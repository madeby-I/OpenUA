"""Translation store, output validation, and the `<field>__en` keys added to page payloads."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import ClassVar

import pytest

from openua.translate import PAGE, Pending, Store, TranslationWorker, Translator, validate


@pytest.fixture
def store(tmp_path: Path) -> Store:
    s = Store(tmp_path / "translations.sqlite")
    yield s
    s.close()


# ------------------------------------------------------------------ validation
@pytest.mark.parametrize(("source", "english", "reason"), [
    ("Хліб пшеничний, кг", "Wheat bread, kg", None),
    ("Закупівля 150 т вугілля на 2026 рік", "Purchase of 150 t of coal for 2026", None),
    ("Ціна 1 250,50 грн", "Price UAH 1,250.50", None),  # digit groups survive regrouping
    ("Хліб", "", "empty"),
    ("Хліб", "Хліб", "cyrillic"),
    ("Хліб пшеничний", "Wheat хліб", "cyrillic"),
    ("Закупівля 150 т вугілля", "Purchase of 15 t of coal", "numbers"),
    ("Лот №3 на 2026 рік", "Lot 3 for 2025", "numbers"),
    ("Хліб", "Bread " * 40, "length"),
    ("Дуже довга назва закупівлі будівельних матеріалів для школи", "Buy", "length"),
])
def test_validate(source: str, english: str, reason: str | None) -> None:
    assert validate(source, english) == reason


# ------------------------------------------------------------------ store
def test_store_queues_once_and_saves(store: Store) -> None:
    store.enqueue([("Хліб пшеничний", "text"), ("Хліб пшеничний", "text"), ("Гречка", "text")])
    assert store.counts() == {"queued": 2, "done": 0, "flagged": 0}
    store.save("Хліб пшеничний", "Wheat bread", engine="claude")
    assert store.lookup(["Хліб  пшеничний", "Гречка"]) == {"Хліб  пшеничний": ("Wheat bread", "claude")}
    assert [p.text for p in store.pending(10)] == ["Гречка"]


def test_store_refuses_invalid_output(store: Store) -> None:
    with pytest.raises(ValueError, match="numbers"):
        store.save("Лот 3", "Lot 4", engine="ollama")
    assert store.lookup(["Лот 3"]) == {}


def test_rejected_items_are_flagged_after_three_tries(store: Store) -> None:
    store.enqueue([("Лот 3", "text")])
    for _ in range(3):
        store.reject("Лот 3", "numbers")
    assert store.counts()["flagged"] == 1
    assert store.pending(10) == []


def test_export_import_round_trip(store: Store, tmp_path: Path) -> None:
    store.enqueue([("Гречка", "text")])
    store.save("Хліб", "Bread", engine="claude")
    rows = store.export()
    assert {r["source"]: r["english"] for r in rows} == {"Хліб": "Bread", "Гречка": None}
    other = Store(tmp_path / "other.sqlite")
    saved, rejected = other.import_rows([{"source": "Гречка", "english": "Buckwheat"}, {"source": "Лот 3", "english": "Lot 4"}], engine="claude")
    assert saved == 1 and rejected == [("Лот 3", "numbers")]
    assert other.lookup(["Гречка"]) == {"Гречка": ("Buckwheat", "claude")}
    other.close()


# ------------------------------------------------------------------ payloads
def _view(rows: list[dict], fields: list[dict], card: dict | None = None) -> dict:
    return {"id": "v", "title": {"uk": "Т", "en": "T"}, "headline": None,
            "blocks": [{"type": "cards" if card else "table", "fields": fields, "card": card, "rows": rows}]}


def test_english_written_by_the_query_is_not_replaced(store: Store) -> None:
    rows = [{"crossing": "Шегині – Медика", "crossing__en": "Shehyni – Medyka"}, {"crossing": "Шегині – Медика", "crossing__en": None}]
    out = Translator(store).view(_view(rows, [{"key": "crossing", "format": "text"}]))["blocks"][0]["rows"]
    assert out[0]["crossing__en"] == "Shehyni – Medyka"
    assert out[1]["crossing__en"]  # an empty one is filled as before


def test_view_rows_get_en_keys_and_keep_the_original(store: Store) -> None:
    store.save("Хліб пшеничний, кг", "Wheat bread, kg", engine="claude")
    rows = [{"name": "Хліб пшеничний, кг", "region": "Донецька обл.", "price": 25.5, "status": "active"}]
    fields = [{"key": "name", "format": "text"}, {"key": "region", "format": "text"},
              {"key": "price", "format": "money"},
              {"key": "status", "format": "text", "map": {"active": {"uk": "Діє", "en": "Active"}}}]
    payload = _view(rows, fields)
    out = Translator(store).view(payload)
    row = out["blocks"][0]["rows"][0]
    assert row["name"] == "Хліб пшеничний, кг" and row["name__en"] == "Wheat bread, kg"
    assert row["region__en"] == "Donetsk region"
    assert "price__en" not in row and "status__en" not in row
    assert out["machine_translated"] is True
    assert "name__en" not in payload["blocks"][0]["rows"][0]  # the cached payload is never changed


def test_missing_translations_are_queued_and_names_romanised_meanwhile(store: Store) -> None:
    rows = [{"title": "Ремонт даху школи", "buyer": 'ТОВ "Ромашка"', "link": "https://x"}]
    card = {"title": "title", "subtitle": "buyer", "value": None, "date": None, "badge": None, "meta": [], "link": "link"}
    out = Translator(store).view(_view(rows, [], card))
    row = out["blocks"][0]["rows"][0]
    assert "title__en" not in row
    assert row["buyer__en"] == 'LLC "Romashka"'
    assert out["machine_translated"] is False
    assert {p.text for p in store.pending(10)} == {"Ремонт даху школи", 'ТОВ "Ромашка"'}


def test_headlines_hubs_and_previews(store: Store) -> None:
    store.save("Укрзалізниця", "Ukrzaliznytsia", engine="claude")
    head = {"value": "Укрзалізниця", "field": {"key": "who", "format": "text"}, "caption": None}
    hubs = Translator(store).hubs([{"id": "h", "headline": head}])
    assert hubs[0]["headline"]["value__en"] == "Ukrzaliznytsia"
    hub = Translator(store).hub({"id": "h", "tiles": [{"id": "t", "headline": head}], "sources": []})
    assert hub["tiles"][0]["headline"]["value__en"] == "Ukrzaliznytsia"
    preview = {"kind": "cards", "title_field": {"format": "text"}, "items": [
        {"title": "Укрзалізниця", "subtitle": {"value": "Київська область", "format": "text"},
         "meta": [{"value": "Укрзалізниця", "format": "text"}, {"value": 12, "format": "number"}]}]}
    item = Translator(store).preview(preview)["items"][0]
    assert item["title__en"] == "Ukrzaliznytsia"
    assert item["subtitle"]["value__en"] == "Kyiv region"
    assert item["meta"][0]["value__en"] == "Ukrzaliznytsia" and "value__en" not in item["meta"][1]


def test_translator_without_store_still_uses_the_vocabulary() -> None:
    out = Translator(None).view(_view([{"region": "м. Київ"}], [{"key": "region", "format": "text"}]))
    assert out["blocks"][0]["rows"][0]["region__en"] == "Kyiv city"


# ------------------------------------------------------------------ worker
class FakeEngine:
    name = "ollama"

    def __init__(self, answers: dict[str, str]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def translate(self, items):
        self.calls.append([i.text for i in items])
        return [self.answers.get(i.text) for i in items]


def test_worker_saves_valid_output_and_flags_the_rest(store: Store) -> None:
    store.enqueue([("Гречка, кг", "text"), ("Лот 3", "text"), ("Сіль", "text")])
    engine = FakeEngine({"Гречка, кг": "Buckwheat, kg", "Лот 3": "Lot 4"})
    saved, rejected = TranslationWorker(store, engine, batch=8).run_once()
    assert (saved, rejected) == (1, 2)
    assert store.lookup(["Гречка, кг"]) == {"Гречка, кг": ("Buckwheat, kg", "ollama")}
    assert {p.text for p in store.pending(10)} == {"Лот 3", "Сіль"}  # still queued until three tries


def test_worker_survives_an_engine_failure(store: Store) -> None:
    class Broken:
        name = "ollama"

        def translate(self, items):
            raise ConnectionError("ollama is down")

    store.enqueue([("Гречка", "text")])
    assert TranslationWorker(store, Broken()).run_once() == (0, 0)
    assert [p.text for p in store.pending(10)] == ["Гречка"]


def test_export_is_plain_json(store: Store, tmp_path: Path) -> None:
    store.save("Хліб", "Bread", engine="claude")
    path = tmp_path / "out.json"
    path.write_text(json.dumps(store.export(), ensure_ascii=False), encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))[0]["engine"] == "claude"


def test_cli_import_status_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from openua import cli
    from openua.config import get_settings

    monkeypatch.setenv("OPENUA_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps([{"source": "Хліб", "english": "Bread", "engine": "claude"},
                                {"source": "Лот 3", "english": "Lot 4"}], ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "out.json"
    try:
        assert cli.main(["translate", "--import", str(seed), "--export", str(out), "--status"]) == 0
    finally:
        get_settings.cache_clear()
    printed = capsys.readouterr().out
    assert "imported 1, rejected 1" in printed and "done 1 (claude 1)" in printed
    assert json.loads(out.read_text(encoding="utf-8"))[0]["english"] == "Bread"


def test_worker_settles_vocabulary_words_without_the_model(store: Store) -> None:
    store.enqueue([("Харків, Харківська обл.", "text"), ("Гречка, кг", "text")])
    engine = FakeEngine({"Гречка, кг": "Buckwheat, kg"})
    assert TranslationWorker(store, engine).run_once() == (2, 0)
    assert engine.calls == [["Гречка, кг"]]
    assert store.lookup(["Харків, Харківська обл."]) == {"Харків, Харківська обл.": ("Kharkiv, Kharkiv region", "vocab")}


def test_originals_strips_every_english_key() -> None:
    from openua.translate import originals

    payload = {"machine_translated": True, "headline": {"value": "Хліб", "value__en": "Bread"},
               "blocks": [{"rows": [{"name": "Хліб", "name__en": "Bread", "n": 1}]}]}
    assert originals(payload) == {"headline": {"value": "Хліб"}, "blocks": [{"rows": [{"name": "Хліб", "n": 1}]}]}
    assert payload["blocks"][0]["rows"][0]["name__en"] == "Bread"  # a copy, never in place


def test_very_long_text_is_translated_as_the_part_people_see(store: Store) -> None:
    long_title = "Закупівля ліків " * 200  # 3,200 characters; the portal shows the first 240
    out = Translator(store).view(_view([{"title": long_title}], [{"key": "title", "format": "text"}]))
    (queued,) = store.pending(10)
    assert len(queued.text) <= 320 and queued.text.endswith("…") and long_title.startswith(queued.text[:-1])
    store.save(queued.text, "Purchase of medicines " * 12 + "…", engine="claude")
    row = Translator(store).view(_view([{"title": long_title}], [{"key": "title", "format": "text"}]))["blocks"][0]["rows"][0]
    assert row["title__en"].startswith("Purchase of medicines") and row["title"] == long_title
    assert "title__en" not in out["blocks"][0]["rows"][0]


def test_texts_within_the_limit_keep_their_full_translation(store: Store) -> None:
    title = "Закупівля ліків для лікарні " * 20  # 560 characters: stored whole
    store.save(title, "Purchase of medicines for the hospital " * 20, engine="claude")
    row = Translator(store).view(_view([{"title": title}], [{"key": "title", "format": "text"}]))["blocks"][0]["rows"][0]
    assert row["title__en"].startswith("Purchase of medicines")


def test_page_texts_are_translated_before_previews_and_newest_first(store: Store) -> None:
    store.enqueue([("Старий запис", "text")])
    store.enqueue([("Запис зі сторінки", "text")], priority=PAGE)
    store.enqueue([("Старий запис", "text")], priority=PAGE)  # now a page shows it too: it moves forward
    store.enqueue([("Запис зі сторінки", "text")])  # a preview asking again does not move it back
    store.enqueue([("Інший запис", "text")])
    assert [p.text for p in store.pending(9)][-1] == "Інший запис"
    assert store.pages_waiting() == 2


def test_an_older_store_gets_the_priority_column(tmp_path: Path) -> None:
    path = tmp_path / "translations.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE translations (hash TEXT PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'text', english TEXT,"
                   " engine TEXT, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, note TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    old = Store(path)
    old.enqueue([("Текст", "text")], priority=PAGE)
    assert old.pages_waiting() == 1
    old.close()


def test_a_text_that_failed_is_retried_alone_and_before_the_backlog(store: Store) -> None:
    class Fragile:
        """Loses a whole batch when one text in it is hard, as small models do; alone the text works."""

        name = "ollama"
        calls: ClassVar[list[int]] = []

        def translate(self, items: list[Pending]) -> list[str | None]:
            self.calls.append(len(items))
            return [None] * len(items) if len(items) > 1 else ["Hard text"]

    store.enqueue([("Старий запис", "text")])
    store.enqueue([("Складний текст", "text"), ("Простий текст", "text")], priority=PAGE)
    worker = TranslationWorker(store, Fragile(), batch=2)
    assert [worker.run_once() for _ in range(3)] == [(0, 2), (1, 0), (1, 0)]
    assert Fragile.calls == [2, 1, 1]
    assert [p.text for p in store.pending(9)] == ["Старий запис"]
