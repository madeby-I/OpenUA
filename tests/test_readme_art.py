"""The README's pictures say what the repository says. After a change: scripts/readme_art.py draws them again."""

from __future__ import annotations

import re
from html import unescape
from xml.etree import ElementTree

import pytest

from openua import __version__
from openua.catalog import Catalog
from openua.config import PROJECT_ROOT
from openua.demo import DEMO_DIR, Manifest

IMAGES = PROJECT_ROOT / "docs" / "images"
MOVING = ["hero.svg", "hero-uk.svg", "assistant.svg", "assistant-uk.svg", "terminal.svg", "copy-for-ai.svg", "copy-for-ai-uk.svg",
          "architecture.svg"]


def words(name: str) -> list[str]:
    return [unescape(t) for t in re.findall(r"<text[^>]*>(.*?)</text>", (IMAGES / name).read_text(encoding="utf-8"))]


@pytest.mark.parametrize("name", MOVING)
def test_every_picture_stands_still_on_request_and_loads_nothing(name: str) -> None:
    svg = (IMAGES / name).read_text(encoding="utf-8")
    ElementTree.fromstring(svg)
    assert "prefers-reduced-motion:reduce" in svg.replace(" ", "")
    assert "<script" not in svg and not re.search(r"""(?:href|src)=["']|url\((?!data:|#)""", svg)


@pytest.mark.parametrize("name", ["hero.svg", "hero-uk.svg"])
def test_the_map_has_one_dot_for_every_source_and_a_row_for_every_subject(name: str) -> None:
    catalog = Catalog.load(PROJECT_ROOT / "catalog")
    counts = catalog.categories()
    said = words(name)
    assert (IMAGES / name).read_text(encoding="utf-8").count("<circle") == sum(counts.values())
    total = f"{sum(counts.values()):,}"
    assert (total if name == "hero.svg" else total.replace(",", " ")) in said and str(len(counts)) in said


def test_the_readmes_describe_the_map_with_the_same_numbers() -> None:
    counts = Catalog.load(PROJECT_ROOT / "catalog").categories()
    for name, total in (("README.md", f"{sum(counts.values()):,}"), ("README.uk.md", f"{sum(counts.values()):,}".replace(",", " "))):
        alt = re.search(r'hero[^>]*alt="([^"]+)"', (PROJECT_ROOT / name).read_text(encoding="utf-8")).group(1)
        assert total in alt and f" {len(counts)} " in alt, name


def test_the_terminal_shows_this_version_and_this_sample() -> None:
    said = words("terminal.svg")
    assert f"openua {__version__} is ready" in said
    assert any(f"reading a sample from {Manifest.load(DEMO_DIR).data_as_of}" in line for line in said)
    script = (PROJECT_ROOT / "install.sh").read_text(encoding="utf-8")
    assert said[1].removesuffix(" | sh") in script  # the first line after the $ is the command the script documents
