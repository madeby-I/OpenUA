"""Scan the repository for what must not be published: secrets, personal paths, e-mail addresses,
private hostnames and machine names, Cloudflare ids, and the owner's own private words.

Usage:  .venv/bin/python scripts/check_public.py              # the working tree (tracked + new files)
        .venv/bin/python scripts/check_public.py --history    # also every commit: added lines and authors
        .venv/bin/python scripts/check_public.py --history --since REV   # only the commits after REV
        .venv/bin/python scripts/check_public.py --add-word WORD   # put a private word on the list

Private words (an account name, another project's name) are kept as salted hashes in
scripts/public_words.txt. That file is yours alone and git-ignored: a short word can be guessed
back from its hash. Without it the other rules still run. Findings print with the match
half-masked; exit code 1 when there is any.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORDS_FILE = ROOT / "scripts" / "public_words.txt"
SALT = "openua-public-check:"
MAX_FILE_BYTES = 20 * 1024 * 1024

RULES: dict[str, re.Pattern[str]] = {
    "anthropic key": re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    "aws key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "github token": re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"),
    "slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY"),
    "secret assignment": re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b[\"']?\s*[:=]\s*[\"'][A-Za-z0-9_\-+/=]{24,}[\"']"
    ),
    "home path": re.compile(r"(?<![\w.:/-])(?:/Users|/home)/(?!runner/|user/|you/|me/)[A-Za-z][\w.-]*/"),
    "e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "private hostname": re.compile(r"\b[\w-]+\.(?:ts\.net|internal|lan|home\.arpa)\b|(?<=://)[\w-]+\.local\b|\b[\w-]+\.local(?=:\d)"),
    "private address": re.compile(
        r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}\b"
    ),
    "machine name": re.compile(r"\bMac[ -]?mini\b|\bMacBook(?:[ -](?:Pro|Air))?\b|\b\w+'s (?:Mac|MacBook|iMac)\b", re.IGNORECASE),
    "cloudflare id": re.compile(r"\"(?:database_id|account_id|zone_id|kv_namespace_id|id)\"\s*:\s*\"[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}"),
    "workers.dev subdomain": re.compile(r"\b[\w-]+\.(?!example\b)([\w-]+)\.workers\.dev\b"),
}
# Addresses and hosts that are fine to publish.
ALLOWED_EMAIL = re.compile(
    r"@(?:example\.(?:com|org|net)|[\w.-]+\.(?:test|example|invalid))$|^noreply@anthropic\.com$|^noreply@github\.com$"
    r"|@users\.noreply\.github\.com$|@(?:[\w-]+\.)*(?:gov\.ua|europa\.eu|entsoe\.eu)$",
    re.IGNORECASE,
)
ALLOWED_WORKERS = {"your-subdomain", "example", "SUBDOMAIN", "<subdomain>"}
# Generated data and vendored files: scanned for secrets and private words only.
DATA_PATHS = re.compile(r"^(catalog/|demo/|docs/(SOURCES|KEYS|DATA_LICENSES)\.md$|docs/robots-report\.json$|web/fonts/)")
SECRET_RULES = {"anthropic key", "aws key", "github token", "slack token", "private key", "secret assignment"}
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# The scanner and its tests spell out what they look for.
SELF = {"scripts/check_public.py", "tests/test_check_public.py"}


@dataclass(frozen=True)
class Finding:
    where: str
    rule: str
    text: str

    def __str__(self) -> str:
        return f"{self.where}: {self.rule}: {mask(self.text)}"


def mask(text: str) -> str:
    keep = max(2, len(text) // 3)
    return text[:keep] + "…" * (len(text) > keep)


@lru_cache(maxsize=200_000)
def word_hash(word: str) -> str:
    return hashlib.sha256((SALT + word.lower()).encode("utf-8")).hexdigest()[:20]


def load_words(path: Path = WORDS_FILE) -> set[str]:
    if not path.is_file():
        return set()
    return {line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8").splitlines()} - {""}


def tokens(line: str) -> Iterator[str]:
    """Every word, and the parts of hyphenated ones ('openua.my-name.dev' -> 'openua', 'my-name', 'my', 'name', 'dev')."""
    for match in TOKEN.finditer(line):
        word = match.group(0)
        yield word
        if "-" in word or "_" in word:
            yield from (part for part in re.split(r"[_-]", word) if part)


def scan_line(line: str, where: str, words: set[str], data: bool = False) -> list[Finding]:
    found: list[Finding] = []
    for rule, pattern in RULES.items():
        if data and rule not in SECRET_RULES:
            continue
        for match in pattern.finditer(line):
            text = match.group(0)
            if rule == "e-mail address" and ALLOWED_EMAIL.search(text):
                continue
            if rule == "workers.dev subdomain" and match.group(1) in ALLOWED_WORKERS:
                continue
            found.append(Finding(where, rule, text))
    if words:
        seen = set()
        for token in tokens(line):
            if token.lower() not in seen and word_hash(token) in words:
                seen.add(token.lower())
                found.append(Finding(where, "private word", token))
    return found


def read_text(path: Path) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(raw) > MAX_FILE_BYTES:
        return None
    if path.name.endswith(".gz"):
        try:
            raw = gzip.decompress(raw)
        except OSError:
            return None
    if b"\0" in raw[:8192]:
        return None
    return raw.decode("utf-8", errors="replace")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def tree_files(root: Path) -> list[str]:
    listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
    return sorted({name for name in listed if name and (root / name).is_file()})


def scan_tree(root: Path, words: set[str], skip: Iterable[str] = ()) -> list[Finding]:
    found: list[Finding] = []
    skipped = set(skip)
    for name in tree_files(root):
        if name in skipped:
            continue
        text = read_text(root / name)
        if text is None:
            continue
        data = bool(DATA_PATHS.match(name))
        for number, line in enumerate(text.splitlines(), 1):
            found.extend(scan_line(line, f"{name}:{number}", words, data))
    return found


def scan_history(root: Path, words: set[str], skip: Iterable[str] = (), since: str | None = None) -> list[Finding]:
    """Authors, committers and messages of every commit, and every line any commit added.

    ``since``: only the commits after that one on the current branch, instead of every commit of every branch."""
    found: list[Finding] = []
    scope = [f"{since}..HEAD"] if since else ["--all"]
    for line in git(root, "log", *scope, "--format=%h %an <%ae> %cn <%ce>").splitlines():
        sha, _, people = line.partition(" ")
        found.extend(scan_line(people, f"commit {sha} author", words))
    for line in git(root, "log", *scope, "--format=%h %B%x00").split("\0"):
        sha, _, message = line.strip().partition(" ")
        for text in message.splitlines():
            found.extend(scan_line(text, f"commit {sha} message", words))
    skipped = set(skip)
    sha = name = ""
    log = git(root, "log", *scope, "-p", "--no-color", "--no-ext-diff", "--format=commit %h", "--unified=0")
    for line in log.splitlines():
        if line.startswith("commit "):
            sha = line.split()[1]
        elif line.startswith("+++ "):
            name = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("+") and name and name not in skipped:
            found.extend(scan_line(line[1:], f"commit {sha} {name}", words, bool(DATA_PATHS.match(name))))
    return found


def unique(findings: Iterable[Finding]) -> list[Finding]:
    """One finding per (place, rule, text); history findings are grouped by file and text."""
    seen: dict[tuple[str, str, str], Finding] = {}
    for finding in findings:
        seen.setdefault((finding.where, finding.rule, finding.text), finding)
    return list(seen.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--history", action="store_true", help="also scan every commit")
    parser.add_argument("--since", metavar="REV", help="with --history: only the commits after REV")
    parser.add_argument("--add-word", metavar="WORD", help="add a private word (stored hashed) and exit")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    words_file = args.root / "scripts" / "public_words.txt"
    if args.add_word:
        with words_file.open("a", encoding="utf-8") as handle:
            handle.write(word_hash(args.add_word.strip()) + "\n")
        print(f"added one private word to {words_file.relative_to(args.root)}")
        return 0
    words = load_words(words_file)
    findings = scan_tree(args.root, words, SELF)
    if args.history:
        findings += scan_history(args.root, words, SELF, args.since)
    findings = unique(findings)
    for finding in findings:
        print(finding)
    scope = ("tree and history" + (f" since {args.since}" if args.since else "")) if args.history else "tree"
    print(f"{len(findings)} findings in the {scope} ({len(words)} private words checked)", file=sys.stderr)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
