"""Write `codeorbit hook` into Claude Code's settings as a UserPromptSubmit hook.

The prompt hook is the one way of adding CodeOrbit that cut a strong model's
input tokens on held-out issues (README, "With a strong agent"), and turning it
on meant hand-editing JSON. Same rules as mcp_config: merge, never replace;
idempotent; reversible; back up before overwriting; refuse a file that does not
parse rather than reset it.

The default file is `.claude/settings.local.json`, not `settings.json`. The
command is an absolute path to this install's executable, which belongs to one
machine; Claude Code keeps settings.local.json out of git for exactly that.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from .mcp_config import Result, _load, find_executable

EVENT = "UserPromptSubmit"


def command(exe: str | None = None) -> str:
    """The shell command Claude Code runs. Hooks go through a shell, so a path
    with spaces must be quoted."""
    exe = exe or find_executable()
    return (f'"{exe}"' if " " in exe else exe) + " hook"


def config_path(root: Path, use_global: bool = False, shared: bool = False) -> Path:
    if use_global:
        return Path.home() / ".claude" / "settings.json"
    return root / ".claude" / ("settings.json" if shared else "settings.local.json")


def is_ours(hook: object) -> bool:
    if not isinstance(hook, dict) or hook.get("type") != "command":
        return False
    cmd = str(hook.get("command", "")).strip().replace('"', "")
    return cmd.endswith(" hook") and "codeorbit" in Path(cmd[:-5]).name.lower()


def _groups(data: dict, path: Path) -> tuple[list | None, str | None]:
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        return None, f'"hooks" in {path} is not an object; refusing to touch it.'
    groups = hooks.setdefault(EVENT, [])
    if not isinstance(groups, list):
        return None, f'"hooks.{EVENT}" in {path} is not a list; refusing to touch it.'
    return groups, None


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    backup = path.with_suffix(path.suffix + ".bak")
    try:
        shutil.copy2(path, backup)
        return backup
    except OSError:
        return None


def _others(groups: list) -> list[str]:
    return [str(h.get("command", "?")) for g in groups if isinstance(g, dict)
            for h in g.get("hooks", []) if isinstance(h, dict) and not is_ours(h)]


def install(root: Path, use_global: bool = False, shared: bool = False,
            exe: str | None = None) -> tuple[Result | None, str | None]:
    path = config_path(root, use_global, shared)
    data, err = _load(path)
    if err:
        return None, err
    groups, err = _groups(data, path)
    if err:
        return None, err

    wanted = {"type": "command", "command": command(exe)}
    found = [(g, h) for g in groups if isinstance(g, dict)
             for h in g.get("hooks", []) if is_ours(h)]
    if len(found) == 1 and found[0][1] == wanted:
        return Result(path, "unchanged", None, _others(groups)), None

    action = "updated" if found else "created"
    backup = _backup(path)
    for g, h in found:                      # drop stale entries, keep the rest
        g["hooks"].remove(h)
    groups[:] = [g for g in groups if not (isinstance(g, dict) and g.get("hooks") == []
                                           and set(g) <= {"hooks", "matcher"})]
    groups.append({"hooks": [wanted]})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return Result(path, action, backup, _others(groups)), None


def remove(root: Path, use_global: bool = False, shared: bool = False
           ) -> tuple[Result | None, str | None]:
    path = config_path(root, use_global, shared)
    if not path.exists():
        return Result(path, "absent", None, []), None
    data, err = _load(path)
    if err:
        return None, err
    hooks = data.get("hooks")
    groups = hooks.get(EVENT) if isinstance(hooks, dict) else None
    if not isinstance(groups, list) or not any(
            is_ours(h) for g in groups if isinstance(g, dict) for h in g.get("hooks", [])):
        return Result(path, "absent", None, []), None

    backup = _backup(path)
    for g in groups:
        if isinstance(g, dict) and isinstance(g.get("hooks"), list):
            g["hooks"] = [h for h in g["hooks"] if not is_ours(h)]
    groups[:] = [g for g in groups if not (isinstance(g, dict) and g.get("hooks") == []
                                           and set(g) <= {"hooks", "matcher"})]
    if not groups:
        del hooks[EVENT]
    if not hooks:
        del data["hooks"]
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return Result(path, "removed", backup, _others(groups)), None
