"""Recovered, bounded OOXML Excel intelligence and deterministic formula verification.

Recovers workbook/worksheet relationship resolution, named-range inspection,
shared-formula translation, broken/missing/inconsistent formula diagnostics,
cell-level provenance, and bounded non-eval Decimal countercalculation from the
pinned DISPATER/ARGUS spreadsheet anchors without executing macros or external links.

Formula text, cached Excel values, and verified Decimal calculations are always
kept separate. Unsupported formulas, external links, and broken references stay
``UNKNOWN_HOLD`` and never fall back to cached values or model guesses.
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import zipfile
from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal, DecimalException, InvalidOperation, localcontext
from typing import Any
from xml.etree import ElementTree as ET

try:
    import openpyxl  # type: ignore[import-untyped]
    from openpyxl.formula.tokenizer import Tokenizer  # type: ignore[import-untyped]
    from openpyxl.formula.translate import Translator  # type: ignore[import-untyped]
    from openpyxl.utils import column_index_from_string, get_column_letter  # type: ignore[import-untyped]
    from openpyxl.worksheet.cell_range import CellRange  # type: ignore[import-untyped]
    _HAS_OPENPYXL = True
except ModuleNotFoundError:  # pragma: no cover - stdlib-only OOXML fallback
    openpyxl = None  # type: ignore[assignment]
    _HAS_OPENPYXL = False

    def column_index_from_string(col: str) -> int:
        idx = 0
        for ch in col.strip().upper():
            if not ("A" <= ch <= "Z"):
                raise ValueError(f"Invalid column letters: {col!r}")
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
        if idx <= 0:
            raise ValueError(f"Invalid column letters: {col!r}")
        return idx

    def get_column_letter(col_idx: int) -> str:
        if col_idx <= 0:
            raise ValueError(f"Invalid column index: {col_idx!r}")
        chars: list[str] = []
        n = col_idx
        while n > 0:
            n, rem = divmod(n - 1, 26)
            chars.append(chr(ord("A") + rem))
        return "".join(reversed(chars))

    class CellRange:  # type: ignore[no-redef]
        def __init__(self, range_string: str) -> None:
            parts = str(range_string or "").strip().split(":")
            if len(parts) != 2:
                raise ValueError(f"Invalid cell range: {range_string!r}")
            m1 = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})", parts[0].strip())
            m2 = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})", parts[1].strip())
            if not m1 or not m2:
                raise ValueError(f"Invalid cell range: {range_string!r}")
            c1, r1 = column_index_from_string(m1.group(1)), int(m1.group(2))
            c2, r2 = column_index_from_string(m2.group(1)), int(m2.group(2))
            self.min_col, self.max_col = min(c1, c2), max(c1, c2)
            self.min_row, self.max_row = min(r1, r2), max(r1, r2)

        def __contains__(self, coord: object) -> bool:
            if not isinstance(coord, str):
                return False
            m = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})", coord.strip())
            if not m:
                return False
            c, r = column_index_from_string(m.group(1)), int(m.group(2))
            return self.min_col <= c <= self.max_col and self.min_row <= r <= self.max_row

    class _StdlibTok:
        __slots__ = ("value", "type", "subtype")

        def __init__(self, value: str, tok_type: str, subtype: str = "") -> None:
            self.value = value
            self.type = tok_type
            self.subtype = subtype

    class Tokenizer:  # type: ignore[no-redef]
        """Deterministic bounded Excel formula tokenizer for stdlib-only environments."""

        def __init__(self, formula: str) -> None:
            s = str(formula or "").strip()
            if s.startswith("="):
                s = s[1:]
            self.items: list[_StdlibTok] = []
            i = 0
            n = len(s)
            prev_is_val = False
            func_depth = 0
            paren_stack: list[str] = []
            while i < n:
                ch = s[i]
                if ch.isspace():
                    i += 1
                    continue
                if ch == '"':
                    raise ValueError("String literal in numeric formula requires openpyxl")
                if ch in ("+", "-") and not prev_is_val:
                    self.items.append(_StdlibTok(ch, "OPERATOR-PREFIX", ""))
                    i += 1
                    prev_is_val = False
                    continue
                if ch in ("+", "-", "*", "/"):
                    self.items.append(_StdlibTok(ch, "OPERATOR-INFIX", ""))
                    i += 1
                    prev_is_val = False
                    continue
                if ch == ",":
                    self.items.append(_StdlibTok(",", "SEP", "ARG"))
                    i += 1
                    prev_is_val = False
                    continue
                if ch == "(":
                    paren_stack.append("PAREN")
                    self.items.append(_StdlibTok("(", "PAREN", "OPEN"))
                    i += 1
                    prev_is_val = False
                    continue
                if ch == ")":
                    kind = paren_stack.pop() if paren_stack else "PAREN"
                    if kind == "FUNC":
                        func_depth = max(0, func_depth - 1)
                        self.items.append(_StdlibTok(")", "FUNC", "CLOSE"))
                    else:
                        self.items.append(_StdlibTok(")", "PAREN", "CLOSE"))
                    i += 1
                    prev_is_val = True
                    continue
                if ch == "#":
                    m_err = re.match(r"#[A-Za-z0-9/!?]+!?", s[i:])
                    if not m_err:
                        raise ValueError("Malformed error token")
                    self.items.append(_StdlibTok(m_err.group(0), "OPERAND", "ERROR"))
                    i += len(m_err.group(0))
                    prev_is_val = True
                    continue
                if ch.isdigit() or ch == ".":
                    m_num = re.match(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", s[i:])
                    if not m_num:
                        raise ValueError("Malformed numeric token")
                    self.items.append(_StdlibTok(m_num.group(0), "OPERAND", "NUMBER"))
                    i += len(m_num.group(0))
                    prev_is_val = True
                    continue
                m_func = re.match(r"([A-Za-z_][A-Za-z0-9_.]*)\(", s[i:])
                if m_func:
                    paren_stack.append("FUNC")
                    func_depth += 1
                    self.items.append(_StdlibTok(m_func.group(0), "FUNC", "OPEN"))
                    i += len(m_func.group(0))
                    prev_is_val = False
                    continue
                m_ref = re.match(
                    r"(?:(?:'[^']+'|[A-Za-z0-9_. -]+)!)?\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}(?::\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})?|[A-Za-z_][A-Za-z0-9_.]*",
                    s[i:],
                )
                if m_ref:
                    self.items.append(_StdlibTok(m_ref.group(0).strip(), "OPERAND", "RANGE"))
                    i += len(m_ref.group(0))
                    prev_is_val = True
                    continue
                raise ValueError(f"Unsupported formula character at index {i}")

    class Translator:  # type: ignore[no-redef]
        def __init__(self, formula: str, origin: str) -> None:
            self.formula = formula
            self.origin = origin

        def translate_formula(self, dest: str) -> str:
            oc, orow = _split_coord(_norm_addr(self.origin))
            dc, drow = _split_coord(_norm_addr(dest))
            dc_off = column_index_from_string(dc) - column_index_from_string(oc)
            dr_off = drow - orow

            def _shift(match: re.Match[str]) -> str:
                prefix = match.group(1) or ""
                c_abs = match.group(2) == "$"
                c_str = match.group(3)
                r_abs = match.group(4) == "$"
                r_num = int(match.group(5))
                new_c = c_str if c_abs else get_column_letter(column_index_from_string(c_str) + dc_off)
                new_r = r_num if r_abs else (r_num + dr_off)
                if new_r <= 0:
                    raise ValueError("Translated row out of bounds")
                return f"{prefix}{'$' if c_abs else ''}{new_c}{'$' if r_abs else ''}{new_r}"

            return re.sub(
                r"((?:(?:'[^']+'|[A-Za-z0-9_.-]+)!)? )?(\$?)([A-Za-z]{1,3})(\$?)([1-9][0-9]{0,6})".replace(" ", ""),
                _shift,
                self.formula,
            )

from aurex.dispater_ingest import FIELDS, REQUIRED, TABLES, IngestError, _cell

MAIN_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
XLSX_PROCESSOR = f"openpyxl@{openpyxl.__version__}" if openpyxl is not None else "stdlib_ooxml_readonly"

MAX_ZIP_ENTRIES = 512
MAX_UNCOMPRESSED_BYTES = 4_000_000
MAX_SHEETS = 16
MAX_CELLS_PER_SHEET = 20_000
MAX_FORMULAS = 2_000
MAX_FORMULA_LEN = 4096
MAX_TOKENS = 128
MAX_EVAL_STEPS = 2_000
MAX_EVAL_DEPTH = 32
MAX_RANGE_CELLS = 2_000

_EXCEL_ERRORS = frozenset({"#REF!", "#NAME?", "#VALUE!", "#DIV/0!", "#N/A", "#NUM!", "#NULL!"})
_VOLATILE_FUNCS = frozenset({"TODAY", "NOW", "RAND", "RANDBETWEEN", "OFFSET", "INDIRECT", "CELL", "INFO"})
_SAFE_FUNCS = frozenset({"SUM", "ROUND", "MIN", "MAX", "ABS"})
_MONEY_FIELDS = frozenset(
    {
        "amount",
        "billable_hours",
        "standby_hours",
        "invoiced_hours",
        "approved_hours",
        "billed_hours",
        "overtime_hours",
        "standby_rate",
        "overtime_rate",
    }
)
# Date fields are ISO text in every admitted synthetic fixture. The scanner does
# not read cell number formats, so a numeric Excel serial cannot be told apart
# from a plain number; serial dates are rejected instead of guessed.
_DATE_FIELDS = frozenset({"date", "start", "end", "service_date", "due_date", "as_of"})
_LITERAL_CELL_TYPES = frozenset({"n", "s", "str", "inlineStr"})
_CELL_REF_RE = re.compile(r"(?:(?:'([^']+)'|([A-Za-z0-9_ .-]+))!)?(\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})\Z")
_RANGE_REF_RE = re.compile(
    r"(?:(?:'([^']+)'|([A-Za-z0-9_ .-]+))!)?(\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6}):(\$?[A-Za-z]{1,3}\$?[1-9][0-9]{0,6})\Z"
)
_ADDR_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})\Z")
_DOCTYPE_OR_ENTITY = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


class _HoldFormula(Exception):
    """Raised when a formula or reference cannot be deterministically verified."""


def _local_tag(element: ET.Element) -> str:
    tag = element.tag
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _attr(element: ET.Element, name: str, default: str | None = None) -> str | None:
    if name in element.attrib:
        return element.attrib[name]
    for key, value in element.attrib.items():
        if key.endswith("}" + name):
            return value
    return default


def _parse_xml_bytes(raw: bytes) -> ET.Element:
    if _DOCTYPE_OR_ENTITY.search(raw):
        raise IngestError("unsafe XML declarations are rejected")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise IngestError("malformed OOXML XML entry") from exc


def _read_bounded_zip(raw: bytes) -> dict[str, bytes]:
    if not isinstance(raw, bytes | bytearray):
        raise IngestError("xlsx source must be bytes")
    if len(raw) > MAX_UNCOMPRESSED_BYTES:
        raise IngestError("xlsx compressed payload exceeds size limit")
    try:
        archive = zipfile.ZipFile(io.BytesIO(bytes(raw)))
    except (zipfile.BadZipFile, UnicodeError, ValueError) as exc:
        raise IngestError("xlsx is not a readable workbook") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise IngestError("xlsx entry count exceeds limit")
        names = [info.filename for info in infos]
        if len(set(names)) != len(names) or len({name.casefold() for name in names}) != len(names):
            raise IngestError("duplicate spreadsheet entry")
        if any(name.startswith("/") or ".." in name.split("/") or "\\" in name for name in names):
            raise IngestError("spreadsheet entry path is outside the workbook")
        if any("vbaproject" in name.casefold() for name in names):
            raise IngestError("spreadsheet macros are rejected")
        total = 0
        entries: dict[str, bytes] = {}
        for info in infos:
            if info.is_dir():
                continue
            if info.file_size > MAX_UNCOMPRESSED_BYTES:
                raise IngestError("spreadsheet entry exceeds the size limit")
            try:
                with archive.open(info) as stream:
                    chunk = stream.read(MAX_UNCOMPRESSED_BYTES + 1)
            except Exception as exc:
                raise IngestError("xlsx is not a readable workbook") from exc
            if len(chunk) > MAX_UNCOMPRESSED_BYTES:
                raise IngestError("spreadsheet entry uncompressed size exceeds limit")
            total += len(chunk)
            if total > MAX_UNCOMPRESSED_BYTES:
                raise IngestError("spreadsheet uncompressed size exceeds the limit")
            if info.filename.casefold().endswith((".xml", ".rels")) and (
                b"\x00" in chunk or _DOCTYPE_OR_ENTITY.search(chunk)
            ):
                raise IngestError("unsafe XML declarations or encoding")
            entries[info.filename] = chunk
        return entries


def _norm_addr(addr: str) -> str:
    m = _ADDR_RE.fullmatch(addr.strip())
    if not m:
        raise _HoldFormula("UNSUPPORTED_REFERENCE")
    col, row_str = m.group(1).upper(), m.group(2)
    if column_index_from_string(col) > 16384 or int(row_str) > 1048576:
        raise _HoldFormula("REFERENCE_BOUNDS")
    return f"{col}{int(row_str)}"


def _split_coord(coord: str) -> tuple[str, int]:
    m = _ADDR_RE.fullmatch(coord)
    if not m:
        raise _HoldFormula("UNSUPPORTED_REFERENCE")
    return m.group(1).upper(), int(m.group(2))


def _to_decimal(text: str) -> Decimal:
    cleaned = text.strip()
    if not cleaned or len(cleaned) > 80:
        raise _HoldFormula("NONNUMERIC_VALUE")
    try:
        dec = Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:
        raise _HoldFormula("NONNUMERIC_VALUE") from exc
    if not dec.is_finite() or (dec and abs(dec.adjusted()) > 100):
        raise _HoldFormula("NUMBER_BOUNDS")
    return dec if dec else Decimal(0)


def _literal_money_text(text: str) -> str:
    """Normalize a literal numeric money/hours cell without inventing cents.

    The OOXML ``<v>`` text is parsed as ``Decimal`` (never ``float``). A value
    that is negative, is not exact to the cent, or exceeds the ``parse_money``
    bound is rejected at ingestion instead of being rounded or sanitized into
    a downstream string the engine would reject.
    """
    try:
        dec = _to_decimal(text)
    except _HoldFormula as exc:
        raise IngestError("numeric money cell is not a bounded Decimal amount") from exc
    if dec < 0:
        raise IngestError("numeric money cell must be nonnegative")
    if dec >= Decimal(1_000_000_000):
        raise IngestError("numeric money cell exceeds the supported amount bound")
    cents = dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if dec != cents:
        raise IngestError("numeric money cell must be exact Decimal cents")
    return f"{cents:.2f}"


def _resolve_target(base_dir: str, target: str) -> str | None:
    cleaned = target.replace("\\", "/")
    if cleaned.startswith("/"):
        norm = posixpath.normpath(cleaned.lstrip("/"))
    else:
        norm = posixpath.normpath(posixpath.join(base_dir, cleaned))
    if norm.startswith("..") or "/../" in norm:
        return None
    return norm


def _parse_shared_strings(entries: dict[str, bytes]) -> list[str]:
    raw_ss = entries.get("xl/sharedStrings.xml")
    if not raw_ss:
        return []
    root = _parse_xml_bytes(raw_ss)
    strings: list[str] = []
    for si in root:
        if _local_tag(si) != "si":
            continue
        parts: list[str] = []
        for elem in si.iter():
            if _local_tag(elem) == "t" and elem.text:
                parts.append(elem.text)
        strings.append("".join(parts))
        if len(strings) > MAX_CELLS_PER_SHEET * 4:
            raise IngestError("sharedStrings exceeds entry limit")
    return strings


def _parse_defined_names(
    wb_root: ET.Element, sheet_names: set[str], ordered_sheets: list[str]
) -> tuple[list[dict[str, Any]], dict[tuple[str | None, str], tuple[str, str, bool]]]:
    """Parse workbook definedNames and resolve simple single-cell or range targets."""
    records: list[dict[str, Any]] = []
    lookup: dict[tuple[str | None, str], tuple[str, str, bool]] = {}
    defined_el = next((el for el in wb_root if _local_tag(el) == "definedNames"), None)
    if defined_el is None:
        return records, lookup
    for child in defined_el:
        if _local_tag(child) != "definedName":
            continue
        name = (_attr(child, "name", "") or "").strip()
        expr = (child.text or "").strip()
        local_id_raw = _attr(child, "localSheetId")
        local_sheet: str | None = None
        if local_id_raw is not None and local_id_raw.isdigit():
            idx = int(local_id_raw)
            if 0 <= idx < len(ordered_sheets):
                local_sheet = ordered_sheets[idx]
        status = "UNRESOLVED"
        target_sheet: str | None = None
        target_ref: str | None = None
        is_range = False
        if not expr or any(err in expr for err in _EXCEL_ERRORS):
            status = "BROKEN_REFERENCE"
        elif "[" in expr or "]" in expr:
            status = "EXTERNAL_LINK_REFUSED"
        else:
            m_range = _RANGE_REF_RE.fullmatch(expr)
            m_cell = _CELL_REF_RE.fullmatch(expr)
            if m_range:
                sh = m_range.group(1) or m_range.group(2) or local_sheet
                if sh and sh in sheet_names:
                    try:
                        c1 = _norm_addr(m_range.group(3))
                        c2 = _norm_addr(m_range.group(4))
                        target_sheet, target_ref, is_range = sh, f"{c1}:{c2}", True
                        status = "RESOLVED"
                    except _HoldFormula:
                        status = "BROKEN_REFERENCE"
                else:
                    status = "BROKEN_REFERENCE"
            elif m_cell:
                sh = m_cell.group(1) or m_cell.group(2) or local_sheet
                if sh and sh in sheet_names:
                    try:
                        c1 = _norm_addr(m_cell.group(3))
                        target_sheet, target_ref, is_range = sh, c1, False
                        status = "RESOLVED"
                    except _HoldFormula:
                        status = "BROKEN_REFERENCE"
                else:
                    status = "BROKEN_REFERENCE"
        records.append(
            {
                "name": name,
                "local_sheet": local_sheet,
                "raw_expression": expr,
                "status": status,
                "target_sheet": target_sheet,
                "target_ref": target_ref,
                "is_range": is_range,
            }
        )
        if status == "RESOLVED" and target_sheet and target_ref and name:
            lookup[(local_sheet, name.casefold())] = (target_sheet, target_ref, is_range)
    return records, lookup


def _parse_sheet_xml(
    xml_bytes: bytes, shared_strings: list[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, list[tuple[str, str, str | None]]], dict[str, int]]:
    root = _parse_xml_bytes(xml_bytes)
    cells: dict[str, dict[str, Any]] = {}
    masters: dict[str, list[tuple[str, str, str | None]]] = defaultdict(list)
    metrics = {
        "merged_ranges": 0,
        "hidden_rows": 0,
        "hidden_columns": 0,
        "data_validations": 0,
        "conditional_formats": 0,
    }
    for elem in root.iter():
        tag = _local_tag(elem)
        if tag == "mergeCell":
            metrics["merged_ranges"] += 1
        elif tag == "dataValidation":
            metrics["data_validations"] += 1
        elif tag == "conditionalFormatting":
            metrics["conditional_formats"] += 1
        elif tag == "row" and _attr(elem, "hidden") in ("1", "true"):
            metrics["hidden_rows"] += 1
        elif tag == "col" and _attr(elem, "hidden") in ("1", "true"):
            metrics["hidden_columns"] += 1
        elif tag == "c":
            if len(cells) >= MAX_CELLS_PER_SHEET:
                raise IngestError("sheet exceeds cell budget")
            coord_raw = _attr(elem, "r", "") or ""
            if not coord_raw:
                raise IngestError("cell missing address coordinate")
            try:
                coord = _norm_addr(coord_raw)
            except _HoldFormula as exc:
                raise IngestError("invalid cell coordinate") from exc
            if coord in cells:
                raise IngestError(f"duplicate cell {coord}")
            ctype = _attr(elem, "t", "n") or "n"
            f_el = next((ch for ch in elem if _local_tag(ch) == "f"), None)
            v_el = next((ch for ch in elem if _local_tag(ch) == "v"), None)
            is_el = next((ch for ch in elem if _local_tag(ch) == "is"), None)
            cached_raw: str | None = v_el.text if v_el is not None else None
            display_val: str | None = cached_raw
            if ctype == "s":
                if not cached_raw or not re.fullmatch(r"[0-9]{1,9}", cached_raw):
                    raise IngestError(f"invalid shared string at {coord}")
                idx = int(cached_raw)
                if idx >= len(shared_strings):
                    raise IngestError(f"missing shared string at {coord}")
                display_val = shared_strings[idx]
            elif ctype == "inlineStr" and is_el is not None:
                display_val = "".join(t.text or "" for t in is_el.iter() if _local_tag(t) == "t")
            formula_raw: str | None = None
            formula_type: str | None = None
            shared_si: str | None = None
            shared_ref: str | None = None
            if f_el is not None:
                formula_type = _attr(f_el, "t", "normal") or "normal"
                shared_si = _attr(f_el, "si")
                shared_ref = _attr(f_el, "ref")
                formula_raw = (f_el.text or "").strip()
                if formula_type == "shared" and formula_raw and shared_si is not None:
                    masters[shared_si].append((coord, formula_raw, shared_ref))
            cells[coord] = {
                "coord": coord,
                "type": ctype,
                "cached_raw": cached_raw,
                "value": display_val,
                "has_formula": f_el is not None,
                "formula_type": formula_type,
                "formula_raw": formula_raw,
                "shared_si": shared_si,
                "shared_ref": shared_ref,
            }
    return cells, masters, metrics


class _WorkbookEvaluator:
    """Bounded, non-eval Decimal formula evaluator across resolved workbook sheets."""

    def __init__(
        self,
        sheets_cells: dict[str, dict[str, dict[str, Any]]],
        resolved_formulas: dict[tuple[str, str], tuple[str | None, str | None]],
        named_lookup: dict[tuple[str | None, str], tuple[str, str, bool]],
    ) -> None:
        self.sheets_cells = sheets_cells
        self.resolved_formulas = resolved_formulas
        self.named_lookup = named_lookup
        self.memo: dict[tuple[str, str], Decimal] = {}
        self.stack: set[tuple[str, str]] = set()
        self.steps = 0

    def _resolve_named(self, sheet: str, name: str) -> tuple[str, str, bool] | None:
        key = name.casefold()
        return self.named_lookup.get((sheet, key)) or self.named_lookup.get((None, key))

    def _expand_range(self, sheet: str, ref: str) -> list[Decimal]:
        c1, c2 = ref.split(":", 1)
        col1, row1 = _split_coord(c1)
        col2, row2 = _split_coord(c2)
        idx1, idx2 = column_index_from_string(col1), column_index_from_string(col2)
        r_lo, r_hi = min(row1, row2), max(row1, row2)
        c_lo, c_hi = min(idx1, idx2), max(idx1, idx2)
        if (r_hi - r_lo + 1) * (c_hi - c_lo + 1) > MAX_RANGE_CELLS:
            raise _HoldFormula("RANGE_BUDGET")
        values: list[Decimal] = []
        sheet_map = self.sheets_cells.get(sheet)
        if sheet_map is None:
            raise _HoldFormula("UNKNOWN_SHEET")
        for r in range(r_lo, r_hi + 1):
            for c_idx in range(c_lo, c_hi + 1):
                coord = f"{get_column_letter(c_idx)}{r}"
                if coord in sheet_map:
                    values.append(self.cell_value(sheet, coord))
        if not values:
            raise _HoldFormula("EMPTY_RANGE")
        return values

    def cell_value(self, sheet: str, coord: str) -> Decimal:
        coord = _norm_addr(coord)
        self.steps += 1
        if self.steps > MAX_EVAL_STEPS or len(self.stack) >= MAX_EVAL_DEPTH:
            raise _HoldFormula("DEPENDENCY_BUDGET")
        key = (sheet, coord)
        if key in self.memo:
            return self.memo[key]
        if key in self.stack:
            raise _HoldFormula("CIRCULAR_REFERENCE")
        sheet_map = self.sheets_cells.get(sheet)
        if sheet_map is None or coord not in sheet_map:
            raise _HoldFormula("BLANK_OR_MISSING_INPUT")
        cell = sheet_map[coord]
        ctype = cell["type"]
        if ctype == "e" or (cell["value"] in _EXCEL_ERRORS):
            raise _HoldFormula(f"BROKEN_REFERENCE:{cell['value'] or 'ERROR'}")
        self.stack.add(key)
        try:
            if cell["has_formula"]:
                expr, hold_reason = self.resolved_formulas[key]
                if hold_reason is not None or expr is None:
                    raise _HoldFormula(hold_reason or "UNRESOLVED_FORMULA")
                val = self.evaluate_expression(sheet, expr)
            else:
                if ctype != "n" or cell["cached_raw"] is None:
                    raise _HoldFormula("NONNUMERIC_OR_ERROR_INPUT")
                val = _to_decimal(str(cell["cached_raw"]))
            if not val.is_finite() or (val and abs(val.adjusted()) > 100):
                raise _HoldFormula("NUMBER_BOUNDS")
            self.memo[key] = val
            return val
        finally:
            self.stack.remove(key)

    def _resolve_operand_range(self, current_sheet: str, token_val: str) -> Decimal | list[Decimal]:
        val = token_val.strip()
        if "[" in val or "]" in val:
            raise _HoldFormula("EXTERNAL_LINK_REFUSED")
        if any(err in val for err in _EXCEL_ERRORS):
            raise _HoldFormula("BROKEN_REFERENCE")
        m_range = _RANGE_REF_RE.fullmatch(val)
        if m_range:
            sh = m_range.group(1) or m_range.group(2) or current_sheet
            if sh not in self.sheets_cells:
                raise _HoldFormula("UNKNOWN_SHEET")
            return self._expand_range(sh, f"{_norm_addr(m_range.group(3))}:{_norm_addr(m_range.group(4))}")
        m_cell = _CELL_REF_RE.fullmatch(val)
        if m_cell:
            sh = m_cell.group(1) or m_cell.group(2) or current_sheet
            if sh not in self.sheets_cells:
                raise _HoldFormula("UNKNOWN_SHEET")
            return self.cell_value(sh, m_cell.group(3))
        named = self._resolve_named(current_sheet, val)
        if named is not None:
            target_sh, target_ref, is_range = named
            if is_range:
                return self._expand_range(target_sh, target_ref)
            return self.cell_value(target_sh, target_ref)
        raise _HoldFormula("UNRESOLVED_NAME_OR_REFERENCE")

    def evaluate_expression(self, current_sheet: str, expr: str) -> Decimal:
        if not expr or len(expr) > MAX_FORMULA_LEN:
            raise _HoldFormula("FORMULA_BUDGET")
        if "[" in expr or "]" in expr:
            raise _HoldFormula("EXTERNAL_LINK_REFUSED")
        if any(err in expr for err in _EXCEL_ERRORS):
            raise _HoldFormula("BROKEN_REFERENCE")
        try:
            tokens = [t for t in Tokenizer("=" + expr.lstrip("=")).items if t.type != "WHITE-SPACE"]
        except Exception as exc:
            raise _HoldFormula("FORMULA_SYNTAX") from exc
        if not tokens or len(tokens) > MAX_TOKENS:
            raise _HoldFormula("TOKEN_BUDGET")

        pos = 0

        def parse_expr(min_prec: int = 0, depth: int = 0) -> Decimal:
            nonlocal pos
            if depth > MAX_EVAL_DEPTH or pos >= len(tokens):
                raise _HoldFormula("EXPRESSION_SYNTAX")
            tok = tokens[pos]
            pos += 1
            if tok.type == "OPERATOR-PREFIX" and tok.value in ("+", "-"):
                left = parse_expr(3, depth + 1)
                if tok.value == "-":
                    left = -left
            elif tok.type == "PAREN" and tok.subtype == "OPEN":
                left = parse_expr(0, depth + 1)
                if pos >= len(tokens) or tokens[pos].type != "PAREN" or tokens[pos].subtype != "CLOSE":
                    raise _HoldFormula("PAREN_SYNTAX")
                pos += 1
            elif tok.type == "OPERAND" and tok.subtype == "NUMBER":
                left = _to_decimal(tok.value)
            elif tok.type == "OPERAND" and tok.subtype == "RANGE":
                resolved = self._resolve_operand_range(current_sheet, tok.value)
                if isinstance(resolved, list):
                    raise _HoldFormula("UNEXPECTED_RANGE")
                left = resolved
            elif tok.type == "OPERAND" and tok.subtype == "ERROR":
                raise _HoldFormula(f"BROKEN_REFERENCE:{tok.value}")
            elif tok.type == "FUNC" and tok.subtype == "OPEN":
                fname = tok.value.rstrip("(").upper().removeprefix("_XLFN.").removeprefix("_XLWS.")
                if fname in _VOLATILE_FUNCS:
                    raise _HoldFormula(f"VOLATILE_FUNCTION:{fname}")
                if fname not in _SAFE_FUNCS:
                    raise _HoldFormula(f"UNSUPPORTED_FUNCTION:{fname}")
                args: list[Decimal | list[Decimal]] = []
                if pos < len(tokens) and not (tokens[pos].type == "FUNC" and tokens[pos].subtype == "CLOSE"):
                    while True:
                        if pos >= len(tokens):
                            raise _HoldFormula("PAREN_SYNTAX")
                        # Check if a single argument is a standalone range token
                        cur = tokens[pos]
                        next_is_sep_or_close = (
                            pos + 1 < len(tokens)
                            and (
                                (tokens[pos + 1].type == "SEP" and tokens[pos + 1].subtype == "ARG")
                                or (tokens[pos + 1].type == "FUNC" and tokens[pos + 1].subtype == "CLOSE")
                            )
                        )
                        if cur.type == "OPERAND" and cur.subtype == "RANGE" and next_is_sep_or_close:
                            pos += 1
                            args.append(self._resolve_operand_range(current_sheet, cur.value))
                        else:
                            args.append(parse_expr(0, depth + 1))
                        if pos < len(tokens) and tokens[pos].type == "SEP" and tokens[pos].subtype == "ARG":
                            pos += 1
                            continue
                        break
                if pos >= len(tokens) or tokens[pos].type != "FUNC" or tokens[pos].subtype != "CLOSE":
                    raise _HoldFormula("PAREN_SYNTAX")
                pos += 1
                left = _eval_safe_func(fname, args)
            else:
                raise _HoldFormula("UNSUPPORTED_TOKEN")

            while pos < len(tokens):
                op = tokens[pos]
                prec = {"+": 1, "-": 1, "*": 2, "/": 2}.get(op.value, 0)
                if op.type != "OPERATOR-INFIX" or prec <= min_prec:
                    break
                pos += 1
                right = parse_expr(prec, depth + 1)
                if op.value == "+":
                    left += right
                elif op.value == "-":
                    left -= right
                elif op.value == "*":
                    left *= right
                elif op.value == "/":
                    if right == 0:
                        raise _HoldFormula("DIVISION_BY_ZERO")
                    left /= right
                if not left.is_finite() or (left and abs(left.adjusted()) > 100):
                    raise _HoldFormula("NUMBER_BOUNDS")
            return left

        with localcontext() as ctx:
            ctx.prec = 40
            res = parse_expr()
            if pos != len(tokens):
                raise _HoldFormula("TRAILING_TOKEN")
            return res


def _eval_safe_func(fname: str, args: list[Decimal | list[Decimal]]) -> Decimal:
    flat: list[Decimal] = []
    for item in args:
        if isinstance(item, list):
            flat.extend(item)
        else:
            flat.append(item)
    if fname == "SUM":
        if not flat:
            raise _HoldFormula("EMPTY_ARGS")
        return sum(flat, Decimal("0"))
    if fname == "MIN":
        if not flat:
            raise _HoldFormula("EMPTY_ARGS")
        return min(flat)
    if fname == "MAX":
        if not flat:
            raise _HoldFormula("EMPTY_ARGS")
        return max(flat)
    if fname == "ABS":
        if len(args) != 1 or isinstance(args[0], list):
            raise _HoldFormula("INVALID_ARGS")
        return abs(args[0])
    if fname == "ROUND":
        if len(args) != 2 or isinstance(args[0], list) or isinstance(args[1], list):
            raise _HoldFormula("INVALID_ARGS")
        digits = int(args[1])
        if args[1] != Decimal(digits) or not -6 <= digits <= 6:
            raise _HoldFormula("INVALID_ROUND_DIGITS")
        quant = Decimal(10) ** (-digits)
        return args[0].quantize(quant, rounding=ROUND_HALF_UP)
    raise _HoldFormula(f"UNSUPPORTED_FUNCTION:{fname}")


def _normalize_row_formula(formula: str, coord: str) -> str | None:
    col, _ = _split_coord(coord)
    try:
        return str(Translator("=" + formula.lstrip("="), origin=coord).translate_formula(f"{col}1"))
    except Exception:
        return None


def inspect_xlsx_workbook(raw: bytes, source_sha256: str = "") -> dict[str, Any]:
    """Inspect OOXML workbook relationships, named ranges, shared/broken/missing/inconsistent formulas.

    Macros and external workbook links are never executed. Cached formula values
    and verified Decimal calculations are recorded separately.
    """
    entries = _read_bounded_zip(raw)
    actual_digest = hashlib.sha256(raw).hexdigest()
    if source_sha256 and source_sha256 != actual_digest:
        raise IngestError("workbook digest mismatch")
    source_sha256 = actual_digest
    if "xl/workbook.xml" not in entries:
        raise IngestError("xlsx is missing xl/workbook.xml")

    # Confirm openpyxl can also open the workbook read-only without macros when installed.
    if openpyxl is not None:
        try:
            wb_openpyxl = openpyxl.load_workbook(
                io.BytesIO(bytes(raw)), read_only=True, data_only=False, keep_vba=False, keep_links=False
            )
            wb_openpyxl.close()
        except Exception as exc:
            raise IngestError("malformed spreadsheet rejected") from exc

    wb_root = _parse_xml_bytes(entries["xl/workbook.xml"])
    rels_bytes = entries.get("xl/_rels/workbook.xml.rels")
    rels_root = _parse_xml_bytes(rels_bytes) if rels_bytes else None

    rel_targets: dict[str, str] = {}
    relationship_ids: set[str] = set()
    external_links: list[dict[str, str]] = []
    if rels_root is not None:
        for rel in rels_root:
            if _local_tag(rel) != "Relationship":
                continue
            rid = _attr(rel, "Id", "") or ""
            if not rid or rid in relationship_ids:
                raise IngestError("missing or duplicate workbook relationship id")
            relationship_ids.add(rid)
            target = _attr(rel, "Target", "") or ""
            mode = _attr(rel, "TargetMode", "") or ""
            rtype = (_attr(rel, "Type", "") or "").rsplit("/", 1)[-1]
            if mode.casefold() == "external" or "externallink" in rtype.casefold():
                external_links.append({"rel_id": rid, "type": rtype, "target": target[:256]})
                continue
            resolved = _resolve_target("xl", target)
            if resolved and rid:
                rel_targets[rid] = resolved

    for name in sorted(entries):
        if name.casefold().startswith("xl/externallinks/"):
            external_links.append({"rel_id": "", "type": "externalLinkPart", "target": name})

    calc_pr = next((el for el in wb_root if _local_tag(el) == "calcPr"), None)
    wb_pr = next((el for el in wb_root if _local_tag(el) == "workbookPr"), None)
    styles_count = 0
    custom_num_fmts = 0
    if "xl/styles.xml" in entries:
        styles_root = _parse_xml_bytes(entries["xl/styles.xml"])
        cell_xfs = next((el for el in styles_root if _local_tag(el) == "cellXfs"), None)
        num_fmts = next((el for el in styles_root if _local_tag(el) == "numFmts"), None)
        if cell_xfs is not None:
            styles_count = len(cell_xfs)
        if num_fmts is not None:
            custom_num_fmts = len(num_fmts)

    sheets_el = next((el for el in wb_root if _local_tag(el) == "sheets"), None)
    sheet_nodes = [el for el in (sheets_el if sheets_el is not None else []) if _local_tag(el) == "sheet"]
    if not sheet_nodes or len(sheet_nodes) > MAX_SHEETS:
        raise IngestError("spreadsheet sheet count is outside limits")

    worksheets: list[dict[str, Any]] = []
    ordered_sheet_names: list[str] = []
    seen_names: Counter[str] = Counter()
    for node in sheet_nodes:
        sname = (_attr(node, "name", "") or "")[:128]
        seen_names[sname.casefold()] += 1
        ordered_sheet_names.append(sname)

    shared_strings = _parse_shared_strings(entries)
    sheets_cells: dict[str, dict[str, dict[str, Any]]] = {}
    sheets_masters: dict[str, dict[str, list[tuple[str, str, str | None]]]] = {}
    broken_references: list[dict[str, Any]] = []
    feature_totals = Counter[str]()

    for node in sheet_nodes:
        sname = (_attr(node, "name", "") or "")[:128]
        sid = _attr(node, "sheetId", "") or ""
        rid = _attr(node, "id", "") or ""
        state = _attr(node, "state", "visible") or "visible"
        target_path = rel_targets.get(rid)
        rel_status = "RESOLVED"
        if not target_path or target_path not in entries or seen_names[sname.casefold()] != 1:
            rel_status = "BROKEN_RELATIONSHIP"
            broken_references.append(
                {
                    "kind": "WORKSHEET_RELATIONSHIP",
                    "sheet": sname,
                    "cell": None,
                    "detail": f"Unresolved or duplicate worksheet relationship (rel_id={rid})",
                }
            )
        else:
            # Check worksheet-level .rels for external hyperlinks/links (read-only).
            ws_rels_path = posixpath.join(
                posixpath.dirname(target_path), "_rels", posixpath.basename(target_path) + ".rels"
            )
            if ws_rels_path in entries:
                ws_rels = _parse_xml_bytes(entries[ws_rels_path])
                for rel in ws_rels:
                    if _local_tag(rel) == "Relationship" and _attr(rel, "TargetMode") == "External":
                        external_links.append(
                            {
                                "rel_id": _attr(rel, "Id", "") or "",
                                "type": "worksheet_external",
                                "target": (_attr(rel, "Target", "") or "")[:256],
                            }
                        )
            cells, masters, metrics = _parse_sheet_xml(entries[target_path], shared_strings)
            sheets_cells[sname] = cells
            sheets_masters[sname] = masters
            for k, v in metrics.items():
                feature_totals[k] += v
        worksheets.append(
            {
                "name": sname,
                "sheet_id": sid,
                "rel_id": rid,
                "state": state,
                "target_path": target_path,
                "relationship_status": rel_status,
            }
        )

    defined_names, named_lookup = _parse_defined_names(
        wb_root, set(sheets_cells.keys()), ordered_sheet_names
    )
    for dn in defined_names:
        if dn["status"] != "RESOLVED":
            broken_references.append(
                {
                    "kind": "DEFINED_NAME",
                    "sheet": dn["local_sheet"],
                    "cell": None,
                    "name": dn["name"],
                    "detail": f"Defined name '{dn['name']}' status={dn['status']} ({dn['raw_expression']})",
                }
            )

    # Resolve shared and direct formulas before deterministic evaluation.
    resolved_formulas: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    formula_meta: dict[tuple[str, str], dict[str, Any]] = {}
    shared_groups_total = 0
    shared_followers_total = 0
    total_formulas = 0

    for sname, cells in sheets_cells.items():
        masters = sheets_masters[sname]
        master_ranges: dict[str, CellRange] = {}
        for si, group_items in masters.items():
            shared_groups_total += 1
            if len(group_items) == 1 and group_items[0][2]:
                try:
                    master_ranges[si] = CellRange(group_items[0][2])
                except ValueError:
                    pass
        for coord, cell in sorted(cells.items()):
            if not cell["has_formula"]:
                if cell["type"] == "e" or cell["value"] in _EXCEL_ERRORS:
                    broken_references.append(
                        {
                            "kind": "CELL_ERROR_LITERAL",
                            "sheet": sname,
                            "cell": coord,
                            "detail": f"Cached error marker {cell['value']}",
                        }
                    )
                continue
            total_formulas += 1
            if total_formulas > MAX_FORMULAS:
                raise IngestError("workbook exceeds formula inspection limit")
            ftype = cell["formula_type"]
            raw_expr = cell["formula_raw"]
            si = cell["shared_si"]
            if ftype not in ("normal", "shared"):
                resolved_formulas[(sname, coord)] = (None, f"UNSUPPORTED_FORMULA_TYPE:{ftype}")
                formula_meta[(sname, coord)] = {
                    "formula_kind": ftype or "unknown",
                    "formula_text": f"={raw_expr}" if raw_expr else None,
                    "shared_group": si,
                }
            elif raw_expr:
                f_kind = "shared_master" if ftype == "shared" else "direct"
                resolved_formulas[(sname, coord)] = ("=" + raw_expr.lstrip("="), None)
                formula_meta[(sname, coord)] = {
                    "formula_kind": f_kind,
                    "formula_text": "=" + raw_expr.lstrip("="),
                    "shared_group": si,
                }
            elif ftype == "shared" and si is not None and si in master_ranges and coord in master_ranges[si]:
                shared_followers_total += 1
                origin, master_expr, _ = masters[si][0]
                try:
                    translated = str(
                        Translator("=" + master_expr.lstrip("="), origin=origin).translate_formula(coord)
                    )
                    resolved_formulas[(sname, coord)] = (translated, None)
                    formula_meta[(sname, coord)] = {
                        "formula_kind": "shared_follower",
                        "formula_text": translated,
                        "shared_group": si,
                        "shared_master": origin,
                    }
                except Exception:
                    resolved_formulas[(sname, coord)] = (None, "SHARED_TRANSLATION_ERROR")
                    formula_meta[(sname, coord)] = {
                        "formula_kind": "unresolved_shared",
                        "formula_text": None,
                        "shared_group": si,
                    }
            else:
                shared_followers_total += 1
                resolved_formulas[(sname, coord)] = (None, "MASTER_UNRESOLVED")
                formula_meta[(sname, coord)] = {
                    "formula_kind": "unresolved_shared",
                    "formula_text": None,
                    "shared_group": si,
                }

    evaluator = _WorkbookEvaluator(sheets_cells, resolved_formulas, named_lookup)
    formula_cells_report: list[dict[str, Any]] = []
    cache_discrepancies: list[dict[str, Any]] = []
    status_counts: Counter[str] = Counter()

    for (sname, coord), meta in sorted(formula_meta.items()):
        cell = sheets_cells[sname][coord]
        expr, hold_reason = resolved_formulas[(sname, coord)]
        cached_raw = cell["cached_raw"]
        cached_status = "CACHED_UNVERIFIED" if cached_raw is not None else "NO_CACHED_VALUE"
        verified_str: str | None = None
        calc_status = "UNKNOWN_HOLD"
        if cell["type"] == "e" or cell["value"] in _EXCEL_ERRORS:
            hold_reason = hold_reason or f"BROKEN_REFERENCE:{cell['value'] or 'ERROR'}"
        if hold_reason is None and expr is not None:
            try:
                evaluator.steps = 0
                evaluator.stack.clear()
                dec_val = evaluator.evaluate_expression(sname, expr)
                cents_calc = dec_val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                # Keep sub-cent precision until extraction. Only an explicit
                # workbook ROUND may turn a fractional cent into billable money.
                verified_str = format(dec_val, "f") if dec_val != cents_calc else str(cents_calc)
                if dec_val == dec_val.to_integral_value():
                    verified_str = format(dec_val.to_integral_value(), "f")
                if cached_raw is not None and cell["type"] == "n":
                    try:
                        cached_dec = _to_decimal(str(cached_raw))
                        if dec_val == cached_dec:
                            calc_status = "VERIFIED_MATCH"
                        else:
                            calc_status = "CACHE_DISCREPANCY"
                            cache_discrepancies.append(
                                {
                                    "sheet": sname,
                                    "cell": coord,
                                    "formula_text": meta["formula_text"],
                                    "cached_value": str(cached_raw),
                                    "verified_calculation": str(cents_calc) if dec_val == cents_calc else verified_str,
                                }
                            )
                    except _HoldFormula:
                        calc_status = "VERIFIED_NO_CACHE"
                else:
                    calc_status = "VERIFIED_NO_CACHE"
            except (_HoldFormula, DecimalException) as exc:
                hold_reason = str(exc)
                calc_status = "UNKNOWN_HOLD"
        if calc_status == "UNKNOWN_HOLD" and hold_reason and "BROKEN_REFERENCE" in hold_reason:
            broken_references.append(
                {
                    "kind": "FORMULA_BROKEN_REFERENCE",
                    "sheet": sname,
                    "cell": coord,
                    "formula_text": meta["formula_text"],
                    "detail": hold_reason,
                }
            )
        status_counts[calc_status] += 1
        formula_cells_report.append(
            {
                "sheet": sname,
                "cell": coord,
                "source_sha256": source_sha256,
                "processor": XLSX_PROCESSOR,
                "formula_kind": meta["formula_kind"],
                "formula_text": meta["formula_text"],
                "shared_group": meta.get("shared_group"),
                "shared_master": meta.get("shared_master"),
                "cached_value": cached_raw,
                "cached_status": cached_status,
                "verified_calculation": verified_str,
                "calculation_status": calc_status,
                "hold_reason": hold_reason,
            }
        )

    missing_formulas, inconsistent_formulas = _detect_column_pattern_anomalies(
        sheets_cells, resolved_formulas
    )

    return {
        "schema": "dispater.xlsx.intelligence.v1",
        "processor": XLSX_PROCESSOR,
        "source_sha256": source_sha256,
        "worksheets": worksheets,
        "defined_names": defined_names,
        "calc_mode": calc_pr.get("calcMode") if calc_pr is not None else None,
        "date1904": wb_pr is not None and wb_pr.get("date1904") in ("1", "true"),
        "styles_count": styles_count,
        "custom_number_formats": custom_num_fmts,
        "shared_formula_groups": shared_groups_total,
        "shared_formula_followers": shared_followers_total,
        "formula_cells_total": total_formulas,
        "formula_status_counts": dict(status_counts),
        "formula_cells": formula_cells_report,
        "cache_discrepancies": cache_discrepancies,
        "broken_references": broken_references,
        "missing_formulas": missing_formulas,
        "inconsistent_formulas": inconsistent_formulas,
        "external_links_present": bool(external_links),
        "external_links": external_links,
        "features": {
            "tables": any(name.startswith("xl/tables/") for name in entries),
            "charts": any(name.startswith("xl/charts/") for name in entries),
            "pivot_tables": any(name.startswith("xl/pivotTables/") for name in entries),
            "external_links": bool(external_links),
            **dict(feature_totals),
        },
        "limits": (
            "Macros and external workbook links are rejected/unexecuted. "
            "Cached values are unverified; unsupported formulas remain UNKNOWN_HOLD."
        ),
        "authority_state": "HOLD",
        "financial_authority": "NONE",
    }


def _detect_column_pattern_anomalies(
    sheets_cells: dict[str, dict[str, dict[str, Any]]],
    resolved_formulas: dict[tuple[str, str], tuple[str | None, str | None]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    missing_formulas: list[dict[str, Any]] = []
    inconsistent_formulas: list[dict[str, Any]] = []

    for sname, cells in sorted(sheets_cells.items()):
        by_col: dict[str, list[tuple[int, str, dict[str, Any]]]] = defaultdict(list)
        max_row = 1
        for coord, cell in cells.items():
            col, row_num = _split_coord(coord)
            max_row = max(max_row, row_num)
            if row_num >= 2:
                by_col[col].append((row_num, coord, cell))

        for col, items in sorted(by_col.items()):
            items.sort(key=lambda x: x[0])
            formula_patterns: list[tuple[int, str, str, str]] = []
            for row_num, coord, cell in items:
                if not cell["has_formula"]:
                    continue
                expr, _ = resolved_formulas.get((sname, coord), (None, None))
                if not expr:
                    continue
                norm = _normalize_row_formula(expr, coord)
                if norm is not None:
                    formula_patterns.append((row_num, coord, expr, norm))

            if len(formula_patterns) < 2:
                continue
            pattern_counts = Counter(p[3] for p in formula_patterns)
            dominant_pattern, dominant_count = pattern_counts.most_common(1)[0]
            if dominant_count < 2:
                continue

            for row_num, coord, expr, norm in formula_patterns:
                if norm != dominant_pattern:
                    inconsistent_formulas.append(
                        {
                            "sheet": sname,
                            "cell": coord,
                            "row": row_num,
                            "column": col,
                            "formula_text": expr,
                            "normalized_pattern": norm,
                            "dominant_pattern": dominant_pattern,
                            "status": "INCONSISTENT_FORMULA",
                        }
                    )

            formula_rows = {p[0] for p in formula_patterns}
            min_f_row, max_f_row = min(formula_rows), max(formula_rows)
            for row_num, coord, cell in items:
                if min_f_row <= row_num <= max_f_row and not cell["has_formula"]:
                    missing_formulas.append(
                        {
                            "sheet": sname,
                            "cell": coord,
                            "row": row_num,
                            "column": col,
                            "expected_pattern": dominant_pattern,
                            "actual_value": cell["value"],
                            "status": "MISSING_FORMULA",
                        }
                    )
    return missing_formulas, inconsistent_formulas


def extract_xlsx_reconcilable(
    raw: bytes, source_sha256: str = "", *, tenant_id: str | None = None
) -> tuple[dict[str, list[dict[str, str]]], list[dict[str, Any]], dict[str, Any]]:
    """Extract canonical reconciliation tables from XLSX using verified Decimal evaluation.

    Unlike ``extract_xlsx`` (which strictly rejects numeric cells for legacy CSV-style text
    workbooks), this extractor accepts verified numeric/formula cells while rejecting
    macros, external links, broken references, and any ``UNKNOWN_HOLD`` formula cell.
    """
    intel = inspect_xlsx_workbook(raw, source_sha256=source_sha256)
    source_sha256 = intel["source_sha256"]
    if intel["external_links_present"]:
        raise IngestError("external workbook links are rejected")
    if intel["broken_references"]:
        raise IngestError("workbook contains broken references")
    for formula in intel["formula_cells"]:
        if formula["calculation_status"] == "UNKNOWN_HOLD":
            raise IngestError(
                f"sheet {formula['sheet']} cell {formula['cell']} formula is UNKNOWN/HOLD "
                f"({formula['hold_reason']})"
            )
    sheets = {ws["name"] for ws in intel["worksheets"]}
    if sheets.isdisjoint(REQUIRED):
        raise IngestError("workbook has no supported reconciliation sheet")

    entries = _read_bounded_zip(raw)
    shared_strings = _parse_shared_strings(entries)
    formula_by_key = {(item["sheet"], item["cell"]): item for item in intel["formula_cells"]}

    # Preserve the original dataset digest when no optional payables sheet is present.
    tables: dict[str, list[dict[str, str]]] = {name: [] for name in TABLES}
    for optional in ("vendor_invoices", "adjustments"):
        if optional in sheets:
            tables[optional] = []
    provenance: list[dict[str, Any]] = []

    for ws in intel["worksheets"]:
        sname = ws["name"]
        if sname not in tables:
            continue
        target_path = ws["target_path"]
        if not target_path or target_path not in entries:
            raise IngestError(f"sheet {sname} has unresolved relationship")
        cells, _, _ = _parse_sheet_xml(entries[target_path], shared_strings)
        by_row: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
        for coord, cell in cells.items():
            col, row_num = _split_coord(coord)
            by_row[row_num][col] = cell

        if 1 not in by_row:
            raise IngestError(f"sheet {sname} is empty")
        headers: dict[str, str] = {}
        for col, cell in by_row[1].items():
            if cell["has_formula"]:
                raise IngestError(f"sheet {sname} requires literal column names")
            if cell["value"] is not None:
                headers[col] = str(cell["value"]).strip()
        populated_headers = [value for value in headers.values() if value]
        if len(populated_headers) != len(set(populated_headers)):
            raise IngestError(f"sheet {sname} has duplicate columns")
        expected = REQUIRED[sname]
        if any(req not in headers.values() for req in expected):
            raise IngestError(f"sheet {sname} is missing required columns")

        scope = {"currency": "USD", "dataset_type": "SYNTHETIC_ONLY", "tenant_id": tenant_id}
        if sname == "jobs":
            scope["status"] = "completed"
        for row_num in sorted(by_row):
            if row_num == 1:
                continue
            if row_num - 1 > 2000:
                raise IngestError("spreadsheet exceeds the row limit")
            row_cells = by_row[row_num]
            if not any(c["has_formula"] or c["value"] not in (None, "") for c in row_cells.values()):
                continue
            for col, key in headers.items():
                if key in scope:
                    declared = row_cells.get(col)
                    if not declared or declared["has_formula"] or str(declared["value"]).strip() != scope[key]:
                        raise IngestError(f"sheet {sname} row {row_num} has unsupported {key}")
            record: dict[str, str] = {}
            for col, key in sorted(headers.items()):
                if key not in FIELDS[sname] or col not in row_cells:
                    continue
                cell = row_cells[col]
                coord = cell["coord"]
                f_info = formula_by_key.get((sname, coord))
                if f_info is not None:
                    verified = f_info["verified_calculation"]
                    if verified is None:
                        raise IngestError(f"sheet {sname} cell {coord} lacks verified calculation")
                    if key in _DATE_FIELDS:
                        raise IngestError(
                            f"sheet {sname} cell {coord} date must be ISO YYYY-MM-DD text; "
                            "numeric serial dates are rejected"
                        )
                    if key in _MONEY_FIELDS:
                        verified = _literal_money_text(verified)
                    cleaned = _cell(verified)
                    record[key] = cleaned
                    provenance.append(
                        {
                            "field": key,
                            "value": cleaned,
                            "qualification": "EXTRACTED",
                            "method": "xlsx_verified_formula",
                            "processor": XLSX_PROCESSOR,
                            "page": None,
                            "sheet": sname,
                            "cell": coord,
                            "formula_text": f_info["formula_text"],
                            "cached_value": f_info["cached_value"],
                            "cached_status": f_info["cached_status"],
                            "verified_calculation": verified,
                            "calculation_status": f_info["calculation_status"],
                            "source_sha256": source_sha256,
                            "inferred": False,
                            "review_required": False,
                        }
                    )
                else:
                    raw_val = cell["value"]
                    if raw_val is None or str(raw_val).strip() == "":
                        continue
                    if cell["type"] not in _LITERAL_CELL_TYPES or str(raw_val) in _EXCEL_ERRORS:
                        raise IngestError(
                            f"sheet {sname} cell {coord} has unsupported cell type '{cell['type']}'"
                        )
                    text = str(raw_val)
                    if cell["type"] == "n" and key in _DATE_FIELDS:
                        raise IngestError(
                            f"sheet {sname} cell {coord} date must be ISO YYYY-MM-DD text; "
                            "numeric serial dates are rejected"
                        )
                    if cell["type"] == "n" and key in _MONEY_FIELDS:
                        text = _literal_money_text(text)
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
                            "sheet": sname,
                            "cell": coord,
                            "formula_text": None,
                            "cached_value": cell["cached_raw"],
                            "cached_status": "LITERAL_CELL",
                            "verified_calculation": None,
                            "calculation_status": "LITERAL_CELL",
                            "source_sha256": source_sha256,
                            "inferred": False,
                            "review_required": False,
                        }
                    )
            if any(not record.get(req) for req in expected):
                raise IngestError(f"sheet {sname} row {row_num} is missing a required value")
            if sname == "rates" and record.get("unit", "FLAT") not in ("FLAT", "HOUR", "DAY"):
                raise IngestError(f"sheet {sname} row {row_num} has unsupported rate unit")
            record["_row"] = str(row_num)
            tables[sname].append(record)

    return tables, provenance, intel
