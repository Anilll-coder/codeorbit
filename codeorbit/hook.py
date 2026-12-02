"""Context injection: CodeOrbit's ranked code, added to the prompt before the
model's first turn.

Measured with Claude Code (bench/agent_runs/*-claude-sonnet*): a strong model
finds the code in about three turns with grep, and every turn re-sends the
agent's own large system prompt. A tool, however lean, still costs a turn to
call, so as a tool CodeOrbit could at best match grep (the lean profile on 30
held-out issues: -3% mean input tokens, the 95% interval spanning zero).

What does not cost a turn is context that is already there. Editors with
codebase awareness (Cursor, Copilot) attach retrieved code to the request
automatically; Claude Code allows the same through a UserPromptSubmit hook,
whose output is added to the prompt. This module is that hook: it ranks the
functions the request is about and prints the lean `find` answer - locations,
signatures, the best match's relevant lines - in about 500 tokens. No tool
definitions, no tool call, no extra turn.

In a long session the same code would be injected again on every prompt that
mentions it, though the model still has it from the first time. So what the
hook has shown is remembered per Claude Code session (`session_id`, in
.codeorbit/hook_sessions/): a later prompt gets only code it has not seen, or
code whose lines have moved since, and nothing at all if that leaves nothing.

Hook input is JSON on stdin with the user's `prompt` and the session's `cwd`.
Everything else - a missing index, an empty prompt, any failure - prints
nothing, because a hook must never block or confuse the request it serves.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PROMPT_CHARS = 4000
HEADER = ("CodeOrbit (automatic, from this repository's call graph): the code this "
          "request is most likely about, ranked, best first. Line numbers are "
          "current; the excerpt is the file's real content.\n")


SESSIONS = "hook_sessions"
SESSION_KEEP = 200          # remembered symbols per session, newest kept


def _session_file(root: Path, session_id: str | None) -> Path | None:
    if not session_id:
        return None
    from . import db
    safe = re.sub(r"[^A-Za-z0-9_-]", "", session_id)[:80]
    return db.db_path(root).parent / SESSIONS / f"{safe}.json" if safe else None


def _load_shown(conn, path: Path | None) -> dict[int, str]:
    """Symbols this session was already given, as current node ids. A symbol is
    remembered with its file and lines; if either changed it counts as new."""
    if not path or not path.exists():
        return {}
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    shown = {}
    for qname, file, start, end in rows:
        hit = conn.execute(
            "SELECT n.id FROM nodes n JOIN files f ON f.id = n.file_id "
            "WHERE n.qname = ? AND f.path = ? AND n.start_line = ? AND n.end_line = ?",
            (qname, file, start, end)).fetchone()
        if hit:
            shown[hit[0]] = qname
    return shown


def _save_shown(conn, path: Path | None, ids) -> None:
    if not path:
        return
    old = []
    if path.exists():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = []
    new = []
    for nid in ids:
        r = conn.execute(
            "SELECT n.qname, f.path, n.start_line, n.end_line FROM nodes n "
            "JOIN files f ON f.id = n.file_id WHERE n.id = ?", (nid,)).fetchone()
        if r:
            new.append(list(r))
    keep = [x for x in old if x not in new] + new
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(keep[-SESSION_KEEP:]), encoding="utf-8")


def _shape(lean) -> None:
    """Experiment knobs, read from the environment so a benchmark can vary them
    without a code change: CODEORBIT_HOOK_EXCERPTS (how many matches get an
    excerpt) and CODEORBIT_HOOK_LINES (lines per excerpt)."""
    import os
    for env, attr in (("CODEORBIT_HOOK_EXCERPTS", "EXCERPTS"),
                      ("CODEORBIT_HOOK_LINES", "EXCERPT_LINES")):
        if os.environ.get(env, "").isdigit():
            setattr(lean, attr, int(os.environ[env]))


def context_for(root: Path, prompt: str, session_id: str | None = None) -> str:
    from . import budget, db, freshness, mcp_lean, mcp_server as ms
    try:
        freshness.refresh(root)
    except Exception:  # noqa: BLE001 - a stale graph still ranks well
        pass
    conn = db.connect(root)
    memo = _session_file(root, session_id)
    try:
        ms.LEDGER = budget.Ledger()
        _shape(mcp_lean)
        before = _load_shown(conn, memo)
        ms.LEDGER.shown.update(before)
        text = mcp_lean.find_text(root, conn, prompt[:PROMPT_CHARS])
        _save_shown(conn, memo, [i for i in ms.LEDGER.shown if i not in before])
    finally:
        conn.close()
    if not text or text.startswith(("No match", "Everything matching")):
        return ""
    return HEADER + text


def main(stdin=None, stdout=None) -> None:
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    try:
        data = json.loads(stdin.read() or "{}")
        prompt = (data.get("prompt") or "").strip()
        root = Path(data.get("cwd") or ".").resolve()
        from . import db
        if not prompt or not db.db_path(root).exists():
            return
        out = context_for(root, prompt, data.get("session_id"))
        if out:
            stdout.write(out + "\n")
    except Exception as e:  # noqa: BLE001 - never break the user's request
        print(f"[codeorbit-hook] {e!r}", file=sys.stderr)
