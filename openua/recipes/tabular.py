"""CSV / TSV / XLSX recipes, including zipped downloads."""

from __future__ import annotations

import csv
import datetime as dt
import io
import zipfile
from typing import Any

from ..catalog import Source
from ..config import Settings
from ..http import Http, decode_bytes
from .base import FetchResult, RecipeError
from .common import build_request, ensure_ok

ZIP_MAGIC = b"PK\x03\x04"
SNIFF_BYTES = 8192
MAX_UNZIPPED_BYTES = 1024 * 1024 * 1024  # a zip or xlsx that unpacks past this is a bomb, not data
MAX_TEXT_BYTES = 256 * 1024 * 1024  # of a longer CSV in a zip only the first part is read: far more rows than are kept
TEXT_EXTENSIONS = (".csv", ".tsv", ".txt")
TABULAR_EXTENSIONS = (".csv", ".tsv", ".txt", ".xlsx", ".json")


def _check_unzipped_size(archive: zipfile.ZipFile) -> None:
    # zipfile never returns more than a member's declared size, so the declared sizes bound the memory
    if sum(info.file_size for info in archive.infolist()) > MAX_UNZIPPED_BYTES:
        raise RecipeError(f"zip archive unpacks to more than {MAX_UNZIPPED_BYTES} bytes")


def _read_member(archive: zipfile.ZipFile, name: str) -> bytes:
    """One file of the archive: whole, or whole lines from the start of a very long text file."""
    if not name.lower().endswith(TEXT_EXTENSIONS):
        _check_unzipped_size(archive)
        return archive.read(name)
    with archive.open(name) as member:
        text = member.read(MAX_TEXT_BYTES)
        if not member.read(1):
            return text
    end = text.rfind(b"\n")
    if end < 0:
        raise RecipeError(f"{name} unpacks to one line of more than {MAX_TEXT_BYTES} bytes")
    return text[: end + 1]


def unzip_first(content: bytes, preferred: tuple[str, ...] = TABULAR_EXTENSIONS) -> tuple[bytes, str]:
    """Return (bytes, member name) of the first tabular-looking member of a zip archive."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/")]
        for ext in preferred:
            for name in names:
                if name.lower().endswith(ext):
                    return _read_member(archive, name), name
        if names:
            return _read_member(archive, names[0]), names[0]
    raise RecipeError("zip archive is empty")


def _normalise_header(cells: list[Any]) -> list[str]:
    header: list[str] = []
    seen: dict[str, int] = {}
    for index, cell in enumerate(cells):
        name = str(cell).strip() if cell is not None else ""
        name = name.replace("﻿", "") or f"col_{index + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name}_{seen[name]}"
        else:
            seen[name] = 1
        header.append(name)
    return header


def parse_csv(content: bytes, encoding: str | None = None, delimiter: str | None = None, header_row: int = 0, cap: int = 50_000) -> list[dict[str, Any]]:
    if content.startswith(ZIP_MAGIC):
        content, _ = unzip_first(content)
    text = decode_bytes(content, encoding)
    if not text.strip():
        return []
    sample = text[:SNIFF_BYTES]
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ";" if sample.count(";") > sample.count(",") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    for _ in range(header_row):
        next(reader, None)
    header_cells = next(reader, None)
    if header_cells is None:
        return []
    header = _normalise_header(header_cells)
    records: list[dict[str, Any]] = []
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        record = {header[i]: row[i].strip() if i < len(row) else None for i in range(len(header))}
        records.append(record)
        if len(records) >= cap:
            break
    return records


def _cell(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return value


def parse_xlsx(content: bytes, sheet: str | int | None = None, header_row: int = 0, cap: int = 50_000) -> list[dict[str, Any]]:
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - dependency declared in pyproject
        raise RecipeError("openpyxl is required for xlsx sources") from exc
    if content.startswith(ZIP_MAGIC) and not looks_like_xlsx(content):
        content, _ = unzip_first(content, (".xlsx",))
    if content.startswith(ZIP_MAGIC):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            _check_unzipped_size(archive)
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:
        raise RecipeError(f"cannot open xlsx: {exc}") from exc
    if isinstance(sheet, str) and sheet in workbook.sheetnames:
        worksheet = workbook[sheet]
    elif isinstance(sheet, int) and 0 <= sheet < len(workbook.worksheets):
        worksheet = workbook.worksheets[sheet]
    else:
        worksheet = workbook.worksheets[0]
    rows = worksheet.iter_rows(values_only=True)
    for _ in range(header_row):
        next(rows, None)
    header_cells = next(rows, None)
    if header_cells is None:
        return []
    header = _normalise_header(list(header_cells))
    records: list[dict[str, Any]] = []
    for row in rows:
        if row is None or not any(v is not None and str(v).strip() for v in row):
            continue
        records.append({header[i]: _cell(row[i]) if i < len(row) else None for i in range(len(header))})
        if len(records) >= cap:
            break
    workbook.close()
    return records


def looks_like_xlsx(content: bytes) -> bool:
    if not content.startswith(ZIP_MAGIC):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            return any(n.startswith("xl/") for n in archive.namelist())
    except zipfile.BadZipFile:
        return False


async def _download(source: Source, http: Http) -> bytes:
    url, params, headers, body = build_request(source)
    if source.recipe.method == "POST":
        response = await http.post(url, params=params, headers=headers, json_body=body)
    else:
        response = await http.get(url, params=params, headers=headers)
    ensure_ok(response, source.id)
    return response.content


async def fetch_csv(source: Source, http: Http, settings: Settings) -> FetchResult:
    content = await _download(source, http)
    recipe = source.recipe
    records = parse_csv(content, recipe.encoding, recipe.delimiter, recipe.header_row, min(recipe.max_records, settings.max_records_per_fetch))
    return FetchResult(records=records, raw_bytes=len(content))


async def fetch_xlsx(source: Source, http: Http, settings: Settings) -> FetchResult:
    content = await _download(source, http)
    recipe = source.recipe
    records = parse_xlsx(content, recipe.sheet, recipe.header_row, min(recipe.max_records, settings.max_records_per_fetch))
    return FetchResult(records=records, raw_bytes=len(content))
