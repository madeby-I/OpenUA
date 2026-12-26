"""``openua connect``: the right command for each app, other settings untouched, and a clean way back."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

from openua import cli, connect

FAKE_CLI = """#!/bin/sh
printf '%s\\n' "$*" >> "{log}"
[ "$2" = remove ] && [ "{refuse}" = remove ] && exit 1
[ "$2" = add ] && [ "{refuse}" = add ] && {{ echo "not allowed here" >&2; exit 1; }}
exit 0
"""


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(connect, "server_command", lambda: ["/apps/openua", "mcp"])
    (tmp_path / "bin").mkdir()
    return tmp_path


def fake_cli(home: Path, name: str, refuse: str = "") -> Path:
    log = home / f"{name}.log"
    program = home / "bin" / name
    program.write_text(FAKE_CLI.format(log=log, refuse=refuse), encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return log


def test_claude_code_gets_the_server_and_the_skill(home: Path) -> None:
    log = fake_cli(home, "claude", refuse="remove")  # nothing to remove the first time: that is not an error
    assert "connected to Claude Code" in connect.add("claude-code")
    assert log.read_text().splitlines() == ["mcp remove --scope user openua", "mcp add --scope user openua -- /apps/openua mcp"]
    assert (home / ".claude/skills/openua/SKILL.md").read_text(encoding="utf-8").startswith("---\nname: openua\n")


def test_codex_gets_the_server_and_the_skill_and_gives_both_back(home: Path) -> None:
    log = fake_cli(home, "codex")
    connect.add("codex")
    assert log.read_text().splitlines()[-1] == "mcp add openua -- /apps/openua mcp"
    assert (home / ".agents/skills/openua/SKILL.md").is_file()
    assert "no longer connected" in connect.remove("codex")
    assert log.read_text().splitlines()[-1] == "mcp remove openua"
    assert not (home / ".agents/skills/openua").exists()


def test_vs_code_gets_one_json_argument(home: Path) -> None:
    log = fake_cli(home, "code")
    connect.add("vscode")
    flag, payload = log.read_text().strip().split(" ", 1)
    assert flag == "--add-mcp" and json.loads(payload) == {"name": "openua", "command": "/apps/openua", "args": ["mcp"]}
    with pytest.raises(connect.ConnectError, match="in the app itself"):
        connect.remove("vscode")


def test_cursor_keeps_every_other_setting_and_the_file_as_it_was(home: Path) -> None:
    config = home / ".cursor" / "mcp.json"
    config.parent.mkdir()
    before = '{"mcpServers": {"other": {"command": "x"}}, "keep": 1}'
    config.write_text(before, encoding="utf-8")
    connect.add("cursor")
    connect.add("cursor")  # twice is the same as once
    after = json.loads(config.read_text(encoding="utf-8"))
    assert after == {"mcpServers": {"other": {"command": "x"}, "openua": {"command": "/apps/openua", "args": ["mcp"]}}, "keep": 1}
    assert config.with_name("mcp.json.before-openua").read_text(encoding="utf-8") == before
    connect.remove("cursor")
    assert json.loads(config.read_text(encoding="utf-8")) == json.loads(before)


def test_a_settings_file_that_is_not_json_is_left_alone(home: Path) -> None:
    config = home / ".cursor" / "mcp.json"
    config.parent.mkdir()
    config.write_text("{ // my notes\n}", encoding="utf-8")
    with pytest.raises(connect.ConnectError, match="left alone"):
        connect.add("cursor")
    assert config.read_text(encoding="utf-8") == "{ // my notes\n}"


def test_a_missing_app_and_a_refusal_say_what_to_do(home: Path) -> None:
    with pytest.raises(connect.ConnectError, match=r"claude mcp add --scope user openua -- /apps/openua mcp"):
        connect.add("claude-code")
    fake_cli(home, "codex", refuse="add")
    with pytest.raises(connect.ConnectError, match="not allowed here"):
        connect.add("codex")


def test_the_command_line_lists_shows_and_reports(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake_cli(home, "claude")
    assert cli.main(["connect"]) == 0
    out = capsys.readouterr().out
    assert "Claude Code (on this computer)" in out and "Codex (not found here)" in out
    assert cli.main(["connect", "claude-code", "--show"]) == 0
    assert "mcp add --scope user openua" in capsys.readouterr().out
    assert not (home / "claude.log").exists() and not (home / ".claude").exists()  # --show changes nothing
    assert cli.main(["connect", "codex"]) == 1
    assert "not on this computer's PATH" in capsys.readouterr().err


def test_the_server_command_never_points_into_uvs_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cached = tmp_path / "archive-v0" / "abc" / "bin" / "openua"
    cached.parent.mkdir(parents=True)
    cached.write_text("", encoding="utf-8")
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "uvx").write_text("#!/bin/sh\n", encoding="utf-8")
    (tools / "uvx").chmod(0o755)
    monkeypatch.setattr(sys, "argv", [str(cached)])
    monkeypatch.setenv("PATH", str(tools))
    assert connect.server_command() == [str(tools / "uvx"), "--from", connect.PACKAGE, "openua", "mcp"]
    installed = tools / "openua"
    installed.write_text("#!/bin/sh\n", encoding="utf-8")
    installed.chmod(0o755)
    assert connect.server_command() == [str(installed), "mcp"]
