"""The data policy: one file, enforced on every surface (API, SQL, search, MCP, copilot, views, export)."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import duckdb
import orjson
import pytest
from fastapi.testclient import TestClient

from openua.api import create_app
from openua.catalog import Catalog
from openua.config import Settings
from openua.copilot import Copilot
from openua.display import render_preview
from openua.lake import Lake, QueryRejected
from openua.mcp_server import LocalBackend, build_server
from openua.policy import Policy, PolicyError, PolicyFile
from openua.presentation import Display
from openua.views import ViewService

from .conftest import TEST_SOURCES, make_source

SECRET = "Іваненко Петро Степанович"
PHONE = "+380671234567"

POLICY_SOURCES: list[dict[str, Any]] = [
    {"id": "wanted-people", "name": "Wanted people", "category": "security", "website": "https://example.test/",
     "business_value": "test", "license": "Public information",
     "recipe": {"kind": "http_json", "url": "https://example.test/wanted.json", "key": ["id"]}},
    {"id": "tenders", "name": "Tenders", "category": "procurement", "website": "https://example.test/",
     "business_value": "test", "license": "CC BY 4.0",
     "recipe": {"kind": "http_json", "url": "https://example.test/tenders.json", "key": ["id"]}},
    {"id": "bankrupts", "name": "Bankruptcies", "category": "business", "website": "https://example.test/",
     "business_value": "test", "license": "Site terms",
     "recipe": {"kind": "http_json", "url": "https://shop.example/bankrupts.json", "key": ["id"]}},
]

POLICY = {
    "licence_rules": [{"pattern": "CC BY", "licence": "open"}, {"pattern": "public information", "licence": "public"}],
    "hosts": {"shop.example": "unofficial"},
    "sources": {
        "wanted-people": {"off": "personal", "reason": {"uk": "Розшукувані люди.", "en": "Wanted people."}},
        "tenders": {"hide": ["buyer.contact", "bids[].contact", {"path": "bids[].code", "if": "\\d{10}"}]},
        "bankrupts": {"people": {"when": {"code": "\\d{10}"}, "keep": ["date"]}},
    },
}

WANTED = [{"id": 1, "name": SECRET, "born": "1980-01-01"}]
TENDERS = [
    {"id": "t1", "title": "Ремонт даху", "amount": 1000,
     "buyer": {"name": "Школа №1", "contact": {"name": SECRET, "phone": PHONE}},
     "bids": [{"name": "ТОВ Ромашка", "code": "12345678", "contact": {"name": SECRET}},
              {"name": "ФОП Петренко", "code": "1234567890", "contact": {"name": "Петренко"}}]},
]
BANKRUPTS = [
    {"id": "b1", "name": "ТОВ Ромашка", "code": "12345678", "date": "2026-01-02"},
    {"id": "b2", "name": SECRET, "code": "2345678901", "date": "2026-02-03"},
]


@pytest.fixture
def policy_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "pcatalog"
    folder.mkdir()
    (folder / "00-test.json").write_text(json.dumps({"sources": [*TEST_SOURCES, *POLICY_SOURCES]}), encoding="utf-8")
    (folder / "policy.json").write_text(json.dumps(POLICY), encoding="utf-8")
    return folder


@pytest.fixture
def policy_settings(settings: Settings, policy_dir: Path) -> Settings:
    from dataclasses import replace

    return replace(settings, catalog_dir=policy_dir)


def seed(lake: Lake, catalog: Catalog) -> None:
    """Rows stored before the policy existed: the policy must hide them at read time."""
    lake.ingest(catalog.require("wanted-people"), WANTED)
    lake.ingest(catalog.require("tenders"), TENDERS)
    lake.ingest(catalog.require("bankrupts"), BANKRUPTS)


@pytest.fixture
def client(policy_settings: Settings):
    app = create_app(policy_settings)
    with TestClient(app) as test_client:
        service = app.state.service
        seed(service.lake, service.catalog)
        yield test_client


def leaks(payload: Any) -> bool:
    text = json.dumps(payload, ensure_ascii=False)
    return SECRET in text or PHONE in text or "1980-01-01" in text or "2345678901" in text or "1234567890" in text


# ---------------------------------------------------------------------- the file
def test_policy_file_is_validated(tmp_path: Path) -> None:
    (tmp_path / "policy.json").write_text(json.dumps({"sources": {"x": {"off": "personal"}}}), encoding="utf-8")
    with pytest.raises(PolicyError, match="reason"):
        Policy.load(tmp_path)
    (tmp_path / "policy.json").write_text(json.dumps({"sources": {"x": {"hide": ["a..b"]}}}), encoding="utf-8")
    with pytest.raises(PolicyError, match="path"):
        Policy.load(tmp_path)
    (tmp_path / "policy.json").write_text(json.dumps({"sources": {"x": {"hide": [{"path": "a", "if": "(?=x)"}]}}}), encoding="utf-8")
    with pytest.raises(PolicyError, match="DuckDB"):
        Policy.load(tmp_path)


def test_catalog_skips_policy_file_and_carries_it(policy_dir: Path) -> None:
    catalog = Catalog.load(policy_dir)
    assert len(catalog) == len(TEST_SOURCES) + len(POLICY_SOURCES)
    assert catalog.policy.off_ids == {"wanted-people"}
    assert catalog.fetchability(catalog.require("wanted-people")) == (False, "off by the data policy (personal)")


def test_private_install_switch_turns_personal_data_back_on(policy_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENUA_INCLUDE_PERSONAL_DATA", "1")
    policy = Policy.load(policy_dir)
    assert not policy.is_off("wanted-people")
    assert policy.mask("tenders", TENDERS[0]) == TENDERS[0]


def test_licence_class_and_redistribution(policy_dir: Path) -> None:
    catalog = Catalog.load(policy_dir)
    verdicts = {s.id: catalog.verdict(s) for s in catalog}
    assert verdicts["tenders"].licence == "open" and verdicts["tenders"].redistribution == "full"
    assert verdicts["wanted-people"].licence == "public"
    assert verdicts["bankrupts"].licence == "unofficial" and verdicts["bankrupts"].redistribution == "figures-only"
    assert Policy(PolicyFile()).licence("x", "", "nowhere.test") == "unofficial"  # unknown terms: cautious


# ---------------------------------------------------------------------- masking
def test_hidden_fields_are_blanked_in_a_copy(policy_dir: Path) -> None:
    policy = Policy.load(policy_dir, include_personal=False)
    masked = policy.mask("tenders", TENDERS[0])
    assert masked["buyer"] == {"name": "Школа №1", "contact": None}
    assert [b["contact"] for b in masked["bids"]] == [None, None]
    assert [b["code"] for b in masked["bids"]] == ["12345678", None]  # a company code stays, a person's goes
    assert TENDERS[0]["buyer"]["contact"]["name"] == SECRET  # the original is untouched


def test_people_rows_keep_only_safe_fields(policy_dir: Path) -> None:
    policy = Policy.load(policy_dir, include_personal=False)
    assert policy.mask("bankrupts", BANKRUPTS[0]) == BANKRUPTS[0]
    assert policy.mask("bankrupts", BANKRUPTS[1]) == {"date": "2026-02-03"}


# ---------------------------------------------------------------------- SQL
@pytest.fixture
def policy_lake(tmp_path: Path, policy_dir: Path) -> Lake:
    catalog = Catalog.load(policy_dir)
    lake = Lake(tmp_path / "p.duckdb", tmp_path / "snaps", policy=catalog.policy)
    seed(lake, catalog)
    yield lake
    lake.close()


def rows(lake: Lake, sql: str) -> list[list[Any]]:
    return lake.query(sql)["rows"]


def test_sql_sees_no_rows_of_an_off_source(policy_lake: Lake) -> None:
    assert rows(policy_lake, "SELECT count(*) FROM t_wanted_people") == [[0]]
    assert rows(policy_lake, "SELECT count(*) FROM records WHERE source_id = 'wanted-people'") == [[0]]
    assert rows(policy_lake, "SELECT count(*) FROM main.t_wanted_people") == [[0]]
    assert not leaks(policy_lake.query("SELECT * FROM records"))


def test_sql_typed_tables_are_masked_with_types_kept(policy_lake: Lake) -> None:
    result = policy_lake.query("SELECT buyer.name, buyer.contact, bids FROM t_tenders")
    assert result["rows"][0][0] == "Школа №1" and result["rows"][0][1] is None
    assert not leaks(result)
    people = policy_lake.query("SELECT name, code, date FROM t_bankrupts ORDER BY date")
    assert people["rows"] == [["ТОВ Ромашка", "12345678", "2026-01-02"], [None, None, "2026-02-03"]]
    # a page can still count people without naming them
    assert rows(policy_lake, "SELECT count(*) FILTER (WHERE name IS NULL) FROM t_bankrupts") == [[1]]


def test_ordinary_sql_still_works_through_the_guard(policy_lake: Lake) -> None:
    assert rows(policy_lake, "SELECT count(*) FROM t_tenders USING SAMPLE 10 ROWS") == [[1]]
    assert rows(policy_lake, "WITH x AS (SELECT * FROM range(3)) SELECT count(*) FROM x") == [[3]]
    assert rows(policy_lake, "SELECT count(*) FROM information_schema.tables WHERE table_name = 'records'")[0][0] >= 1
    assert policy_lake.query("DESCRIBE t_tenders")["row_count"] > 0
    assert policy_lake.query("EXPLAIN SELECT * FROM t_tenders")["row_count"] > 0


def test_sql_records_json_is_masked(policy_lake: Lake) -> None:
    result = policy_lake.query("SELECT data FROM records WHERE source_id IN ('tenders', 'bankrupts')")
    assert result["row_count"] == 3 and not leaks(result)


@pytest.mark.parametrize("sql", [
    "SELECT * FROM p.main.records",
    "SELECT * FROM p.records",
    "SELECT * FROM p.main.t_wanted_people",
    "SELECT * FROM query('SELECT * FROM p.main.records')",
    "SELECT * FROM query_table('records')",
    "SELECT json_execute_serialized_sql(json_serialize_sql('SELECT 1'))",
    "SELECT * FROM read_ndjson_objects('snaps/wanted-people/*.jsonl.gz')",
    "SELECT * FROM 'snaps/wanted-people/x.jsonl.gz'",
    'SELECT * FROM "snaps/wanted-people/x.jsonl.gz"',
    "SELECT * FROM glob('*')",
    "SELECT getenv('HOME')",
    "WITH x AS (SELECT * FROM p.main.records) SELECT * FROM x",
    "SELECT (SELECT max(data) FROM p.main.records)",
    "EXPLAIN SELECT * FROM p.main.records",
    "PIVOT records ON source_id USING count(*)",
])
def test_sql_cannot_step_around_the_policy(policy_lake: Lake, sql: str) -> None:
    with pytest.raises(QueryRejected, match="data policy"):
        policy_lake.query(sql)


def test_masking_view_follows_a_new_pull(policy_lake: Lake, policy_dir: Path) -> None:
    catalog = Catalog.load(policy_dir)
    assert not leaks(policy_lake.query("SELECT * FROM t_tenders"))
    renamed = [{**TENDERS[0], "id": "t2", "extra": 1}]
    policy_lake.ingest(catalog.require("tenders"), renamed)  # typed table rebuilt with a new column
    result = policy_lake.query("SELECT * FROM t_tenders")
    assert "extra" in result["columns"] and not leaks(result)


def test_lake_records_and_search(policy_lake: Lake) -> None:
    assert policy_lake.records("wanted-people") == []
    tender = policy_lake.records("tenders")[0]["data"]
    assert tender["bids"][0]["name"] == "ТОВ Ромашка" and not leaks(tender)  # lists kept, contacts blanked
    assert policy_lake.records("tenders", q="Іваненко") == []  # a hidden value never selects a record
    found = policy_lake.search("Іваненко")
    assert found["per_source"] == [] and found["hits"] == []
    assert policy_lake.search("Ромашка")["hits"] and not leaks(policy_lake.search("Ромашка"))


# ---------------------------------------------------------------------- every surface
def test_api_surfaces(client: TestClient) -> None:
    listing = {r["id"]: r for r in client.get("/api/sources").json()}
    off = listing["wanted-people"]
    assert off["policy"]["shown"] is False and off["policy"]["reason"]["en"] == "Wanted people."
    assert off["fetchable"] is False
    assert listing["tenders"]["policy"]["personal_fields_hidden"] is True

    detail = client.get("/api/sources/wanted-people").json()
    assert detail["sample"] == [] and not leaks(detail)
    assert not leaks(client.get("/api/sources/tenders").json())
    assert not leaks(client.get("/api/sources/bankrupts").json())

    records = client.get("/api/sources/wanted-people/records").json()
    assert records["records"] == [] and records["policy"]["off"] == "personal"
    for sid in ("tenders", "bankrupts"):
        assert not leaks(client.get(f"/api/sources/{sid}/records").json())

    preview = client.get("/api/sources/wanted-people/preview").json()
    assert preview["items"] == [] and preview["off"] == "personal"
    assert not leaks(client.get("/api/sources/bankrupts/preview").json())

    assert not leaks(client.get("/api/search", params={"q": "Іваненко"}).json())
    assert not leaks(client.post("/api/query", json={"sql": "SELECT * FROM records"}).json())
    assert client.post("/api/query", json={"sql": "SELECT * FROM lake.main.records"}).status_code == 400

    exported = {s["id"]: s for s in client.get("/api/catalog.json").json()}
    assert exported["wanted-people"]["policy"]["shown"] is False  # listed, with its reason
    assert client.get("/api/stats").json()["off_by_policy"] == 1


def test_off_source_is_never_pulled_even_when_forced(client: TestClient) -> None:
    result = client.post("/api/sources/wanted-people/fetch").json()
    assert result["status"] == "off"


def test_mcp_tools(client: TestClient) -> None:
    backend = LocalBackend(client.app.state.service, client.app.state.views)
    server = build_server(backend)

    def call(tool: str, **args: Any) -> Any:
        return asyncio.run(server.call_tool(tool, args))

    for tool, args in [
        ("describe_source", {"source_id": "wanted-people"}),
        ("get_records", {"source_id": "tenders"}),
        ("search_records", {"q": "Іваненко"}),
        ("query_sql", {"sql": "SELECT * FROM t_bankrupts"}),
        ("list_sources", {}),
    ]:
        assert not leaks(str(call(tool, **args))), tool
    brief = asyncio.run(backend.list_sources("", ""))
    wanted = next(s for s in brief["sources"] if s["id"] == "wanted-people")
    assert wanted["typed_table"] is None and wanted["off"] == "Wanted people."


def test_copilot_tools(client: TestClient) -> None:
    copilot = Copilot(client.app.state.service, "claude-opus-5", False)
    for tool, args in [
        ("describe_source", {"source_id": "wanted-people"}),
        ("get_records", {"source_id": "wanted-people"}),
        ("get_records", {"source_id": "tenders"}),
        ("search_records", {"q": "Іваненко"}),
        ("query_sql", {"sql": "SELECT * FROM records"}),
        ("list_sources", {}),
    ]:
        content, _ = asyncio.run(copilot.run_tool(tool, args))
        assert SECRET not in content and PHONE not in content, tool
    content, is_error = asyncio.run(copilot.run_tool("query_sql", {"sql": "SELECT * FROM lake.main.records"}))
    assert is_error and "data policy" in content
    listed, _ = asyncio.run(copilot.run_tool("list_sources", {"q": "wanted people"}))
    assert "Wanted people." in listed and '"off"' in listed  # listed with the reason, so it can say why


def test_views_show_counts_not_names(tmp_path: Path, policy_lake: Lake, policy_dir: Path) -> None:
    folder = tmp_path / "views"
    folder.mkdir()
    hub = {
        "id": "biz", "title": {"uk": "Б", "en": "B"}, "summary": {"uk": "Б", "en": "B"}, "icon": "briefcase",
        "views": [{
            "id": "bankruptcy", "title": {"uk": "Б", "en": "B"}, "summary": {"uk": "Б", "en": "B"},
            "sources": ["bankrupts", "wanted-people"],
            "blocks": [
                {"type": "table", "sql": "SELECT name, date FROM t_bankrupts ORDER BY date",
                 "fields": [{"key": "name"}, {"key": "date"}]},
                {"type": "table", "sql": "SELECT name FROM t_wanted_people", "fields": [{"key": "name"}]},
            ],
        }],
    }
    (folder / "10-biz.json").write_text(json.dumps(hub), encoding="utf-8")
    views = ViewService(folder, policy_lake, lambda: Catalog.load(policy_dir))
    page = views.view("bankruptcy")
    assert not leaks(page)
    assert len(page["blocks"]) == 1  # the block that read only the switched-off source is gone
    assert [r["name"] for r in page["blocks"][0]["rows"]] == ["ТОВ Ромашка", None]  # a person: a row, no name
    assert [s["id"] for s in page["sources"]] == ["bankrupts"]


def test_page_of_only_switched_off_sources_is_hidden(tmp_path: Path, policy_lake: Lake, policy_dir: Path) -> None:
    folder = tmp_path / "views"
    folder.mkdir()
    view = {"id": "wanted", "title": {"uk": "Р", "en": "W"}, "summary": {"uk": "Р", "en": "W"}, "sources": ["wanted-people"],
            "blocks": [{"type": "table", "sql": "SELECT name FROM t_wanted_people", "fields": [{"key": "name"}]}]}
    hub = {"id": "sec", "title": {"uk": "Б", "en": "S"}, "summary": {"uk": "Б", "en": "S"}, "icon": "shield", "views": [view]}
    (folder / "10-sec.json").write_text(json.dumps(hub), encoding="utf-8")
    views = ViewService(folder, policy_lake, lambda: Catalog.load(policy_dir))
    assert views.hub("sec")["tiles"] == []
    with pytest.raises(KeyError):
        views.view("wanted")


def test_view_sql_grows_linearly_with_rules(tmp_path: Path) -> None:
    """Each rule once wrapped the previous expression: 60 rules on one column made billions of characters."""
    from openua.policy_sql import masked_select

    lake = Lake(tmp_path / "g.duckdb", tmp_path / "gs")
    try:
        lake.ingest(make_source("deep"), [{"id": 1, "a": {"b": [{"c": {"d": "x", "e": "y"}}]}}])
        cur = lake._con.cursor()
        columns = {n: t for n, t, *_ in cur.execute("SELECT * FROM t_deep LIMIT 0").description}

        def size(rule_count: int) -> int:
            hide = [{"path": "a.b[].c.d", "if": f"x{i}"} for i in range(rule_count)] + ["a.b[].c.e"]
            rules = Policy(PolicyFile.model_validate({"sources": {"deep": {"hide": hide}}})).rules("deep")
            return len(masked_select("t", columns, rules))

        assert size(60) < 10 * size(6)
        assert lake.records("deep")  # still readable
    finally:
        lake.close()


def test_public_copy_carries_no_bulk_records_of_unofficial_or_off_sources(client: TestClient) -> None:
    """export.py and push.py both build their per-source files with online.source_row."""
    from openua.online import LocalReader, source_row

    reader = LocalReader(client.app.state.service, client.app.state.views)
    unofficial = source_row(reader, "bankrupts")  # unofficial terms: small preview only
    assert json.loads(unofficial.records)["records"] == [] and json.loads(unofficial.records)["withheld"]
    assert json.loads(unofficial.body)["sample"] == []
    off = source_row(reader, "wanted-people")
    assert json.loads(off.records)["withheld"]["en"] == "Wanted people." and not leaks(off.texts())
    shown = source_row(reader, "tenders")  # open licence: records go, masked
    assert json.loads(shown.records)["records"] and not leaks(shown.texts())


def test_raw_json_of_masked_sources_fails_closed_until_rebuilt(policy_lake: Lake, policy_dir: Path) -> None:
    """SQL reads masked JSON from records_public, and only while it matches the source's current rules."""
    count = "SELECT count(*) FROM records WHERE source_id = 'tenders'"
    assert rows(policy_lake, count) == [[1]]
    stricter = {**POLICY, "sources": {**POLICY["sources"], "tenders": {"hide": ["buyer", "bids"]}}}
    policy_lake.set_policy(Policy(PolicyFile.model_validate(stricter)))
    assert rows(policy_lake, count) == [[0]]  # rules changed: the old copy is not served
    assert policy_lake.refresh_public()["rebuilt"] == ["tenders"]
    data = json.loads(rows(policy_lake, "SELECT data FROM records WHERE source_id = 'tenders'")[0][0])
    assert "buyer" not in data or data["buyer"] is None
    assert policy_lake.refresh_public()["rebuilt"] == []  # nothing left to do


def test_the_masked_copy_stores_each_record_exactly_and_without_contacts(tmp_path: Path) -> None:
    """Compared with the rules applied in Python, for keys and values that JSON writes in a special way."""
    policy = Policy(PolicyFile.model_validate({"sources": {"deep": {"hide": ["buyer.contact", "bids[].contact"]}}}))
    contact = {"name": SECRET, "phone": PHONE}
    odd: list[dict[str, Any]] = [
        {"id": "plain", "buyer": {"name": "Школа №1", "contact": contact}, "bids": [{"n": 1, "contact": contact}]},
        {"id": 'a "quoted"\\key\n\t', "text": 'line\nтаб\t"лапки" \\ \u0000 😀', "buyer": {"contact": contact}},
        {"id": "null", "buyer": None, "bids": [], "empty": {}, "nothing": None, "yes": True},
        {"id": "5", "big": 9876543210987654321, "small": 1e-7, "price": 1.10, "k": "not the key", "d": {"d": 1}},
    ]
    lake = Lake(tmp_path / "m.duckdb", tmp_path / "ms", policy=policy)
    try:
        lake.ingest(make_source("deep"), odd)
        raw = dict(lake._con.execute("SELECT record_key, data FROM records WHERE source_id = 'deep'").fetchall())
        kept = dict(lake._con.execute("SELECT record_key, data FROM records_public WHERE source_id = 'deep'").fetchall())
    finally:
        lake.close()
    assert len(raw) == len(odd) and any(leaks(text) for text in raw.values())
    assert kept == {key: orjson.dumps(policy.mask("deep", orjson.loads(data))).decode() for key, data in raw.items()}
    assert not leaks([orjson.loads(text) for text in kept.values()])


@pytest.fixture
def damaged(policy_lake: Lake, policy_dir: Path) -> Lake:
    """Two tenders, one of them with zero bytes in the middle of its stored text, as found in a real lake."""
    source = Catalog.load(policy_dir).require("tenders")
    policy_lake.ingest(source, [*TENDERS, {**TENDERS[0], "id": "t2", "title": "Ремонт школи"}])
    # DuckDB does not let such a text into a JSON column, so the column is plain text here.
    policy_lake._con.execute("ALTER TABLE records ALTER data TYPE VARCHAR")
    policy_lake._con.execute(
        "UPDATE records SET data = replace(data, 'Ремонт даху', 'Рем' || repeat(chr(0), 16384)) "
        "WHERE source_id = 'tenders' AND record_key = 't1'")
    [(text,)] = policy_lake._con.execute("SELECT data::VARCHAR FROM records WHERE record_key = 't1'").fetchall()
    assert text.count("\0") == 16384
    return policy_lake


def test_a_damaged_record_is_left_out_and_the_rest_goes_on(damaged: Lake, policy_dir: Path, caplog: pytest.LogCaptureFixture) -> None:
    sources = {name: {**rules, "hide": [*rules.get("hide", []), "note"]} if name != "wanted-people" else rules
               for name, rules in POLICY["sources"].items()}
    damaged.set_policy(Policy(PolicyFile.model_validate({**POLICY, "sources": sources})))
    with caplog.at_level(logging.WARNING, logger="openua.public_records"):
        done = damaged.refresh_public()  # as at the start after the rules changed
    assert (done["rebuilt"], done["failed"], done["rows"]) == (["bankrupts", "tenders"], [], 3)
    assert "tenders: the stored record t1 is damaged" in caplog.text and not leaks(caplog.text)
    assert rows(damaged, "SELECT record_key FROM records WHERE source_id = 'tenders'") == [["t2"]]
    assert [r["key"] for r in damaged.records("tenders")] == ["t2"]
    assert [r["key"] for r in damaged.records("tenders", q="Ромашка")] == ["t2"]
    assert [h["key"] for h in damaged.search("Школа")["hits"]] == ["t2"]
    assert not leaks(damaged.records("tenders"))

    source = Catalog.load(policy_dir).require("tenders")  # a pull without the damaged record is stored as always
    assert damaged.ingest(source, [{**TENDERS[0], "id": "t3"}]).new == 1
    assert sorted(r["key"] for r in damaged.records("tenders")) == ["t2", "t3"]
    damaged.ingest(source, TENDERS)  # the publisher sends it again: it is back, masked
    assert sorted(r["key"] for r in damaged.records("tenders")) == ["t1", "t2", "t3"]
    assert sorted(rows(damaged, "SELECT record_key FROM records WHERE source_id = 'tenders'")) == [["t1"], ["t2"], ["t3"]]
    assert not leaks(damaged.records("tenders"))


def test_a_source_whose_masked_copy_fails_stays_hidden_and_the_others_are_built(
    policy_lake: Lake, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from openua import public_records

    stricter = {"tenders": {"hide": ["buyer", "bids"]}, "bankrupts": {"hide": ["name", "code"]}}
    policy_lake.set_policy(Policy(PolicyFile.model_validate({**POLICY, "sources": {**POLICY["sources"], **stricter}})))
    real = public_records.rebuild

    def rebuild(con: Any, policy: Policy, source_id: str, *rest: Any) -> int:
        if source_id == "bankrupts":
            raise duckdb.OutOfMemoryException("out of memory")
        return real(con, policy, source_id, *rest)

    monkeypatch.setattr(public_records, "rebuild", rebuild)
    with caplog.at_level(logging.ERROR, logger="openua.lake"):
        done = policy_lake.refresh_public()
    assert (done["rebuilt"], done["failed"]) == (["tenders"], ["bankrupts"]) and "masked copy of bankrupts failed" in caplog.text
    assert rows(policy_lake, "SELECT source_id FROM records WHERE source_id IN ('tenders', 'bankrupts')") == [["tenders"]]
    monkeypatch.setattr(public_records, "rebuild", real)
    assert policy_lake.refresh_public()["rebuilt"] == ["bankrupts"]


# ---------------------------------------------------------------------- source card previews
def test_preview_skips_rows_whose_title_the_policy_blanked(policy_lake: Lake, policy_dir: Path) -> None:
    source = Catalog.load(policy_dir).require("bankrupts")
    spec = Display.model_validate({"title": {"key": "name"}, "date": {"key": "date", "format": "date"}})
    assert [item["title"] for item in render_preview(policy_lake, source, spec)["items"]] == ["ТОВ Ромашка"]
    assert all(item["title"] for item in render_preview(policy_lake, source)["items"])  # the automatic card too


def test_masked_table_rows_are_told_apart_without_rowid(policy_lake: Lake, policy_dir: Path) -> None:
    """A masked typed table is a view without rowid; a display picks one row per group by a whole-row hash."""
    source = Catalog.load(policy_dir).require("bankrupts")
    spec = Display.model_validate({
        "title": {"key": "name"},
        "where": "hash(t_bankrupts) IN (SELECT min(hash(p)) FROM t_bankrupts p GROUP BY code)",
    })
    assert [item["title"] for item in render_preview(policy_lake, source, spec)["items"]] == ["ТОВ Ромашка"]


def test_preview_looks_further_when_most_names_are_blanked(policy_lake: Lake, policy_dir: Path) -> None:
    """The newest rows may all be people; the preview then filters the whole table for the companies behind them."""
    source = Catalog.load(policy_dir).require("bankrupts")
    people = [{"id": f"p{n}", "name": SECRET, "code": "2345678901", "date": f"2026-03-{n % 28 + 1:02d}"} for n in range(2100)]
    spec = Display.model_validate({"title": {"key": "name"}, "date": {"key": "date", "format": "date"}})
    policy_lake.ingest(source, [*BANKRUPTS, *people])
    preview = render_preview(policy_lake, source, spec)
    assert [item["title"] for item in preview["items"]] == ["ТОВ Ромашка"] and not leaks(preview)


# ---------------------------------------------------------------------- a publisher renames a column
def test_rules_follow_a_column_whose_letter_case_changed(tmp_path: Path, policy_dir: Path) -> None:
    catalog = Catalog.load(policy_dir)
    source = catalog.require("bankrupts")
    renamed = [{key.capitalize(): value for key, value in row.items()} for row in BANKRUPTS]
    masked = [catalog.policy.mask("bankrupts", row) for row in renamed]
    assert masked[0] == renamed[0]  # the company stays
    assert not leaks(masked)
    lake = Lake(tmp_path / "case.duckdb", tmp_path / "case-snaps", policy=catalog.policy)
    try:
        lake.ingest(source, renamed)
        assert rows(lake, "SELECT name, code FROM t_bankrupts ORDER BY date") == [["ТОВ Ромашка", "12345678"], [None, None]]
        assert not leaks(lake.query("SELECT * FROM records"))
    finally:
        lake.close()


def test_the_portal_list_says_why_an_off_source_is_off_in_both_languages(client: TestClient) -> None:
    slim = client.get("/api/sources", params={"fields": "brief"}).json()
    at = {name: i for i, name in enumerate(slim["fields"])}
    rows = {row[at["id"]]: row for row in slim["rows"]}
    assert slim["fields"][-1] == "updated"  # the online copy drops the last column as the check time
    assert slim["reasons"][rows["wanted-people"][at["off"]]] == {"uk": "Розшукувані люди.", "en": "Wanted people."}
    assert rows["tenders"][at["off"]] is None


def test_sources_md_lists_a_switched_off_source_as_off_with_its_reason() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("gen_sources_md", Path(__file__).parents[1] / "scripts" / "gen_sources_md.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    catalog = Catalog.load(Path(__file__).parents[1] / "catalog")
    off_id = sorted(catalog.policy.off_ids)[0]
    line = next(line for line in gen.sources_lines(catalog) if line.startswith(f"| `{off_id}` |"))
    reason = catalog.policy.spec(off_id).reason.en
    assert "| off |" in line and reason.replace("|", "/") in line and "| live |" not in line
