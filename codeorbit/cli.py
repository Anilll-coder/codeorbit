"""CodeOrbit CLI - local-first code intelligence with graph-grounded LLMs."""
from __future__ import annotations

import asyncio
import contextlib
import sys
from pathlib import Path

import requests
import typer
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from . import audit as auditmod
from . import context as ctxmod
from . import db, llm, query
from . import review as reviewmod
from .indexer import index_project
from .resolve import resolve_project

SEV_COLOR = {"high": "red", "medium": "yellow", "low": "dim"}

EPILOG = """[bold]Start here[/bold]
  codeorbit index .                      build the graph for this project
  codeorbit ask "how does X work?"       ask the local model about it

[bold]Then[/bold]
  codeorbit viz                          explore it in a browser
  codeorbit review                       review your change with its blast radius
  codeorbit install-mcp                  hand the graph to Claude Code or Cursor

[dim]Every command takes a project path: codeorbit -p ~/code/app audit
Full documentation: https://anilll-coder.github.io/codeorbit/[/dim]"""

app = typer.Typer(
    add_completion=False,
    rich_markup_mode="rich",
    # A bare `codeorbit` used to print a usage error. For a tool with twenty
    # commands, the help IS the answer to "what do I type".
    no_args_is_help=True,
    help="Local code intelligence over a code graph.",
    epilog=EPILOG,
)
console = Console()

PATH_HELP = "Project to work on (default: the current directory)"

# --path may be given once before the command (`codeorbit -p DIR audit`) or on
# the command itself (`codeorbit audit -p DIR`). The per-command option wins.
# Without the shared one, every command had to repeat it and the two commands
# that took a positional path behaved differently from the rest.
_shared: dict[str, str | None] = {"path": None}


def _version_callback(value: bool):
    """Print what is installed and where it runs from, then exit.

    "Where from" is half the point: a stale install and a broken install look
    identical without it.
    """
    if not value:
        return
    from . import upgrade as upgrademod

    console.print(f"codeorbit {upgrademod.version()}")
    console.print(f"[dim]running from {Path(sys.executable).parent}[/dim]")
    src = upgrademod.editable_source() or upgrademod.recorded_source()
    if src:
        console.print(f"[dim]installed from {src}[/dim]")
    raise typer.Exit()


@app.callback()
def _root(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    version: bool = typer.Option(None, "--version", "-V", callback=_version_callback,
                                 is_eager=True, help="Show the installed version"),
):
    """Local code intelligence over a code graph."""
    _shared["path"] = path


from .llm import OllamaError as OllamaErrorType  # noqa: E402
from .providers import ProviderError as ProviderErrorType  # noqa: E402


def _resolve(path: str | None) -> str:
    return path or _shared["path"] or "."


def _looks_like_a_path(text: str) -> bool:
    """Is this argument a directory rather than a question?

    Narrow on purpose. "." and ".." and an existing directory are paths; a
    sentence is not, even one that happens to contain a slash. A question is
    never a bare token that resolves to a directory on disk.
    """
    text = text.strip()
    if not text or " " in text or "?" in text:
        return False
    if text in (".", ".."):
        return True
    try:
        return Path(text).expanduser().is_dir()
    except OSError:
        return False


def _open(path: str | None):
    root = Path(_resolve(path)).resolve()
    try:
        return root, query.open_graph(root)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)


def _pick(conn, name: str):
    hits = query.search(conn, name, limit=10)
    if not hits:
        console.print(f"[red]No symbol matching[/red] {name!r}")
        raise typer.Exit(1)
    return hits[0]


def _report_skipped(st: dict) -> None:
    """Name the languages in this tree that no installed grammar can read.

    An index that quietly produced nothing was the worst outcome of the old
    nine-suffix registry: a Kotlin or Go project reported "0 files" and gave no
    reason, and the obvious conclusion was that the tool was broken. Saying
    which languages were skipped, and what would fix it, costs one line.
    """
    from . import langs as langsmod

    missing = st.get("skipped") or []
    if not missing:
        return
    named = ", ".join(f"{lang} ({n})" for lang, n in missing[:6])
    console.print(f"  [yellow]skipped[/yellow] [dim]{named}"
                  f"{' and more' if len(missing) > 6 else ''}"
                  " - no grammar installed[/dim]")
    if not langsmod.summary()["pack"]:
        console.print("  [dim]pip install tree-sitter-language-pack adds "
                      "grammars for ~370 languages.[/dim]")


@app.command(rich_help_panel="Build the graph")
def langs(
    verbose: bool = typer.Option(False, "--verbose", "-v",
                                 help="List every language, not just a summary"),
):
    """Which languages and file types this installation can read."""
    from .langs import summary

    s = summary()
    console.print(f"[bold]{s['count']}[/bold] languages, "
                  f"[bold]{len(s['suffixes'])}[/bold] file extensions")
    console.print("[dim]single-file components (script block is parsed): "
                  + ", ".join(s["embedded"]) + "[/dim]")
    if not s["pack"]:
        console.print("\n[yellow]Only the three built-in grammars are "
                      "available.[/yellow]")
        console.print("[dim]pip install tree-sitter-language-pack adds the "
                      "rest.[/dim]")

    if verbose:
        console.print("\n" + "  ".join(s["languages"]))
    else:
        console.print("\n" + "  ".join(s["languages"][:40])
                      + f"  [dim]... and {max(0, s['count'] - 40)} more "
                      "(--verbose for all)[/dim]")


@app.command(rich_help_panel="Build the graph")
def index(
    path_arg: str = typer.Argument(None, metavar="[PATH]", help="Project root to index"),
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    full: bool = typer.Option(False, "--full", help="Re-parse every file, ignoring hashes"),
):
    """Parse the project and build its graph (only changed files, unless --full)."""
    root = Path(_resolve(path or path_arg)).resolve()
    console.print(f"Indexing [bold]{root}[/bold]")
    with console.status("parsing..."):
        st = index_project(root, full=full)

    if not full and st["unchanged"] and not st["touched"]:
        console.print(
            f"  [green]up to date[/green] - {st['unchanged']} file(s) unchanged, nothing to parse"
        )
    else:
        detail = []
        if st["added"]:
            detail.append(f"{st['added']} new")
        if st["changed"]:
            detail.append(f"{st['changed']} changed")
        if st["removed"]:
            detail.append(f"{st['removed']} removed")
        if st["unchanged"]:
            detail.append(f"{st['unchanged']} unchanged")
        console.print(
            f"  parsed [bold]{st['files']}[/bold] files "
            f"([bold]{st['loc']:,}[/bold] lines) -> "
            f"[bold]{st['nodes']}[/bold] symbols"
            + (f"   [dim]({', '.join(detail)})[/dim]" if detail else "")
        )

    _report_skipped(st)

    # Resolution is whole-graph: a call site binds against every definition in
    # the project, so it cannot be done per-file. But if no file was touched,
    # nothing it would compute has changed - skip it rather than redo it.
    conn = db.connect(root)
    have_edges = conn.execute("SELECT count(*) FROM edges").fetchone()[0]
    conn.close()

    if not full and st["touched"] == 0 and have_edges:
        console.print(f"  [dim]graph unchanged: {have_edges} edges (resolve skipped)[/dim]")
        console.print(f"[green]Done.[/green] Index at {db.db_path(root)}")
        return

    with console.status("resolving references..."):
        rs = resolve_project(root)
    total = rs["exact"] + rs["heuristic"] + rs["unresolved"]
    pct = 100 * (rs["exact"] + rs["heuristic"]) / max(total, 1)
    console.print(
        f"  resolved [bold]{rs['exact']}[/bold] exact + "
        f"[bold]{rs['heuristic']}[/bold] heuristic call edges "
        f"([bold]{pct:.0f}%[/bold] of in-project call sites)"
    )
    console.print(f"  graph: [bold]{rs['edges']}[/bold] edges")
    console.print(f"[green]Done.[/green] Index at {db.db_path(root)}")


@app.command(rich_help_panel="Build the graph")
def status(
    path_arg: str = typer.Argument(None, metavar="[PATH]"),
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
):
    """Show what the index contains."""
    root, conn = _open(path or path_arg)
    st = db.stats(conn)
    t = Table(show_header=False, box=None)
    t.add_row("project", str(root))
    for k in ("files", "loc", "nodes", "edges"):
        t.add_row(k, f"{st[k]:,}")
    kinds = conn.execute(
        "SELECT kind, count(*) c FROM nodes GROUP BY kind ORDER BY c DESC"
    ).fetchall()
    t.add_row("symbols", ", ".join(f"{r['kind']}={r['c']}" for r in kinds))
    ek = conn.execute(
        "SELECT kind, count(*) c FROM edges GROUP BY kind ORDER BY c DESC"
    ).fetchall()
    t.add_row("edges by kind", ", ".join(f"{r['kind']}={r['c']}" for r in ek))
    t.add_row("ollama", "up" if llm.available() else "[red]not running[/red]")
    console.print(Panel(t, title="CodeOrbit"))


@app.command(rich_help_panel="Explore")
def search(term: str, path: str = typer.Option(None, "--path", "-p", help=PATH_HELP), limit: int = 15):
    """Find symbols by name."""
    root, conn = _open(path)
    rows = query.search(conn, term, limit)
    if not rows:
        console.print("[yellow]no matches[/yellow]")
        return
    t = Table("kind", "symbol", "location")
    for r in rows:
        t.add_row(r["kind"], r["qname"], f"{r['path']}:{r['start_line']}")
    console.print(t)


@app.command(rich_help_panel="Explore")
def show(name: str, path: str = typer.Option(None, "--path", "-p", help=PATH_HELP)):
    """Show a symbol's source with its callers and callees."""
    root, conn = _open(path)
    row = _pick(conn, name)
    console.print(
        f"[bold]{row['kind']} {row['qname']}[/bold]  "
        f"[dim]{row['path']}:{row['start_line']}-{row['end_line']}[/dim]"
    )
    ins = query.callers(conn, row["id"])
    outs = query.callees(conn, row["id"])
    if ins:
        console.print("\n[cyan]called by[/cyan]")
        for c in ins:
            mark = "" if c["resolution"] == "exact" else " [dim](uncertain)[/dim]"
            console.print(f"  {c['qname']}  [dim]{c['path']}:{c['call_line']}[/dim]{mark}")
    if outs:
        console.print("\n[cyan]calls[/cyan]")
        for c in outs:
            mark = "" if c["resolution"] == "exact" else " [dim](uncertain)[/dim]"
            console.print(f"  {c['qname']}  [dim]line {c['call_line']}[/dim]{mark}")
    body = query.source_of(root, row, max_lines=120)
    if body:
        console.print()
        console.print(Syntax(body, row["lang"], theme="ansi_dark", word_wrap=False))


@app.command(rich_help_panel="Explore")
def callers(name: str, path: str = typer.Option(None, "--path", "-p", help=PATH_HELP)):
    """Who calls this symbol."""
    root, conn = _open(path)
    row = _pick(conn, name)
    rows = query.callers(conn, row["id"], limit=50)
    console.print(f"[bold]{len(rows)}[/bold] callers of {row['qname']}")
    for c in rows:
        console.print(f"  {c['qname']}  [dim]{c['path']}:{c['call_line']}[/dim]")


@app.command(rich_help_panel="Explore")
def impact(name: str, path: str = typer.Option(None, "--path", "-p", help=PATH_HELP), depth: int = 3):
    """Blast radius: everything that transitively reaches this symbol."""
    root, conn = _open(path)
    row = _pick(conn, name)
    hits = query.impact(conn, row["id"], depth)
    console.print(
        f"Changing [bold]{row['qname']}[/bold] can affect "
        f"[bold]{len(hits)}[/bold] symbols (depth {depth})"
    )
    for d, r in hits[:40]:
        console.print(f"  {'  ' * (d - 1)}[dim]{d}[/dim] {r['qname']}  [dim]{r['path']}[/dim]")
    tests = query.affected_tests(conn, row["id"], depth + 1)
    if tests:
        console.print(f"\n[yellow]tests to run ({len(tests)})[/yellow]")
        for t in tests[:20]:
            console.print(f"  {t['qname']}  [dim]{t['path']}[/dim]")


@app.command(rich_help_panel="Explore")
def entry(path: str = typer.Option(None, "--path", "-p", help=PATH_HELP)):
    """What the most code depends on - a place to start reading."""
    root, conn = _open(path)
    t = Table("fan-in", "symbol", "location")
    for r in query.entry_points(conn):
        t.add_row(str(r["fan_in"]), r["qname"], f"{r['path']}:{r['start_line']}")
    console.print(t)


@app.command(rich_help_panel="Explore")
def dead(path: str = typer.Option(None, "--path", "-p", help=PATH_HELP)):
    """Definitions nothing in the project calls."""
    root, conn = _open(path)
    rows = query.dead_code(conn)
    console.print(f"[bold]{len(rows)}[/bold] uncalled definitions")
    for r in rows:
        span = r["end_line"] - r["start_line"] + 1
        console.print(f"  {r['qname']}  [dim]{r['path']}:{r['start_line']} ({span} lines)[/dim]")


@app.command(rich_help_panel="Ask questions")
def ask(
    question: str,
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    model: str = typer.Option(llm.DEFAULT_MODEL, "--model", "-m"),
    symbols: int = typer.Option(2, "--symbols", "-n", help="How many symbols to retrieve"),
    max_tokens: int = typer.Option(320, "--max-tokens", "-t",
                                   help="Cap the answer length (CPU generates ~1-2 tok/s)"),
    show_context: bool = typer.Option(False, "--show-context", help="Print what was retrieved"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Retrieve only, skip the model"),
    no_semantic: bool = typer.Option(False, "--no-semantic",
                                     help="Keyword retrieval only (for A/B comparison)"),
):
    """Ask a question about the codebase, answered from the graph by a local model."""
    root, conn = _open(path)

    with console.status("retrieving from graph..."):
        ctx, picks = ctxmod.build(root, conn, question, max_symbols=symbols,
                                  semantic=not no_semantic)

    if not picks:
        console.print("[yellow]Nothing in the graph matched that question.[/yellow]")
        console.print("Try naming a symbol, or run [bold]codeorbit search <name>[/bold].")
        raise typer.Exit(1)

    console.print("[dim]retrieved: " + ", ".join(
        f"{p['qname']} ({p['path']}:{p['start_line']})" for p in picks
    ) + f"  |  {len(ctx):,} chars[/dim]\n")

    if show_context:
        console.print(Panel(ctx[:6000], title="context"))

    if no_llm:
        return

    if not llm.available():
        console.print("[red]Ollama is not running.[/red] Start it with: ollama serve")
        raise typer.Exit(1)

    have = llm.models()
    if model not in have and f"{model}:latest" not in have:
        console.print(f"[red]Model {model!r} not found.[/red] Installed: {', '.join(have)}")
        raise typer.Exit(1)

    prompt = ctxmod.prompt_for(question, ctx)
    try:
        for piece in llm.stream(prompt, model=model, system=ctxmod.SYSTEM,
                                num_predict=max_tokens):
            sys.stdout.write(piece)
            sys.stdout.flush()
    except llm.OllamaError as e:
        console.print(f"\n[red]{e}[/red]")
        raise typer.Exit(1)
    print()


@app.command(rich_help_panel="Review and fix")
def review(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    base: str = typer.Option(None, "--base", "-b",
                             help="Review against this ref (e.g. main, HEAD~1)"),
    staged: bool = typer.Option(False, "--staged", help="Review staged changes only"),
    model: str = typer.Option(llm.DEFAULT_MODEL, "--model", "-m"),
    symbols: int = typer.Option(4, "--symbols", "-n", help="Max changed symbols to review"),
    max_tokens: int = typer.Option(400, "--max-tokens", "-t"),
    show_context: bool = typer.Option(False, "--show-context"),
    no_llm: bool = typer.Option(False, "--no-llm", help="Show the blast radius, skip the model"),
    pr: int = typer.Option(None, "--pr", help="Review this GitHub pull request instead"),
    repo: str = typer.Option(None, "--repo",
                             help="owner/name, when the PR is not in origin's repository"),
    post: bool = typer.Option(False, "--post",
                              help="Post the review to the PR (asks first)"),
):
    """Review the current change together with what the graph says it reaches."""
    # A pull request never uses this project's index: it is reviewed against a
    # graph built from its own head, so resolve the path without opening the
    # local database, which may not even exist yet.
    if pr:
        if staged or base:
            console.print("[red]--pr cannot be combined with --staged or --base.[/red] "
                          "A pull request already says what it is against.")
            raise typer.Exit(1)
        return _review_pr(Path(_resolve(path)).resolve(), pr, repo, model,
                          symbols, max_tokens, show_context, no_llm, post)

    if post:
        console.print("[red]--post only applies to --pr.[/red] "
                      "There is nowhere to post a review of a local change.")
        raise typer.Exit(1)

    root, conn = _open(path)

    if not reviewmod.is_repo(root):
        console.print(f"[red]{root} is not a git repository.[/red]")
        raise typer.Exit(1)

    try:
        with console.status("reading diff and walking the graph..."):
            diff, changed, summary = reviewmod.collect(root, conn, base, staged, symbols)
    except reviewmod.GitError as e:
        console.print(f"[red]git: {e}[/red]")
        raise typer.Exit(1)

    if not diff.strip():
        where = "staged" if staged else (f"vs {base}" if base else "working tree")
        console.print(f"[yellow]No changes to review ({where}).[/yellow]")
        raise typer.Exit(0)

    console.print(
        f"[bold]{summary['files']}[/bold] file(s) changed  "
        f"[green]+{summary['added']}[/green] [red]-{summary['removed']}[/red]  |  "
        f"[bold]{summary['symbols']}[/bold] symbol(s) touched"
    )

    if changed:
        t = Table("symbol", "signature", "blast", "callers", "tests",
                  title="what the change reaches")
        for cs in changed:
            t.add_row(
                cs.row["qname"],
                ("[red]changed[/red]" if cs.callers else "changed")
                if cs.signature_change else "",
                str(cs.blast),
                str(len(cs.callers)),
                str(len(cs.tests)) if cs.tests else "[red]none[/red]",
            )
        console.print(t)
        for cs in changed:
            if cs.signature_change and cs.callers:
                console.print(
                    f"[red]![/red] {cs.row['qname']}: signature changed and "
                    f"{len(cs.callers)} caller(s) may not match - "
                    + ", ".join(f"{c['path']}:{c['call_line']}" for c in cs.callers[:4]))

    if summary["unindexed"]:
        console.print(
            "[yellow]not in the index[/yellow] (nothing known about what they reach): "
            + ", ".join(summary["unindexed"][:6])
        )

    prompt = reviewmod.build_prompt(root, diff, changed, summary)
    if show_context:
        console.print(Panel(prompt[:6000], title="review context"))
    if no_llm:
        return

    if not llm.available():
        console.print("[red]Ollama is not running.[/red] Start it with: ollama serve")
        raise typer.Exit(1)

    console.print()
    try:
        for piece in llm.stream(prompt, model=model, system=reviewmod.SYSTEM,
                                num_predict=max_tokens):
            sys.stdout.write(piece)
            sys.stdout.flush()
    except llm.OllamaError as e:
        console.print(f"\n[red]{e}[/red]")
        raise typer.Exit(1)
    print()


def _review_pr(root: Path, number: int, repo_slug: str, model: str,
               symbols: int, max_tokens: int, show_context: bool,
               no_llm: bool, post: bool) -> None:
    """Review a GitHub pull request against a graph of its own head."""
    from . import github as ghmod
    from . import pr as prmod

    if not reviewmod.is_repo(root):
        console.print(f"[red]{root} is not a git repository.[/red] "
                      "Reviewing a PR needs one, to check its head out.")
        raise typer.Exit(1)

    try:
        with console.status("reading the pull request...") as st:
            data = prmod.prepare(root, number, repo_slug, symbols,
                                 progress=st.update)
    except (ghmod.GitHubError, prmod.PRError) as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)

    pr, s = data.pr, data.summary
    console.print(
        f"[bold]{data.repo.slug}#{pr.number}[/bold]  {pr.title}\n"
        f"[dim]by {pr.author}  |  {pr.base_ref} <- {pr.head_ref} "
        f"@ {pr.head_sha[:12]}"
        + ("  |  DRAFT" if pr.draft else "") + "[/dim]"
    )
    console.print(
        f"[bold]{s['files']}[/bold] file(s) changed  "
        f"[green]+{s['added']}[/green] [red]-{s['removed']}[/red]  |  "
        f"[bold]{s['symbols']}[/bold] symbol(s) touched"
    )

    if data.changed:
        t = Table("symbol", "blast", "callers", "tests",
                  title="what this PR reaches")
        for cs in data.changed:
            t.add_row(cs.row["qname"], str(cs.blast), str(len(cs.callers)),
                      str(len(cs.tests)) if cs.tests else "[red]none[/red]")
        console.print(t)

    if s["unindexed"]:
        console.print(
            "[yellow]not in the index[/yellow] (nothing known about what they "
            "reach): " + ", ".join(s["unindexed"][:6]))

    if show_context:
        console.print(Panel(data.prompt[:6000], title="review context"))
    if no_llm:
        return

    if not llm.available():
        console.print("[red]Ollama is not running.[/red] Start it with: ollama serve")
        raise typer.Exit(1)

    console.print()
    pieces: list[str] = []
    try:
        for piece in llm.stream(data.prompt, model=model, system=data.system,
                                num_predict=max_tokens):
            pieces.append(piece)
            sys.stdout.write(piece)
            sys.stdout.flush()
    except llm.OllamaError as e:
        console.print(f"\n[red]{e}[/red]")
        raise typer.Exit(1)
    print()

    if not post:
        return

    text = "".join(pieces).strip()
    if not text:
        console.print("[yellow]The model returned nothing. Not posting.[/yellow]")
        return

    # Posting is public, attributed to the token's owner, and notifies everyone
    # watching the PR. It gets an explicit yes, every time, and the URL is
    # printed first so it is obvious which pull request is about to be written
    # to. Nothing about a review being requested implies consent to publish it.
    body = prmod.comment_body(text, pr, s)
    console.print()
    console.print(
        f"[bold]About to post this review[/bold] to "
        f"https://github.com/{data.repo.slug}/pull/{pr.number}")
    console.print("[dim]It will be public, attributed to your GitHub account, "
                  "and will notify everyone watching the PR.[/dim]")
    if not typer.confirm("Post it?"):
        console.print("[yellow]Not posted.[/yellow]")
        return

    tok = ghmod.token()
    if not tok:
        console.print(f"[red]{ghmod.NO_TOKEN}[/red]")
        raise typer.Exit(1)
    try:
        url = ghmod.post_review(data.repo, pr.number, tok, body,
                                commit_sha=pr.head_sha)
    except ghmod.GitHubError as e:
        console.print(f"[red]Could not post: {e}[/red]")
        raise typer.Exit(1)
    console.print(f"[green]Posted[/green] {url}")


@app.command(rich_help_panel="Review and fix")
def audit(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    severity: str = typer.Option("low", "--severity", "-s",
                                 help="Minimum severity: high, medium or low"),
    include_tests: bool = typer.Option(False, "--include-tests"),
    limit: int = typer.Option(25, "--limit", "-l", help="Findings to display"),
    explain: bool = typer.Option(False, "--explain",
                                 help="Ask the local model which are real and how to fix them"),
    model: str = typer.Option(llm.DEFAULT_MODEL, "--model", "-m"),
    max_tokens: int = typer.Option(400, "--max-tokens", "-t"),
    findings_to_explain: int = typer.Option(4, "--explain-count"),
):
    """Find bugs and security issues, ranked by how much code they reach."""
    root, conn = _open(path)

    if severity not in ("high", "medium", "low"):
        console.print("[red]--severity must be high, medium or low[/red]")
        raise typer.Exit(1)

    with console.status("scanning..."):
        report = auditmod.audit_project(root, conn, include_tests, severity)

    counts = report.by_severity()
    if not report.findings:
        console.print(
            f"[green]No findings[/green] in {report.files_scanned} files "
            f"({report.lines_scanned:,} lines)."
        )
        return

    console.print(
        f"[bold]{len(report.findings)}[/bold] finding(s) in "
        f"{report.files_scanned} files ({report.lines_scanned:,} lines)   "
        + "  ".join(
            f"[{SEV_COLOR[s]}]{counts.get(s, 0)} {s}[/{SEV_COLOR[s]}]"
            for s in ("high", "medium", "low") if counts.get(s)
        )
    )

    t = Table("sev", "finding", "location", "inside", "reach", "test")
    for f in report.findings[:limit]:
        c = SEV_COLOR[f.rule.severity]
        t.add_row(
            f"[{c}]{f.rule.severity}[/{c}]",
            f.rule.title,
            f"{f.path}:{f.line}",
            (f.symbol or "-").rsplit(".", 2)[-1],
            str(f.blast) if f.blast else "-",
            "yes" if f.tested else "[red]no[/red]",
        )
    console.print(t)

    if len(report.findings) > limit:
        console.print(f"[dim]... and {len(report.findings) - limit} more (raise --limit)[/dim]")

    if not explain:
        console.print("\n[dim]--explain asks the local model which are real and how to fix them[/dim]")
        return

    if not llm.available():
        console.print("[red]Ollama is not running.[/red] Start it with: ollama serve")
        raise typer.Exit(1)

    prompt = auditmod.build_prompt(root, conn, report.findings, findings_to_explain)
    console.print()
    try:
        for piece in llm.stream(prompt, model=model, system=auditmod.SYSTEM,
                                num_predict=max_tokens):
            sys.stdout.write(piece)
            sys.stdout.flush()
    except llm.OllamaError as e:
        console.print(f"\n[red]{e}[/red]")
        raise typer.Exit(1)
    print()


@app.command(rich_help_panel="Review and fix")
def fix(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    rule: str = typer.Option(None, "--rule", "-r", help="Only fix findings from this rule id"),
    severity: str = typer.Option("high", "--severity", "-s"),
    limit: int = typer.Option(3, "--limit", "-l", help="How many findings to attempt"),
    apply_fixes: bool = typer.Option(False, "--apply",
                                     help="Write verified fixes (default: preview only)"),
    with_tests: bool = typer.Option(False, "--test",
                                    help="Also run the test suite against each fix"),
    model: str = typer.Option(llm.DEFAULT_MODEL, "--model", "-m"),
    max_tokens: int = typer.Option(500, "--max-tokens", "-t"),
):
    """Generate fixes for audit findings, verify them, and optionally apply."""
    from . import fixer, verify as verifymod

    root, conn = _open(path)

    if not llm.available():
        console.print("[red]Ollama is not running.[/red] Start it with: ollama serve")
        raise typer.Exit(1)

    with console.status("scanning..."):
        report = auditmod.audit_project(root, conn, min_severity=severity)

    targets = [f for f in report.findings if f.symbol_id is not None]
    if rule:
        targets = [f for f in targets if f.rule.id == rule]
    targets = targets[:limit]

    if not targets:
        console.print("[green]Nothing to fix[/green] at that severity.")
        return

    if with_tests:
        with console.status("checking the test suite is green before we start..."):
            base = verifymod.baseline_tests_pass(root)
        if not base.ok:
            console.print(
                f"[red]Tests already fail before any change[/red] ({base.detail}).\n"
                "Fix that first, or drop --test: otherwise every candidate looks rejected."
            )
            raise typer.Exit(1)
        console.print(f"[dim]baseline tests: {base.detail or 'green'}[/dim]")

    console.print(f"Attempting [bold]{len(targets)}[/bold] fix(es)"
                  + ("  [dim](preview only; --apply writes)[/dim]" if not apply_fixes else ""))

    applied = rejected = skipped = 0

    for i, finding in enumerate(targets, 1):
        console.print(
            f"\n[bold]{i}/{len(targets)}[/bold] [{SEV_COLOR[finding.rule.severity]}]"
            f"{finding.rule.severity}[/{SEV_COLOR[finding.rule.severity]}] "
            f"{finding.rule.title}  [dim]{finding.path}:{finding.line}[/dim]"
        )

        with console.status("asking the model..."):
            cand = fixer.propose(root, conn, finding, model=model, max_tokens=max_tokens)

        if cand is None or cand.replacement is None:
            reason = (cand.error if cand else "could not locate the symbol")
            console.print(f"  [yellow]skipped[/yellow] - {reason}")
            skipped += 1
            continue

        with console.status("verifying in a sandbox..."):
            cand = fixer.verify_candidate(root, cand, with_tests)

        for g in cand.verdict.gates:
            mark = "[green]pass[/green]" if g.ok else "[red]FAIL[/red]"
            extra = f" [dim]{g.detail}[/dim]" if g.detail else ""
            console.print(f"  {g.name:<8} {mark}{extra}")

        if not cand.verdict.ok:
            console.print("  [red]rejected[/red] - not written")
            rejected += 1
            continue

        diff = fixer.diff_lines(cand)
        if diff:
            console.print(Syntax("\n".join(diff), "diff", theme="ansi_dark"))

        if apply_fixes:
            target = fixer.apply(root, cand)
            console.print(f"  [green]applied[/green] -> {target.name} "
                          f"[dim](backup: {target.name}.orig)[/dim]")
            applied += 1
        else:
            console.print("  [green]verified[/green] - rerun with --apply to write it")
            applied += 1

    console.print(
        f"\n[bold]{applied}[/bold] verified"
        + (f", [red]{rejected}[/red] rejected" if rejected else "")
        + (f", [yellow]{skipped}[/yellow] skipped" if skipped else "")
    )
    if applied and apply_fixes:
        console.print("[dim]re-run `codeorbit index` to refresh the graph[/dim]")


@app.command(rich_help_panel="Build the graph")
def embed(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    model: str = typer.Option(llm.EMBED_MODEL, "--model", "-m"),
):
    """Build semantic embeddings so `ask` can find code by meaning, not just names."""
    from . import semantic as sem

    root, conn = _open(path)

    if not llm.available():
        console.print("[red]Ollama is not running.[/red] Start it with: ollama serve")
        raise typer.Exit(1)
    have = llm.models()
    if model not in have and f"{model}:latest" not in have:
        console.print(f"[red]Model {model!r} not found.[/red] Try: ollama pull {model}")
        raise typer.Exit(1)

    todo = len(sem.pending(conn, model))
    if not todo:
        console.print(f"[green]Up to date[/green] - {sem.count(conn, model)} symbols embedded.")
        return

    console.print(f"Embedding [bold]{todo}[/bold] symbol(s) with [bold]{model}[/bold]")
    with console.status("embedding...") as status:
        def tick(done, total):
            status.update(f"embedding... {done}/{total}")
        try:
            st = sem.build(conn, root, model, progress=tick)
        except (requests.ConnectionError, requests.Timeout):
            # Everything embedded before Ollama went away is kept; running this
            # again continues from there.
            done = sem.count(conn, model)
            conn.close()
            console.print(f"[red]Lost the connection to Ollama[/red] - {done} symbol(s) "
                          "embedded so far are kept. Start it again and re-run "
                          "`codeorbit embed` to continue.")
            raise typer.Exit(1)

    console.print(f"  [green]{st['embedded']}[/green] embedded"
                  + (f" ({st['reused']} unchanged, reused)" if st.get("reused") else "")
                  + (f", [red]{st['failed']}[/red] failed" if st["failed"] else ""))
    console.print(f"  {st['total']} symbols now searchable by meaning")
    conn.close()


def _open_browser(target: str, is_file: bool = False) -> None:
    """Open a URL or file, and say plainly when it could not be opened.

    `webbrowser.open` used to be called directly and its answer thrown away, so
    a headless box, a container, an SSH session and WSL all printed "serving
    at..." and then nothing ever appeared. The message below is the whole
    point: on those machines there is nothing to fix, the user just has to be
    told to open the URL themselves.
    """
    from . import browser

    result = (browser.open_file(Path(target)) if is_file
              else browser.open_url(target))
    if result.opened:
        return
    console.print(f"[yellow]Could not open a browser[/yellow] ({result.how}).")
    if result.hint:
        console.print(f"[dim]{result.hint}[/dim]")


def _viz_serve(root: Path, view: str, focus: str, port: int, open_it: bool) -> None:
    """Run the explorer until the user stops it."""
    from . import server as servermod

    if view not in ("modules", "symbols"):
        console.print("[red]--view must be 'modules' or 'symbols'[/red]")
        raise typer.Exit(1)

    def ready(url: str) -> None:
        target = url
        if focus:
            target = f"{url}?view=symbols&focus={focus}"
        elif view == "symbols":
            target = f"{url}?view=symbols"
        console.print(f"[green]CodeOrbit[/green] is serving {root.name} at "
                      f"[bold]{target}[/bold]")
        console.print("[dim]Bound to 127.0.0.1 only - nothing else on your "
                      "network can reach it.[/dim]")
        console.print("[dim]Ctrl-C to stop.[/dim]")
        if open_it:
            _open_browser(target)

    try:
        servermod.serve(root, port, on_ready=ready)
    except OSError as e:
        console.print(f"[red]{e}[/red]")
        raise typer.Exit(1)
    console.print("[dim]Stopped.[/dim]")


@app.command(rich_help_panel="Explore")
def viz(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    view: str = typer.Option("modules", "--view", "-v", help="modules or symbols"),
    focus: str = typer.Option(None, "--focus", "-f",
                              help="Centre the symbol view on this symbol"),
    depth: int = typer.Option(2, "--depth", "-d", help="Hops around --focus"),
    out: str = typer.Option(None, "--out", "-o",
                            help="Write a standalone file instead of serving"),
    fmt: str = typer.Option("html", "--format", help="html or mermaid"),
    port: int = typer.Option(None, "--port", help="Serve on this port instead of the default set"),
    open_it: bool = typer.Option(True, "--open/--no-open", help="Open in a browser"),
):
    """Explore the graph in a browser, served from this machine.

    With --out, writes the old self-contained page instead: one file, no
    server, still works from a USB stick.
    """
    from . import viz as vizmod

    root, conn = _open(path)

    # The server is the default because it can answer questions a static file
    # cannot: search the whole index, open a neighbourhood, read a body. The
    # file is still what you want when the graph has to travel.
    if fmt == "html" and not out:
        conn.close()
        return _viz_serve(root, view, focus, port, open_it)

    if view not in ("modules", "symbols"):
        console.print("[red]--view must be 'modules' or 'symbols'[/red]")
        raise typer.Exit(1)
    if fmt not in ("html", "mermaid"):
        console.print("[red]--format must be 'html' or 'mermaid'[/red]")
        raise typer.Exit(1)

    focus_id = None
    if focus:
        row = _pick(conn, focus)
        focus_id = row["id"]
        view = "symbols"

    with console.status("building the graph..."):
        data = (vizmod.module_graph(conn) if view == "modules"
                else vizmod.symbol_graph(conn, focus_id, depth))

    if not data["nodes"]:
        console.print("[yellow]Nothing to draw[/yellow] - is the project indexed?")
        raise typer.Exit(1)

    if fmt == "mermaid":
        text = vizmod.to_mermaid(data)
        target = Path(out) if out else root / "codeorbit-graph.mmd"
        target.write_text(text, encoding="utf-8")
        console.print(f"[green]Wrote[/green] {target}  "
                      f"[dim]({len(data['nodes'])} nodes)[/dim]")
        return

    title = f"CodeOrbit - {root.name}"
    sub = (f"{len(data['nodes'])} modules, {len(data['edges'])} imports"
           if view == "modules" else
           f"{len(data['nodes'])} symbols, {len(data['edges'])} calls"
           + (f" around {focus}" if focus else ""))

    html = vizmod.render_html(data, title, sub)
    target = Path(out) if out else root / "codeorbit-graph.html"
    target.write_text(html, encoding="utf-8")
    console.print(f"[green]Wrote[/green] {target}  [dim]({sub})[/dim]")

    if open_it:
        _open_browser(str(target), is_file=True)


@app.command(rich_help_panel="Explore")
def why(
    source: str,
    target: str,
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    max_depth: int = typer.Option(8, "--depth", "-d"),
):
    """Show the call path from one symbol to another."""
    root, conn = _open(path)
    a = _pick(conn, source)
    b = _pick(conn, target)

    hops = query.call_path(conn, a["id"], b["id"], max_depth)
    if not hops:
        console.print(
            f"[yellow]No call path[/yellow] from {a['qname']} to {b['qname']} "
            f"within {max_depth} hops."
        )
        console.print("[dim]They may be connected only through dynamic dispatch, "
                      "which static parsing cannot follow.[/dim]")
        raise typer.Exit(1)

    console.print(f"[bold]{len(hops) - 1}[/bold] hop(s) from {a['qname']} to {b['qname']}\n")
    for i, (row, line) in enumerate(hops):
        arrow = "   " if i == 0 else " -> "
        at = f"  [dim]{row['path']}:{line or row['start_line']}[/dim]"
        console.print(f"{arrow}{row['qname']}{at}")


@app.command(rich_help_panel="Connect an AI agent")
def mcp(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    lean: bool = typer.Option(False, "--lean", help="Two tools and grep-sized answers: "
                              "fewest tokens, for strong models."),
):
    """Serve the graph over MCP so Claude Code, Cursor and other agents can use it."""
    from . import mcp_server

    root = Path(_resolve(path)).resolve()

    # stdout is the protocol transport: anything printed there corrupts the
    # stream and the client drops the connection. Everything user-facing in
    # this command therefore goes to stderr.
    if not db.db_path(root).exists():
        print(f"[codeorbit-mcp] warning: {root} is not indexed yet. "
              f"Tools will return guidance until `codeorbit index` is run.",
              file=sys.stderr, flush=True)

    try:
        if lean:
            from . import mcp_lean
            mcp_lean.serve(root)
        else:
            mcp_server.serve(root)
    except KeyboardInterrupt:
        pass


@app.command(rich_help_panel="Connect an AI agent")
def hook():
    """Claude Code UserPromptSubmit hook: add the code a request is about to the prompt.

    Reads the hook's JSON on stdin; prints the ranked locations and the best
    match's relevant lines, or nothing. Configure it in .claude/settings.json:
    {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command",
    "command": "codeorbit hook"}]}]}}
    """
    from . import hook as hookmod
    hookmod.main()


@app.command("install-hook", rich_help_panel="Connect an AI agent")
def install_hook(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    use_global: bool = typer.Option(False, "--global", "-g",
                                    help="Write ~/.claude/settings.json, for every project"),
    shared: bool = typer.Option(False, "--shared",
                                help="Write .claude/settings.json (committed) "
                                     "instead of settings.local.json"),
    remove_it: bool = typer.Option(False, "--remove",
                                   help="Take the hook back out"),
):
    """Turn on the prompt hook for Claude Code: each request arrives with the code it is about.

    Writes `codeorbit hook` as a UserPromptSubmit hook, merged into the
    settings file - other settings and hooks are left as they were. On 30
    held-out issues this cut Sonnet's input tokens 14% at the same accuracy.
    """
    from . import hook_config

    root = Path(_resolve(path)).resolve()
    if remove_it:
        result, err = hook_config.remove(root, use_global, shared)
        if err:
            console.print(f"[red]{err}[/red]")
            raise typer.Exit(1)
        if result.action == "absent":
            console.print(f"[yellow]The hook was not in[/yellow] {result.path}")
            return
        console.print(f"[green]Removed[/green] the hook from {result.path}")
        if result.backup:
            console.print(f"[dim]backup: {result.backup}[/dim]")
        return

    result, err = hook_config.install(root, use_global, shared)
    if err:
        console.print(f"[red]{err}[/red]")
        raise typer.Exit(1)
    verb = {"created": "Wrote", "updated": "Updated",
            "unchanged": "Already configured in"}[result.action]
    console.print(f"[green]{verb}[/green] {result.path}")
    if result.backup:
        console.print(f"[dim]backup: {result.backup}[/dim]")
    if result.others:
        console.print(f"[dim]other hooks left untouched: {', '.join(result.others)}[/dim]")
    if not use_global and not db.db_path(root).exists():
        console.print(f"[yellow]Note:[/yellow] {root} is not indexed yet; the hook "
                      "stays silent until you run:")
        print(f"  codeorbit index {root}")
    console.print("[dim]Takes effect from the next Claude Code session.[/dim]")


PROVIDER_HELP = (
    "ollama (default, fully local, no key) | openai (any OpenAI-compatible "
    "server: LM Studio, vLLM, llama.cpp, or the real OpenAI API) | anthropic "
    "(Claude models directly)"
)


@app.command(rich_help_panel="Ask questions")
def agent(
    question: str = typer.Argument(
        None, help="A question. Omit it to start an interactive session."),
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    model: str = typer.Option(None, "--model", "-m",
                              help="A tool-calling model, meaningful to --provider"),
    provider: str = typer.Option("ollama", "--provider", help=PROVIDER_HELP),
    base_url: str = typer.Option(
        None, "--base-url",
        help="openai/anthropic only: e.g. http://localhost:1234/v1 for a "
             "local server. Defaults to the provider's own cloud API."),
    api_key_env: str = typer.Option(
        None, "--api-key-env",
        help="Env var holding the key (default OPENAI_API_KEY / "
             "ANTHROPIC_API_KEY). The key itself is never read from the "
             "command line."),
    rounds: int = typer.Option(6, "--rounds", "-r", help="Max tool-calling rounds"),
    max_tokens: int = typer.Option(700, "--max-tokens", "-t"),
    check: bool = typer.Option(False, "--check",
                               help="Only report which models can call tools"),
):
    """Drive the MCP tools with a model of your choice. Omit the question for a session.

    The tools are the same either way: a structural graph of this project,
    served over real MCP. --provider only chooses what answers it - Ollama by
    default (fully local, no key, and the only choice this needs no network
    for), or any OpenAI-compatible server, or Claude directly.
    """
    from . import agent as agentmod

    root = Path(_resolve(path)).resolve()

    # A path is not a question. `codeorbit agent .` is someone asking to work on
    # this directory, and answering "." wastes a round having the model reply
    # that it is ready. Treat it as the session request it obviously is.
    if question is not None and _looks_like_a_path(question):
        root = Path(_resolve(path or question)).resolve()
        # Say it. A bare word can be both a directory and something you wanted
        # to ask about, and silently picking one is how a tool feels haunted.
        if question not in (".", ".."):
            console.print(f"[dim]Reading {question!r} as a project path, not a "
                          f"question. To ask about it: codeorbit agent "
                          f'"what is {question}?"[/dim]')
        question = None

    if provider not in ("ollama", "openai", "anthropic"):
        console.print(f"[red]Unknown provider {provider!r}.[/red] Choose one of: "
                      "ollama, openai, anthropic")
        raise typer.Exit(1)

    if provider != "ollama":
        asyncio.run(_agent_remote(
            agentmod, root, question, provider, model, base_url, api_key_env,
            rounds, max_tokens, check))
        return

    # ---- the original, fully local path: unchanged below this line -------

    if not llm.available():
        if not llm.installed():
            console.print(f"[red]{llm.NOT_INSTALLED}[/red]")
            raise typer.Exit(1)
        with console.status("starting Ollama..."):
            started = llm.start_server()
        if not started:
            console.print(f"[red]{llm.WOULD_NOT_START}[/red]")
            raise typer.Exit(1)
        console.print("[dim]started Ollama[/dim]")

    if check:
        console.print("Probing local models for tool-calling support...\n")
        t = Table("model", "calls tools?")
        for m in agentmod.installed_models():
            if "embed" in m:
                continue
            ok, _ = agentmod.supports_tools(m)
            t.add_row(m, "[green]yes[/green]" if ok else "[red]no[/red]")
        console.print(t)
        console.print("\n[dim]Tool calling comes from the model's chat template, "
                      "not from Ollama - a model without one invents results "
                      "instead of calling.[/dim]")
        return

    if not model:
        # Pick an installed model that can actually call tools.
        for candidate, _ in agentmod.TOOL_CAPABLE_HINTS:
            base = candidate.split(":")[0]
            for have in agentmod.installed_models():
                if have.split(":")[0] == base:
                    model = have
                    break
            if model:
                break
    if not model:
        console.print("[red]No tool-calling model found.[/red]\n")
        console.print(agentmod.suggest_model())
        raise typer.Exit(1)

    with console.status(f"checking {model} can call tools..."):
        ok, reply = agentmod.supports_tools(model)
    if not ok:
        console.print(
            f"[red]{model} cannot call tools.[/red] Its chat template has no "
            "tool support, so instead of calling anything it invents a "
            "plausible answer:\n"
        )
        if reply:
            console.print(f"  [dim]{reply[:180]}[/dim]\n")
        console.print("Use one of these instead:\n")
        console.print(agentmod.suggest_model())
        console.print('\n[dim]Or ask without an agent loop: '
                      'codeorbit ask "your question"[/dim]')
        raise typer.Exit(1)

    if question:
        console.print(f"[dim]{model} driving the MCP tools "
                      f"(max {rounds} rounds)[/dim]\n")
        asyncio.run(_agent_once(agentmod, root, question, model, rounds, max_tokens))
        return

    asyncio.run(_agent_session(agentmod, root, model, rounds, max_tokens))


async def _agent_remote(agentmod, root: Path, question: str | None, provider: str,
                        model: str | None, base_url: str | None,
                        api_key_env: str | None, rounds: int, max_tokens: int,
                        check: bool) -> None:
    """The openai/anthropic path: same MCP tools, a different backend.

    Split out from `agent()` rather than interleaved with the Ollama branch,
    so neither reads like an afterthought bolted onto the other - and so the
    original Ollama path above stays exactly as it was, line for line.
    """
    from . import providers

    prov = providers.resolve(provider, base_url, api_key_env)
    hint = providers.key_missing_hint(provider, api_key_env)
    if hint:
        console.print(f"[red]{hint}[/red]")
        raise typer.Exit(1)

    if check:
        console.print(f"Probing {prov.base_url} for tool-calling models...\n")
        names = prov.list_models()
        if not names:
            console.print("[dim]This provider did not list its models (some "
                          "API keys cannot). Naming one with --model still "
                          "works.[/dim]\n")
            console.print("Known to call tools:")
            for name, note in prov.model_hints():
                console.print(f"  {name}   [dim]{note}[/dim]")
            return
        t = Table("model", "calls tools?")
        for name in names:
            if "embed" in name:
                continue
            with console.status(f"probing {name}..."):
                ok, _ = prov.supports_tools(name)
            t.add_row(name, "[green]yes[/green]" if ok else "[red]no[/red]")
        console.print(t)
        return

    if not model:
        console.print(f"[red]--model is required for --provider {provider}.[/red]\n")
        console.print("A few that are known to call tools:")
        for name, note in prov.model_hints():
            console.print(f"  {name}   [dim]{note}[/dim]")
        raise typer.Exit(1)

    with console.status(f"checking {model} can call tools..."):
        try:
            ok, reply = await asyncio.to_thread(prov.supports_tools, model)
        except providers.ProviderError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(1) from e
    if not ok:
        console.print(f"[red]{model} did not call the probe tool.[/red] Either "
                      "the model has no tool-calling support, or the name is "
                      "wrong for this provider:\n")
        if reply:
            console.print(f"  [dim]{reply[:180]}[/dim]\n")
        raise typer.Exit(1)

    label = f"{model} (via {provider})"
    if question:
        console.print(f"[dim]{model} (via {provider}) driving the MCP tools "
                      f"(max {rounds} rounds)[/dim]\n")
        try:
            result = await _with_progress(
                lambda on_status: agentmod.run(
                    root, question, model, max_rounds=rounds,
                    num_predict=max_tokens, on_step=_agent_step,
                    on_status=on_status, chat_fn=prov.chat))
        except (OSError, providers.ProviderError) as e:
            console.print(f"[red]Could not run the agent: {e}[/red]")
            raise typer.Exit(1) from e
        _agent_answer(result, label)
        return

    await _agent_session(agentmod, root, model, rounds, max_tokens,
                         chat_fn=prov.chat, label=label)


def _agent_step(step) -> None:
    args = ", ".join(f"{k}={v!r}" for k, v in step.args.items() if v is not None)
    console.print(f"  [cyan]{step.tool}[/cyan]({args[:90]}) "
                  f"[dim]-> {len(step.result):,} chars[/dim]")


async def _with_progress(coro_fn):
    """Run one agent question under a spinner that says what it is waiting on.

    A local model on CPU takes tens of seconds per round, and a terminal that
    prints nothing in that time is indistinguishable from one that has hung.
    The elapsed counter matters as much as the spinner: it is the difference
    between "this is slow" and "this is broken".

    `coro_fn(on_status)` gets a callback to report the current phase.
    """
    import time

    phase = {"text": "thinking"}
    started = time.monotonic()

    with console.status("[dim]thinking[/dim]", spinner="dots") as status:
        async def tick():
            while True:
                await asyncio.sleep(0.4)
                secs = int(time.monotonic() - started)
                status.update(f"[dim]{phase['text']}  {secs}s[/dim]")

        def on_status(text: str) -> None:
            phase["text"] = text

        ticker = asyncio.create_task(tick())
        try:
            return await coro_fn(on_status)
        finally:
            ticker.cancel()
            # The task is cancelled, not awaited to completion: it never
            # finishes on its own.
            with contextlib.suppress(asyncio.CancelledError):
                await ticker


def _agent_answer(result, model: str) -> None:
    console.print()
    if result.answer:
        body = result.answer
        if result.truncated:
            # Say it, rather than letting an answer stop mid-word and read as
            # if that was all the model had.
            body += "\n\n[yellow](cut off at the token limit - "
            body += "ask again with --max-tokens for more)[/yellow]"
        console.print(Panel(body, title=f"{model} - {result.rounds} round(s), "
                                        f"{len(result.steps)} tool call(s)"))
    else:
        console.print(f"[yellow]No answer.[/yellow] {result.stopped}")
        if result.steps:
            console.print("[dim]It did call: "
                          + ", ".join(s.tool for s in result.steps) + "[/dim]")


async def _agent_once(agentmod, root: Path, question: str, model: str,
                      rounds: int, max_tokens: int) -> None:
    try:
        result = await _with_progress(
            lambda on_status: agentmod.run(
                root, question, model, max_rounds=rounds,
                num_predict=max_tokens, on_step=_agent_step,
                on_status=on_status))
    except OSError as e:
        console.print(f"[red]Could not run the agent: {e}[/red]")
        raise typer.Exit(1)
    _agent_answer(result, model)


AGENT_HELP = """[bold]Commands[/bold]
  /clear    forget the conversation so far
  /rounds N change the tool-call budget
  /help     this
  /exit     leave (Ctrl-D also works)"""


async def _agent_session(agentmod, root: Path, model: str, rounds: int,
                         max_tokens: int, chat_fn=None, label: str | None = None
                         ) -> None:
    """One question at a time, against one MCP server held open throughout.

    The server is started once here rather than per question: on the machines
    this targets, spawning it and shaking hands is most of the wait before the
    first token.

    `chat_fn` picks the backend answering each question - `None` means the
    original Ollama path, unchanged; `--provider openai|anthropic` passes a
    bound `providers.Provider.chat` instead. `label` is what gets shown for
    "who answered", since `model` alone ("gpt-4o-mini") does not say which
    provider it came from the way an Ollama model tag already does.
    """
    console.print(f"[bold]{label or model}[/bold] on [bold]{root.name}[/bold] "
                  f"[dim]- ask about this codebase. /help for commands, "
                  f"/exit to leave.[/dim]\n")

    history: list[dict] = []
    try:
        async with agentmod.session_for(root) as (session, tools):
            while True:
                try:
                    question = console.input("[bold cyan]>[/bold cyan] ").strip()
                except (EOFError, KeyboardInterrupt):
                    console.print("\n[dim]bye[/dim]")
                    return

                if not question:
                    continue
                low = question.lower()
                if low in ("/exit", "/quit", "exit", "quit", ":q"):
                    console.print("[dim]bye[/dim]")
                    return
                if low == "/help":
                    console.print(AGENT_HELP)
                    continue
                if low == "/clear":
                    history = []
                    console.print("[dim]conversation cleared[/dim]")
                    continue
                if low.startswith("/rounds"):
                    parts = question.split()
                    if len(parts) == 2 and parts[1].isdigit():
                        rounds = max(1, min(int(parts[1]), 20))
                        console.print(f"[dim]tool-call budget: {rounds} rounds[/dim]")
                    else:
                        console.print("[dim]usage: /rounds 6[/dim]")
                    continue
                if question.startswith("/"):
                    console.print(f"[dim]unknown command {question.split()[0]}. "
                                  "/help for the list.[/dim]")
                    continue

                # The tool trace starts on its own line, not appended to the
                # line the user just typed into.
                console.print()
                try:
                    result = await _with_progress(
                        lambda on_status: agentmod.ask_once(
                            session, tools, question, model, history=history,
                            max_rounds=rounds, num_predict=max_tokens,
                            on_step=_agent_step, on_status=on_status,
                            chat_fn=chat_fn))
                except KeyboardInterrupt:
                    # Abandon this question, keep the session and its server.
                    console.print("\n[yellow]cancelled[/yellow]")
                    continue
                except (OllamaErrorType, ProviderErrorType) as e:
                    console.print(f"[red]{e}[/red]")
                    continue

                _agent_answer(result, label or model)
                console.print()
                if result.answer:
                    history = agentmod.remember(history, question, result.answer)
    except OSError as e:
        console.print(f"[red]Could not start the graph server: {e}[/red]")
        raise typer.Exit(1)


@app.command("install-mcp", rich_help_panel="Connect an AI agent")
def install_mcp(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    agent: str = typer.Option(
        "claude", "--agent", "-a",
        help="claude, claude-desktop, cursor, windsurf or vscode"),
    use_global: bool = typer.Option(False, "--global", "-g",
                                    help="Write the user-wide config, not this project's"),
    show: bool = typer.Option(False, "--print",
                              help="Only print the config; change nothing"),
    remove_it: bool = typer.Option(False, "--remove",
                                   help="Take CodeOrbit back out of the config"),
):
    """Register CodeOrbit with an AI agent by writing its MCP config.

    This covers the agents with a well-documented config file worth writing
    for you. Any other MCP client reads the same `mcpServers` shape - run with
    --print and paste the block into whatever config file it expects.
    """
    import json

    from . import mcp_config

    root = Path(_resolve(path)).resolve()

    if agent not in mcp_config.TARGETS:
        console.print(f"[red]Unknown agent {agent!r}.[/red] Choose one of: "
                      + ", ".join(mcp_config.TARGETS))
        raise typer.Exit(1)
    target = mcp_config.TARGETS[agent]

    if show:
        exe = mcp_config.find_executable()
        try:
            cfg_path = mcp_config.config_path(agent, root, use_global)
        except ValueError as e:
            console.print(f"[red]{e}[/red]")
            raise typer.Exit(1)
        console.print(f"[bold]{target.name}[/bold] - config for {cfg_path}:\n")
        print(json.dumps(
            {target.servers_key: {"codeorbit": mcp_config.server_entry(root, exe)}},
            indent=2))
        if agent == "claude":
            console.print("\n[dim]or, as one command:[/dim]")
            print(f"  claude mcp add codeorbit -- {exe} mcp --path {root}")
        return

    if remove_it:
        result, err = mcp_config.remove(agent, root, use_global)
        if err:
            console.print(f"[red]{err}[/red]")
            raise typer.Exit(1)
        if result.action == "absent":
            console.print(f"[yellow]CodeOrbit was not in[/yellow] {result.path}")
            return
        console.print(f"[green]Removed[/green] CodeOrbit from {result.path}")
        if result.backup:
            console.print(f"[dim]backup: {result.backup}[/dim]")
        if result.others:
            console.print(f"[dim]left untouched: {', '.join(result.others)}[/dim]")
        console.print("[dim]Restart the agent for it to take effect.[/dim]")
        return

    if not db.db_path(root).exists():
        console.print(f"[yellow]Note:[/yellow] {root} is not indexed yet. "
                      "The tools will return guidance until you run:")
        print(f"  codeorbit index {root}\n")

    result, err = mcp_config.install(agent, root, use_global)
    if err:
        console.print(f"[red]{err}[/red]")
        raise typer.Exit(1)

    verb = {"created": "Wrote", "updated": "Updated",
            "unchanged": "Already configured in"}[result.action]
    console.print(f"[green]{verb}[/green] {result.path}")
    console.print(f"[dim]{target.name} - {target.description}[/dim]")
    if result.backup:
        console.print(f"[dim]backup: {result.backup}[/dim]")
    if result.others:
        console.print(f"[dim]other servers left untouched: "
                      f"{', '.join(result.others)}[/dim]")

    if result.action != "unchanged":
        console.print(f"\n[bold]Restart {target.name}[/bold] to pick it up.")

    if agent == "cursor":
        # Writing the config is only half of it. Cursor's agent will not load a
        # server the user has not approved, and it keys that approval to a hash
        # of this exact entry - so it must be approved once, and again after
        # anything changes it. Worth saying out loud because the failure looks
        # like a broken connection: `cursor-agent mcp list` does not check
        # approvals, so the server lists there, with its tools, while every
        # session refuses it with "has not been approved".
        console.print("\n[bold]Cursor also needs you to approve it.[/bold]")
        console.print("  Start cursor-agent in this project and approve "
                      "[bold]codeorbit[/bold] when it asks, or run [bold]/mcp[/bold].")
        console.print("[dim]  The approval covers this exact entry. Re-running "
                      "install-mcp after a move or upgrade rewrites it, and "
                      "Cursor will ask again.[/dim]")
        console.print("[dim]  `cursor-agent mcp list` does not check approvals - "
                      "a server listed fine there can still be refused in a "
                      "session.[/dim]")
        # The escape hatch, with the reason to prefer approving properly. It is
        # a blanket switch: it turns the gate off for the whole run, for every
        # server the project configures, not for CodeOrbit alone.
        console.print("[yellow]  If a session still reports it as unavailable:"
                      "[/yellow] [bold]cursor-agent --approve-mcps[/bold]")
        console.print("[dim]  That approves EVERY MCP server this project "
                      "configures, for that run - so use it to confirm the "
                      "cause, then approve normally.[/dim]")
        console.print()

    console.print("[dim]Then ask it something like: "
                  '"use codeorbit to explain how X works"[/dim]')
    console.print(
        "\n[dim]What an agent retrieves is your source code. A cloud-backed "
        "agent sends what it receives to its own provider; `codeorbit agent` "
        "does not.[/dim]"
    )


@app.command(rich_help_panel="Manage this install")
def upgrade(
    source: str = typer.Option(None, "--from", "-f",
                               help="Path or git URL to install from"),
    no_pull: bool = typer.Option(False, "--no-pull",
                                 help="Skip git pull on a local checkout"),
    dry_run: bool = typer.Option(False, "--dry-run",
                                 help="Show what would happen, change nothing"),
):
    """Upgrade this CodeOrbit install in place."""
    from . import upgrade as upgrademod

    current = upgrademod.version()
    src, how = upgrademod.resolve_source(source)

    console.print(f"installed: [bold]codeorbit {current}[/bold]")
    console.print(f"[dim]from {Path(sys.executable).parent}[/dim]")
    console.print(f"upgrade source: [bold]{src}[/bold]  [dim]({how})[/dim]")

    if not upgrademod.is_virtualenv():
        console.print(
            "\n[red]Not in a virtualenv.[/red] Upgrading here would modify the "
            "system Python.\n  pip install --upgrade codeorbit")
        raise typer.Exit(1)

    if dry_run:
        console.print("\n[dim]--dry-run: nothing was changed[/dim]")
        return

    with console.status("upgrading..."):
        outcome = upgrademod.run(source, pull=not no_pull)

    # The pending path already reports its own detail below; printing it here
    # too showed the same line twice.
    if outcome.detail and outcome.ok and outcome.after != "pending":
        console.print(f"[dim]{outcome.detail}[/dim]")

    if not outcome.ok:
        console.print(f"\n[red]Upgrade failed.[/red] {outcome.detail}")
        raise typer.Exit(1)

    if outcome.after == "pending":
        console.print(
            "\n[green]Upgrade started.[/green] Windows cannot replace "
            "codeorbit.exe while it is\nthe program running, so the last step "
            "runs once this command exits."
        )
        console.print(f"[dim]{outcome.detail}[/dim]")
        console.print("[dim]Check it landed with:  codeorbit --version[/dim]")
    elif outcome.changed:
        console.print(f"\n[green]Upgraded[/green] {outcome.before} -> "
                      f"[bold]{outcome.after}[/bold]")
    else:
        console.print(f"\n[green]Already current[/green] at {outcome.after}")
        console.print("[dim]Reinstalled from source, so code changes since the "
                      "last version bump are now live.[/dim]")


@app.command(rich_help_panel="Manage this install")
def uninstall(
    path: str = typer.Option(None, "--path", "-p", help=PATH_HELP),
    with_index: bool = typer.Option(False, "--index",
                                    help="Also delete this project's .codeorbit/ index"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask for confirmation"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be removed"),
):
    """Remove CodeOrbit from this machine."""
    from . import uninstall as uninstallmod

    project = Path(_resolve(path)).resolve()
    plan = uninstallmod.build_plan(project, with_index)

    if plan.refusal:
        console.print(f"[red]{plan.refusal}[/red]")
        raise typer.Exit(1)

    if not plan.anything:
        console.print("[green]Nothing to remove[/green] - no CodeOrbit install found.")
        return

    console.print("[bold]This will remove:[/bold]")
    if plan.venv:
        console.print(f"  the CodeOrbit environment   [dim]{plan.venv}[/dim]")
    for p in plan.launchers:
        console.print(f"  the launcher                [dim]{p}[/dim]")
    if plan.path_entry:
        console.print(f"  a PATH entry                [dim]{plan.path_entry}[/dim]")
    for rc in plan.rc_files:
        console.print(f"  its PATH line in            [dim]{rc}[/dim]")
    if plan.index:
        console.print(f"  this project's index        [dim]{plan.index}[/dim]")
    if plan.temp_files:
        console.print(f"  temporary files             "
                      f"[dim]{len(plan.temp_files)} in TEMP[/dim]")
    for cfg in plan.mcp_configs:
        console.print(f"  its entry in an agent config[dim] {cfg}[/dim]")

    console.print("\n[bold]This will NOT touch:[/bold]")
    console.print("  any of your source code")
    if plan.editable_source:
        console.print(f"  your CodeOrbit checkout     [dim]{plan.editable_source}[/dim]")
    if not plan.index:
        console.print("  project .codeorbit/ indexes [dim](pass --index for this one)[/dim]")
    console.print("  Ollama, or any model you pulled")

    if dry_run:
        console.print("\n[dim]--dry-run: nothing was removed[/dim]")
        return

    if not yes:
        console.print()
        if not typer.confirm("Remove CodeOrbit?"):
            console.print("[yellow]Cancelled.[/yellow] Nothing was removed.")
            raise typer.Exit(1)

    console.print()
    for line in uninstallmod.execute(plan):
        console.print(f"  {line}")

    console.print("\n[green]CodeOrbit removed.[/green]")
    if plan.path_entry or plan.rc_files:
        console.print("[dim]Open a new terminal for the PATH change to apply.[/dim]")
    if not plan.index:
        console.print("[dim]Project indexes were kept. Delete a .codeorbit/ folder "
                      "to remove one.[/dim]")


def main():
    app()


if __name__ == "__main__":
    main()
