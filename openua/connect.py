"""``openua connect``: add OpenUA to an AI app, so its assistant can read the data.

Claude Code, Codex and VS Code are asked through their own command line; Claude Desktop and Cursor keep a
JSON file, where only the ``openua`` entry is touched and the file as it was is kept next to it. Claude Code
and Codex also get the OpenUA skill, a short guide to using the tools well.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import RESOURCES

NAME = "openua"
PACKAGE = "git+https://github.com/madeby-I/openua"
SKILL = RESOURCES / "plugin" / "skills" / NAME / "SKILL.md"
BACKUP_SUFFIX = ".before-openua"
UV_THROWAWAY = ("archive-v", "environments-v", "builds-v")  # folders of uv's cache that `uvx` runs from


class ConnectError(RuntimeError):
    """The app could not be changed; the message says what to do instead."""


@dataclass(frozen=True)
class App:
    label: str
    ready: str  # what to do in the app afterwards
    command: str = ""  # its command line, when it has one that adds MCP servers
    add: Callable[[list[str]], list[str]] | None = None
    remove: tuple[str, ...] = ()
    config: Callable[[], Path] | None = None  # its JSON file otherwise
    skills: str = ""  # the folder under the home directory it reads skills from


def _claude_desktop_config() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "Claude" / "claude_desktop_config.json"


APPS: dict[str, App] = {
    "claude-code": App(
        "Claude Code", "start a new session and ask: What was annual inflation in Ukraine last month?", "claude",
        lambda server: ["mcp", "add", "--scope", "user", NAME, "--", *server],
        ("mcp", "remove", "--scope", "user", NAME), skills=".claude/skills",
    ),
    "codex": App(
        "Codex", "start a new session and ask: What was annual inflation in Ukraine last month?", "codex",
        lambda server: ["mcp", "add", NAME, "--", *server], ("mcp", "remove", NAME), skills=".agents/skills",
    ),
    "claude-desktop": App("Claude Desktop", "quit Claude and open it again", config=_claude_desktop_config),
    "cursor": App("Cursor", "open Settings, then MCP, and check that openua is on",
                  config=lambda: Path.home() / ".cursor" / "mcp.json"),
    "vscode": App("VS Code", "run MCP: List Servers and start openua", "code",
                  lambda server: ["--add-mcp", json.dumps({"name": NAME, "command": server[0], "args": server[1:]})]),
}


def app_ids() -> list[str]:
    return list(APPS)


def server_command() -> list[str]:
    """What the app runs. Full paths, because apps started from the dock do not see the shell's PATH."""
    here = Path(sys.argv[0]).resolve()
    if here.stem == NAME and here.is_file() and not any(part.startswith(UV_THROWAWAY) for part in here.parts):
        return [str(Path(sys.argv[0]).absolute()), "mcp"]
    installed = shutil.which(NAME)
    if installed and not any(part.startswith(UV_THROWAWAY) for part in Path(installed).resolve().parts):
        return [installed, "mcp"]
    if uvx := shutil.which("uvx"):
        return [uvx, "--from", PACKAGE, NAME, "mcp"]
    return [sys.executable, "-m", "openua.mcp_server"]


def _present(app: App) -> bool:
    if app.command:
        return shutil.which(app.command) is not None
    return app.config is not None and app.config().parent.is_dir()


def overview() -> str:
    lines = ["OpenUA can be added to:"]
    for app_id, app in APPS.items():
        where = "on this computer" if _present(app) else "not found here"
        lines.append(f"  openua connect {app_id:<15} {app.label} ({where})")
    return "\n".join([*lines, "", "--show prints the change without making it, --remove undoes it."])


def _run(app: App, arguments: list[str] | tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    return subprocess.run([shutil.which(app.command) or app.command, *arguments], capture_output=True, text=True, check=False)


def _read_config(path: Path) -> dict[str, Any]:
    if not path.exists() or not path.read_text(encoding="utf-8").strip():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ConnectError(f"{path} is not valid JSON ({exc}), so it was left alone; add this under mcpServers yourself:\n"
                           f'"{NAME}": {json.dumps(_entry())}') from exc
    if not isinstance(config, dict) or not isinstance(config.get("mcpServers", {}), dict):
        raise ConnectError(f"{path} does not look like an MCP settings file, so it was left alone")
    return config


def _write_config(path: Path, config: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = path.with_name(path.name + BACKUP_SUFFIX)
    if path.exists() and not backup.exists():
        shutil.copy2(path, backup)
    fresh = path.with_name(path.name + ".tmp")
    fresh.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if path.exists():
        shutil.copymode(path, fresh)
    fresh.replace(path)


def _entry() -> dict[str, Any]:
    server = server_command()
    return {"command": server[0], "args": server[1:]}


def _skill_target(app: App) -> Path:
    return Path.home() / app.skills / NAME / "SKILL.md"


def _plan(app: App) -> str:
    if app.add:
        steps = [shlex.join([app.command, *app.add(server_command())])]
    else:
        assert app.config is not None
        steps = [f'in {app.config()}, under mcpServers:\n"{NAME}": {json.dumps(_entry(), indent=2)}']
    if app.skills:
        steps.append(f"copy {SKILL} to {_skill_target(app)}")
    return "\n".join(steps)


def add(app_id: str, show_only: bool = False) -> str:
    app = APPS[app_id]
    if show_only:
        return _plan(app)
    if app.add:
        if not _present(app):
            raise ConnectError(f"`{app.command}` is not on this computer's PATH. Once it is, run:\n{_plan(app)}")
        if app.remove:
            _run(app, app.remove)  # an older entry, if there is one; adding over it is refused
        done = _run(app, app.add(server_command()))
        if done.returncode:
            raise ConnectError(f"{app.label} refused: {(done.stderr or done.stdout).strip()}")
    else:
        assert app.config is not None
        config = _read_config(app.config())
        _write_config(app.config(), {**config, "mcpServers": {**config.get("mcpServers", {}), NAME: _entry()}})
    if app.skills:
        _skill_target(app).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SKILL, _skill_target(app))
    return f"OpenUA is connected to {app.label}. Next: {app.ready}"


def remove(app_id: str) -> str:
    app = APPS[app_id]
    if app.add and not app.remove:
        raise ConnectError(f"{app.label} has no command for that: remove openua in the app itself")
    if app.remove:
        if not _present(app):
            raise ConnectError(f"`{app.command}` is not on this computer's PATH")
        done = _run(app, app.remove)
        if done.returncode:
            raise ConnectError(f"{app.label}: {(done.stderr or done.stdout).strip()}")
    else:
        assert app.config is not None
        config = _read_config(app.config())
        servers = {name: entry for name, entry in config.get("mcpServers", {}).items() if name != NAME}
        if servers != config.get("mcpServers", {}):
            _write_config(app.config(), {**config, "mcpServers": servers})
    if app.skills:
        _skill_target(app).unlink(missing_ok=True)
        if _skill_target(app).parent.is_dir() and not any(_skill_target(app).parent.iterdir()):
            _skill_target(app).parent.rmdir()
    return f"OpenUA is no longer connected to {app.label}"
