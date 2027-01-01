"""The bundled demo: what may go in, how it installs, and that the shipped folder obeys the policy."""

from __future__ import annotations

import datetime as dt
import gzip
import json
from pathlib import Path

import orjson
import pytest

from openua import demo
from openua.catalog import Catalog
from openua.config import PROJECT_ROOT
from openua.lake import Lake
from openua.policy import Policy, PolicyFile
from openua.translate import Store
from openua.views import ViewService

from .conftest import make_source

DEMO_DIR = PROJECT_ROOT / "demo"
MAX_DEMO_BYTES = 8 * 1024 * 1024

OPEN = make_source("open-src", license="CC BY 4.0", recipe={"kind": "http_json", "url": "https://x/", "key": ["id"]})
MASKED = make_source("masked-src", license="CC BY 4.0")
OFF = make_source("off-src", license="CC BY 4.0")
UNOFFICIAL = make_source("shop-src", license="site terms")


def policy() -> Policy:
    return Policy(PolicyFile.model_validate({"sources": {
        "masked-src": {"hide": ["phone"]},
        "off-src": {"off": "personal", "reason": {"uk": "Люди.", "en": "People."}},
    }}))


def catalog() -> Catalog:
    return Catalog([OPEN, MASKED, OFF, UNOFFICIAL], policy())


def write_demo(folder: Path, sources: dict[str, list[dict]], schemas: dict | None = None,
               translations: list[dict] | None = None, built_at: str = "2026-12-24T22:00:00Z") -> Path:
    """A demo folder in the shipped layout: snapshots, manifest, empty tables, translations."""
    for source_id, records in sources.items():
        target = folder / "snapshots" / source_id
        target.mkdir(parents=True)
        with gzip.open(target / "20261224T220000.jsonl.gz", "wb") as handle:
            handle.writelines(orjson.dumps(r) + b"\n" for r in records)
    manifest = {"data_as_of": "2026-12-25", "built_at": built_at,
                "sources": {sid: {"rows": len(rows), "pulled_at": "2026-12-24T22:00:00Z"} for sid, rows in sources.items()}}
    (folder / demo.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    (folder / demo.SCHEMAS).write_text(json.dumps(schemas or {}), encoding="utf-8")
    with gzip.open(folder / demo.TRANSLATIONS, "wt", encoding="utf-8") as handle:
        json.dump(translations or [], handle)
    return folder


# ---------------------------------------------------------------------- what may go in
@pytest.mark.parametrize(("source", "allowed"), [(OPEN, True), (MASKED, False), (OFF, False), (UNOFFICIAL, False)])
def test_only_shown_freely_licensed_sources_without_hidden_fields_are_eligible(source, allowed) -> None:
    assert demo.eligible(catalog(), source) is allowed


# ---------------------------------------------------------------------- install
def test_install_restores_records_state_empty_tables_and_translations(tmp_path: Path) -> None:
    folder = write_demo(
        tmp_path / "demo",
        {"open-src": [{"id": 1, "city": "Київ"}, {"id": 2, "city": "Львів"}]},
        schemas={"t_shop_src": [["price", "DOUBLE"], ["name", "VARCHAR"]]},
        translations=[{"source": "Київ", "english": "Kyiv", "kind": "name", "engine": "manual"}],
    )
    result = demo.install(folder, tmp_path / "data", catalog())

    assert result == {"sources": 1, "records": 2, "translations": 1, "data_as_of": "2026-12-25", "skipped": False}
    lake = Lake(tmp_path / "data" / "lake.duckdb", tmp_path / "data" / "snapshots", policy=policy())
    try:
        assert lake.query("SELECT id, city FROM t_open_src ORDER BY id")["rows"] == [[1, "Київ"], [2, "Львів"]]
        assert lake.query("SELECT count(*) FROM t_shop_src")["rows"] == [[0]]  # columns only, never rows
        state = lake.source_state("open-src")
        assert state["last_status"] == "ok"
        assert state["last_success_at"] == dt.datetime(2026, 12, 24, 22, 0).isoformat()  # the pull's real time
    finally:
        lake.close()
    store = Store(tmp_path / "data" / "translations.sqlite")
    try:
        assert store.lookup(["Київ"]) == {"Київ": ("Kyiv", "manual")}
    finally:
        store.close()


def test_a_second_install_of_the_same_build_is_skipped_and_a_new_build_replaces_it(tmp_path: Path) -> None:
    data = tmp_path / "data"
    demo.install(write_demo(tmp_path / "a", {"open-src": [{"id": 1}]}), data, catalog())
    again = demo.install(tmp_path / "a", data, catalog())
    assert again["skipped"] is True

    newer = write_demo(tmp_path / "b", {"open-src": [{"id": 1}, {"id": 2}, {"id": 3}]}, built_at="2026-12-26T00:00:00Z")
    assert demo.install(newer, data, catalog())["records"] == 3


def test_an_installed_sample_gets_the_answers_of_a_new_release(tmp_path: Path) -> None:
    folder, data = write_demo(tmp_path / "demo", {"open-src": [{"id": 1}]}), tmp_path / "data"
    demo.Answers({"old wording": None}).save(folder)
    demo.install(folder, data, catalog())
    demo.Answers({"new wording": None}).save(folder)
    assert demo.install(folder, data, catalog())["skipped"] is True
    assert demo.Answers.load(data).items == {"new wording": None}


def test_install_never_overwrites_a_lake_it_did_not_create(tmp_path: Path) -> None:
    data = tmp_path / "data"
    Lake(data / "lake.duckdb", data / "snapshots").close()
    with pytest.raises(demo.DemoError, match="not the demo's"):
        demo.install(write_demo(tmp_path / "demo", {"open-src": [{"id": 1}]}), data, catalog())
    assert (data / "lake.duckdb").exists()


def test_sources_the_policy_no_longer_allows_are_left_out(tmp_path: Path) -> None:
    folder = write_demo(tmp_path / "demo", {"open-src": [{"id": 1}], "off-src": [{"id": 1, "name": "A person"}]})
    result = demo.install(folder, tmp_path / "data", catalog())
    assert result["sources"] == 1
    assert not (tmp_path / "data" / "snapshots" / "off-src").exists()


def test_an_empty_table_with_a_suspicious_type_is_not_created(tmp_path: Path) -> None:
    folder = write_demo(tmp_path / "demo", {"open-src": [{"id": 1}]},
                        schemas={"t_shop_src": [["x", "INTEGER); DROP TABLE records; --"]], "bad name": [["x", "INTEGER"]]})
    demo.install(folder, tmp_path / "data", catalog())
    lake = Lake(tmp_path / "data" / "lake.duckdb", tmp_path / "data" / "snapshots")
    try:
        assert "t_shop_src" not in lake.tables()
        assert lake.count("open-src") == 1
    finally:
        lake.close()


def test_the_installed_demo_knows_when_it_was_taken_and_a_real_lake_does_not(tmp_path: Path) -> None:
    demo.install(write_demo(tmp_path / "demo", {"open-src": [{"id": 1}]}), tmp_path / "data", catalog())
    assert demo.taken_at(tmp_path / "data").startswith("2026-12-24T22:00")
    assert demo.taken_at(tmp_path) is None


def test_a_missing_demo_folder_says_where_to_look(tmp_path: Path) -> None:
    with pytest.raises(demo.DemoError, match="no demo dataset"):
        demo.install(tmp_path / "nowhere", tmp_path / "data", catalog())


# ---------------------------------------------------------------------- the shipped folder
@pytest.fixture(scope="module")
def shipped() -> demo.Manifest:
    return demo.Manifest.load(DEMO_DIR)


def test_the_shipped_demo_is_small_and_dated(shipped: demo.Manifest) -> None:
    size = sum(p.stat().st_size for p in DEMO_DIR.rglob("*") if p.is_file())
    assert size < MAX_DEMO_BYTES
    assert dt.date.fromisoformat(shipped.data_as_of)
    assert shipped.data_as_of in (DEMO_DIR / "README.md").read_text(encoding="utf-8")


def test_every_shipped_source_is_allowed_by_the_current_policy(shipped: demo.Manifest) -> None:
    real = Catalog.load(PROJECT_ROOT / "catalog")
    refused = [sid for sid in shipped.sources if (s := real.get(sid)) is None or not demo.eligible(real, s)]
    assert refused == [], "rebuild demo/ (scripts/build_demo.py): the policy no longer allows these"


def test_snapshots_and_manifest_list_the_same_sources(shipped: demo.Manifest) -> None:
    on_disk = {p.name for p in (DEMO_DIR / "snapshots").iterdir() if p.is_dir()}
    assert on_disk == set(shipped.sources)
    for source_id in on_disk:
        assert len(list((DEMO_DIR / "snapshots" / source_id).glob("*.jsonl.gz"))) == 1


def test_empty_tables_carry_column_names_only(shipped: demo.Manifest) -> None:
    schemas = json.loads((DEMO_DIR / demo.SCHEMAS).read_text(encoding="utf-8"))
    for table, columns in schemas.items():
        assert demo.TABLE_NAME.match(table)
        assert all(len(column) == 2 and not demo.UNSAFE_TYPE.search(column[1]) for column in columns)


# ---------------------------------------------------------------------- stricter than the policy
def test_minimise_blanks_contact_details_and_keeps_the_rest() -> None:
    record = {"name": "КНП Лікарня №1", "division_email": "info@clinic.test", "division_phone": "+380441234567",
              "contacts": [{"note": "пишіть на a.b@mail.test"}], "beds": 40}
    assert demo.minimise(record) == {"name": "КНП Лікарня №1", "division_email": None, "division_phone": None,
                                     "contacts": [{"note": None}], "beds": 40}
    assert record["division_email"] == "info@clinic.test"  # the input is not changed


def test_minimise_drops_a_row_that_names_a_sole_trader() -> None:
    assert demo.minimise({"business_name": "ФОП Петренко Іван Іванович", "risk": "Високий"}) is None
    assert demo.minimise({"who": {"form": "Фізична особа - підприємець"}}) is None
    assert demo.minimise({"who": "ФОП «Сидоренко»"}) is None
    assert demo.minimise({"business_name": "ФІЗИЧНА ОСОБА-ПІДПРИЄМЕЦЬ КОВАЛЬ ОЛЕНА"}) is None
    assert demo.minimise({"business_name": "ТОВ «Ромашка»"}) == {"business_name": "ТОВ «Ромашка»"}


def test_text_that_only_mentions_sole_traders_is_kept() -> None:
    grant = {"title": "Гранти для ФОП та малого бізнесу", "who": "ФОП можуть подати заявку до 1 березня"}
    assert demo.minimise(grant) == grant


def test_a_source_that_names_individuals_is_left_out_even_when_the_policy_shows_it() -> None:
    doctors = make_source("nszu-primary-care-doctors", license="CC BY 4.0")
    assert not demo.eligible(Catalog([doctors]), doctors)


def test_the_shipped_records_carry_no_e_mail_addresses_or_sole_traders(shipped: demo.Manifest) -> None:
    for path in (DEMO_DIR / "snapshots").glob("*/*.jsonl.gz"):
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            for line in handle:
                assert not demo.EMAIL.search(line), path.parent.name
                assert demo.minimise(json.loads(line)) is not None, path.parent.name


# ---------------------------------------------------------------------- the pages' answers
HUB = {
    "id": "topic", "title": {"uk": "Тема", "en": "Topic"}, "summary": {"uk": "Тема", "en": "Topic"}, "icon": "coin", "categories": ["finance"],
    "views": [{
        "id": "topic-page", "title": {"uk": "Сторінка", "en": "Page"}, "summary": {"uk": "Сторінка", "en": "Page"},
        "headline": {"sql": "SELECT count(*) AS n FROM t_open_src", "value": {"key": "n"}},
        "blocks": [{"type": "stats", "sql": "SELECT count(*) AS n FROM t_masked_src", "fields": [{"key": "n"}]}],
        "sources": ["open-src", "masked-src"],
    }],
}


def page(tmp_path: Path, answers: demo.Answers | None) -> dict:
    (tmp_path / "views").mkdir()
    (tmp_path / "views" / "topic.json").write_text(json.dumps(HUB), encoding="utf-8")
    known = catalog()
    folder = write_demo(tmp_path / "demo", {"open-src": [{"id": 1}, {"id": 2}]}, schemas={"t_masked_src": [["id", "BIGINT"]]})
    if answers is not None:
        answers.save(folder)
    demo.install(folder, tmp_path / "data", known)
    lake = Lake(tmp_path / "data" / "lake.duckdb", tmp_path / "data" / "snapshots", policy=known.policy)
    try:
        return ViewService(tmp_path / "views", lake, lambda: known, answers=demo.Answers.load(tmp_path / "data")).view("topic-page")
    finally:
        lake.close()


def test_a_demo_page_shows_the_full_total_not_a_count_of_the_sample(tmp_path: Path) -> None:
    view = HUB["views"][0]
    dating = {"as_of": {"value": "2026-12-24", "precision": "day"}, "stale": False, "source": None, "checked": "2026-12-24T22:00:00"}
    data = page(tmp_path, demo.Answers({
        demo.answer_key(view["headline"]["sql"]): {"rows": [{"n": 51234}], "dating": dating},
        demo.answer_key(view["blocks"][0]["sql"]): None,
    }))
    assert data["headline"]["value"] == 51234
    assert data["headline"]["as_of"] == dating["as_of"]
    assert data["blocks"][0]["unavailable"] is True, "a register that is not in the demo is never counted as 0"
    assert data["blocks"][0]["rows"] == []


def test_without_shipped_answers_a_page_reads_the_lake(tmp_path: Path) -> None:
    assert page(tmp_path, None)["headline"]["value"] == 2


def test_an_answer_is_found_whatever_the_spacing_of_its_query() -> None:
    assert demo.answer_key("SELECT 1\n  FROM t_a") == demo.answer_key("SELECT 1 FROM t_a")


def test_the_shipped_answers_carry_no_contacts_or_sole_traders(shipped: demo.Manifest) -> None:
    answers = demo.Answers.load(DEMO_DIR)
    assert answers is not None
    kept = [row for answer in answers.items.values() if answer for row in answer["rows"]]
    assert len(kept) > 500
    assert [row for row in kept if demo.minimise(row) != row] == []
