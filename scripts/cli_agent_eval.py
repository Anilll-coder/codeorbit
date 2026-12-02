"""Claude Code or OpenCode as the agent: the same issues, with and without CodeOrbit.

The frontier-model half of the pre-registered agent test (bench/PREREGISTRATION.md).
Each issue is given to Claude Code twice, non-interactively (`claude -p`), each
time in a fresh session in the repository at the issue's commit:

  without  Claude Code's read-only tools: Read, Grep, Glob
  with     the same, plus CodeOrbit's MCP server (explore, search, node, outline,
           impact; the server's instructions reach the model through MCP)

Claude must not edit or run anything; it ends its reply with ANSWER: and up to
five locations. Issues, gold targets and scoring are exactly those of
scripts/agent_eval.py, and the rows it writes are in the same format, so

    python scripts/cli_agent_eval.py run --split verified --exclude-split lite --sample 100 --seed 3 --embed
    python scripts/agent_eval.py report bench/agent_runs/<run>

reports both models the same way. Authentication is Claude Code's own: on a
server, a token from `claude setup-token` in CLAUDE_CODE_OAUTH_TOKEN. This
script never reads or prints it.

Usage limits: when Claude Code reports a usage or rate limit, the run stops
cleanly without recording that issue; `--resume` continues from there.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import agent_eval as ae                         # noqa: E402
import benchmark as bench                       # noqa: E402
import swebench as swe                          # noqa: E402
from codeorbit import db                        # noqa: E402
from codeorbit.indexer import index_project     # noqa: E402
from codeorbit.resolve import resolve_project   # noqa: E402

CONDITIONS = ("without", "with")
BASE_TOOLS = ["Read", "Grep", "Glob"]
CO_TOOLS = [f"mcp__codeorbit__{n}" for n in ae.CO_PARAMS]          # the same five
CO_HIDDEN = [f"mcp__codeorbit__codeorbit_{n}" for n in ("path", "audit", "overview")]
# `codeorbit mcp --lean`: two tools, grep-sized answers (codeorbit/mcp_lean.py)
CO_TOOLS_LEAN = ["mcp__codeorbit__codeorbit_find", "mcp__codeorbit__codeorbit_show"]
LEAN = False
# `--inject`: no tools at all; a UserPromptSubmit hook (`codeorbit hook`) adds the
# ranked code to the prompt before the first turn (codeorbit/hook.py)
INJECT = False
SESSION_TIMEOUT = 30 * 60
LIMIT_WORDS = re.compile(r"usage limit|rate limit|limit reached|quota|overloaded|"
                         r"too many requests|credit balance", re.I)

PROMPT = """\
You are localising a bug in the repository in the current directory. Read the \
GitHub issue below and find the functions or methods that must change to fix it. \
Do not edit any file and do not run any code.

When you are done, end your reply with a line containing only ANSWER: followed by \
up to 5 locations, one per line, most likely first, each written as \
<file path>:<function> or <file path>:<Class>.<method>, with the file path relative \
to the repository root.

Issue:
{issue}
"""


def claude_bin(path: str | None) -> str:
    b = path or shutil.which("claude")
    if not b:
        sys.exit("claude not found - install Claude Code first")
    return b


def mcp_command() -> list[str]:
    """The MCP server, run by THIS interpreter, so it is the code under test.

    Not `shutil.which("codeorbit")`: that found an older CodeOrbit installed on
    PATH, and every with-CodeOrbit session silently ran it instead of this
    checkout (or the frozen version on PYTHONPATH)."""
    return [sys.executable, "-c", "import sys; "
            "sys.path[:] = [p for p in sys.path if p not in ('', '.')]; "
            "from codeorbit.entry import main; sys.argv[0] = 'codeorbit'; main()"]

# `--chain`: the next issue in the same, continuing session.
PROMPT_NEXT = """Next task, in the same repository. The working tree has moved on to the commit this issue was reported against, so files may differ from what you read before. Same rules: find the functions or methods that must change, do not edit any file and do not run any code, and end your reply with ANSWER: and up to 5 locations as before.

Issue:
{issue}
"""


def chains_of(tasks: list[dict], length: int) -> list[list[dict]]:
    """Issues grouped into one continuing session per repository, oldest first:
    `length` consecutive issues from each repository that has that many."""
    by: dict[str, list[dict]] = {}
    for t in sorted(tasks, key=lambda t: (t["repo"], t["created_at"])):
        by.setdefault(t["repo"], []).append(t)
    return [ts[:length] for _, ts in sorted(by.items()) if len(ts) >= length]


def hook_command(where: Path) -> str:
    """`codeorbit hook`, run by this interpreter like the MCP server, as one
    shell command (Claude Code runs hooks through a shell)."""
    runner = where / "codeorbit_hook.py"
    runner.write_text("import sys\n"
                      "sys.path[:] = [p for p in sys.path if p not in ('', '.')]\n"
                      "from codeorbit.entry import main\n"
                      "sys.argv = ['codeorbit', 'hook']\nmain()\n", encoding="utf-8")
    return f'"{Path(sys.executable).as_posix()}" "{runner.as_posix()}"'


def mcp_code_version() -> dict:
    """Where the MCP server's codeorbit is imported from, checked in the same
    environment the agent will launch it in."""
    out = subprocess.run(mcp_command()[:2] + [
        "import sys; sys.path[:] = [p for p in sys.path if p not in ('', '.')]; "
        "import codeorbit, hashlib, pathlib; p = pathlib.Path(codeorbit.__file__).parent; "
        "print(p); print(hashlib.sha1(b''.join(f.read_bytes() for f in "
        "sorted(p.rglob('*.py')))).hexdigest()[:12])"],
        capture_output=True, text=True, env=os.environ)
    path, _, digest = out.stdout.strip().partition("\n")
    return {"path": path, "sha1_of_py": digest}


def hide_index(dest: Path) -> None:
    """Keep .codeorbit/ out of Grep and Glob in both conditions: ripgrep honours
    .git/info/exclude, so the index never shows up as a file to search."""
    ex = dest / ".git" / "info" / "exclude"
    ex.parent.mkdir(parents=True, exist_ok=True)
    text = ex.read_text(encoding="utf-8") if ex.exists() else ""
    if ".codeorbit/" not in text:
        ex.write_text(text + ("\n" if text and not text.endswith("\n") else "") + ".codeorbit/\n",
                      encoding="utf-8")


def parse_answer(text: str) -> list[str] | None:
    """Locations after the last ANSWER: line, or None if there is none."""
    if not text:
        return None
    m = None
    for m in re.finditer(r"(?im)^\s*[*_#\s]*ANSWER[*_\s]*:[*_\s]*(.*)$", text):
        pass
    if m is None:
        return None
    tail = (m.group(1) + "\n" + text[m.end():]).strip()
    locs = []
    for line in tail.splitlines():
        line = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line).strip().strip("`")
        if line:
            locs.append(line)
    return locs[:ae.MAX_ANSWERS] or None


def session(binary: str, model: str, cond: str, prompt: str, dest: Path, cfg: Path,
            max_turns: int, count, chain: list[str] | None = None) -> dict:
    """One Claude Code session; returns the episode record. `chain` is
    ["--session-id", id] to start a kept session or ["--resume", id] to go on
    with one; without it the session is fresh and not kept."""
    cmd = [binary, "-p", prompt, "--model", model, "--max-turns", str(max_turns),
           "--output-format", "stream-json", "--verbose",
           *(chain or ["--no-session-persistence"]),
           "--strict-mcp-config", "--tools", ",".join(BASE_TOOLS)]
    allowed = list(BASE_TOOLS)
    if cond == "with":
        if INJECT:
            cmd += ["--settings", str(cfg)]
        elif LEAN:
            cmd += ["--mcp-config", str(cfg)]
            allowed += CO_TOOLS_LEAN
        else:
            cmd += ["--mcp-config", str(cfg), "--disallowedTools", ",".join(CO_HIDDEN)]
            allowed += CO_TOOLS
    cmd += ["--allowedTools", ",".join(allowed)]
    t0 = time.perf_counter()
    try:
        p = subprocess.run(cmd, cwd=dest, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=SESSION_TIMEOUT)
        out = p.stdout
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
    seconds = round(time.perf_counter() - t0, 1)

    return parse_stream(out, seconds, count)


def parse_stream(out: str, seconds: float, count) -> dict:
    """The episode record from Claude Code's stream-json output."""
    tools: dict[str, int] = {}
    tool_tokens = 0
    peak = 0
    final, texts = None, []
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            msg = ev.get("message", {})
            u = msg.get("usage") or {}
            peak = max(peak, u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                       + u.get("cache_creation_input_tokens", 0))
            for c in msg.get("content", []):
                if c.get("type") == "tool_use":
                    name = c.get("name", "?").replace("mcp__codeorbit__", "")
                    tools[name] = tools.get(name, 0) + 1
                elif c.get("type") == "text":
                    texts.append(c.get("text", ""))
        elif ev.get("type") == "user":
            for c in ev.get("message", {}).get("content", []):
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    body = c.get("content")
                    if isinstance(body, list):
                        body = "".join(x.get("text", "") for x in body if isinstance(x, dict))
                    tool_tokens += count(str(body or ""))
        elif ev.get("type") == "result":
            final = ev
    if final is None:
        return {"error": "no result event (timeout or crash)", "seconds": seconds}
    if final.get("terminal_reason") == "api_error" or final.get("subtype") == "api_error":
        # e.g. an expired login: the agent never ran, so this is no miss
        return {"error": str(final.get("result", ""))[:300], "seconds": seconds}
    if final.get("is_error") and not texts:
        return {"error": str(final.get("result", ""))[:300], "seconds": seconds}

    u = final.get("usage") or {}
    text = final.get("result") if isinstance(final.get("result"), str) else "\n".join(texts)
    answer = parse_answer(text) or parse_answer("\n".join(texts))
    return {
        "answer": answer, "answered": bool(answer), "malformed": 0,
        "turns": final.get("num_turns", 0),
        # Billed input: fresh + written to cache + read from cache, every turn.
        "input_tokens": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        + u.get("cache_read_input_tokens", 0),
        "input_tokens_uncached": u.get("input_tokens", 0),
        "cache_read_tokens": u.get("cache_read_input_tokens", 0),
        "output_tokens": u.get("output_tokens", 0),
        "tool_tokens": tool_tokens, "peak_context": peak, "seconds": seconds,
        "tool_calls": tools, "stop": final.get("terminal_reason") or final.get("subtype"),
        "models": sorted((final.get("modelUsage") or {}).keys()),
        "cost_usd": final.get("total_cost_usd"),
        "session_id": final.get("session_id"),
        "final_text": (text or "")[-1500:],
    }


# ------------------------------------------------------------------ OpenCode
#
# The same test with OpenCode (opencode.ai) as the agent and a free hosted model.
# Its read-only tools are read, grep, glob and list; everything that edits, runs,
# fetches or delegates is denied, and `steps` caps the agentic iterations the way
# --max-turns does for Claude Code. CodeOrbit's MCP tools are named
# codeorbit_codeorbit_<tool> there.

OC_BASE = ["read", "grep", "glob", "list"]
OC_DENY = ["edit", "bash", "webfetch", "websearch", "task", "todowrite", "question",
           "skill", "lsp", "external_directory"]


def opencode_bin(path: str | None) -> str:
    """The native executable: npm's `opencode` is a .cmd wrapper on Windows, and
    passing an issue's text through cmd.exe would mangle it."""
    if path:
        return path
    found = shutil.which("opencode")
    if found and os.name == "nt":
        exe = Path(found).parent / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
        if exe.exists():
            return str(exe)
    if not found:
        sys.exit("opencode not found - install OpenCode first")
    return found


def opencode_config(cond: str, dest: Path, max_turns: int) -> dict:
    perm = {**{k: "deny" for k in OC_DENY}, **{k: "allow" for k in OC_BASE}}
    cfg = {"$schema": "https://opencode.ai/config.json",
           "agent": {"build": {"steps": max_turns, "permission": perm}}}
    if cond == "with":
        perm.update({f"codeorbit_{t}": "deny" for t in
                     ("codeorbit_path", "codeorbit_audit", "codeorbit_overview")})
        cmd = mcp_command() + ["mcp", "--path", str(dest)]
        cfg["mcp"] = {"codeorbit": {"type": "local", "command": cmd, "enabled": True}}
    return cfg


def session_opencode(binary: str, model: str, cond: str, prompt: str, dest: Path,
                     cfg: Path, max_turns: int, count) -> dict:
    cfg.write_text(json.dumps(opencode_config(cond, dest, max_turns)), encoding="utf-8")
    env = dict(os.environ, OPENCODE_CONFIG=str(cfg.resolve()))
    cmd = [binary, "run", "--agent", "build", "--model", model, "--format", "json", prompt]
    t0 = time.perf_counter()
    # On a usage limit OpenCode retries quietly instead of exiting; its own log
    # says why, so watch the log and stop the session as soon as it appears.
    oclog = Path.home() / ".local" / "share" / "opencode" / "log" / "opencode.log"
    start = oclog.stat().st_size if oclog.exists() else 0
    with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
        p = subprocess.Popen(cmd, cwd=dest, env=env, stdout=fo, stderr=fe)
        err = ""
        while p.poll() is None:
            time.sleep(5)
            if time.perf_counter() - t0 > SESSION_TIMEOUT:
                err = "timeout"
            elif oclog.exists() and oclog.stat().st_size > start:
                with open(oclog, encoding="utf-8", errors="replace") as f:
                    f.seek(start)
                    hit = re.search(r"Free usage limit reached|usage limit|rate limit", f.read(), re.I)
                if hit:
                    err = f"usage limit ({hit.group(0)})"
            if err:
                p.kill()
                p.wait()
        fo.seek(0)
        fe.seek(0)
        out = fo.read().decode("utf-8", "replace")
        err = err or fe.read().decode("utf-8", "replace")
    return parse_opencode(out, round(time.perf_counter() - t0, 1), count, err)


def parse_opencode(out: str, seconds: float, count, err: str = "") -> dict:
    """The episode record from `opencode run --format json` events."""
    tools: dict[str, int] = {}
    tool_tokens = steps = peak = 0
    tin = tout = tread = twrite = 0
    texts, errors, finished = [], [], False
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind, part = ev.get("type"), ev.get("part") or {}
        if kind == "tool_use":
            name = str(part.get("tool", "?")).replace("codeorbit_codeorbit_", "codeorbit_")
            tools[name] = tools.get(name, 0) + 1
            tool_tokens += count(str((part.get("state") or {}).get("output") or ""))
        elif kind == "text":
            texts.append(part.get("text", ""))
        elif kind == "step_finish":
            steps += 1
            t = part.get("tokens") or {}
            c = t.get("cache") or {}
            step_in = t.get("input", 0) + c.get("read", 0) + c.get("write", 0)
            tin += t.get("input", 0)
            tread += c.get("read", 0)
            twrite += c.get("write", 0)
            tout += t.get("output", 0) + t.get("reasoning", 0)
            peak = max(peak, step_in)
            finished = finished or part.get("reason") == "stop"
        elif kind == "error":
            errors.append(json.dumps(ev.get("error", ev))[:300])
    if err == "timeout" or err.startswith("usage limit"):   # the service's fault, not a miss
        return {"error": err, "seconds": seconds}
    if not steps:
        return {"error": (errors[0] if errors else (err or "no output"))[:300], "seconds": seconds}
    text = "\n".join(texts)
    answer = parse_answer(text)
    return {
        "answer": answer, "answered": bool(answer), "malformed": 0, "turns": steps,
        "input_tokens": tin + tread + twrite, "input_tokens_uncached": tin,
        "cache_read_tokens": tread, "output_tokens": tout,
        "tool_tokens": tool_tokens, "peak_context": peak, "seconds": seconds,
        "tool_calls": tools, "stop": "finish" if finished else (errors[0][:80] if errors else "steps"),
        "final_text": text[-1500:],
    }


def run(args) -> None:
    global LEAN, INJECT, CONDITIONS
    opencode = args.agent == "opencode"
    binary = opencode_bin(args.binary) if opencode else claude_bin(args.binary)
    tok_name, count, tok_exact = bench.make_tokenizer(args.tokenizer)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    if args.resume:
        out = Path(args.resume).resolve()
        meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        sel = meta["dataset"]["selection"]
        for k in ("split", "repos", "instances", "limit", "sample", "seed", "exclude_split",
                  "exclude_sample", "exclude_seed", "langs"):
            setattr(args, k, sel.get(k))
        args.model, args.embed, args.max_turns = (meta["run"]["model"], meta["run"]["embed"],
                                                  meta["run"]["max_turns"])
        args.lean = meta["run"].get("profile") == "lean"
        args.inject = meta["run"].get("profile") == "inject"
        args.chain = meta["run"].get("chain")
        if meta["run"].get("agent", "claude-code") != ("opencode" if opencode else "claude-code"):
            sys.exit(f"{out} was run with {meta['run'].get('agent')}; pass the same --agent")
        rows = [json.loads(l) for l in (out / "runs.jsonl").read_text(encoding="utf-8").splitlines() if l]
        done = {(r["question_id"], r["condition"]) for r in rows}
        print(f"resuming {out}: {len(done)} session(s) already done")
    else:
        done = set()
    if args.resume:
        # A run must not change code halfway: the server's code is pinned in meta.
        now = mcp_code_version()
        was = meta["run"].get("mcp_code")
        if was and was.get("sha1_of_py") != now["sha1_of_py"]:
            sys.exit(f"MCP server code changed since this run started: {was} -> {now}")
        if not was:
            meta["run"]["mcp_code_from_resume"] = now
    LEAN = bool(args.lean)
    INJECT = bool(args.inject)
    if getattr(args, "only", None):
        CONDITIONS = (args.only,)
    elif args.resume and len(meta["run"]["conditions"]) == 1:
        CONDITIONS = tuple(meta["run"]["conditions"])
    if LEAN and INJECT:
        sys.exit("--lean and --inject are different profiles: choose one")
    if (LEAN or INJECT) and opencode:
        sys.exit("--lean is wired for Claude Code only")

    tasks = swe.load_tasks(args.split)
    if args.exclude_split:
        used = {t["instance_id"] for t in swe.load_tasks(args.exclude_split)}
        tasks = [t for t in tasks if t["instance_id"] not in used]
    if args.exclude_sample:     # e.g. dev issues outside a pre-registered sample
        seen = {t["instance_id"] for t in swe.select(tasks, None, None, None,
                                                     args.exclude_sample, args.exclude_seed)}
        tasks = [t for t in tasks if t["instance_id"] not in seen]
    if args.langs:              # only issues whose fix is mostly in these languages
        want = set(args.langs.split(","))
        tasks = [t for t in tasks if swe.task_language(t) in want]
    tasks = swe.select(tasks, args.repos, args.instances, args.limit, args.sample, args.seed)
    if not tasks:
        sys.exit("no tasks selected")
    if args.chain and opencode:
        sys.exit("--chain is wired for Claude Code only")

    version = subprocess.run([binary, "--version"], capture_output=True, text=True).stdout.strip()
    agent = "opencode" if opencode else "claude-code"
    if not args.resume:
        out = Path(args.out).resolve() / (f"{stamp}-{'opencode' if opencode else 'claude'}-"
                                f"{re.sub(r'[^A-Za-z0-9.]+', '-', args.model)}"
                                f"{'-lean' if LEAN else '-inject' if INJECT else ''}"
                                f"{f'-chain{args.chain}' if args.chain else ''}")
        out.mkdir(parents=True, exist_ok=True)
        meta = {
            "dataset": {"name": f"swebench-{args.split}", "source": swe.SPLITS[args.split],
                        "sha256": hashlib.sha256((swe.CACHE / f"{args.split}.jsonl")
                                                 .read_bytes()).hexdigest(),
                        "selection": {"split": args.split, "repos": args.repos,
                                      "instances": args.instances, "limit": args.limit,
                                      "sample": args.sample, "seed": args.seed,
                                      "exclude_split": args.exclude_split,
                                      "exclude_sample": args.exclude_sample,
                                      "exclude_seed": args.exclude_seed,
                                      "langs": args.langs}},
            "codeorbit": {"commit": bench._git("rev-parse", "HEAD", cwd=REPO),
                          "dirty": bool(bench._git("status", "--porcelain",
                                                   "--untracked-files=no", cwd=REPO))},
            "run": {"utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "agent": agent, "agent_version": version,
                    "model": args.model, "conditions": list(CONDITIONS),
                    "max_turns": args.max_turns, "embed": args.embed,
                    "base_tools": OC_BASE if opencode else BASE_TOOLS,
                    "codeorbit_tools": CO_TOOLS_LEAN if LEAN else [] if INJECT else CO_TOOLS,
                    "profile": "lean" if LEAN else "inject" if INJECT else "full",
                    "chain": args.chain,
                    "hook_env": {k: v for k, v in os.environ.items()
                                 if k.startswith("CODEORBIT_HOOK")},
                    "mcp_code": mcp_code_version(),
                    "tokenizer_for_tool_tokens": tok_name, "tasks_selected": len(tasks),
                    "complete": False, "models_seen": []},
            "environment": {"python": sys.version.split()[0], "platform": platform.platform(),
                            "packages": bench.package_versions()},
        }
        (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    cfg_dir = out / "_mcp"
    cfg_dir.mkdir(exist_ok=True)
    if args.chain:
        stopped, reason, wall = run_chains(args, binary, tasks, done, out, cfg_dir, count)
        meta["run"]["complete"] = not stopped
        meta["run"]["wall_s"] = round(meta["run"].get("wall_s", 0) + wall, 1)
        (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        shutil.rmtree(cfg_dir, ignore_errors=True)
        if reason:
            print(f"\nstopped: {reason}\nresume with: python scripts/cli_agent_eval.py run "
                  f"--resume {out}")
        ae.report_runs([out])
        return
    log = (out / "runs.jsonl").open("a", encoding="utf-8")
    t_start, stopped, reason = time.perf_counter(), False, ""
    seen_models = set(meta["run"].get("models_seen", []))
    for n, task in enumerate(tasks, 1):
        iid = task["instance_id"]
        todo = [c for c in CONDITIONS if (iid, c) not in done]
        if not todo:
            continue
        if args.max_hours and time.perf_counter() - t_start > args.max_hours * 3600:
            stopped, reason = True, f"--max-hours {args.max_hours}"
            break
        owner, name = task["repo"].split("/")
        dest = Path(args.checkouts) / f"{owner}__{name}"
        print(f"[{n}/{len(tasks)}] {iid}", flush=True)
        try:
            with swe.task_deadline(3600):
                swe.checkout(f"https://github.com/{task['repo']}", task["base_commit"], dest)
                index_project(dest)
                resolve_project(dest)
                conn = db.connect(dest)
                if args.embed:
                    from codeorbit import semantic
                    semantic.build(conn, dest)
        except Exception as e:      # noqa: BLE001 - reported, never silently dropped
            print(f"    skipped (setup): {type(e).__name__}: {e}", flush=True)
            continue
        hide_index(dest)
        targets, files = swe.gold_targets(conn, task["patch"])
        tfiles = ae.target_files(conn, targets)
        if INJECT:
            # build the hook's ranking index now, so no session waits for it
            from codeorbit import rank
            rank.bm25_for(dest, conn)
        conn.close()
        if not files:
            print("    skipped: the fix touches no indexed file", flush=True)
            continue
        cfg = cfg_dir / f"{owner}__{name}.json"
        if INJECT:
            cfg.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [
                {"type": "command", "command": hook_command(cfg_dir)}]}]}}), encoding="utf-8")
        elif not opencode:
            cfg.write_text(json.dumps({"mcpServers": {"codeorbit": {
                "command": mcp_command()[0],
                "args": mcp_command()[1:] + ["mcp", "--path", str(dest)]
                + (["--lean"] if LEAN else [])}}}), encoding="utf-8")
        prompt = PROMPT.format(issue=task["problem_statement"][:swe.QUESTION_CHARS])
        kind = swe.question_kind(task["problem_statement"], targets)
        order = todo if n % 2 else todo[::-1]
        marks = []
        for cond in order:
            run_one = session_opencode if opencode else session
            ccfg = cfg.with_name(f"{owner}__{name}.{cond}.json") if opencode else cfg
            rec = run_one(binary, args.model, cond, prompt, dest, ccfg, args.max_turns, count)
            if "error" in rec:
                # An error is the service's, not the agent's: a usage limit, an
                # unavailable free model, a network failure. Recording it as "no
                # answer" would count it against one condition, so retry once,
                # then stop cleanly and resume later.
                print(f"    {cond}: error ({rec['error'][:120]}); retrying in 60 s", flush=True)
                time.sleep(60)
                rec = run_one(binary, args.model, cond, prompt, dest, ccfg, args.max_turns, count)
                if "error" in rec:
                    stopped, reason = True, rec["error"]
                    break
            banned = sorted(set(rec.get("tool_calls", {})) & set(OC_DENY)) if opencode else []
            if banned:
                # The config was not applied (OpenCode's defaults allow these):
                # the session is not the condition it claims to be. Never record it.
                stopped, reason = True, f"denied tools were used: {banned} - config not applied"
                break
            seen_models.update(rec.get("models", []))
            row = {"question_id": iid, "repo": task["repo"], "kind": kind, "condition": cond,
                   "targets": targets, "files": files, "target_files": tfiles,
                   **rec, **ae.score_answer(rec["answer"], targets, tfiles, files)}
            log.write(json.dumps(row) + "\n")
            log.flush()
            marks.append(f"{cond}: {'fn' if row['fn_hit'] else 'file' if row['file_hit'] else 'miss'}"
                         f" {row['turns']}t {row['input_tokens']}tok {row['seconds']}s")
        print("    " + " | ".join(marks), flush=True)
        if stopped:
            break
    log.close()
    if reason:
        print(f"\nstopped: {reason}\nresume with: python scripts/cli_agent_eval.py run "
              f"--agent {args.agent} --resume {out}")
    meta["run"]["complete"] = not stopped
    meta["run"]["models_seen"] = sorted(seen_models)
    meta["run"]["wall_s"] = round(meta["run"].get("wall_s", 0) + time.perf_counter() - t_start, 1)
    (out / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    shutil.rmtree(cfg_dir, ignore_errors=True)
    ae.report_runs([out])


def prepare(task: dict, args, cfg_dir: Path) -> dict | None:
    """Check the issue's commit out, index it, and write the agent's config.
    None if it cannot be used (reported)."""
    owner, name = task["repo"].split("/")
    dest = Path(args.checkouts) / f"{owner}__{name}"
    try:
        with swe.task_deadline(3600):
            swe.checkout(f"https://github.com/{task['repo']}", task["base_commit"], dest)
            index_project(dest)
            resolve_project(dest)
    except Exception as e:      # noqa: BLE001 - reported, never silently dropped
        print(f"    skipped (setup): {type(e).__name__}: {e}", flush=True)
        return None
    hide_index(dest)
    conn = db.connect(dest)
    targets, files = swe.gold_targets(conn, task["patch"])
    tfiles = ae.target_files(conn, targets)
    if INJECT:
        from codeorbit import rank
        rank.bm25_for(dest, conn)
    conn.close()
    cfg = cfg_dir / f"{owner}__{name}.json"
    if INJECT:
        cfg.write_text(json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [
            {"type": "command", "command": hook_command(cfg_dir)}]}]}}), encoding="utf-8")
    else:
        cfg.write_text(json.dumps({"mcpServers": {"codeorbit": {
            "command": mcp_command()[0],
            "args": mcp_command()[1:] + ["mcp", "--path", str(dest)]
            + (["--lean"] if LEAN else [])}}}), encoding="utf-8")
    return {"dest": dest, "cfg": cfg, "targets": targets, "files": files, "tfiles": tfiles}


def run_chains(args, binary, tasks, done, out, cfg_dir, count):
    """`--chain N`: per repository, one Claude Code session that is given N
    issues one after another, as in a working day, in each condition. Between
    issues the checkout moves to the next issue's commit and is re-indexed;
    the session keeps everything it read before. Each issue is a row, with
    its place in the chain; its tokens are those of that request only, which
    include re-reading the session so far."""
    import uuid
    chains = chains_of(tasks, args.chain)
    print(f"{len(chains)} chain(s) of {args.chain}: "
          + ", ".join(c[0]["repo"] for c in chains), flush=True)
    log = (out / "runs.jsonl").open("a", encoding="utf-8")
    t0, stopped, reason = time.perf_counter(), False, ""
    for ci, chain in enumerate(chains, 1):
        conds = CONDITIONS if ci % 2 else CONDITIONS[::-1]
        for cond in conds:
            have = [(t["instance_id"], cond) in done for t in chain]
            if all(have):
                continue
            if any(have):
                stopped, reason = True, (f"chain {ci} ({cond}) is half done; a chain "
                                         "cannot resume mid-session - remove its rows")
                break
            if args.max_hours and time.perf_counter() - t0 > args.max_hours * 3600:
                stopped, reason = True, f"--max-hours {args.max_hours}"
                break
            sid = str(uuid.uuid4())
            for pos, task in enumerate(chain):
                iid = task["instance_id"]
                print(f"[chain {ci}/{len(chains)} {cond} {pos + 1}/{len(chain)}] {iid}",
                      flush=True)
                prep = prepare(task, args, cfg_dir)
                if prep is None or not prep["files"]:
                    stopped, reason = True, f"{iid}: cannot be prepared; chain broken"
                    break
                text = task["problem_statement"][:swe.QUESTION_CHARS]
                prompt = (PROMPT if pos == 0 else PROMPT_NEXT).format(issue=text)
                flags = ["--session-id", sid] if pos == 0 else ["--resume", sid]
                rec = session(binary, args.model, cond, prompt, prep["dest"], prep["cfg"],
                              args.max_turns, count, chain=flags)
                if "error" in rec:
                    stopped, reason = True, rec["error"]
                    break
                kind = swe.question_kind(task["problem_statement"], prep["targets"])
                row = {"question_id": iid, "repo": task["repo"], "kind": kind,
                       "condition": cond, "chain": ci, "chain_pos": pos + 1,
                       "chain_session": sid,
                       "targets": prep["targets"], "files": prep["files"],
                       "target_files": prep["tfiles"],
                       **rec, **ae.score_answer(rec["answer"], prep["targets"],
                                                prep["tfiles"], prep["files"])}
                log.write(json.dumps(row) + "\n")
                log.flush()
                print(f"    {'fn' if row['fn_hit'] else 'file' if row['file_hit'] else 'miss'}"
                      f" {row['turns']}t {row['input_tokens']}tok ${row['cost_usd']}",
                      flush=True)
            if stopped:
                break
        if stopped:
            break
    log.close()
    return stopped, reason, time.perf_counter() - t0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--agent", choices=["claude", "opencode"], default="claude")
    r.add_argument("--model", default="sonnet",
                   help="Claude Code alias/ID, or OpenCode provider/model (e.g. opencode/big-pickle)")
    r.add_argument("--split", default="verified", choices=list(swe.SPLITS))
    r.add_argument("--exclude-split", choices=list(swe.SPLITS))
    r.add_argument("--exclude-sample", type=int, help="leave out this sample (with --exclude-seed)")
    r.add_argument("--exclude-seed", type=int, default=0)
    r.add_argument("--langs", help="only issues whose fix is mostly in these languages")
    r.add_argument("--repos")
    r.add_argument("--instances")
    r.add_argument("--limit", type=int)
    r.add_argument("--sample", type=int)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--max-turns", type=int, default=ae.MAX_TURNS)
    r.add_argument("--embed", action="store_true")
    r.add_argument("--tokenizer", default="hf:microsoft/Phi-4-mini-instruct")
    r.add_argument("--checkouts", default=str(swe.CHECKOUTS))
    r.add_argument("--out", default=str(REPO / "bench" / "agent_runs"))
    r.add_argument("--max-hours", type=float)
    r.add_argument("--resume")
    r.add_argument("--lean", action="store_true", help="CodeOrbit's lean MCP profile (Claude Code)")
    r.add_argument("--inject", action="store_true",
                   help="CodeOrbit as a prompt hook, no tools (Claude Code)")
    r.add_argument("--only", choices=list(CONDITIONS),
                   help="run one condition only, e.g. a variant's 'with' against a "
                        "baseline run's 'without'")
    r.add_argument("--chain", type=int,
                   help="give N issues per repository to one continuing session (Claude Code)")
    r.add_argument("--binary", "--claude", dest="binary", help="path to the agent's binary")
    args = ap.parse_args()
    run(args)


if __name__ == "__main__":
    main()
