"""Closed-list vocabulary: regions, cities, periods, legal forms."""

from __future__ import annotations

import pytest

from openua.vocab import lookup, name_fallback


@pytest.mark.parametrize(("ukrainian", "english"), [
    ("Донецька обл.", "Donetsk region"),
    ("Донецька обл", "Donetsk region"),
    ("Київська область", "Kyiv region"),
    ("Київської області", "Kyiv region"),
    ("Дніпропетровська", "Dnipropetrovsk region"),
    ("Івано-Франківська обл.", "Ivano-Frankivsk region"),
    ("Хмельницька", "Khmelnytskyi region"),
    ("Запорізька", "Zaporizhzhia region"),
    ("м. Київ", "Kyiv city"),
    ("м.Київ", "Kyiv city"),
    ("Київ", "Kyiv"),
    ("АР Крим", "Crimea"),
    ("  Одеська   область ", "Odesa region"),
])
def test_regions_and_cities(ukrainian: str, english: str) -> None:
    assert lookup(ukrainian) == english


@pytest.mark.parametrize(("ukrainian", "english"), [
    ("серпень 2026", "August 2026"),
    ("липня 2026", "July 2026"),
    ("січень–липень 2026", "January–July 2026"),
    ("II кв. 2026", "Q2 2026"),
    ("IV квартал 2025 р.", "Q4 2025"),
    ("I півріччя 2026", "H1 2026"),
    ("2026 р.", "2026"),
])
def test_periods(ukrainian: str, english: str) -> None:
    assert lookup(ukrainian) == english


def test_unknown_words_are_left_to_the_store() -> None:
    assert lookup("Хліб пшеничний, кг") is None
    assert lookup("Пилипенко") is None  # a surname that starts like "липень" is never a month
    assert lookup("київська") is None  # lower-case adjective is not a region name
    assert lookup("Prozorro") is None  # nothing Cyrillic: nothing to do
    assert lookup("") is None


@pytest.mark.parametrize("apostrophe", ["'", "’", "ʼ"])
def test_apostrophe_forms_meet(apostrophe: str) -> None:
    assert lookup(f"Кам{apostrophe}янське") == "Kamianske"


@pytest.mark.parametrize(("name", "english"), [
    ('ТОВ "УкрМедГрупа"', 'LLC "UkrMedHrupa"'),
    ("ПрАТ «АПТЕКИ ЗАПОРІЖЖЯ»", "JSC «APTEKY ZAPORIZHZHIA»"),
    ('КП "ФАРМАЦІЯ"', 'Municipal enterprise "FARMATSIIA"'),
    ("ФОП Коваленко Олег Петрович", "Sole proprietor Kovalenko Oleh Petrovych"),
    ("Державне підприємство «Антонов»", "State enterprise «Antonov»"),
    ("Шевченко Тарас", "Shevchenko Taras"),
])
def test_name_fallback_translates_the_legal_form_and_romanises_the_name(name: str, english: str) -> None:
    assert name_fallback(name) == english


def test_name_fallback_does_not_eat_a_word_that_merely_starts_like_a_form() -> None:
    assert name_fallback("Атлант") == "Atlant"  # "АТ" + "лант" is not a legal form


@pytest.mark.parametrize(("place", "english"), [
    ("Харків, Харківська обл.", "Kharkiv, Kharkiv region"),
    ("Нова Ушиця, Хмельницька обл.", "Nova Ushytsia, Khmelnytskyi region"),
    ("Миколаївка, Дніпропетровська область", "Mykolaivka, Dnipropetrovsk region"),
    ("м. Київ, Київська обл.", "Kyiv city, Kyiv region"),
])
def test_town_and_region(place: str, english: str) -> None:
    assert lookup(place) == english


def test_town_and_region_needs_a_real_region() -> None:
    assert lookup("Хліб, Свіжа обл.") is None
    assert lookup("Хліб пшеничний, кг") is None


@pytest.mark.parametrize(("place", "english"), [
    ("м. Долина, Івано-Франківська обл.", "Dolyna, Ivano-Frankivsk region"),
    ("с. Ковалівка, Черкаська обл.", "Kovalivka, Cherkasy region"),
    ("смт Решетилівка, Полтавська область", "Reshetylivka, Poltava region"),
])
def test_settlement_prefixes_are_dropped(place: str, english: str) -> None:
    assert lookup(place) == english


@pytest.mark.parametrize(("place", "english"), [
    ("Одеська область · Олександрівка", "Odesa region · Oleksandrivka"),
    ("Полтавська область · Нова діброва", "Poltava region · Nova dibrova"),
    ("Київ · Київська обл.", None),  # only "region · town" is a closed pattern
])
def test_region_dot_town(place: str, english: str | None) -> None:
    assert lookup(place) == english
