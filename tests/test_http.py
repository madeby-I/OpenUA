"""Text decoding of fetched files: one bad byte must not garble a whole UTF-8 file."""

from openua.http import HttpResponse


def response(content: bytes) -> HttpResponse:
    return HttpResponse(status=200, url="https://example.test/file.csv", content=content)


def test_clean_utf8_with_bom() -> None:
    assert response("﻿Іванів".encode()).text() == "Іванів"


def test_mostly_utf8_with_one_broken_character_stays_utf8() -> None:
    # data.gov.ua's bankruptcy CSV: 32 MB of UTF-8 with one truncated character. Strict UTF-8
    # failed, cp1251 failed on byte 0x98 ("И" = D0 98), and Latin-1 garbled every row.
    rows = "Оголошення про визнання боржника банкрутом\tТзОВ «Ивано-Франківськ»\n" * 200
    content = rows.encode() + "аукціону з продажу м".encode()[:-1]
    text = response(content).text()
    assert text.startswith("Оголошення про визнання")
    assert "Ивано-Франківськ" in text
    assert text.count("�") == 1


def test_real_cp1251_file_still_decodes_as_cp1251() -> None:
    assert response("Київ, вулиця Хрещатик".encode("cp1251")).text() == "Київ, вулиця Хрещатик"


def test_utf8_with_many_bad_bytes_is_not_forced() -> None:
    # Mostly undecodable as UTF-8 (cp1251 text with one UTF-8 word): cp1251 wins.
    content = "Харків ".encode("cp1251") * 50 + "Київ".encode()
    assert response(content).text().startswith("Харків")


def test_explicit_encoding_wins() -> None:
    assert response("Львів".encode("cp1251")).text(encoding="cp1251") == "Львів"


def test_csv_with_one_broken_character_parses_as_utf8() -> None:
    # The recipe path (parse_csv) must use the same decoder as HttpResponse.text.
    from openua.recipes.tabular import parse_csv

    rows = "number\tfirm_name\ttype\n" + "".join(f"{i}\tТзОВ «Ивано-Франківськ»\tвизнання боржника банкрутом\n" for i in range(300))
    content = rows.encode() + "301\tаукціон\tпродаж м".encode()[:-1] + b"\n"
    parsed = parse_csv(content, delimiter="\t")
    assert parsed[0]["firm_name"] == "ТзОВ «Ивано-Франківськ»"
    assert parsed[0]["type"] == "визнання боржника банкрутом"
