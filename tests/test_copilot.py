from types import SimpleNamespace as NS

from openua.copilot import Copilot


class FakeViews:
    def outline(self):
        return [{"id": "finance", "title": {"uk": "Фінанси", "en": "Finance"},
                 "pages": [{"id": "exchange-rates", "title": {"uk": "Курси валют", "en": "Rates"}, "summary": {"uk": "", "en": "NBU and banks"}}]}]

    def list_hubs(self):
        return [{"id": "finance", "title": {"uk": "Фінанси", "en": "Finance"}}]

    def hub(self, hub_id):
        return {"tiles": [{"id": "exchange-rates", "title": {"uk": "Курси валют", "en": "Rates"}, "summary": {"uk": "", "en": "NBU and banks"}}]}

    def view(self, view_id):
        if view_id != "exchange-rates":
            raise KeyError(view_id)
        return {"id": view_id, "title": {"uk": "Курси валют", "en": "Exchange rates"}, "ask": [],
                "blocks": [{"type": "stats", "rows": [{"usd": 44.84}]}], "sources": [{"id": "nbu-exchange-rates"}]}


class FakeService:
    catalog = NS(get=lambda sid: NS(id=sid, name="NBU rates", name_uk="Курс НБУ") if sid == "nbu-exchange-rates" else None)


def turns():
    usage = NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0)
    tool = NS(type="tool_use", id="t1", name="read_view", input={"view_id": "exchange-rates"})
    first = NS(content=[NS(type="text", text="Подивлюсь…"), tool], stop_reason="tool_use", usage=usage, model="m")
    second = NS(content=[NS(type="text", text="Долар — 44,84 ₴.")], stop_reason="end_turn", usage=usage, model="m")
    return [([{"type": "text", "text": "Подивлюсь…"}], first), ([{"type": "text", "text": "Долар — 44,84 ₴."}], second)]


async def test_working_notes_are_withdrawn_and_pages_are_read(monkeypatch) -> None:
    copilot = Copilot(FakeService(), "m", fallbacks=False)
    copilot.views = FakeViews()
    script = iter(turns())

    async def fake_turn(self, messages, lang="uk"):
        events, final = next(script)
        for event in events:
            yield event
        yield {"type": "message", "message": final}

    monkeypatch.setattr(Copilot, "_stream_turn", fake_turn)
    events = [e async for e in copilot.chat([], "Скільки коштує долар?", "uk")]
    kinds = [e["type"] for e in events]
    assert kinds.index("reset") > kinds.index("text")                       # the note is withdrawn …
    assert kinds.index("reset") < kinds.index("status")                     # … before the page is read
    status = next(e for e in events if e["type"] == "status")["text"]
    assert "Курси валют" in status
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["is_error"] is False and "44.84" in result["preview"]
    assert next(e for e in events if e["type"] == "sources")["items"] == [{"id": "nbu-exchange-rates", "name": "Курс НБУ"}]
    answer = "".join(e["text"] for e in events[kinds.index("reset") + 1:] if e["type"] == "text")
    assert answer == "Долар — 44,84 ₴."


def test_tool_results_carry_kyiv_time() -> None:
    import datetime as dt

    from openua.copilot import _clip

    text = _clip({"rows": [["2026-10-12T21:00:00", dt.datetime(2026, 1, 15, 22, 30), "2026-10-12", "не дата"]]})
    assert "2026-10-13 00:00 Kyiv" in text          # summer: UTC+3, the deadline is the 13th in Kyiv
    assert "2026-01-16 00:30 Kyiv" in text          # winter: UTC+2
    assert '"2026-10-12"' in text and "не дата" in text  # date-only values and text are left alone


class FakeTranslator:
    def view(self, payload):
        rows = [{**r, "region__en": "Cherkasy region"} if "region" in r else r for r in payload["blocks"][0]["rows"]]
        return {**payload, "blocks": [{**payload["blocks"][0], "rows": rows}]}


class RegionViews(FakeViews):
    def view(self, view_id):
        page = super().view(view_id)
        return {**page, "blocks": [{"type": "table", "rows": [{"region": "Черкаська", "price": 56.4}]}]}


async def test_an_english_reader_gets_the_page_in_english() -> None:
    copilot = Copilot(FakeService(), "m", fallbacks=False)
    copilot.views, copilot.translator = RegionViews(), FakeTranslator()
    english, _ = await copilot.run_tool("read_view", {"view_id": "exchange-rates"}, "en")
    assert "Cherkasy region" in english and "Exchange rates" in english
    assert "Черкаська" not in english and "__en" not in english
    ukrainian, _ = await copilot.run_tool("read_view", {"view_id": "exchange-rates"}, "uk")
    assert "Черкаська" in ukrainian and "Курси валют" in ukrainian and "Cherkasy" not in ukrainian


def test_the_request_tells_the_model_today_and_the_page_language() -> None:
    copilot = Copilot(FakeService(), "m", fallbacks=False)
    copilot.catalog_digest = lambda: "map"
    system = copilot._request_kwargs([], False, "en")["system"]
    assert system[-1]["text"].startswith("Now: ") and "in English" in system[-1]["text"]
    assert "cache_control" in system[-2] and "cache_control" not in system[-1]
