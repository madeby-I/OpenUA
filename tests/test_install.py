"""What somebody else installs: the package carries its data, and every address in the instructions agrees."""

from __future__ import annotations

import base64
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pytest

from openua import config, connect
from openua.config import PROJECT_ROOT

REPO = "madeby-I/openua"


def read(name: str) -> str:
    return (PROJECT_ROOT / name).read_text(encoding="utf-8")


def test_an_installed_package_keeps_its_lake_in_the_users_own_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert config.default_data_dir() == PROJECT_ROOT / "data"  # a clone keeps everything inside itself
    monkeypatch.setattr(config, "PACKAGED", True)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert config.default_data_dir() == tmp_path / "openua"


def test_the_wheel_packs_every_folder_the_server_reads() -> None:
    bundled = re.search(r"BUNDLED = \((.*?)\)", read("hatch_build.py")).group(1)
    folders = set(re.findall(r'"(\w+)"', bundled))
    assert folders == {"catalog", "views", "web", "demo", "plugin"}
    assert all((PROJECT_ROOT / folder).is_dir() for folder in folders)


def test_the_install_script_is_valid_shell() -> None:
    subprocess.run(["sh", "-n", str(PROJECT_ROOT / "install.sh")], check=True)


@pytest.mark.parametrize("name", ["install.sh", "README.md", "README.uk.md", "docs/AI_SETUP.md", "docs/index.html", ".github/ISSUE_TEMPLATE/config.yml", "plugin/.mcp.json",
                                  "plugin/skills/openua/SKILL.md", "web/js/ai.js"])
def test_every_address_points_at_this_repository(name: str) -> None:
    found = set(re.findall(r"(?:github|raw\.githubusercontent)\.com/([\w-]+/openua)\b", read(name)))
    assert found == {REPO}


def test_the_plugin_and_the_package_run_the_same_server() -> None:
    entry = json.loads(read("plugin/.mcp.json"))["mcpServers"]["openua"]
    assert [entry["command"], *entry["args"]] == ["uvx", "--from", connect.PACKAGE, "openua", "mcp"]
    listed = json.loads(read(".claude-plugin/marketplace.json"))["plugins"][0]
    manifest = json.loads(read("plugin/.claude-plugin/plugin.json"))
    assert listed["name"] == manifest["name"] == "openua" and listed["source"] == "./plugin"
    assert f'version = "{manifest["version"]}"' in read("pyproject.toml")


def test_the_prompt_to_copy_is_the_same_everywhere() -> None:
    prompt = re.search(r"PROMPT = `([^`]+)`", read("web/js/ai.js")).group(1)
    assert prompt in read("README.md") and prompt in read("README.uk.md") and prompt in read("docs/index.html")


def test_the_one_click_links_add_the_same_server_as_the_plugin() -> None:
    readme = read("README.md")
    entry = json.loads(read("plugin/.mcp.json"))["mcpServers"]["openua"]
    vscode = unquote(unquote(re.search(r"^\[vscode\]: .*url=(\S+)$", readme, re.MULTILINE).group(1)))
    assert vscode.startswith("vscode:mcp/install?")
    assert json.loads(vscode.split("?", 1)[1]) == {"name": "openua", **entry}
    cursor = unquote(re.search(r"^\[cursor\]: .*config=(\S+)$", readme, re.MULTILINE).group(1))
    assert json.loads(base64.b64decode(cursor)) == entry


def test_the_ai_guide_only_uses_commands_that_exist() -> None:
    guide = read("docs/AI_SETUP.md")
    used = set(re.findall(r"openua connect ([a-z-]+)", guide)) - {"--show"}
    assert used and used <= set(connect.app_ids())
