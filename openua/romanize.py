"""Ukrainian -> Latin by the official table (Cabinet of Ministers resolution No. 55 of 27 January 2010).

Used for names of people, streets, places and companies: the passport and road-sign spelling
("Київ" -> "Kyiv", "Згорани" -> "Zghorany"), never a translation. Pure function, no dependencies.
"""

from __future__ import annotations

# Lower-case letter -> (at the start of a word, anywhere else).
TABLE: dict[str, tuple[str, str]] = {
    "а": ("a", "a"), "б": ("b", "b"), "в": ("v", "v"), "г": ("h", "h"), "ґ": ("g", "g"),
    "д": ("d", "d"), "е": ("e", "e"), "є": ("ye", "ie"), "ж": ("zh", "zh"), "з": ("z", "z"),
    "и": ("y", "y"), "і": ("i", "i"), "ї": ("yi", "i"), "й": ("y", "i"), "к": ("k", "k"),
    "л": ("l", "l"), "м": ("m", "m"), "н": ("n", "n"), "о": ("o", "o"), "п": ("p", "p"),
    "р": ("r", "r"), "с": ("s", "s"), "т": ("t", "t"), "у": ("u", "u"), "ф": ("f", "f"),
    "х": ("kh", "kh"), "ц": ("ts", "ts"), "ч": ("ch", "ch"), "ш": ("sh", "sh"), "щ": ("shch", "shch"),
    "ь": ("", ""), "ю": ("yu", "iu"), "я": ("ya", "ia"),
    # Russian letters that turn up in old registry records, spelled the way Ukrainian sources do.
    "ё": ("yo", "io"), "ы": ("y", "y"), "э": ("e", "e"), "ъ": ("", ""),
}
APOSTROPHES = frozenset("'’ʼ`‘")


def _is_letter(ch: str) -> bool:
    return ch.isalpha() or ch in APOSTROPHES


def _cased(latin: str, original: str, neighbours_upper: bool) -> str:
    if not latin or not original.isupper():
        return latin
    # "Щука" -> "Shchuka", but "ЩУКА" -> "SHCHUKA"
    return latin.upper() if neighbours_upper else latin[:1].upper() + latin[1:]


def romanize(text: str) -> str:
    """Romanise every Cyrillic letter in ``text``; Latin, digits and punctuation pass through."""
    out: list[str] = []
    for i, ch in enumerate(text):
        lower = ch.lower()
        if ch in APOSTROPHES and 0 < i < len(text) - 1 and text[i - 1].isalpha() and text[i + 1].isalpha():
            continue  # the apostrophe inside a word is not written
        if lower not in TABLE:
            out.append(ch)
            continue
        initial = i == 0 or not _is_letter(text[i - 1])
        latin = TABLE[lower][0 if initial else 1]
        if lower == "г" and i > 0 and text[i - 1].lower() == "з":
            latin = "gh"  # "зг" -> "zgh", so it never reads as "zh"
        prev_upper = i > 0 and text[i - 1].isupper()
        next_upper = i + 1 < len(text) and text[i + 1].isupper()
        out.append(_cased(latin, ch, prev_upper or next_upper))
    return "".join(out)
