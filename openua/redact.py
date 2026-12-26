"""Take secrets and private paths out of an error text before it is stored, logged or shown.

Error texts carry the URL a recipe asked for (with ``?apiKey=…``), a slice of the answer and file paths, and
they are served by the public source listing and pushed to the online copy.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PSK|PASSWORD|PASSWD|AUTH")
MIN_SECRET_CHARS = 8  # shorter values would blank ordinary words
QUERY = re.compile(r"(https?://[^\s?#'\"<>]+)[?#][^\s'\"<>]*")
USERINFO = re.compile(r"(https?://)[^\s/@'\"<>]+@")
HIDDEN = "…"


def redact(text: str | None) -> str | None:
    if not text:
        return text
    for name, value in os.environ.items():
        if len(value) >= MIN_SECRET_CHARS and SECRET_NAME.search(name):
            text = text.replace(value, HIDDEN)
    text = USERINFO.sub(r"\1", text)
    text = QUERY.sub(rf"\1?{HIDDEN}", text)
    home = str(Path.home())
    return text.replace(home, "~") if len(home) > 1 else text
