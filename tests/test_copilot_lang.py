"""The copilot reads data in the reader's language and names its sources publisher first."""

import datetime as dt

from openua.copilot_lang import chip_name, context_line, localize

VIEW = {
    "title": {"uk": "Ціни на пальне", "en": "Fuel prices"},
    "machine_translated": True,
    "blocks": [{"rows": [{"region": "Черкаська", "region__en": "Cherkasy region", "price": 56.4, "chain": "Фактор"}]}],
}


def test_english_readers_get_the_english_twin_and_label() -> None:
    out = localize(VIEW, "en")
    assert out["title"] == "Fuel prices"
    assert out["blocks"][0]["rows"][0] == {"region": "Cherkasy region", "price": 56.4, "chain": "Фактор"}
    assert "machine_translated" not in out


def test_ukrainian_readers_keep_the_originals_without_twins() -> None:
    out = localize(VIEW, "uk")
    assert out["title"] == "Ціни на пальне"
    assert out["blocks"][0]["rows"][0] == {"region": "Черкаська", "price": 56.4, "chain": "Фактор"}


def test_localize_leaves_the_payload_untouched() -> None:
    localize(VIEW, "en")
    assert VIEW["blocks"][0]["rows"][0]["region"] == "Черкаська"


def test_the_context_line_has_kyiv_time_and_the_page_language() -> None:
    winter = dt.datetime(2026, 12, 25, 2, 5, tzinfo=dt.UTC)
    assert context_line("en", winter) == "Now: 25 December 2026, 04:05 Kyiv time. The page the person is on is in English."
    assert context_line("xx", winter).endswith("is in Ukrainian.")


def test_chips_put_the_publisher_first_once() -> None:
    assert chip_name("Official exchange rates", "National Bank of Ukraine") == "National Bank of Ukraine · Official exchange rates"
    assert chip_name("NBU official exchange rates", "NBU") == "NBU official exchange rates"
    assert chip_name("Minfin fuel prices", "Minfin.com.ua") == "Minfin fuel prices"
    assert chip_name("Курс НБУ", "") == "Курс НБУ"


def test_chips_recognise_a_publisher_named_by_initials() -> None:
    assert chip_name("NBU official exchange rates", "National Bank of Ukraine") == "NBU official exchange rates"
    assert chip_name("Офіційний курс гривні НБУ", "Національний банк України") == "Офіційний курс гривні НБУ"
