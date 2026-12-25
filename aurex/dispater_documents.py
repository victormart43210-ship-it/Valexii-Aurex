"""Bounded PDF and spreadsheet extraction.

Digital PDF text is extracted with pypdf. Spreadsheets are read with openpyxl.
Neither library executes macros, fetches URLs, or becomes a financial authority.
Image-only pages and PNG/JPEG scans are rejected when no OCR runtime is installed.
A failed parse is never returned as an empty successful extraction.
"""

from __future__ import annotations

import io
import re
import zipfile
from typing import Any, NoReturn

try:
    import openpyxl  # type: ignore[import-untyped]
except ModuleNotFoundError:  # pragma: no cover - stdlib-only sandbox fallback
    openpyxl = None  # type: ignore[assignment]

try:
    import pypdf
    from pypdf.errors import PdfReadError
except ModuleNotFoundError:  # pragma: no cover - stdlib-only sandbox fallback
    pypdf = None  # type: ignore[assignment]

    class PdfReadError(Exception):  # type: ignore[no-redef]
        """Placeholder when pypdf is not installed."""

from aurex.dispater_ingest import FIELDS, MAX_ROWS, REQUIRED, TABLES, IngestError, _cell

MAX_PAGES = 40
MAX_SHEETS = 8
MAX_ZIP_ENTRIES = 256
MAX_COLUMNS = 64
MAX_UNCOMPRESSED = 4_000_000
MAX_PAGE_TEXT = 32_000
MAX_EDGE = 4000
MAX_PIXELS = 8_000_000
_DOCTYPE_OR_ENTITY = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
PDF_PROCESSOR = f"pypdf@{pypdf.__version__}" if pypdf is not None else "pypdf@NOT_AVAILABLE"
XLSX_PROCESSOR = f"openpyxl@{openpyxl.__version__}" if openpyxl is not None else "stdlib_ooxml_readonly"


def _pages_from_text(text: str, page_number: int, source_sha256: str) -> tuple[str, dict[str, str], list[dict[str, Any]]]:
    rows: dict[str, str] = {}
    provenance: list[dict[str, Any]] = []
    table = ""
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key == "table":
            if table:
                raise IngestError(f"page {page_number} contains multiple table labels")
            table = _cell(value)
            continue
        if not key:
            continue
        if key in rows:
            raise IngestError(f"page {page_number} contains duplicate field labels")
        cleaned = _cell(value)
        rows[key] = cleaned
        provenance.append(
            {
                "field": key,
                "value": cleaned,
                "qualification": "EXTRACTED",
                "method": "pdf_text",
                "processor": PDF_PROCESSOR,
                "page": page_number,
                "source_sha256": source_sha256,
                "inferred": False,
                "review_required": False,
            }
        )
    if table not in TABLES and table not in ("equipment", "labor"):
        raise IngestError(f"page {page_number} has no supported table label")
    return table, rows, provenance


def extract_pdf(raw: bytes, source_sha256: str) -> tuple[dict[str, list[dict[str, str]]], list[dict[str, Any]]]:
    if pypdf is None:
        raise IngestError("pypdf runtime unavailable (NOT_AVAILABLE)")
    try:
        reader = pypdf.PdfReader(io.BytesIO(raw))
        if reader.is_encrypted:
            raise IngestError("encrypted pdf rejected")
        pages = reader.pages
    except IngestError:
        raise
    except (PdfReadError, ValueError, TypeError) as exc:
        raise IngestError("malformed pdf rejected") from exc
    if len(pages) == 0 or len(pages) > MAX_PAGES:
        raise IngestError("pdf page count is outside the limit")
    tables: dict[str, list[dict[str, str]]] = {name: [] for name in (*TABLES, "equipment", "labor")}
    provenance: list[dict[str, Any]] = []
    for index, page in enumerate(pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            raise IngestError(f"page {index} could not be read") from exc
        if not text.strip():
            raise IngestError(
                f"page {index} has no extractable text; OCR runtime is not installed and the page was not interpreted"
            )
        if len(text) > MAX_PAGE_TEXT:
            raise IngestError(f"page {index} exceeds the extracted text limit")
        table, fields, fields_provenance = _pages_from_text(text, index, source_sha256)
        expected = REQUIRED[table]
        if any(not fields.get(key) for key in expected):
            raise IngestError(f"page {index} is missing a required field")
        record = {key: fields[key] for key in FIELDS[table] if key in fields}
        record["_row"] = str(index)
        tables[table].append(record)
        provenance.extend(fields_provenance)
    return tables, provenance


def extract_xlsx(
    raw: bytes, source_sha256: str = ""
) -> tuple[dict[str, list[dict[str, str]]], list[dict[str, Any]]]:
    """Legacy text-cell extraction, with the historical bounded-archive pre-scan.

    Kept for the established ``ingest_source(kind="xlsx")`` contract (text
    cells only; numeric money cells are rejected). Verified numeric and
    formula workbooks use ``extract_xlsx_reconcilable`` instead. The pre-scan
    adopts the recovery file ``06_dispater_documents.py`` bounds that do not
    change that contract: entry count, duplicate entries, case-insensitive
    macro/external-link parts, actually-read uncompressed size, and unsafe
    XML declarations, all checked before openpyxl parses anything.
    """
    if not isinstance(raw, bytes | bytearray):
        raise IngestError("xlsx source must be bytes")
    raw_bytes = bytes(raw)
    if len(raw_bytes) > MAX_UNCOMPRESSED:
        raise IngestError("xlsx compressed payload exceeds size limit")
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ZIP_ENTRIES or len({info.filename.casefold() for info in infos}) != len(infos):
                raise IngestError("spreadsheet archive has too many or duplicate entries")
            names = [info.filename for info in infos]
            if any(name.startswith("/") or ".." in name.split("/") or "\\" in name for name in names):
                raise IngestError("spreadsheet entry path is outside the workbook")
            if any("vbaproject" in name.casefold() for name in names):
                raise IngestError("spreadsheet macros are rejected")
            if any(name.casefold().startswith("xl/externallinks/") for name in names):
                raise IngestError("external workbook links are rejected")
            total = 0
            for info in infos:
                if info.is_dir():
                    continue
                if info.file_size > MAX_UNCOMPRESSED:
                    raise IngestError("spreadsheet entry exceeds the size limit")
                try:
                    with archive.open(info) as stream:
                        chunk = stream.read(MAX_UNCOMPRESSED + 1)
                except Exception as exc:
                    raise IngestError("xlsx is not a readable workbook") from exc
                if len(chunk) > MAX_UNCOMPRESSED:
                    raise IngestError("spreadsheet entry uncompressed size exceeds the limit")
                total += len(chunk)
                if total > MAX_UNCOMPRESSED:
                    raise IngestError("spreadsheet uncompressed size exceeds the limit")
                lowered = info.filename.casefold()
                if lowered.endswith((".xml", ".rels")) and (
                    b"\x00" in chunk or _DOCTYPE_OR_ENTITY.search(chunk)
                ):
                    raise IngestError("unsafe XML declarations or encoding are rejected")
    except (zipfile.BadZipFile, UnicodeError) as exc:
        raise IngestError("xlsx is not a readable workbook") from exc
    if openpyxl is None:
        raise IngestError("openpyxl runtime unavailable for legacy text-cell xlsx (NOT_AVAILABLE)")
    try:
        workbook = openpyxl.load_workbook(
            io.BytesIO(raw_bytes), read_only=True, data_only=False, keep_vba=False, keep_links=False
        )
    except Exception as exc:
        raise IngestError("malformed spreadsheet rejected") from exc
    try:
        if len(workbook.sheetnames) > MAX_SHEETS:
            raise IngestError("spreadsheet has too many sheets")
        tables: dict[str, list[dict[str, str]]] = {name: [] for name in (*TABLES, "equipment", "labor")}
        provenance: list[dict[str, Any]] = []
        for sheet_name in workbook.sheetnames:
            if sheet_name not in tables:
                raise IngestError(f"sheet {sheet_name} is not a supported table")
            sheet = workbook[sheet_name]
            if (sheet.max_column or 0) > MAX_COLUMNS or (sheet.max_row or 0) > MAX_ROWS + 1:
                raise IngestError("spreadsheet dimensions exceed the supported limits")
            rows = sheet.iter_rows(values_only=False, max_col=MAX_COLUMNS + 1)
            try:
                header = next(rows)
            except StopIteration as exc:
                raise IngestError(f"sheet {sheet_name} is empty") from exc
            columns = [
                str(getattr(cell, "value", None)).strip()
                if cell is not None and getattr(cell, "value", None) is not None
                else ""
                for cell in header
            ]
            populated = [column for column in columns if column]
            if len(populated) > MAX_COLUMNS:
                raise IngestError("spreadsheet exceeds the column limit")
            if len(populated) != len(set(populated)):
                raise IngestError(f"sheet {sheet_name} has duplicate columns")
            expected = REQUIRED[sheet_name]
            if any(key not in columns for key in expected):
                raise IngestError(f"sheet {sheet_name} is missing required columns")
            for index, row in enumerate(rows, start=2):
                if index - 1 > MAX_ROWS:
                    raise IngestError("spreadsheet exceeds the row limit")
                values = [getattr(cell, "value", None) if cell is not None else None for cell in row]
                coordinates = [
                    str(getattr(cell, "coordinate", "") or "") if cell is not None else ""
                    for cell in row
                ]
                if all(cell is None or str(cell).strip() == "" for cell in values):
                    continue
                if len(values) > MAX_COLUMNS and any(
                    value is not None and str(value).strip() != "" for value in values[MAX_COLUMNS:]
                ):
                    raise IngestError("spreadsheet exceeds the column limit")
                record: dict[str, str] = {}
                for key, cell, coordinate in zip(columns, values, coordinates, strict=False):
                    if key not in FIELDS[sheet_name] or cell is None:
                        continue
                    if isinstance(cell, bool | int | float):
                        raise IngestError(f"sheet {sheet_name} row {index} uses a numeric cell; money must be text")
                    text = str(cell)
                    if text.startswith("="):
                        text = "'" + text
                    cleaned = _cell(text)
                    record[key] = cleaned
                    provenance.append(
                        {
                            "field": key,
                            "value": cleaned,
                            "qualification": "EXTRACTED",
                            "method": "xlsx_cell",
                            "processor": XLSX_PROCESSOR,
                            "page": None,
                            "sheet": sheet_name,
                            "cell": coordinate,
                            "source_sha256": source_sha256,
                            "inferred": False,
                            "review_required": False,
                        }
                    )
                if any(not record.get(key) for key in expected):
                    raise IngestError(f"sheet {sheet_name} row {index} is missing a required value")
                record["_row"] = str(index)
                tables[sheet_name].append(record)
        return tables, provenance
    finally:
        workbook.close()


def _png_size(raw: bytes) -> tuple[int, int]:
    if len(raw) < 24 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise IngestError("malformed png rejected")
    width = int.from_bytes(raw[16:20], "big")
    height = int.from_bytes(raw[20:24], "big")
    if width <= 0 or height <= 0 or width > MAX_EDGE or height > MAX_EDGE or width * height > MAX_PIXELS:
        raise IngestError("image dimensions exceed the limit")
    return width, height


def _jpeg_size(raw: bytes) -> tuple[int, int]:
    if not raw.startswith(b"\xff\xd8"):
        raise IngestError("malformed jpeg rejected")
    index = 2
    while index + 8 < len(raw) and index < 200_000:
        if raw[index] != 0xFF:
            raise IngestError("malformed jpeg rejected")
        while index < len(raw) and raw[index] == 0xFF:
            index += 1
        if index >= len(raw):
            break
        marker = raw[index]
        index += 1
        if marker in (0xD8, 0xD9) or index + 2 > len(raw):
            continue
        length = int.from_bytes(raw[index : index + 2], "big")
        if length < 2:
            raise IngestError("malformed jpeg rejected")
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            if index + 7 > len(raw):
                raise IngestError("malformed jpeg rejected")
            height = int.from_bytes(raw[index + 3 : index + 5], "big")
            width = int.from_bytes(raw[index + 5 : index + 7], "big")
            if width <= 0 or height <= 0 or width > MAX_EDGE or height > MAX_EDGE or width * height > MAX_PIXELS:
                raise IngestError("image dimensions exceed the limit")
            return width, height
        index += length
    raise IngestError("jpeg dimensions were not found; the image was not interpreted")


def reject_unparsed_image(raw: bytes, kind: str) -> NoReturn:
    """Validate the image, then stop. No OCR runtime is invoked."""
    if kind == "png":
        _png_size(raw)
    elif kind == "jpeg":
        _jpeg_size(raw)
    else:
        raise IngestError("unsupported image type")
    raise IngestError("OCR runtime is not installed; the image was not interpreted")


def inspect_xlsx_workbook(raw: bytes, source_sha256: str = "") -> dict[str, Any]:
    from aurex.dispater_xlsx import inspect_xlsx_workbook as _inspect

    return _inspect(raw, source_sha256=source_sha256)


def extract_xlsx_reconcilable(
    raw: bytes, source_sha256: str = "", *, tenant_id: str | None = None
) -> tuple[dict[str, list[dict[str, str]]], list[dict[str, Any]], dict[str, Any]]:
    from aurex.dispater_xlsx import extract_xlsx_reconcilable as _extract

    return _extract(raw, source_sha256=source_sha256, tenant_id=tenant_id)
