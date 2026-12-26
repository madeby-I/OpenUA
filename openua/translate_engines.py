"""Engines for the translation worker: a local Ollama model (default) or Anthropic (only when configured).

Both get the same instructions and return one English string (or None) per queued text; the
worker validates every answer before it is stored (``translate.validate``).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .translate import Pending
from .vocab import name_fallback

log = logging.getLogger("openua.translate")

OLLAMA_TIMEOUT_SECONDS = 300.0
ANTHROPIC_MAX_TOKENS = 4000
DEFAULT_ANTHROPIC_MODEL = "claude-haiku-5-5"

INSTRUCTIONS = """You translate short texts from Ukrainian public data (tender titles, news headlines, product
names, organisation and place names) into plain, natural American English for a reader who knows nothing
about Ukraine. Keep each one as short as the original; a title stays a title.

Rules:
- Keep every number digit for digit (2026, 150, 3/2026). Never round, convert or spell out; only a decimal
  comma becomes a point (1,5 -> 1.5). Money: "150 тис. $" -> "$150 thousand", "1 млн ₴" -> "UAH 1 million".
- Names of people, streets, towns and brands are romanised by the official Ukrainian table
  (Cabinet of Ministers resolution 55, 2010): а a, б b, в v, г h, ґ g, д d, е e, є ye/ie, ж zh, з z, и y,
  і i, ї yi/i, й y/i, к k, л l, м m, н n, о o, п p, р r, с s, т t, у u, ф f, х kh, ц ts, ч ch, ш sh,
  щ shch, ю yu/iu, я ya/ia (the first form at the start of a word), зг zgh, drop ь and apostrophes.
  Kyiv, Odesa, Kharkiv, Dnipro, Lviv, Zaporizhzhia. Do not translate a surname's meaning.
- Company forms: ТОВ -> LLC, АТ/ПАТ/ПрАТ -> JSC, ПП -> Private enterprise, ДП -> State enterprise,
  КП -> Municipal enterprise, ФОП -> Sole proprietor. The company's own name is romanised and keeps its
  quotes: ТОВ "Ромашка" -> LLC "Romashka". Well-known bodies use their English names (НБУ -> National Bank
  of Ukraine, Верховна Рада -> Verkhovna Rada, Кабмін -> Cabinet of Ministers, ДПС -> State Tax Service).
- "Київська область" -> "Kyiv region"; "м. Київ" -> "Kyiv city"; грн -> UAH.
- A text of type "name" comes with "latin", its official romanisation: copy the proper name itself from it,
  but translate the descriptive words around it (hospital, ministry, council, enterprise, school, department):
  КНП "ЛИСЕЦЬКА ЛІКАРНЯ" -> Municipal nonprofit enterprise "Lysetska Hospital". Never translate a brand's meaning
  ("Авантаж 7" -> "Avantazh 7", "Дзеркало тижня" -> "Dzerkalo Tyzhnia"). Street types: вулиця -> Street,
  проспект -> Avenue, бульвар -> Boulevard, провулок -> Lane, площа -> Square, узвіз -> Descent.
- The answer has no Cyrillic letters, no notes and no explanations.

Reply with JSON only: {"translations": ["...", "..."]}, one string per input text, same order."""


def _request(items: list[Pending]) -> str:
    # names carry their official romanisation ("latin"); the model copies the proper name from it
    texts = [{"text": item.text, "type": item.kind, **({"latin": name_fallback(item.text)} if item.kind == "name" else {})}
             for item in items]
    return json.dumps({"texts": texts}, ensure_ascii=False)


def parse_answer(raw: str, expected: int) -> list[str | None]:
    """The model's JSON -> exactly ``expected`` strings (None where it gave nothing usable)."""
    text = raw.strip()
    fenced = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        data = json.loads(fenced.group(0) if fenced else text)
    except (json.JSONDecodeError, AttributeError):
        return [None] * expected
    values: Any = data.get("translations") if isinstance(data, dict) else data
    if not isinstance(values, list):
        return [None] * expected
    out = [v.strip() if isinstance(v, str) else None for v in values[:expected]]
    if len(values) != expected:
        log.warning("model returned %d translations for %d texts", len(values), expected)
        if len(values) < expected:
            return [None] * expected  # order can't be trusted any more
    return out


class OllamaEngine:
    """A local model through Ollama's chat API (http://127.0.0.1:11434 by default)."""

    name = "ollama"

    def __init__(self, model: str, url: str = "http://127.0.0.1:11434", client: httpx.Client | None = None) -> None:
        self.model = model
        self.url = url.rstrip("/")
        self.client = client or httpx.Client(timeout=OLLAMA_TIMEOUT_SECONDS)

    def translate(self, items: list[Pending]) -> list[str | None]:
        response = self.client.post(f"{self.url}/api/chat", json={
            "model": self.model,
            "messages": [{"role": "system", "content": INSTRUCTIONS}, {"role": "user", "content": _request(items)}],
            "stream": False,
            "format": "json",
            "think": False,
            "keep_alive": "15m",
            "options": {"temperature": 0},
        })
        response.raise_for_status()
        return parse_answer(response.json().get("message", {}).get("content", ""), len(items))


class AnthropicEngine:
    """Claude through the Anthropic API. Costs money: used only when OPENUA_TRANSLATE=anthropic."""

    name = "anthropic"

    def __init__(self, model: str = DEFAULT_ANTHROPIC_MODEL, client: Any = None) -> None:
        if client is None:
            import anthropic  # imported lazily: the default setup never needs it

            client = anthropic.Anthropic()
        self.model = model
        self.client = client

    def translate(self, items: list[Pending]) -> list[str | None]:
        message = self.client.messages.create(
            model=self.model,
            max_tokens=ANTHROPIC_MAX_TOKENS,
            system=INSTRUCTIONS,
            messages=[{"role": "user", "content": _request(items)}],
        )
        raw = "".join(getattr(block, "text", "") for block in message.content)
        return parse_answer(raw, len(items))


def make_engine(name: str, model: str, ollama_url: str) -> OllamaEngine | AnthropicEngine | None:
    """The configured engine, or None when translation is off."""
    name = (name or "").strip().lower()
    if name in {"", "0", "off", "none"}:
        return None
    if name == "ollama":
        return OllamaEngine(model, ollama_url)
    if name == "anthropic":
        return AnthropicEngine(model if model.startswith("claude") else DEFAULT_ANTHROPIC_MODEL)
    raise ValueError(f"OPENUA_TRANSLATE must be 'ollama' or 'anthropic', got {name!r}")
