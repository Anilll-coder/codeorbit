"""`codeorbit install-hook` edits a settings file the user owns: merge, never replace."""
from __future__ import annotations

import json

from codeorbit import hook_config as hc

EXE = "/opt/code orbit/bin/codeorbit"


def _read(p):
    return json.loads(p.read_text(encoding="utf-8"))


def test_writes_the_local_settings_with_a_quoted_command(tmp_path):
    r, err = hc.install(tmp_path, exe=EXE)
    assert err is None and r.action == "created"
    assert r.path == tmp_path / ".claude" / "settings.local.json"
    cmd = _read(r.path)["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
    assert cmd == '"/opt/code orbit/bin/codeorbit" hook'


def test_keeps_other_settings_and_hooks_and_is_idempotent(tmp_path):
    p = tmp_path / ".claude" / "settings.local.json"
    p.parent.mkdir()
    other = {"type": "command", "command": "echo hi"}
    p.write_text(json.dumps({"model": "x", "hooks": {
        "UserPromptSubmit": [{"hooks": [other]}],
        "Stop": [{"hooks": [{"type": "command", "command": "bye"}]}]}}))
    r, _ = hc.install(tmp_path, exe=EXE)
    assert r.action == "created" and r.backup and r.others == ["echo hi"]
    data = _read(p)
    assert data["model"] == "x" and data["hooks"]["Stop"][0]["hooks"][0]["command"] == "bye"
    assert data["hooks"]["UserPromptSubmit"][0]["hooks"] == [other]
    r2, _ = hc.install(tmp_path, exe=EXE)
    assert r2.action == "unchanged"
    assert len(_read(p)["hooks"]["UserPromptSubmit"]) == 2


def test_a_moved_install_replaces_its_old_entry(tmp_path):
    hc.install(tmp_path, exe="/old/codeorbit.exe")
    r, _ = hc.install(tmp_path, exe=EXE)
    groups = _read(r.path)["hooks"]["UserPromptSubmit"]
    assert r.action == "updated" and len(groups) == 1
    assert "code orbit" in groups[0]["hooks"][0]["command"]


def test_remove_takes_only_ours_out(tmp_path):
    p = tmp_path / ".claude" / "settings.local.json"
    p.parent.mkdir()
    p.write_text(json.dumps({"hooks": {"UserPromptSubmit": [
        {"hooks": [{"type": "command", "command": "echo hi"}]}]}}))
    hc.install(tmp_path, exe=EXE)
    r, _ = hc.remove(tmp_path)
    assert r.action == "removed"
    assert _read(p)["hooks"]["UserPromptSubmit"] == [
        {"hooks": [{"type": "command", "command": "echo hi"}]}]
    assert hc.remove(tmp_path)[0].action == "absent"


def test_remove_leaves_no_empty_hooks_behind(tmp_path):
    hc.install(tmp_path, exe=EXE)
    r, _ = hc.remove(tmp_path)
    assert _read(r.path) == {}


def test_refuses_a_file_it_cannot_parse(tmp_path):
    p = tmp_path / ".claude" / "settings.local.json"
    p.parent.mkdir()
    p.write_text("{not json")
    r, err = hc.install(tmp_path, exe=EXE)
    assert r is None and "not valid JSON" in err
    assert p.read_text() == "{not json"


def test_recognises_its_own_command_only():
    assert hc.is_ours({"type": "command", "command": '"C:\\x y\\codeorbit.exe" hook'})
    assert hc.is_ours({"type": "command", "command": "codeorbit hook"})
    assert not hc.is_ours({"type": "command", "command": "other hook"})
    assert not hc.is_ours({"type": "command", "command": "codeorbit mcp"})
