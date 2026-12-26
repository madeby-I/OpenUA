"""Every monthly report of one form in a single JSON file (the Prosecutor General's open data).

``cells`` say what each number of the form means, and ``reports`` hold the numbers, one entry per month::

    {"cells": [{"id": 0, "tableCode": "1", "rowNum": "1", "metricCode": "m1", "dimensions": {"level1Name": "…"}}],
     "reports": [{"period": {"year": 2026, "monthFrom": 1, "monthTo": 11}, "values": {"0": 529214}}]}

The recipe option ``"ckan": {"layout": "form-reports"}`` reads the newest report: one record per number, with the
month it runs to in ``period`` ("2026-11").
"""

from __future__ import annotations

from typing import Any

from .base import RecipeError

LAYOUT = "form-reports"


def _order(report: dict[str, Any]) -> tuple[int, int, int]:
    period = report["period"]
    return int(period["year"]), int(period["monthTo"]), int(report.get("revision") or 0)


def newest_report(payload: Any, source_id: str) -> list[dict[str, Any]]:
    """The records of the newest report: what the cell is, its ``value`` and the ``period`` it runs to."""
    if not isinstance(payload, dict) or not payload.get("cells") or not payload.get("reports"):
        raise RecipeError(f"{source_id}: the file has no cells or no reports")
    try:
        report = max(payload["reports"], key=_order)
        year, month, _ = _order(report)
        cells = {str(cell["id"]): cell for cell in payload["cells"]}
        tables = {table["code"]: table["name"] for table in payload.get("tables") or []}
        return [_record(cells[cell_id], value, tables, f"{year}-{month:02d}") for cell_id, value in report["values"].items()]
    except (ValueError, KeyError, TypeError) as exc:
        raise RecipeError(f"{source_id}: not a file of form reports ({type(exc).__name__}: {exc})") from exc


def _record(cell: dict[str, Any], value: Any, tables: dict[str, str], period: str) -> dict[str, Any]:
    facts = {name: fact for name, fact in cell.items() if name != "id"}
    return {**facts, "tableName": tables.get(cell["tableCode"]), "value": value, "period": period}
