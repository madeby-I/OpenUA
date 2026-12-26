from __future__ import annotations

import datetime as dt

import pytest

from openua.asof import drop_now, is_ahead, is_stale, live_stale, newest, parse_period, short_publisher

NOW = dt.datetime(2026, 12, 25, 10, 0)


@pytest.mark.parametrize(("raw", "value", "precision"), [
    ("2026-11", "2026-11", "month"),
    ("2026-Q3", "2026-Q3", "quarter"),
    ("2026", "2026", "year"),
    (2025, "2025", "year"),
    ("2026-12-24", "2026-12-24", "day"),
    ("20261201", "2026-12-01", "day"),
    ("24.12.2026", "2026-12-24", "day"),
    (dt.date(2026, 12, 24), "2026-12-24", "day"),
    (dt.datetime(2026, 12, 24, 0, 0), "2026-12-24", "day"),
    (dt.datetime(2026, 12, 24, 19, 38, 5), "2026-12-24T19:38", "time"),
    ("2026-12-24T19:38:05", "2026-12-24T19:38", "time"),
    ("2026-12-24 19:38", "2026-12-24T19:38", "time"),
    ("серпень 2026", "2026-08", "month"),
    # a moment with an offset is said in UTC, as every time the portal gets (site finding 4: 1 h ahead)
    ("2026-12-26T06:57:00+01:00", "2026-12-26T05:57", "time"),
    ("2026-12-25T22:39:00+02:00", "2026-12-25T20:39", "time"),
    ("2026-12-25T23:47:36.473000+01:00", "2026-12-25T22:47", "time"),
    ("2026-12-26T05:57:00Z", "2026-12-26T05:57", "time"),
    (dt.datetime(2026, 12, 28, 10, 25, tzinfo=dt.timezone(dt.timedelta(hours=1))), "2026-12-28T09:25", "time"),
    # 01:00 in Kyiv's winter time is a moment that falls on midnight in UTC, not a bare day
    (dt.datetime(2026, 12, 24, 1, 0, tzinfo=dt.timezone(dt.timedelta(hours=1))), "2026-12-24T00:00", "time"),
    ("2026-12-24T02:00:00+02:00", "2026-12-24T00:00", "time"),
    ("2026-12-24T00:00:00+02:00", "2026-12-24", "day"),
])
def test_parse_period_reads_every_written_form(raw, value, precision) -> None:
    period = parse_period(raw)
    assert period is not None
    assert (period.value, period.precision) == (value, precision)


@pytest.mark.parametrize("raw", [None, "", "soon", "2026-13", "Q5 2026", 42, True, {"a": 1}])
def test_parse_period_refuses_what_is_not_a_date(raw) -> None:
    assert parse_period(raw) is None


def test_newest_takes_the_latest_period_of_a_repeated_column() -> None:
    assert newest(["2026-08", "2026-11", None, "nonsense", "2026-10"]).value == "2026-11"
    assert newest([None, "x"]) is None


def test_monthly_data_may_lag_two_months_plus_the_check_interval() -> None:
    week = 7 * 86400
    assert not is_stale(parse_period("2026-11"), week, NOW)
    assert not is_stale(parse_period("2026-10"), week, NOW)
    assert is_stale(parse_period("2026-08"), week, NOW)


def test_daily_quarterly_and_yearly_rhythms() -> None:
    day = 86400
    assert not is_stale(parse_period("2026-12-22"), day, NOW)
    assert is_stale(parse_period("2026-12-15"), day, NOW)
    assert not is_stale(parse_period("2026-Q3"), day, NOW)
    assert is_stale(parse_period("2026-Q1"), day, NOW)
    assert not is_stale(parse_period("2025"), day, NOW)
    assert is_stale(parse_period("2024"), day, NOW)


def test_a_month_end_day_on_rarely_checked_data_is_a_monthly_figure() -> None:
    assert not is_stale(parse_period("2026-11-30"), 7 * 86400, NOW)
    assert is_stale(parse_period("2026-08-31"), 7 * 86400, NOW)
    assert is_stale(parse_period("2026-11-30"), 3600, NOW)  # a daily feed that stopped on the last day


def test_a_date_far_ahead_is_not_the_datas_own() -> None:
    assert is_ahead(parse_period("2030-02-20"), NOW)  # a bond's maturity
    assert not is_ahead(parse_period("2026-12-28"), NOW)  # Monday's rate, set on Friday
    assert not is_ahead(parse_period("2027"), NOW)  # next year's plan


def test_a_future_date_is_never_stale() -> None:
    assert not is_stale(parse_period("2026-12-26"), 86400, NOW)


def test_live_data_is_stale_only_when_checks_stopped() -> None:
    hourly = 3600
    assert not live_stale("2026-12-25T08:30:00", hourly, NOW)
    assert live_stale("2026-12-24T20:00:00", hourly, NOW)
    assert not live_stale(None, hourly, NOW)


def test_drop_now_takes_the_word_now_off_a_stale_label() -> None:
    assert drop_now({"uk": "Ціни зараз", "en": "Prices now"}) == {"uk": "Ціни", "en": "Prices"}
    assert drop_now({"uk": "Курс сьогодні", "en": "Rate today"}) == {"uk": "Курс", "en": "Rate"}
    assert drop_now({"uk": "Поточна ставка", "en": "Current rate"}) == {"uk": "Ставка", "en": "Rate"}
    assert drop_now({"uk": "Зараз", "en": "Right now"}) == {"uk": "Зараз", "en": "Right now"}  # nothing left: keep
    assert drop_now({"uk": "Знання", "en": "Nowhere"}) == {"uk": "Знання", "en": "Nowhere"}  # whole words only
    assert drop_now(None) is None


def test_short_publisher_drops_the_parenthesis() -> None:
    assert short_publisher("National Bank of Ukraine (source: Ukrstat)") == "National Bank of Ukraine"
    assert short_publisher("Silpo — online shop") == "Silpo"
    assert short_publisher("") == ""
