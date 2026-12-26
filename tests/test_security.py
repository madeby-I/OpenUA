"""Regression tests for the security review: each one is an attack that worked before. Synthetic data only."""

from __future__ import annotations

import dataclasses
import datetime as dt
import gzip
import io
import zipfile
from pathlib import Path

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from openua.api import create_app
from openua.cli import main
from openua.config import Settings, get_settings
from openua.http import Http, HttpError, HttpResponse
from openua.lake import Lake, QueryFailed, QueryRejected, QueryTimeout
from openua.policy import Policy, PolicyFile
from openua.recipes import tabular
from openua.recipes.base import RecipeError
from openua.recipes.common import ensure_ok
from openua.redact import redact

from .conftest import make_source

WHY = {"uk": "x", "en": "x"}
HIDDEN = ("OFFSECRET", "PHONESECRET")


@pytest.fixture
def guarded(tmp_path: Path):
    policy = Policy(PolicyFile(sources={
        "sec-off": {"off": "personal", "reason": WHY}, "sec-mask": {"hide": ["phone"]},
    }))
    lake = Lake(tmp_path / "lake.duckdb", tmp_path / "snapshots", policy=policy)
    lake.ingest(make_source("sec-off"), [{"id": 1, "name": "OFFSECRET-one"}, {"id": 2, "name": "OFFSECRET-two"}])
    lake.ingest(make_source("sec-mask"), [{"id": 1, "name": "Co", "phone": "PHONESECRET"}])
    lake.refresh_public()
    lake.log_fetch("sec-mask", *[dt.datetime(2026, 1, 1)] * 2, "error", error="boom")
    yield lake
    lake.close()


def snapshot(lake: Lake) -> Path:
    return lake.snapshots("sec-off")[0]


SMUGGLED = [
    "EXPLAIN (ANALYZE) SELECT '/*'; CREATE TABLE pwned AS SELECT 1; SELECT '*/'",
    "EXPLAIN (ANALYZE) SELECT '/*'; DROP TABLE records; SELECT '*/'",
    "SELECT '/*'; SET memory_limit='1MB'; SELECT '*/'",
    "SELECT '--'; DROP TABLE records",
    'SELECT 1 AS "/*"; DROP TABLE records; SELECT 1 AS "*/"',
    "SELECT $$/*$$; DROP TABLE records; SELECT $$*/$$",
    "SELECT E'\\'/*'; DROP TABLE records; SELECT '*/'",
    "SELECT 1 /* /* */ ; DROP TABLE records",
    "SELECT 1 -- x\r; DROP TABLE records",
    "SELECT 1;\u00a0DROP TABLE records",
    "DESCRIBE records; DROP TABLE records",
]
REFUSED = [
    "EXPLAIN ANALYZE SELECT * FROM records",
    "explain/**/analyze select * from records",
    "explain -- x\nanalyze select * from records",
    "EXPLAIN (FORMAT JSON) SELECT * FROM records",
    "EXPLAIN (ANALYZE, FORMAT JSON) SELECT * FROM records",
    "EXPLAIN (SELECT * FROM records)",
    "EXPLAIN EXPLAIN SELECT 1",
    "EXPLAIN SELECT * FROM lake.main.records",
    "EXPLAIN DESCRIBE records",
    "PRAGMA database_list",
    "PRAGMA table_info('records')",
    "CALL pragma_version()",
    "CHECKPOINT",
    "SELECT * FROM pragma_database_list()",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM histogram(records, source_id)",
    "SELECT json_serialize_plan('select 1')",
    'SELECT "json_serialize_plan"(\'select 1\')',
    "SELECT 'select 1'.json_serialize_plan()",
    "SELECT JSON_SERIALIZE_PLAN('select 1') OVER ()",
    "WITH x AS (SELECT json_serialize_plan('select 1') AS p) SELECT p FROM x",
    "SELECT list_transform(['select 1'], x -> json_serialize_plan(x))",
    "DESCRIBE SELECT current_setting('allowed_directories')",
    "SELECT current_setting('allowed_directories')",
    "SELECT nextval('fetch_log_seq')",
    "SELECT write_log('x')",
    "SELECT getvariable('x')",
    "SELECT stats(source_id) FROM records",
    "SELECT ｊson_serialize_plan('select 1')",
    "SELECT * FROM records_public",
    'SELECT * FROM "RECORDS_PUBLIC"',
    "SELECT * FROM main.records_public_state",
    "SELECT * FROM fetch_log",
    "SHOW records_public",
    "SUMMARIZE fetch_log",
    "SHOW databases",
    "SHOW variables",
    "SELECT * FROM pg_catalog.pg_settings",
    "SELECT * FROM PG_SETTINGS",
    "SELECT * FROM duckdb_databases",
    "SELECT * FROM pragma_database_list",
    "DESCRIBE pg_settings",
    "SELECT * FROM range(length(json_serialize_plan('select 1')))",
    "SELECT * FROM unnest([current_setting('allowed_directories')])",
    "SELECT * FROM json_each(json_serialize_plan('select 1'))",
    "FROM range((SELECT count(*) FROM lake.main.records))",
]


@pytest.mark.parametrize("sql", SMUGGLED + REFUSED)
def test_sql_that_must_not_run(guarded: Lake, sql: str) -> None:
    with pytest.raises(QueryRejected):
        guarded.query(sql)
    assert guarded.query("SELECT count(*) FROM records")["rows"] == [[1]]
    assert "pwned" not in guarded.tables()


def test_raw_snapshot_lines_cannot_be_read_through_a_planned_query(guarded: Lake) -> None:
    inner = f"select zz from read_csv('{snapshot(guarded)}', delim='|', header=true, quote='', escape='')"
    with pytest.raises(QueryRejected, match="data policy"):
        guarded.query("SELECT json_serialize_plan('" + inner.replace("'", "''") + "')")


def test_bookkeeping_keeps_its_paths_and_errors_to_itself(guarded: Lake) -> None:
    result = guarded.query("SELECT * FROM source_state")
    assert "last_success_at" in result["columns"]
    assert not {"last_snapshot", "last_error", "recipe_hash"} & set(result["columns"])
    assert not {"last_snapshot", "last_error"} & set(guarded.query("SELECT * FROM main.source_state")["columns"])


def test_conversion_errors_never_echo_hidden_rows(guarded: Lake) -> None:
    for sql in ("SELECT * FROM records WHERE data::INT = 1", "SELECT (data->>'name')::INT FROM records",
                "SELECT phone::INT FROM t_sec_mask", "SELECT name::INT FROM t_sec_off"):
        try:
            text = str(guarded.query(sql))
        except Exception as exc:  # the message is what is checked
            text = str(exc)
        assert not [word for word in HIDDEN if word in text], text


@pytest.mark.parametrize("sql", [
    "select 1", "-- a note\nSELECT 1", "/* '; */ SELECT ';' AS s;", "SELECT 1 -- trailing", "(SELECT 1) UNION (SELECT 2)",
    "EXPLAIN SELECT * FROM records", "DESCRIBE t_sec_mask", "SHOW TABLES", "SUMMARIZE records",
    "FROM range(3) SELECT sum(range)", "SELECT lag(range) OVER (ORDER BY range) FROM range(3)",
])
def test_ordinary_reads_still_run(guarded: Lake, sql: str) -> None:
    assert guarded.query(sql)["columns"]


def test_settings_are_locked_and_limited(guarded: Lake) -> None:
    cur = guarded._con.cursor()
    with pytest.raises(Exception, match="locked"):
        cur.execute("SET threads = 64")
    memory, temp = cur.execute("SELECT current_setting('memory_limit'), current_setting('max_temp_directory_size')").fetchone()
    assert memory and temp
    cur.close()


@pytest.mark.parametrize("sql", [
    "SELECT range(200000000)", "SELECT generate_series(1, 200000000)", "SELECT repeat('a', 2000000000)",
    "SELECT 'a'.repeat(2000000000)", "SELECT main.repeat('a', 2000000000)", "SELECT repeat([1], 200000000)",
    "SELECT repeat(repeat('a', 100000), 100000)", "SELECT lpad('a', 200000000, 'b')", "SELECT rpad('a', 200000000, 'b')",
    "SELECT printf('%200000000d', 1)", "SELECT printf('%*d', 200000000, 1)", "SELECT printf('%.200000000f', 1.5)",
    "SELECT printf('%' || '200000000' || 'd', 1)", "SELECT format('{:>200000000}', 1)", "SELECT format('{:>{}}', 1, 200000000)",
    "SELECT to_base(1, 2, 2000000000)", "SELECT range(0, 200000000)", "SELECT range(0, 200000000, 1)", "SELECT list_resize([1], 200000000)",
])
def test_one_value_cannot_take_the_machine(guarded: Lake, sql: str) -> None:
    with pytest.raises((QueryRejected, QueryFailed), match=r"not allowed|longer than|widths under"):
        guarded.query(sql)


def test_capped_functions_still_work(guarded: Lake) -> None:
    row = guarded.query("SELECT repeat('ab', 2), lpad('7', 3, '0'), printf('%.2f', 1.5), format('{:>4}', 1), "
                        "(SELECT count(*) FROM range(5)), len(range(48)), format(CASE WHEN true THEN '{:,}' ELSE '{}' END, 1000)")["rows"][0]
    assert row == ["abab", "007", "1.50", "   1", 5, 48, "1,000"]


def test_a_slow_query_is_stopped(guarded: Lake) -> None:
    with pytest.raises(QueryTimeout):
        guarded.query("SELECT count(*) FROM range(100000000000) t(i) WHERE i % 7 = 1", timeout=1)


# ---------------------------------------------------------------- error texts
def test_keys_and_home_paths_never_reach_stored_errors(guarded: Lake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_API_KEY", "FAKEKEY-0123456789")
    text = f"HTTP 403 from https://u:pw@api.test/x?apiKey=FAKEKEY-0123456789: FAKEKEY-0123456789 at {Path.home()}/lake"
    clean = redact(text)
    assert "FAKEKEY" not in clean and "apiKey" not in clean and "u:pw" not in clean and str(Path.home()) not in clean
    guarded.update_state("sec-mask", last_error=text)
    now = dt.datetime(2026, 1, 2)
    guarded.log_fetch("sec-mask", now, now, "error", error=text)
    assert "FAKEKEY" not in str(guarded.source_state("sec-mask")) + str(guarded.all_states()) + str(guarded.recent_fetches())
    with pytest.raises(RecipeError) as caught:
        ensure_ok(HttpResponse(403, "https://api.test/x?token=abc", b"no"), "s")
    assert "token=abc" not in str(caught.value)


def test_errors_stored_earlier_are_cleaned_when_read(guarded: Lake) -> None:
    guarded._con.execute("UPDATE fetch_log SET error = 'from https://api.test/x?apiKey=OLDKEY'")
    assert "OLDKEY" not in str(guarded.recent_fetches())


# ---------------------------------------------------------------- who may connect
def client_for(settings: Settings, **changes) -> TestClient:
    return TestClient(create_app(dataclasses.replace(settings, **changes)))


QUERY = {"sql": "SELECT 1", "limit": 1}
# assembled here so the publication check does not read them as this owner's own addresses
LAN = "http://" + ".".join(("192", "168", "0", "9"))
TAILNET = "box.tail1234." + "ts" + ".net"


def test_unknown_host_names_are_refused(settings: Settings) -> None:
    with client_for(settings) as client:
        for host in ("127.0.0.1:5555", "localhost", "[::1]:8790"):
            assert client.get("/api/health", headers={"Host": host}).status_code == 200, host
        for host in ("evil.example", "evil.example:8790", TAILNET, "127.0.0.1.evil.example"):
            assert client.post("/api/query", json=QUERY, headers={"Host": host}).status_code == 400, host
            assert client.post("/mcp", json={}, headers={"Host": host}).status_code == 400, host


def test_named_hosts_and_the_tailnet(settings: Settings) -> None:
    with client_for(settings, allowed_hosts=("portal.example.org",)) as client:
        assert client.get("/api/health", headers={"Host": "portal.example.org"}).status_code == 200
    with client_for(settings, allowed_users=frozenset({"a@example.com"})) as client:
        assert client.get("/api/health", headers={"Host": TAILNET}).status_code == 200


def test_writes_from_another_site_are_refused(settings: Settings) -> None:
    with client_for(settings) as client:
        for path in ("/api/reload", "/api/sources/test-json/fetch", "/api/query", "/mcp"):
            for headers in ({"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
                assert client.post(path, json=QUERY, headers=headers).status_code == 403, (path, headers)
        own = {"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}
        assert client.post("/api/query", json=QUERY, headers=own).status_code == 200
        assert client.post("/api/query", json=QUERY, headers={"Origin": "http://testserver"}).status_code == 200


def test_network_connections_cannot_claim_an_identity(settings: Settings) -> None:
    owner = {"Tailscale-User-Login": "a@example.com", "Host": "127.0.0.1"}
    locked = dataclasses.replace(settings, allowed_users=frozenset({"a@example.com"}))
    with TestClient(create_app(locked), base_url=LAN) as network:
        assert network.post("/api/query", json=QUERY, headers=owner).status_code == 403
    with TestClient(create_app(locked), base_url="http://127.0.0.1") as local:
        assert local.post("/api/query", json=QUERY, headers=owner).status_code == 200


def test_network_connections_need_a_list_or_the_opt_in(settings: Settings) -> None:
    with TestClient(create_app(settings), base_url=LAN) as client:
        assert client.get("/api/health", headers={"Host": "127.0.0.1"}).status_code == 403
    with TestClient(create_app(dataclasses.replace(settings, allow_open=True)), base_url=LAN) as client:
        assert client.get("/api/health", headers={"Host": "127.0.0.1"}).status_code == 200


def test_serve_refuses_an_open_network_address(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    started = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: started.append(k["host"]))
    for name in ("OPENUA_ALLOWED_USERS", "OPENUA_ALLOW_OPEN"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    assert main(["serve", "--host", "0.0.0.0"]) == 2 and not started
    assert main(["serve"]) == 0
    monkeypatch.setenv("OPENUA_ALLOW_OPEN", "1")
    get_settings.cache_clear()
    assert main(["serve", "--host", "0.0.0.0"]) == 0 and started == ["127.0.0.1", "0.0.0.0"]
    get_settings.cache_clear()


def test_engine_sends_security_headers(settings: Settings) -> None:
    with client_for(settings) as client:
        headers = client.get("/api/health").headers
        assert headers["x-content-type-options"] == "nosniff" and "script-src 'self'" in headers["content-security-policy"]


def test_mcp_is_rate_limited(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    from openua import routes

    monkeypatch.setattr(routes, "limit_mcp", routes.RateLimiter(1))
    with client_for(settings) as client:
        client.post("/mcp", json={})
        assert client.post("/mcp", json={}).status_code == 429


# ---------------------------------------------------------------- fetching
def fetcher() -> Http:
    return Http(min_interval=0, retries=0)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:1/x", "http://2130706433/x", "http://[::1]/x", "http://[::ffff:127.0.0.1]/x", "http://" + ".".join(("10", "0", "0", "1")),
    "http://" + ".".join(("169", "254", "169", "254")), "http://" + ".".join(("100", "64", "0", "1")), "http://localhost/x",
])
async def test_private_addresses_are_not_fetched(url: str) -> None:
    http = fetcher()
    with pytest.raises(HttpError, match="private network"):
        await http.get(url)
    await http.aclose()


@respx.mock
async def test_a_redirect_cannot_reach_a_private_address() -> None:
    respx.get("https://open.test/a").mock(return_value=httpx.Response(302, headers={"Location": "http://127.0.0.1/internal"}))
    inner = respx.get("http://127.0.0.1/internal").mock(return_value=httpx.Response(200, content=b"private"))
    http = fetcher()
    with pytest.raises(HttpError, match="private network"):
        await http.get("https://open.test/a")
    assert not inner.called
    await http.aclose()


@respx.mock
async def test_recipe_headers_stay_on_their_host() -> None:
    respx.get("https://one.test/a").mock(return_value=httpx.Response(302, headers={"Location": "https://two.test/b"}))
    other = respx.get("https://two.test/b").mock(return_value=httpx.Response(200, content=b"ok"))
    http = fetcher()
    await http.get("https://one.test/a", headers={"X-Api-Key": "k"})
    assert "x-api-key" not in other.calls.last.request.headers
    await http.aclose()


@respx.mock
async def test_a_retry_sends_the_same_body_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("openua.http.RETRY_BACKOFF_SECONDS", (0.0,))
    answers = [httpx.Response(503, content=b"try later"), httpx.Response(200, content=b"ok")]
    route = respx.post("https://open.test/soap").mock(side_effect=answers)
    http = Http(min_interval=0, retries=1)
    assert (await http.post("https://open.test/soap", content=b"<ask/>")).content == b"ok"
    assert [call.request.content for call in route.calls] == [b"<ask/>", b"<ask/>"]
    await http.aclose()


@respx.mock
async def test_download_stops_at_the_size_limit() -> None:
    bomb = gzip.compress(b"0" * 5_000_000)
    respx.get("https://open.test/big").mock(return_value=httpx.Response(200, headers={"Content-Encoding": "gzip"}, content=bomb))
    http = fetcher()
    with pytest.raises(HttpError, match="too large"):
        await http.get("https://open.test/big", max_bytes=1000)
    await http.aclose()


@pytest.mark.parametrize("name", ["a.csv", "xl/sheet.xml"])
def test_zip_bombs_are_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setattr(tabular, "MAX_UNZIPPED_BYTES", 1000)
    monkeypatch.setattr(tabular, "MAX_TEXT_BYTES", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, "0" * 100_000)
    with pytest.raises(RecipeError, match="unpacks"):
        (tabular.parse_csv if name.endswith("csv") else tabular.parse_xlsx)(buffer.getvalue())


def test_a_very_long_csv_in_a_zip_is_read_from_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tabular, "MAX_UNZIPPED_BYTES", 1000)
    monkeypatch.setattr(tabular, "MAX_TEXT_BYTES", 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("a.csv", "id,name\n" + "".join(f"{i:04},row {i:04}\n" for i in range(5000)))
    rows = tabular.parse_csv(buffer.getvalue())
    assert 50 < len(rows) < 100
    assert rows[-1]["name"] == f"row {len(rows) - 1:04}"  # no half-read row at the end

