"""Translation engines: request shape, answer parsing, and the off-by-default switch."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest
import respx

from openua.translate import Pending
from openua.translate_engines import AnthropicEngine, OllamaEngine, make_engine, parse_answer

ITEMS = [Pending("Хліб пшеничний", "text", 0), Pending('ТОВ "Ромашка"', "name", 0)]


def test_parse_answer_accepts_fenced_json_and_pads_nothing() -> None:
    assert parse_answer('```json\n{"translations": ["Wheat bread", "LLC \\"Romashka\\""]}\n```', 2) == ["Wheat bread", 'LLC "Romashka"']
    assert parse_answer("not json", 2) == [None, None]
    assert parse_answer('{"translations": ["only one"]}', 2) == [None, None]  # order can't be trusted
    assert parse_answer('{"translations": ["a", 5]}', 2) == ["a", None]


@respx.mock
def test_ollama_sends_rules_and_texts_without_thinking() -> None:
    route = respx.post("http://127.0.0.1:11434/api/chat").mock(return_value=httpx.Response(
        200, json={"message": {"content": json.dumps({"translations": ["Wheat bread", 'LLC "Romashka"']})}}))
    out = OllamaEngine("gemma4:12b").translate(ITEMS)
    assert out == ["Wheat bread", 'LLC "Romashka"']
    body = json.loads(route.calls[0].request.content)
    assert body["model"] == "gemma4:12b" and body["think"] is False and body["format"] == "json"
    assert "resolution 55" in body["messages"][0]["content"]
    sent = json.loads(body["messages"][1]["content"])["texts"]
    assert sent[0] == {"text": "Хліб пшеничний", "type": "text"}
    assert sent[1] == {"text": 'ТОВ "Ромашка"', "type": "name", "latin": 'LLC "Romashka"'}  # the official spelling to copy


@respx.mock
def test_ollama_errors_reach_the_worker() -> None:
    respx.post("http://127.0.0.1:11434/api/chat").mock(return_value=httpx.Response(500))
    with pytest.raises(httpx.HTTPStatusError):
        OllamaEngine("gemma4:12b").translate(ITEMS)


def test_anthropic_engine_uses_the_given_client() -> None:
    calls = []

    class Messages:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(content=[SimpleNamespace(text='{"translations": ["Wheat bread", "LLC \\"Romashka\\""]}')])

    engine = AnthropicEngine("claude-haiku-5-5", client=SimpleNamespace(messages=Messages()))
    assert engine.translate(ITEMS)[0] == "Wheat bread"
    assert calls[0]["model"] == "claude-haiku-5-5"


def test_translation_is_off_unless_configured() -> None:
    assert make_engine("", "x", "http://127.0.0.1:11434") is None
    assert make_engine("off", "x", "http://127.0.0.1:11434") is None
    assert isinstance(make_engine("ollama", "gemma4:12b", "http://127.0.0.1:11434"), OllamaEngine)
    with pytest.raises(ValueError):
        make_engine("deepl", "x", "")
