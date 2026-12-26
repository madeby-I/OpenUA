from __future__ import annotations

import asyncio
import copy
import json
import threading
from typing import Any

import httpx
import pytest
import respx

from openua import push as push_module
from openua.config import read_key
from openua.online import Row, without_noise
from openua.push import (
    NOISE_SECONDS,
    HttpTransport,
    Pusher,
    PushError,
    PushRefused,
    batches,
    row_hash,
    wire_size,
)

T0 = 1_766_592_000.0  # 2025-12-24 16:00 UTC


def test_a_source_that_was_only_checked_is_not_rendered() -> None:
    reader = FakeReader()
    reader_state = lambda at, changed: {"last_fetch_at": at, "last_success_at": at, "last_change_at": changed}  # noqa: E731
    pusher = Pusher(reader, transport=None, clock=lambda: T0)
    pusher.last_push = push_module._parse("2025-12-24T15:00:00")
    pusher.known = {f"source:{s}": push_module._Sent("x.y", T0 - 60) for s in ("checked", "changed", "unknown", "old")}
    pusher.known["source:old"].at = T0 - NOISE_SECONDS
    sources = [
        {"id": "checked", "state": reader_state("2025-12-24T15:05:00", "2025-12-20T09:00:00")},
        {"id": "changed", "state": reader_state("2025-12-24T15:05:00", "2025-12-24T14:58:00")},  # stamped, then stored
        {"id": "unknown", "state": reader_state("2025-12-24T15:05:00", None)},
        {"id": "old", "state": reader_state("2025-12-24T15:05:00", "2025-12-20T09:00:00")},
    ]
    assert pusher._due_sources(sources, T0) == ["changed", "unknown", "old"]


class FakeReader:
    """The engine's answers as plain dicts that a test can change between pushes."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {
            "stats": {"sources": 2, "updated": "2025-12-24T15:59:00"},
            "hubs": [{"id": "money", "title": {"uk": "Гроші", "en": "Money"}}],
            "hub:money": {"id": "money", "tiles": [{"id": "rates", "title": {"uk": "Курси", "en": "Rates"}, "summary": {"uk": "к", "en": "r"}}]},
            "view:rates": {"id": "rates", "title": {"uk": "Курси", "en": "Rates"}, "headline": {"value": 41.5}, "sources": [{"id": "a"}]},
        }
        self.sources_list = [self._source("a"), self._source("b")]
        self.records_by_id = {"a": [{"rate": 41.5, "last_seen": "2025-12-24T15:00:00"}], "b": [{"n": 1}]}

    @staticmethod
    def _source(sid: str) -> dict[str, Any]:
        return {"id": sid, "name": sid.upper(), "name_uk": sid, "category": "finance", "status": "live",
                "state": {"last_fetch_at": "2025-12-24T15:00:00", "last_success_at": "2025-12-24T15:00:00", "total_records": 1}}

    def fetched(self, sid: str, at: str, **data: Any) -> None:
        """Simulate the scheduler re-fetching a source at `at`, optionally with new data."""
        source = next(s for s in self.sources_list if s["id"] == sid)
        source["state"] = {**source["state"], "last_fetch_at": at, "last_success_at": at}
        self.records_by_id[sid] = [{**self.records_by_id[sid][0], **data, "last_seen": at}]

    def stats(self) -> dict[str, Any]:
        return copy.deepcopy(self.data["stats"])

    def hubs(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.data["hubs"])

    def hub(self, hub_id: str) -> dict[str, Any]:
        return copy.deepcopy(self.data[f"hub:{hub_id}"])

    def view(self, view_id: str) -> dict[str, Any]:
        return copy.deepcopy(self.data[f"view:{view_id}"])

    def sources(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.sources_list)

    def sources_brief(self) -> dict[str, Any]:
        return {"fields": ["id", "updated"], "rows": [[s["id"], s["state"]["last_success_at"]] for s in self.sources_list]}

    def checks(self) -> dict[str, str]:
        return {s["id"]: s["state"]["last_success_at"] for s in self.sources_list}

    def source(self, source_id: str) -> dict[str, Any]:
        return copy.deepcopy(next(s for s in self.sources_list if s["id"] == source_id))

    def preview(self, source_id: str) -> dict[str, Any]:
        return {"kind": "cards", "items": [{"title": json.dumps(self.records_by_id[source_id][0].get("rate"))}]}

    def records(self, source_id: str, limit: int) -> dict[str, Any]:
        return {"source_id": source_id, "records": copy.deepcopy(self.records_by_id[source_id])}


class FakeWorker:
    def __init__(self, hashes: dict[str, str] | None = None, fail: bool = False) -> None:
        self.stored = dict(hashes or {})
        self.posts: list[list[dict[str, Any]]] = []
        self.fail = fail

    def hashes(self) -> dict[str, str]:
        return dict(self.stored)

    def send(self, at: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        if self.fail:
            raise PushError("the Worker did not answer")
        assert at.endswith("Z")
        self.posts.append(rows)
        self.stored.update({r["key"]: r["hash"] for r in rows})
        return {"ok": True}

    def last_keys(self) -> list[str]:
        return [r["key"] for r in self.posts[-1]]


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> float:
        return self.now


def make(daily: int = 25_000, worker: FakeWorker | None = None, **kwargs: Any) -> tuple[Pusher, FakeReader, FakeWorker, Clock]:
    reader, clock = FakeReader(), Clock()
    worker = worker or FakeWorker()
    return Pusher(reader, worker, daily_rows=daily, clock=clock, **kwargs), reader, worker, clock


def test_hash_tells_real_changes_from_rechecks() -> None:
    a = Row("source:x", body='{"v":1,"last_success_at":"10:00"}', stable=json.dumps(without_noise({"v": 1, "last_success_at": "10:00"})))
    recheck = Row("source:x", body='{"v":1,"last_success_at":"11:00"}', stable=json.dumps(without_noise({"v": 1, "last_success_at": "11:00"})))
    changed = Row("source:x", body='{"v":2,"last_success_at":"11:00"}', stable=json.dumps(without_noise({"v": 2, "last_success_at": "11:00"})))
    assert row_hash(a).split(".")[0] == row_hash(recheck).split(".")[0] and row_hash(a) != row_hash(recheck)
    assert row_hash(a).split(".")[0] != row_hash(changed).split(".")[0]
    page = Row("view:x", body="{}")
    assert row_hash(page).split(".")[0] == row_hash(page).split(".")[1]  # pages: every change counts


def test_first_push_sends_everything_pages_first_then_only_changes() -> None:
    pusher, reader, worker, clock = make()
    report = pusher.push_once()
    assert not report.error and report.sources == 2
    keys = [r["key"] for post in worker.posts for r in post]
    assert keys[:4] == ["stats", "hubs", "hub:money", "view:rates"]
    assert keys.index("c:meta") < keys.index("source:a")
    assert {r["key"]: r for post in worker.posts for r in post}["source:a"].keys() >= {"hash", "body", "preview", "copilot", "records"}

    clock.now += 600
    quiet = pusher.push_once()
    assert quiet.sent == 0 and worker.posts[-1] == []  # still one (empty) POST: the heartbeat

    reader.data["view:rates"]["headline"]["value"] = 41.7
    clock.now += 600
    pusher.push_once()
    assert worker.last_keys() == ["view:rates"]


def test_a_recheck_alone_waits_six_hours_but_new_data_goes_at_once() -> None:
    pusher, reader, worker, clock = make()
    pusher.push_once()
    clock.now += 600
    reader.fetched("a", "2025-12-24T16:05:00")  # same data, only a new "last checked" time
    report = pusher.push_once()
    assert "source:a" not in worker.last_keys() and report.noise >= 1
    assert "checks" in worker.last_keys()  # the small list of last checks never waits

    clock.now += 600
    reader.fetched("b", "2025-12-24T16:15:00", n=2)  # real change
    pusher.push_once()
    assert "source:b" in worker.last_keys() and "source:a" not in worker.last_keys()

    clock.now = T0 + NOISE_SECONDS + 60  # a's re-check goes out now, without another fetch
    pusher.push_once()
    assert "source:a" in worker.last_keys()


def test_daily_budget_holds_back_sources_never_pages_and_resets_next_day() -> None:
    pusher, reader, worker, clock = make(daily=11)
    first = pusher.push_once()
    assert first.over_budget == 1 and first.sources == 1  # 10 page rows + 1 source fit in 11
    clock.now += 600
    reader.data["view:rates"]["headline"]["value"] = 99
    later = pusher.push_once()
    assert "view:rates" in worker.last_keys() and later.over_budget == 1  # pages still go, sources wait
    clock.now += 86_400
    assert pusher.push_once().sources == 1  # a new UTC day, a new budget


def test_after_a_restart_the_workers_hashes_prevent_resending() -> None:
    _, _, worker, _ = (made := make())
    made[0].push_once()
    restarted, _, again, _ = make(worker=FakeWorker(worker.stored))
    report = restarted.push_once()
    assert report.sent == 0 and again.posts == [[]]


def test_a_failed_push_is_reported_and_retried_next_time() -> None:
    worker = FakeWorker(fail=True)
    pusher, _, _, clock = make(worker=worker)
    report = pusher.push_once()
    assert "did not answer" in report.error and report.sent == 0
    worker.fail = False
    clock.now += 600
    assert pusher.push_once().sources == 2


def test_requests_stay_under_both_caps_and_oversized_rows_are_skipped() -> None:
    rows = [Row(f"view:v{i}", body="x" * 300) for i in range(120)]
    groups = batches(rows, max_bytes=2_000)
    assert all(sum(wire_size(r) for r in g) <= 2_000 and len(g) <= 50 for g in groups)
    assert [r.key for g in groups for r in g] == [r.key for r in rows]
    assert max(len(g) for g in batches(rows, max_bytes=10**9)) == 50

    pusher, reader, worker, _ = make(max_request_bytes=3_000)
    reader.data["view:rates"]["blocks"] = ["y" * 5_000]
    report = pusher.push_once()
    assert report.too_big == ["view:rates"] and "view:rates" not in worker.stored


def test_the_loop_runs_off_the_event_loop_and_survives_failures() -> None:
    worker = FakeWorker(fail=True)
    stop = threading.Event()
    pusher, _, _, _ = make(worker=worker, stop=stop)
    ticks: list[int] = []

    async def scenario() -> None:
        async def heartbeat() -> None:
            while not stop.is_set():
                ticks.append(1)
                await asyncio.sleep(0.01)

        beat = asyncio.create_task(heartbeat())
        loop = asyncio.create_task(pusher.run_forever(interval=0.05, first_delay=0))
        await asyncio.sleep(0.3)
        stop.set()
        await asyncio.wait_for(loop, 3)
        await beat

    asyncio.run(scenario())
    assert len(ticks) > 10  # the event loop kept running while pushes failed


def test_an_early_push_follows_only_every_other_unfinished_one(monkeypatch: pytest.MonkeyPatch) -> None:
    stop, waits = threading.Event(), []
    pusher, _, _, _ = make(stop=stop)
    pusher.unfinished = lambda: True  # page texts keep waiting for their English

    async def no_sleep(_stop: threading.Event, seconds: float) -> bool:
        waits.append(seconds)
        return len(waits) > 4

    monkeypatch.setattr(push_module, "_sleep", no_sleep)
    asyncio.run(pusher.run_forever(interval=600, first_delay=30))
    assert waits == [30, push_module.FOLLOW_UP_SECONDS, 600, push_module.FOLLOW_UP_SECONDS, 600]


def test_pushes_keep_to_the_clock_and_one_lands_before_each_round_ends() -> None:
    def next_push(now: float, interval: float = 300, round_seconds: int = 900) -> float:
        return now + push_module.until_next_push(now, interval, round_seconds)
    quarter = 1_766_700_000.0 // 900 * 900
    assert next_push(quarter) == quarter + 180
    assert next_push(quarter + 185) == quarter + 480
    assert next_push(quarter + 485) == quarter + 780  # two minutes before the next quarter
    assert next_push(quarter + 775) == quarter + 1_080  # a push has just run: not again five seconds later
    assert push_module.until_next_push(quarter, 300, 0) == 300  # no common round: the plain interval
    assert push_module.until_next_push(quarter, 600, 900) == 600


@respx.mock
def test_http_transport_authenticates_and_retries_only_what_can_succeed() -> None:
    route = respx.post("https://copy.example/ingest/live").mock(side_effect=[
        httpx.Response(503), httpx.Response(200, json={"ok": True, "written": 1}),
    ])
    transport = HttpTransport("https://copy.example/", "secret-key", backoff=0)
    assert transport.send("2025-12-24T16:00:00Z", [{"key": "stats", "hash": "a.b", "body": "{}"}])["written"] == 1
    sent = route.calls[-1].request
    assert sent.headers["Authorization"] == "Bearer secret-key"
    assert json.loads(sent.content)["rows"][0]["key"] == "stats"

    respx.get("https://copy.example/ingest/live").mock(return_value=httpx.Response(200, json={"stats": "a.b"}))
    assert transport.hashes() == {"stats": "a.b"}

    refused = respx.post("https://copy.example/ingest/live").mock(return_value=httpx.Response(401, text="no"))
    before = refused.call_count  # respx keeps one route per URL, with its earlier calls
    with pytest.raises(PushError, match="refused"):
        transport.send("x", [])
    assert refused.call_count - before == 1  # a wrong key is not retried


def test_push_key_comes_from_the_variable_or_a_file(tmp_path) -> None:
    key_file = tmp_path / "push.key"
    key_file.write_text("from-file\n", encoding="utf-8")
    assert read_key(" direct ", str(key_file)) == "direct"
    assert read_key("", str(key_file)) == "from-file"
    assert read_key("", str(tmp_path / "missing")) == ""


def test_settings_never_print_the_push_key(settings) -> None:
    import dataclasses

    configured = dataclasses.replace(settings, push_url="https://copy.example", push_key="k-123-secret")
    assert configured.push_enabled and "k-123-secret" not in repr(configured)
    assert not settings.push_enabled


def test_the_api_starts_and_stops_the_push_loop(settings, monkeypatch) -> None:
    import dataclasses

    from fastapi.testclient import TestClient

    from openua import api as api_module

    started: list[tuple[float, int]] = []

    async def fake_forever(self, interval: float, first_delay: float = 0, round_seconds: int = 0) -> None:
        started.append((interval, round_seconds))
        while not self.stop.is_set():
            await asyncio.sleep(0.01)

    monkeypatch.setattr(api_module.Pusher, "run_forever", fake_forever)
    configured = dataclasses.replace(settings, push_url="https://copy.example", push_key="k", push_interval=300, check_seconds=900)
    with TestClient(api_module.create_app(configured)) as client:
        assert client.get("/api/health").status_code == 200
    assert started == [(300, 900)]


def test_sources_held_back_by_the_budget_go_out_the_next_day_without_a_new_fetch() -> None:
    pusher, _reader, worker, clock = make(daily=10)
    pusher.push_once()  # 9 pages + source:a; source:b is held back
    assert "source:b" not in worker.stored
    clock.now += 600
    assert pusher.push_once().sources == 0  # same day: still waiting, and not re-rendered for nothing
    clock.now += 86_400  # next UTC day, b was never fetched again
    pusher.push_once()
    assert "source:b" in worker.stored


def test_a_source_that_failed_to_render_is_tried_again_next_push() -> None:
    pusher, reader, worker, clock = make()
    original = reader.preview
    reader.preview = lambda sid: (_ for _ in ()).throw(RuntimeError("lake busy")) if sid == "b" else original(sid)
    first = pusher.push_once()
    assert first.failed == ["b"] and "source:b" not in worker.stored
    reader.preview = original
    clock.now += 600
    pusher.push_once()
    assert "source:b" in worker.stored


class PickyWorker(FakeWorker):
    """Refuses any request carrying one particular row, like a Worker with a stricter key pattern."""

    def send(self, at: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        if any(r["key"] == "source:b" for r in rows):
            raise PushRefused("HTTP 400: row 3: unknown key")
        return super().send(at, rows)


def test_one_refused_row_does_not_stall_the_others() -> None:
    worker = PickyWorker()
    pusher, reader, _, clock = make(worker=worker)
    report = pusher.push_once()
    assert not report.error and report.refused == ["source:b"]
    assert "source:a" in worker.stored and "c:meta" in worker.stored
    clock.now += 600
    assert pusher.push_once().refused == []  # not retried until it changes
    reader.fetched("b", "2025-12-24T16:20:00", n=5)
    clock.now += 600
    assert pusher.push_once().refused == ["source:b"]


def test_wrong_key_is_not_split_into_single_rows() -> None:
    class WrongKey(FakeWorker):
        def send(self, at: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
            self.posts.append(rows)
            raise PushError("the Worker refused the push: HTTP 401")

    worker = WrongKey()
    pusher, _, _, _ = make(worker=worker)
    assert "401" in pusher.push_once().error and len(worker.posts) == 1
