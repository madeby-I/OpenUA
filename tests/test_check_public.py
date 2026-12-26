"""scripts/check_public.py: what it finds, what it lets through, and that this repository passes it."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from openua.config import PROJECT_ROOT

spec = importlib.util.spec_from_file_location("check_public", PROJECT_ROOT / "scripts" / "check_public.py")
check_public = importlib.util.module_from_spec(spec)
sys.modules["check_public"] = check_public  # dataclasses look their module up while the class is built
spec.loader.exec_module(check_public)

# Files other branches are changing in this release; their private strings are removed after the merge.
# Keep this list empty once they are.
KNOWN_PENDING: set[str] = set()


def rules(line: str, words: set[str] | None = None, data: bool = False) -> list[str]:
    return [f.rule for f in check_public.scan_line(line, "x", words or set(), data)]


@pytest.mark.parametrize("line", [
    "key = sk-ant-api03-" + "a" * 40,
    "AKIA" + "ABCDEFGHIJKLMNOP",
    "token ghp_" + "x" * 36,
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    'API_KEY = "' + "Zx9" * 10 + '"',
])
def test_secrets_are_found_even_in_data_files(line: str) -> None:
    assert rules(line, data=True)


@pytest.mark.parametrize(("line", "rule"), [
    ("cp /Users/somebody/projects/x .", "home path"),
    ("KEY_FILE=/home/alice/.env", "home path"),
    ("write to jane.doe@gmail.com", "e-mail address"),
    ("ssh box.tail1234.ts.net", "private hostname"),
    ("http://printer.local/status", "private hostname"),
    ("listen 192.168.1.20 and 100.101.5.6", "private address"),
    ("the engine on the Mac" + " mini", "machine name"),
    ('"database_id": ' + '"12345678-90ab-4cde-8f01-23456789abcd"', "cloudflare id"),
    ("https://openua.someone" + ".workers.dev/", "workers.dev subdomain"),
])
def test_private_strings_are_found(line: str, rule: str) -> None:
    assert rule in rules(line)


@pytest.mark.parametrize("line", [
    "SELECT * FROM glob('/Users/*')",                  # a pattern, not somebody's folder
    "https://example.gov/home/page/",                   # /home/ inside a URL
    "contact: someone@example.com, a@b.test",
    "Co-Authored-By: A Helper <noreply@example.com>",
    "press@nbu.gov.ua",                                 # a public body's published address
    "self._local = threading.local()",
    "127.0.0.1:8790 and 10.5 percent",
    "https://openua.your-subdomain" + ".workers.dev",
    "MacOS and Linux",
])
def test_ordinary_text_passes(line: str) -> None:
    assert rules(line) == []


def test_private_words_are_matched_by_hash_inside_hosts_and_paths() -> None:
    words = {check_public.word_hash("secretname")}
    assert rules("https://openua.SecretName.workers.dev", words, data=True) == ["private word"]
    assert rules("$HOME/secretname-bot/.env", words, data=True) == ["private word"]
    assert rules("secretnames and notsecretname", words) == []  # whole words only


def test_findings_print_half_masked() -> None:
    finding = check_public.Finding("a.txt:3", "e-mail address", "jane.doe@gmail.com")
    assert str(finding) == "a.txt:3: e-mail address: jane.d…"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def test_history_finds_what_the_tree_no_longer_has(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "run.sh").write_text("cd /Users/somebody/work\n", encoding="utf-8")
    git(repo, "add", "run.sh")
    git(repo, "commit", "-qm", "first")
    (repo / "run.sh").write_text('cd "$(dirname "$0")"\n', encoding="utf-8")
    git(repo, "commit", "-qam", "second")

    assert check_public.scan_tree(repo, set()) == []
    found = check_public.scan_history(repo, set())
    assert [f.rule for f in found] == ["home path"]
    assert found[0].where.startswith("commit ") and found[0].where.endswith(" run.sh")


def test_history_since_a_commit_reads_only_the_commits_after_it(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.com")
    (repo / "run.sh").write_text("cd /Users/somebody/work\n", encoding="utf-8")
    git(repo, "add", "run.sh")
    git(repo, "commit", "-qm", "first")
    git(repo, "tag", "start")
    (repo / "notes.txt").write_text("ask somebody@gmail.com\n", encoding="utf-8")
    git(repo, "add", "notes.txt")
    git(repo, "commit", "-qm", "second")

    found = check_public.scan_history(repo, set(), since="start")
    assert [f.rule for f in found] == ["e-mail address"]
    assert found[0].where.endswith(" notes.txt")


def test_add_word_stores_a_hash_not_the_word(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    assert check_public.main(["--root", str(tmp_path), "--add-word", "MyAccount"]) == 0
    stored = (tmp_path / "scripts" / "public_words.txt").read_text(encoding="utf-8")
    assert "myaccount" not in stored.lower() and check_public.word_hash("myaccount") in stored


def test_this_repository_is_clean_apart_from_files_still_being_changed() -> None:
    found = check_public.scan_tree(PROJECT_ROOT, check_public.load_words(), check_public.SELF)
    outside = sorted({str(f) for f in found if f.where.split(":", 1)[0] not in KNOWN_PENDING})
    assert outside == []
