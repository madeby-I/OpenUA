"""Official Ukrainian romanisation (Cabinet of Ministers resolution No. 55, 27 January 2010)."""

from __future__ import annotations

import pytest

from openua.romanize import romanize

# Every example printed in the resolution's table, one per letter rule.
OFFICIAL_EXAMPLES = [
    ("Алушта", "Alushta"), ("Андрій", "Andrii"),
    ("Борщагівка", "Borshchahivka"), ("Борисенко", "Borysenko"),
    ("Вінниця", "Vinnytsia"), ("Володимир", "Volodymyr"),
    ("Гадяч", "Hadiach"), ("Богдан", "Bohdan"), ("Згурський", "Zghurskyi"),
    ("Ґалаґан", "Galagan"), ("Ґорґани", "Gorgany"),
    ("Донецьк", "Donetsk"), ("Дмитро", "Dmytro"),
    ("Рівне", "Rivne"), ("Олег", "Oleh"), ("Есмань", "Esman"),
    ("Єнакієве", "Yenakiieve"), ("Гаєвич", "Haievych"), ("Короп'є", "Koropie"),
    ("Житомир", "Zhytomyr"), ("Жанна", "Zhanna"), ("Жежелів", "Zhezheliv"),
    ("Закарпаття", "Zakarpattia"), ("Казимирчук", "Kazymyrchuk"),
    ("Медвин", "Medvyn"), ("Михайленко", "Mykhailenko"),
    ("Іванків", "Ivankiv"), ("Іващенко", "Ivashchenko"),
    ("Їжакевич", "Yizhakevych"), ("Кадиївка", "Kadyivka"), ("Мар'їне", "Marine"),
    ("Йосипівка", "Yosypivka"), ("Стрий", "Stryi"), ("Олексій", "Oleksii"),
    ("Київ", "Kyiv"), ("Коваленко", "Kovalenko"),
    ("Лебедин", "Lebedyn"), ("Леонід", "Leonid"),
    ("Миколаїв", "Mykolaiv"), ("Маринич", "Marynych"),
    ("Ніжин", "Nizhyn"), ("Наталія", "Nataliia"),
    ("Одеса", "Odesa"), ("Онищенко", "Onyshchenko"),
    ("Полтава", "Poltava"), ("Петро", "Petro"),
    ("Решетилівка", "Reshetylivka"), ("Рибчинський", "Rybchynskyi"),
    ("Суми", "Sumy"), ("Соломія", "Solomiia"),
    ("Тернопіль", "Ternopil"), ("Троць", "Trots"),
    ("Ужгород", "Uzhhorod"), ("Уляна", "Uliana"),
    ("Фастів", "Fastiv"), ("Філіпчук", "Filipchuk"),
    ("Харків", "Kharkiv"), ("Христина", "Khrystyna"),
    ("Біла Церква", "Bila Tserkva"), ("Стеценко", "Stetsenko"),
    ("Чернівці", "Chernivtsi"), ("Шевченко", "Shevchenko"),
    ("Шостка", "Shostka"), ("Кишеньки", "Kyshenky"),
    ("Щербухи", "Shcherbukhy"), ("Гоща", "Hoshcha"), ("Гаращенко", "Harashchenko"),
    ("Юрій", "Yurii"), ("Корюківка", "Koriukivka"),
    ("Яготин", "Yahotyn"), ("Ярошенко", "Yaroshenko"), ("Костянтин", "Kostiantyn"),
    ("Знам'янка", "Znamianka"), ("Феодосія", "Feodosiia"),
    ("Русь", "Rus"), ("Львів", "Lviv"),
]


@pytest.mark.parametrize(("ukrainian", "latin"), OFFICIAL_EXAMPLES)
def test_official_table_examples(ukrainian: str, latin: str) -> None:
    assert romanize(ukrainian) == latin


def test_zh_and_zgh_are_kept_apart() -> None:
    # "зг" -> "zgh" so it never reads as "zh" (Згорани / Розгон)
    assert romanize("Згорани") == "Zghorany"
    assert romanize("Розгон") == "Rozghon"
    assert romanize("Жданів") == "Zhdaniv"


@pytest.mark.parametrize("apostrophe", ["'", "’", "ʼ", "`", "‘"])
def test_every_apostrophe_form_is_dropped(apostrophe: str) -> None:
    assert romanize(f"Знам{apostrophe}янка") == "Znamianka"


def test_initial_forms_apply_at_the_start_of_every_word() -> None:
    assert romanize("Єва Їжак Йосип Юлія Яна") == "Yeva Yizhak Yosyp Yuliia Yana"
    assert romanize("вул. Юності") == "vul. Yunosti"
    assert romanize("Нова-Ярова") == "Nova-Yarova"


def test_case_follows_the_original() -> None:
    assert romanize("ЩУКА") == "SHCHUKA"
    assert romanize("ЄВРОПА") == "YEVROPA"
    assert romanize("Щука") == "Shchuka"
    assert romanize("ТОВ «ЯСЕН»") == "TOV «YASEN»"


def test_latin_digits_and_punctuation_pass_through() -> None:
    assert romanize("Prozorro 2026, №15 — «Київ»") == "Prozorro 2026, №15 — «Kyiv»"
    assert romanize("") == ""


def test_soft_sign_is_dropped() -> None:
    assert romanize("Тетерів, Ковель, Львівська") == "Teteriv, Kovel, Lvivska"
