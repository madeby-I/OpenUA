"""The moving pictures of the README, drawn from the repository's own data into docs/images/*.svg.

Usage:  .venv/bin/python -m pip install 'fonttools[woff]' && .venv/bin/python scripts/readme_art.py

Every number and name in them is computed here: the sources and subjects from catalog/, the inflation page
from the bundled sample, the output lines from the program itself. tests/test_readme_art.py fails when a
picture no longer matches. They are plain SVG with CSS animation: no script, no outside files, still for
readers who ask for reduced motion.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import os
import random
import re
import sys
import tempfile
from html import escape
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openua import __version__  # noqa: E402
from openua.catalog import Catalog  # noqa: E402

OUT = ROOT / "docs" / "images"
INSTALL = "curl -LsSf https://raw.githubusercontent.com/madeby-I/openua/main/install.sh | sh"

# web/tokens.css, as hex: GitHub shows the pictures outside the portal, where its variables do not exist.
GRAPHITE, GRAPHITE_2, GRAPHITE_RULE = "#161b22", "#22272e", "#333840"
WHITE, MUTED, BLUE, YELLOW, GREEN, FILL = "#e4e8ed", "#a9b0b9", "#62acff", "#f4cd4b", "#b0d6b6", "#0051cc"

FONTS = {"display": ("space-grotesk", 600), "body": ("inter", 450), "strong": ("inter", 650), "mono": ("jetbrains-mono", 450)}


# ---------------------------------------------------------------------- the frame every picture shares
def _font_faces(svg: str, used: list[str]) -> str:
    """The fonts cut down to the characters in this picture and embedded: an <img> may not load others."""
    from fontTools.subset import Options, Subsetter
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    text = re.sub(r"<style>.*?</style>|<[^>]+>", "", svg, flags=re.DOTALL)
    wanted = {ord(c) for c in text if not c.isspace()} | {32}
    faces = []
    for name in used:
        file, weight = FONTS[name]
        for script in ("latin", "cyrillic", "currency"):
            path = ROOT / "web" / "fonts" / f"{file}-{script}.woff2"
            if not path.exists():
                continue
            font = TTFont(path)
            cover = wanted & set(font.getBestCmap())
            if not cover or (script != "latin" and cover <= {32}):
                continue
            instantiateVariableFont(font, {"wght": weight}, inplace=True)
            options = Options()
            options.flavor = "woff2"
            options.layout_features = ["kern", "ccmp", "tnum"]  # no "calt": it would join // into one sign
            subsetter = Subsetter(options)
            subsetter.populate(unicodes=cover)
            subsetter.subset(font)
            font.flavor = "woff2"
            data = io.BytesIO()
            font.save(data)
            letters = ",".join(f"U+{code:X}" for code in sorted(cover))
            faces.append(f"@font-face{{font-family:{name};src:url(data:font/woff2;base64,{base64.b64encode(data.getvalue()).decode()});"
                         f"unicode-range:{letters}}}")
    return "".join(faces)


def picture(width: int, height: int, title: str, css: str, body: str, fonts: list[str]) -> str:
    base = (
        ".display{font-family:display,strong,system-ui,sans-serif;font-weight:600}.body{font-family:body,system-ui,sans-serif}"
        ".strong{font-family:strong,system-ui,sans-serif;font-weight:600}.mono{font-family:mono,ui-monospace,Menlo,monospace}"
        f"text{{fill:{WHITE}}}.muted{{fill:{MUTED}}}.blue{{fill:{BLUE}}}.green{{fill:{GREEN}}}"
    )
    still = "@media (prefers-reduced-motion:reduce){*{animation:none!important}.moving{display:none}}"
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" '
           f'aria-label="{escape(title)}"><title>{escape(title)}</title><style>FONTS{base}{css}{still}</style>{body}</svg>\n')
    return svg.replace("FONTS", _font_faces(svg, fonts), 1)


def panel(width: int, height: int, fill: str = GRAPHITE) -> str:
    return f'<rect x=".75" y=".75" width="{width - 1.5}" height="{height - 1.5}" rx="20" fill="{fill}" stroke="{GRAPHITE_RULE}" stroke-width="1.5"/>'


def starts_finished(seconds: float) -> str:
    """The loop opens on its last three seconds, so whoever scrolls to it sees the whole picture, not an empty box."""
    return f"*{{animation-delay:{3 - seconds:.0f}s!important}}"


# ---------------------------------------------------------------------- 1. the map that sorts itself
HERO = {
    "en": {"line": ["Ukraine's data.", "Every 15 minutes."], "from": "public sources", "to": "subjects, one place",
           "title": "{sources} public sources stand on the map of Ukraine as dots, then sort themselves into {subjects} subjects"},
    "uk": {"line": ["Дані України.", "Кожні 15 хвилин."], "from": "публічних джерел", "to": "тем в одному місці",
           "title": "{sources} публічних джерел стоять точками на карті України, а тоді розходяться за {subjects} темами"},
}
HERO_W, HERO_H, HERO_SECONDS = 1200, 500, 15


def thousands(value: int, lang: str) -> str:
    """1,159 in English, 1 159 in Ukrainian (where a comma would read as a decimal point)."""
    return f"{value:,}" if lang == "en" else f"{value:,}".replace(",", " ")


def subject_names() -> dict[str, tuple[str, str]]:
    """The names the portal uses, read from its own table."""
    table = (ROOT / "web" / "js" / "i18n.js").read_text(encoding="utf-8").split("const CATEGORIES = {", 1)[1].split("};", 1)[0]
    return {key: (uk, en) for key, uk, en in re.findall(r"'?([\w-]+)'?: \['([^']+)', '([^']+)'\]", table)}


def spread(points: list[tuple[float, float]], count: int) -> list[tuple[float, float]]:
    """``count`` of the points, each as far as possible from the ones already taken, so the map fills evenly."""
    chosen = [points[0]]
    gap = [math.dist(p, chosen[0]) for p in points]
    while len(chosen) < count:
        index = max(range(len(points)), key=gap.__getitem__)
        chosen.append(points[index])
        gap = [min(g, math.dist(p, points[index])) for g, p in zip(gap, points)]
    return chosen


def map_dots(count: int) -> list[tuple[float, float]]:
    raw = json.loads((OUT / "data" / "centres.json").read_text(encoding="utf-8"))["points"]
    squeeze = math.cos(math.radians(48.5))  # a degree of longitude is this much shorter than one of latitude here
    flat = [(lon * squeeze, -lat) for lon, lat in raw]
    left, top = min(x for x, _ in flat), min(y for _, y in flat)
    scale = 645 / (max(x for x, _ in flat) - left)
    return spread([(500 + (x - left) * scale, 34 + (y - top) * scale) for x, y in flat], count)


def chart_dots(subjects: list[tuple[str, int]]) -> tuple[list[tuple[float, float]], list[tuple[float, float, str]]]:
    """Two columns of rows, a stack of three dots at a time; returns the dots and where each row's name goes."""
    dots, names = [], []
    half = math.ceil(len(subjects) / 2)
    for index, (key, count) in enumerate(subjects):
        left, y = (490, 38 + index * 33.4) if index < half else (832, 38 + (index - half) * 33.4)
        names.append((left + 128, y + 13, key))
        dots += [(left + 141 + (n // 3) * 6.7, y + (n % 3) * 7.2) for n in range(count)]
    return dots, names


def hero(lang: str, catalog: Catalog) -> str:
    words, names = HERO[lang], subject_names()
    subjects = sorted(catalog.categories().items(), key=lambda item: (-item[1], item[0]))
    goal, labels = chart_dots(subjects)
    # Both sides are taken from left to right, a strip at a time, so the dots flow instead of crossing.
    start = sorted(map_dots(len(goal)), key=lambda p: (int(p[0] / 26), p[1]))
    goal = sorted(goal, key=lambda p: (int(p[0] / 26), p[1]))
    middle = sorted(y for _, y in start)[len(start) // 2]
    rng = random.Random(7)
    dots = "".join(
        f'<circle class="{"b" if y < middle else "y"} w{rng.randrange(9)}" cx="{x:.0f}" cy="{y:.0f}" r="2.9" '
        f'style="--x:{gx - round(x):.0f}px;--y:{gy - round(y):.0f}px"/>'
        for (x, y), (gx, gy) in zip(start, goal)
    )
    ease = "animation-timing-function:cubic-bezier(.6,0,.2,1)"
    css = (
        f".b{{--c:{BLUE}}}.y{{--c:{YELLOW}}}circle{{fill:var(--c);animation:go {HERO_SECONDS}s infinite}}"
        f"@keyframes go{{0%,20%{{transform:none;fill:var(--c);{ease}}}36%,76%{{transform:translate(var(--x),var(--y));fill:{BLUE};{ease}}}92%,100%{{transform:none;fill:var(--c)}}}}"
        + "".join(f".w{n}{{animation-delay:{n * 0.09:.2f}s}}" for n in range(9))
        + f".names{{opacity:0;animation:chart {HERO_SECONDS}s infinite}}.on-map{{animation:map {HERO_SECONDS}s infinite}}.on-chart{{opacity:0;animation:chart {HERO_SECONDS}s infinite}}"
        "@keyframes chart{0%,34%{opacity:0}40%,75%{opacity:1}80%,100%{opacity:0}}@keyframes map{0%,22%{opacity:1}28%,86%{opacity:0}92%,100%{opacity:1}}"
    )
    label = "".join(
        f'<text class="body" x="{x:.0f}" y="{y:.0f}" font-size="15.5" text-anchor="end">{escape(names[key][lang == "en"])}</text>' for x, y, key in labels
    )
    body = (
        panel(HERO_W, HERO_H)
        + '<text class="display" x="54" y="150" font-size="84" letter-spacing="-3">OpenUA</text>'
        + "".join(f'<text class="body" x="58" y="{204 + n * 38}" font-size="28">{escape(line)}</text>' for n, line in enumerate(words["line"]))
        + f'<g class="on-map"><text class="display blue" x="56" y="388" font-size="68" letter-spacing="-2">{thousands(len(goal), lang)}</text>'
        f'<text class="body" x="58" y="426" font-size="24">{escape(words["from"])}</text></g>'
        + f'<g class="on-chart"><text class="display blue" x="56" y="388" font-size="68" letter-spacing="-2">{len(subjects)}</text>'
        f'<text class="body" x="58" y="426" font-size="24">{escape(words["to"])}</text></g>'
        + f'<g class="names">{label}</g>{dots}'
    )
    title = f"OpenUA. {words['title'].format(sources=thousands(len(goal), lang), subjects=len(subjects))}"
    return picture(HERO_W, HERO_H, title, css, body, ["display", "body", "strong"])


# ---------------------------------------------------------------------- 2. the terminal
def terminal(check_line: str) -> str:
    """What typing the three commands looks like. The answers are the program's own words."""
    lines = [("$", INSTALL), ("", f"openua {__version__} is ready"), ("$", "openua connect claude-code"), ("", check_line),
             ("$", "openua demo"), ("", "open http://127.0.0.1:8790/  (Ctrl+C stops it)")]
    width, step, letter, seconds = 1200, 41, 11.4, 16.0
    height = 56 + step * len(lines) + 6
    clock, css, body = 0.6, starts_finished(seconds), panel(width, height)
    clips = f'<clipPath id="in"><rect x="3" y="3" width="{width - 6}" height="{height - 6}" rx="18"/></clipPath>'
    rows, last = "", len(lines) - 1
    for n, (prompt, text) in enumerate(lines):
        y = 58 + n * step
        if prompt:
            typing, wide = 0.5 + len(text) * 0.022, len(text) * letter
            begin, end = clock / seconds * 100, (clock + typing) / seconds * 100
            css += (f"@keyframes t{n}{{0%,{begin:.2f}%{{transform:none;animation-timing-function:steps({len(text)})}}{end:.2f}%,100%{{transform:translateX({wide:.0f}px)}}}}"
                    f"@keyframes c{n}{{0%,{max(begin - 3, 0):.2f}%{{opacity:0}}{max(begin - 2.99, 0.01):.2f}%,{end + 3:.2f}%{{opacity:1}}{end + 3.01:.2f}%,100%{{opacity:0}}}}"
                    f".t{n}{{animation:t{n} {seconds}s infinite}}.c{n}{{opacity:0;animation:c{n} {seconds}s infinite}}")
            rows += (f'<text class="mono blue" x="40" y="{y}" font-size="19">$</text><text class="mono" x="64" y="{y}" font-size="19" xml:space="preserve">{escape(text)}</text>'
                     f'<g class="moving t{n}"><rect x="63" y="{y - 24}" width="1160" height="34" fill="{GRAPHITE}"/><rect class="c{n}" x="65" y="{y - 17}" width="10" height="22" fill="{BLUE}"/></g>')
            clock += typing + 0.5
        else:
            shown = clock / seconds * 100
            css += f"@keyframes o{n}{{0%,{shown:.2f}%{{opacity:0}}{shown + 2:.2f}%,100%{{opacity:1}}}}.o{n}{{animation:o{n} {seconds}s infinite}}"
            rows += f'<text class="mono green o{n}" x="64" y="{y}" font-size="19">{escape(text)}</text>'
            clock += 1.5 if n != last else 0
    title = "Three commands: install OpenUA, connect it to Claude Code, open the portal with sample data"
    return picture(width, height, title, css, f'<defs>{clips}</defs>{body}<g clip-path="url(#in)">{rows}</g>', ["mono"])


# ---------------------------------------------------------------------- 3. an assistant asks
ASSISTANT = {
    "en": {"ask": "What is annual inflation in Ukraine now?", "pages": "{n} pages, one line each", "page": "the page, its dates and sources",
           "answer": ["{value}% in {month}. {first} rose most,", "{top}%. Source: {source}."], "card": "Inflation and prices", "caption": "Annual inflation",
           "over": "Price rise over a year",
           "title": "An assistant is asked for annual inflation, calls two OpenUA tools and answers: {value}% in {month}, with the source"},
    "uk": {"ask": "Яка зараз річна інфляція в Україні?", "pages": "сторінок: {n}, по рядку на кожну", "page": "сторінка з датами і джерелами",
           "answer": ["{value}%, {month}. Найбільше зріс {first}:", "{top}%. Джерело: {source}."], "card": "Інфляція і ціни", "caption": "Інфляція за рік",
           "over": "Зростання цін за рік",
           "title": "Асистента питають про річну інфляцію, він викликає два інструменти OpenUA і відповідає: {value}%, {month}, з джерелом"},
}


def assistant(lang: str, page: dict[str, Any], pages: int) -> str:
    words, seconds = ASSISTANT[lang], 15.0
    width, height = 1200, 470
    head = page["headline"]
    table = next(b for b in page["blocks"] if b["type"] == "table" and b.get("rows"))
    groups = next(f["map"] for f in table["fields"] if f["key"] == "grp")
    rows = [(groups[r["grp"]][lang], float(r["yoy"])) for r in table["rows"][:6]]
    year, number = head["as_of"]["value"].split("-")
    month = f"{MONTHS[lang][int(number) - 1]} {year}"
    source = head["source"]["name" if lang == "en" else "name_uk"]
    fill = {"value": f"{head['value']:.1f}", "month": month, "first": rows[0][0] if lang == "en" else rows[0][0].lower(), "top": f"{rows[0][1]:.1f}", "source": source, "n": pages}
    if lang == "uk":
        fill |= {"value": fill["value"].replace(".", ","), "top": fill["top"].replace(".", ",")}

    def at(name: str, begin: float, rise: int = 8) -> str:
        start, done = begin / seconds * 100, (begin + 0.45) / seconds * 100
        return (f"@keyframes {name}{{0%,{start:.2f}%{{opacity:0;transform:translateY({rise}px)}}{done:.2f}%,97%{{opacity:1;transform:none}}100%{{opacity:0}}}}"
                f".{name}{{animation:{name} {seconds}s infinite cubic-bezier(.2,.7,.2,1)}}")

    letters = len(words["ask"])
    css = starts_finished(seconds) + at("q", 0.2) + at("one", 2.6) + at("two", 4.6) + at("card", 5.4, 14) + at("reply", 8.4)
    css += (f"@keyframes type{{0%,{0.7 / seconds * 100:.2f}%{{transform:none;animation-timing-function:steps({letters})}}{2.3 / seconds * 100:.2f}%,100%{{transform:translateX(560px)}}}}"
            f".type{{animation:type {seconds}s infinite}}")
    for n in range(len(rows)):
        begin, done = (5.9 + n * 0.14) / seconds * 100, (6.8 + n * 0.14) / seconds * 100
        css += (f"@keyframes r{n}{{0%,{begin:.2f}%{{transform:scaleX(0)}}{done:.2f}%,100%{{transform:none}}}}"
                f".r{n}{{transform-origin:860px 0;animation:r{n} {seconds}s infinite cubic-bezier(.2,.7,.2,1)}}"
                f"@keyframes v{n}{{0%,{done - 2:.2f}%{{opacity:0}}{done:.2f}%,100%{{opacity:1}}}}.v{n}{{animation:v{n} {seconds}s infinite}}")
    # The data on its way: dots run from the page to the tool that asked for it.
    flow = ""
    for n in range(14):
        begin = (4.9 + n * 0.16) / seconds * 100
        css += (f"@keyframes f{n}{{0%,{begin:.2f}%{{offset-distance:0%;opacity:0}}{begin + 0.6:.2f}%{{opacity:1}}{begin + 7:.2f}%{{offset-distance:100%;opacity:1}}{begin + 7.6:.2f}%,100%{{offset-distance:100%;opacity:0}}}}"
                f".f{n}{{offset-path:path('M640,{150 + (n % 7) * 38} C 606,{150 + (n % 7) * 38} 614,239 580,239');animation:f{n} {seconds}s infinite}}")
        flow += f'<circle class="moving f{n}" r="3.4" fill="{YELLOW if n % 3 == 0 else BLUE}"/>'

    top = max(v for _, v in rows)
    bars = "".join(
        f'<text class="body" x="848" y="{221 + n * 36}" font-size="17" text-anchor="end">{escape(_short(name, lang))}</text>'
        f'<rect class="r{n}" x="860" y="{207 + n * 36}" width="{value / top * 220:.0f}" height="18" rx="3" fill="{BLUE}"/>'
        f'<text class="strong v{n}" x="{870 + value / top * 220:.0f}" y="{221 + n * 36}" font-size="17">{_number(value, lang)}%</text>'
        for n, (name, value) in enumerate(rows)
    )
    def call(cls: str, y: int, name: str, argument: str, gives: str) -> str:
        return (f'<g class="{cls}"><rect x="40" y="{y}" width="540" height="74" rx="12" fill="none" stroke="{GRAPHITE_RULE}" stroke-width="1.5"/>'
                f'<text class="mono blue" x="60" y="{y + 31}" font-size="18" xml:space="preserve">{name}<tspan fill="{WHITE}">{argument}</tspan></text>'
                f'<text class="body muted" x="60" y="{y + 57}" font-size="17">{escape(gives)}</text></g>')

    answer = "".join(f'<text class="body" x="62" y="{352 + n * 31}" font-size="{21 if lang == "en" else 20}">{escape(line.format(**fill))}</text>' for n, line in enumerate(words["answer"]))
    body = (
        panel(width, height)
        + '<defs><clipPath id="ask"><rect x="40" y="38" width="540" height="58" rx="14"/></clipPath></defs>'
        + f'<g class="q"><rect x="40" y="38" width="540" height="58" rx="14" fill="{FILL}"/><g clip-path="url(#ask)">'
        f'<text class="body" x="62" y="74" font-size="21" fill="#fff" style="fill:#fff">{escape(words["ask"])}</text>'
        f'<rect class="moving type" x="60" y="42" width="560" height="50" fill="{FILL}"/></g></g>'
        + call("one", 114, "list_views", "", words["pages"].format(n=pages))
        + call("two", 202, "read_view", "  economy-inflation", words["page"])
        + f'<g class="reply"><rect x="40" y="308" width="540" height="96" rx="14" fill="{GRAPHITE_2}"/>{answer}</g>'
        + f'<g class="card"><rect x="640" y="38" width="520" height="394" rx="16" fill="{GRAPHITE_2}" stroke="{GRAPHITE_RULE}" stroke-width="1.5"/>'
        f'<text class="display" x="668" y="80" font-size="22">{escape(words["card"])}</text>'
        f'<text class="display blue" x="666" y="146" font-size="54" letter-spacing="-1.5">{fill["value"]}%</text>'
        f'<text class="body" x="{820 if lang == "en" else 822}" y="124" font-size="18">{escape(words["caption"])}</text><text class="body muted" x="{820 if lang == "en" else 822}" y="147" font-size="17">{escape(month)}</text>'
        f'<text class="body muted" x="668" y="184" font-size="17">{escape(words["over"])}</text>{bars}</g>'
        + flow
    )
    return picture(width, height, words["title"].format(**fill), css, body, ["body", "strong", "display", "mono"])


MONTHS = {
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
    "uk": ["січень", "лютий", "березень", "квітень", "травень", "червень", "липень", "серпень", "вересень", "жовтень", "листопад", "грудень"],
}


def _number(value: float, lang: str) -> str:
    return f"{value:.1f}" if lang == "en" else f"{value:.1f}".replace(".", ",")


def _short(name: str, lang: str) -> str:
    """A long official group name, cut at its first comma or "and" so that it fits beside its bar."""
    if len(name) <= 20:
        return name
    return re.split(r",| and | & | і | й | та ", name)[0]


# ---------------------------------------------------------------------- 4. the button
BUTTON = {"en": ("Copy for your AI", "Paste the lines below into Claude Code or Codex"),
          "uk": ("Скопіювати для свого ШІ", "Вставте рядки нижче в Claude Code або Codex")}


def button(lang: str) -> str:
    big, small = BUTTON[lang]
    width, height = 1200, 236
    css = (
        "@keyframes sheet{0%,18%{transform:none}42%,72%{transform:translate(15px,15px)}96%,100%{transform:none}}.sheet{animation:sheet 3.2s infinite cubic-bezier(.6,0,.2,1)}"
        "@keyframes down{0%,100%{transform:none}50%{transform:translateY(11px)}}.down{animation:down 1.6s infinite ease-in-out}"
        "@keyframes drift{from{transform:none}to{transform:translateX(-48px)}}.drift{animation:drift 2.4s infinite linear}"
    )
    rows = "".join(f'<circle cx="{x}" cy="{y}" r="2.4"/>' for x in range(24, width + 72, 24) for y in range(19, height, 24))
    icon = (f'<g fill="none" stroke="#fff" stroke-width="6" stroke-linejoin="round"><rect x="58" y="66" width="64" height="78" rx="11"/>'
            f'<rect class="sheet" x="66" y="74" width="64" height="78" rx="11" fill="{FILL}"/></g>')
    arrow = '<g class="down" fill="none" stroke="#fff" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"><path d="M1114,72 V148"/><path d="M1086,121 L1114,149 L1142,121"/></g>'
    body = (
        f'<defs><clipPath id="edge"><rect width="{width}" height="{height}" rx="24"/></clipPath></defs><g clip-path="url(#edge)">'
        f'<rect width="{width}" height="{height}" fill="{FILL}"/><g class="drift" fill="#fff" opacity=".1">{rows}</g></g>{icon}'
        f'<text class="{"display" if lang == "en" else "strong"}" x="196" y="118" font-size="{94 if lang == "en" else 68}" letter-spacing="{-3 if lang == "en" else -1.5}" style="fill:#fff">{escape(big)}</text>'
        f'<text class="body" x="200" y="176" font-size="34" style="fill:#fff">{escape(small)}</text>{arrow}'
    )
    return picture(width, height, f"{big}. {small}", css, body, ["display", "body"] if lang == "en" else ["strong", "body"])


# ---------------------------------------------------------------------- putting them on disk
async def _from_the_sample() -> tuple[dict[str, Any], int, str]:
    from openua import standalone
    from openua.mcp_server import build_server

    with tempfile.TemporaryDirectory() as folder:
        os.environ["OPENUA_LIVE"] = "0"  # the picture shows the bundled sample, the same on every run
        standalone.demo.DEFAULT_DATA_DIR = Path(folder) / "demo"
        sample = standalone.Sample(Path(folder))
        try:
            backend = await sample.backend()
            page = await backend.view("economy-inflation")
            pages = len((await build_server(backend).call_tool("list_views", {"lang": "en"})).content)
        finally:
            await sample.close()
        return page, pages, await standalone.check()


def draw() -> dict[str, str]:
    logging.disable(logging.WARNING)
    catalog = Catalog.load(ROOT / "catalog")
    page, pages, check_line = asyncio.run(_from_the_sample())
    drawn = {"terminal.svg": terminal(check_line)}
    for lang, suffix in (("en", ""), ("uk", "-uk")):
        drawn[f"hero{suffix}.svg"] = hero(lang, catalog)
        drawn[f"assistant{suffix}.svg"] = assistant(lang, page, pages)
        drawn[f"copy-for-ai{suffix}.svg"] = button(lang)
    return drawn


def main() -> int:
    for name, svg in draw().items():
        (OUT / name).write_text(svg, encoding="utf-8")
        print(f"{name:<22} {len(svg.encode()) / 1024:6.0f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
