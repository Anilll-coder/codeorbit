"""Generate the site's data files from the tool itself.

Hand-written documentation is wrong within two releases and nobody notices,
because nothing fails. Both files here are read out of the live objects:

  site/commands.json   every command and flag, from the Click command tree
  site/languages.json  every language and extension, from the registry

So the site cannot claim an option that does not exist, and it cannot claim to
read a language this build has no grammar for. Only the examples are written by
hand, and a test asserts every command has one.

    python scripts/gen_commands.py          # rewrite both
    python scripts/gen_commands.py --check  # fail if either is stale (CI)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import click
import typer.main

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from codeorbit.cli import app  # noqa: E402

SITE = Path(__file__).resolve().parent.parent / "site"
OUT = SITE / "commands.json"
LANGS_OUT = SITE / "languages.json"

# What someone would actually type. One line per example, with the reason it is
# worth showing - the site renders the note under the command.
EXAMPLES: dict[str, list[tuple[str, str]]] = {
    "index": [
        ("codeorbit index .", "Build the graph for the current project."),
        ("codeorbit index ~/code/app", "Index somewhere else."),
        ("codeorbit index --full", "Re-parse every file, ignoring the hash cache."),
    ],
    "status": [
        ("codeorbit status", "What the index holds, and whether Ollama is up."),
    ],
    "langs": [
        ("codeorbit langs", "Which languages and file types this install can read."),
        ("codeorbit langs --verbose", "The full list, not a summary."),
    ],
    "embed": [
        ("codeorbit embed", "One time. Lets `ask` find code by meaning, not just names."),
    ],
    "search": [
        ("codeorbit search Console", "Find symbols whose name matches."),
        ("codeorbit search render --limit 30", "More results."),
    ],
    "show": [
        ("codeorbit show Console.print", "Source, callers and callees in one view."),
    ],
    "callers": [
        ("codeorbit callers render", "Who calls this."),
    ],
    "impact": [
        ("codeorbit impact Segment", "Everything that transitively reaches this symbol."),
        ("codeorbit impact Segment --depth 2", "Stop at two hops."),
    ],
    "entry": [
        ("codeorbit entry", "What the most code depends on: where to start reading."),
    ],
    "dead": [
        ("codeorbit dead", "Definitions nothing in the project calls."),
    ],
    "why": [
        ("codeorbit why make_user normalize", "The call path between two symbols."),
    ],
    "viz": [
        ("codeorbit viz", "Explore the graph in a browser, served from your machine."),
        ("codeorbit viz --focus Segment", "Open centred on one symbol."),
        ("codeorbit viz --out graph.html", "Write a standalone file instead of serving."),
        ("codeorbit viz --format mermaid", "A diagram to paste into a report."),
    ],
    "ask": [
        ('codeorbit ask "How does Console.print render output?"',
         "Answered by a local model, grounded in the graph."),
        ('codeorbit ask "what calls load?" --show-context',
         "See exactly what the model was given."),
    ],
    "agent": [
        ("codeorbit agent",
         "Start a session. Ask, read, ask again; Ollama is started for you."),
        ("codeorbit agent .",
         "The same, on this directory. A path is not treated as a question."),
        ('codeorbit agent "is load safe to change?"',
         "One question, one answer. The model drives the tools itself."),
        ("codeorbit agent --check",
         "Which of your local models can actually call tools."),
        ("codeorbit agent --provider openai --model gpt-4o-mini",
         "Drive the same tools with any OpenAI-compatible model instead."),
        ("codeorbit agent --provider openai --model local-model "
         "--base-url http://localhost:1234/v1",
         "...or a local server: LM Studio, vLLM, llama.cpp."),
        ("codeorbit agent --provider anthropic --model claude-sonnet-5",
         "...or Claude directly. Reads ANTHROPIC_API_KEY, never a CLI argument."),
    ],
    "review": [
        ("codeorbit review", "Review your working tree with its blast radius."),
        ("codeorbit review --base main", "Review the branch against main."),
        ("codeorbit review --staged --no-llm", "Just the risk table, instantly."),
        ("codeorbit review --pr 42", "Review a GitHub PR against a graph of its own head."),
        ("codeorbit review --pr 42 --post", "...and offer to post it back. Asks first."),
    ],
    "audit": [
        ("codeorbit audit", "Bugs and security issues, ranked by how much they reach."),
        ("codeorbit audit -s high --explain", "High severity only, explained by the model."),
    ],
    "fix": [
        ("codeorbit fix -s high", "Propose fixes. Preview only, nothing is written."),
        ("codeorbit fix -s high --apply --test", "Write them, gated on your test suite."),
    ],
    "mcp": [
        ("codeorbit mcp", "Serve the graph over MCP. Agents run this, you rarely do."),
        ("codeorbit mcp --lean", "Two tools and grep-sized answers, for strong models."),
    ],
    "hook": [
        ("codeorbit hook", "Claude Code runs this on each prompt (a UserPromptSubmit "
         "hook) and adds the ranked code to it."),
    ],
    "install-hook": [
        ("codeorbit install-hook", "Turn the prompt hook on for this project."),
        ("codeorbit install-hook --remove", "...and off again."),
    ],
    "install-mcp": [
        ("codeorbit install-mcp", "Register with Claude Code."),
        ("codeorbit install-mcp -a cursor",
         "...or Cursor, Windsurf, VS Code, or the Claude desktop app."),
        ("codeorbit install-mcp -a vscode", "Writes .vscode/mcp.json."),
        ("codeorbit install-mcp -a claude-desktop",
         "No per-project file for this one - writes the app's global config."),
        ("codeorbit install-mcp --print",
         "Show the config for any other MCP client to paste in by hand."),
    ],
    "upgrade": [
        ("codeorbit upgrade", "Upgrade in place from wherever it was installed."),
        ("codeorbit upgrade --dry-run", "Show what would happen."),
    ],
    "uninstall": [
        ("codeorbit uninstall --dry-run", "Show exactly what removal would touch."),
        ("codeorbit uninstall", "Remove it. Project indexes are kept."),
    ],
}


def param_kind(p: click.Parameter) -> str:
    """option or argument, without isinstance.

    Typer's TyperOption does not subclass click.Option in every Typer/Click
    combination - here its MRO is Parameter only - so an isinstance check
    silently discards every flag and the generated page documents a command as
    having no options at all. `param_type_name` is Click's own discriminator
    and is stable across both.
    """
    kind = getattr(p, "param_type_name", "")
    if kind in ("option", "argument"):
        return kind
    return "option" if any(o.startswith("-") for o in getattr(p, "opts", [])) else "argument"


def describe_param(p: click.Parameter) -> dict | None:
    if param_kind(p) == "argument":
        return {
            "kind": "argument",
            "name": (p.metavar or p.name or "").strip(),
            "help": (getattr(p, "help", "") or "").strip(),
            "required": bool(p.required),
        }
    if p.name == "help":
        return None
    default = p.default
    if default in (None, False):
        default = ""
    elif default is True:
        default = "on"
    else:
        default = str(default)
    return {
        "kind": "option",
        "name": ", ".join(p.opts + p.secondary_opts),
        "help": (p.help or "").strip(),
        "required": bool(p.required),
        "default": default,
        "metavar": (p.metavar or "").strip(),
    }


def build() -> dict:
    cli = typer.main.get_command(app)
    ctx = click.Context(cli, info_name="codeorbit")

    commands = []
    for name in sorted(cli.list_commands(ctx)):
        cmd = cli.get_command(ctx, name)
        if cmd is None or cmd.hidden:
            continue

        doc = (cmd.help or "").strip()
        summary = (cmd.short_help or doc.split("\n")[0]).strip()
        # Anything after the first line is the longer explanation.
        rest = "\n".join(doc.split("\n")[1:]).strip()

        params = [describe_param(p) for p in cmd.params]
        params = [p for p in params if p]

        sub = click.Context(cmd, info_name=name, parent=ctx)
        commands.append({
            "name": name,
            "panel": getattr(cmd, "rich_help_panel", "") or "Other",
            "summary": summary,
            "description": rest,
            # typer >= 0.28 brackets an optional argument twice ("[[PATH]]").
            # Normalised so the committed file does not depend on its version.
            "usage": re.sub(r"\[\[([^\[\]]+)\]\]", r"[\1]",
                            " ".join(cmd.collect_usage_pieces(sub))),
            "arguments": [p for p in params if p["kind"] == "argument"],
            "options": [p for p in params if p["kind"] == "option"],
            "examples": [{"cmd": c, "note": n}
                         for c, n in EXAMPLES.get(name, [])],
        })

    # Panel order comes from the CLI's own ordering, which is the order the
    # commands are defined in, so the site groups them the way --help does.
    seen: list[str] = []
    for c in sorted(commands, key=lambda c: c["name"]):
        if c["panel"] not in seen:
            seen.append(c["panel"])

    return {
        "generated_by": "scripts/gen_commands.py",
        "panels": PANEL_ORDER + [p for p in seen if p not in PANEL_ORDER],
        "commands": commands,
    }


PANEL_ORDER = [
    "Build the graph", "Explore", "Ask questions",
    "Review and fix", "Connect an AI agent", "Manage this install",
]


# The languages read by a hand-written extractor rather than the generic one.
TIER_BUILTIN = ("python", "javascript", "typescript", "tsx")


def build_languages() -> dict:
    """The language registry, as the site renders it.

    Generated rather than written down, because the numbers *are* the claim. A
    page saying "137 languages" beside a build that reads three would be worse
    than a page that said nothing, and that is exactly the drift nobody
    notices.
    """
    from codeorbit import langs
    from codeorbit.extract import generic

    supported = sorted(langs.supported())
    # .vue/.svelte/.astro/.html are read by the hand-written JS/TS extractors.
    builtin = [lang for lang in (*TIER_BUILTIN, *sorted(langs.EMBEDDED))
               if lang in supported]
    tabled = sorted(set(generic.TUNED) & set(supported) - set(builtin))
    inferred = [lang for lang in supported
                if lang not in tabled and lang not in builtin]

    by_lang: dict[str, list[str]] = {}
    for suffix, lang in sorted(langs.SUFFIX.items()):
        if lang in supported:
            by_lang.setdefault(lang, []).append(suffix)

    return {
        "count": len(supported),
        "suffixes": sum(len(v) for v in by_lang.values()),
        "tiers": {
            "builtin": builtin,
            "tabled": tabled,
            "inferred": len(inferred),
        },
        "embedded": sorted(langs.EMBEDDED),
        "languages": [
            {
                "id": lang,
                "suffixes": by_lang.get(lang, []),
                "tier": ("builtin" if lang in builtin
                         else "tabled" if lang in tabled else "inferred"),
            }
            for lang in supported
        ],
    }


def _sync(path: Path, data: dict, check: bool, label: str) -> int:
    text = json.dumps(data, indent=2) + "\n"
    if check:
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current != text:
            print(f"{path} is out of date. Run: python scripts/gen_commands.py")
            return 1
        print(f"{path} is up to date.")
        return 0

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    print(f"wrote {path} ({label})")
    return 0


def main() -> int:
    check = "--check" in sys.argv
    commands = build()
    languages = build_languages()

    # Both files, always, and the worse of the two exit codes. A run that fixed
    # one and left the other stale is how a site ends up half-right.
    rc = _sync(OUT, commands, check, f"{len(commands['commands'])} commands")
    rc |= _sync(LANGS_OUT, languages, check, f"{languages['count']} languages")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
