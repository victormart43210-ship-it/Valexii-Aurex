"""Bounded read-only REA schema sniffer and declarative contract draft generator.

100% Python standard library. Zero disk writes, zero session state mutation,
zero live connectors, and zero automatic activation.

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface. Products: DISPATER, MEDAURUS.
- Evidence -> Qualification -> Reality -> Authority -> Effect.
- Every generated mapping draft stays DRAFT_REQUIRES_HUMAN_APPROVAL with
  auto_activated=False, live_connector_active=False, authority_state="HOLD",
  financial_authority="NONE", compliance_authority="NONE", permitted_effect="NONE".
- Suspected PII fields (SSN, DOB, bank/routing, tax ID) are blocked and NEVER
  echoed in draft JSON or shadow previews; employee/person name columns are
  explicitly tagged CONTAINS_NAME_PII_RESTRICTED_TEST_DATA under
  pii_guard_mode="HEURISTIC_ALLOWLIST_NOT_EXHAUSTIVE".
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

REA_DRAFT_SCHEMA = "valexii.dispater.intake.rea_contract_draft.v1"
DATA_SCOPE = "SYNTHETIC_OR_AUTHORIZED_TEST_DATA_ONLY"
PII_GUARD_MODE = "HEURISTIC_ALLOWLIST_NOT_EXHAUSTIVE"
MAX_CSV_PAYLOAD_BYTES = 1_048_576  # 1 MiB
MAX_SAMPLE_ROWS = 50

_SAFE_DELIMITERS: tuple[tuple[str, str], ...] = (
    (",", "COMMA"),
    ("\t", "TAB"),
    (";", "SEMICOLON"),
    ("|", "PIPE"),
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

# Frozen target intake contracts (mirrors aurex/intake_reconstruction.py without cross-module deps)
_TARGET_CONTRACTS: dict[str, dict[str, Any]] = {
    "adp_timecards": {
        "required": (
            "employee_id",
            "employee_name",
            "job_id",
            "work_date",
            "regular_hours",
            "overtime_hours",
            "pay_rate_usd",
        ),
        "optional": ("record_id", "role", "cost_center", "shift_code", "department", "notes"),
        "decimal_fields": ("regular_hours", "overtime_hours", "pay_rate_usd"),
        "id_fields": ("employee_id", "job_id", "record_id", "cost_center", "shift_code"),
        "date_fields": ("work_date",),
    },
    "paycom_timecards": {
        "required": (
            "employee_id",
            "employee_name",
            "job_id",
            "work_date",
            "regular_hours",
            "overtime_hours",
            "pay_rate_usd",
        ),
        "optional": ("record_id", "role", "department", "roster_status", "notes"),
        "decimal_fields": ("regular_hours", "overtime_hours", "pay_rate_usd"),
        "id_fields": ("employee_id", "job_id", "record_id"),
        "date_fields": ("work_date",),
    },
    "gl_ap_ar": {
        "required": (
            "entry_id",
            "ledger_type",
            "reference_id",
            "counterparty",
            "posting_date",
            "amount_usd",
            "status",
        ),
        "optional": ("job_id", "invoice_id", "purchase_order", "gl_account", "memo"),
        "decimal_fields": ("amount_usd",),
        "id_fields": ("entry_id", "reference_id", "job_id", "invoice_id", "purchase_order", "gl_account"),
        "date_fields": ("posting_date",),
    },
    "maintenance_iron_dot": {
        "required": (
            "asset_id",
            "asset_class",
            "unit_name",
            "event_type",
            "event_date",
            "status",
        ),
        "optional": (
            "serial_number",
            "usdot_number",
            "expiration_date",
            "downtime_start",
            "downtime_end",
            "job_id",
            "work_order_id",
            "inspection_standard",
            "compliance_profile",
            "notes",
        ),
        "decimal_fields": (),
        "id_fields": ("asset_id", "serial_number", "usdot_number", "job_id", "work_order_id"),
        "date_fields": ("event_date",),
    },
    "employee_certifications": {
        "required": (
            "employee_id",
            "employee_name",
            "profile_id",
            "requirement_code",
            "issued_date",
            "expiration_date",
        ),
        "optional": ("requirement_name", "issuer", "credential_id", "status_note", "job_id"),
        "decimal_fields": (),
        "id_fields": ("employee_id", "profile_id", "requirement_code", "credential_id", "job_id"),
        "date_fields": ("issued_date",),
    },
}

# Deterministic normalized header synonyms -> canonical contract field
_FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "employee_id": ("employee_id", "emp_id", "badge_id", "badge_no", "badge_number", "worker_id", "staff_id", "ee_id", "payroll_id"),
    "employee_name": ("employee_name", "emp_name", "worker_name", "worker_full_name", "full_name", "operator_name", "driver_name", "staff_name"),
    "job_id": ("job_id", "work_ticket", "ticket_id", "ticket_ref", "field_ticket", "job_no", "job_number", "dispatch_id", "project_id"),
    "work_date": ("work_date", "shift_date", "shift_day", "service_date", "timesheet_date", "punch_date"),
    "regular_hours": ("regular_hours", "reg_hours", "reg_hrs", "straight_hours", "base_hours", "std_hrs"),
    "overtime_hours": ("overtime_hours", "ot_hours", "ot_hrs", "overtime_hrs", "extra_hours"),
    "pay_rate_usd": ("pay_rate_usd", "pay_rate", "hourly_rate", "hourly_rate_usd", "hourly_usd", "wage_rate", "rate_usd"),
    "role": ("role", "job_title", "position", "craft", "crew_role"),
    "department": ("department", "dept", "division"),
    "roster_status": ("roster_status", "employment_status", "hr_status"),
    "cost_center": ("cost_center", "cc_code"),
    "shift_code": ("shift_code", "shift_id"),
    "record_id": ("record_id", "row_id", "timecard_id", "punch_id"),
    "notes": ("notes", "vendor_note", "comment", "comments", "remarks"),
    "entry_id": ("entry_id", "journal_id", "voucher_id", "gl_entry_id", "txn_id"),
    "ledger_type": ("ledger_type", "subledger", "ap_ar", "book_type"),
    "reference_id": ("reference_id", "ref_id", "doc_ref", "bill_number", "vendor_invoice_no"),
    "counterparty": ("counterparty", "vendor_name", "customer_name", "payee", "supplier_name"),
    "posting_date": ("posting_date", "post_date", "gl_date", "ledger_date", "invoice_date"),
    "amount_usd": ("amount_usd", "amount", "gross_amount", "total_usd", "voucher_amount", "open_amount_usd"),
    "status": ("status", "posting_status", "asset_status", "wo_status", "state"),
    "invoice_id": ("invoice_id", "invoice_no", "inv_id", "inv_number"),
    "purchase_order": ("purchase_order", "po_number", "po_no", "po_id"),
    "gl_account": ("gl_account", "account_code", "gl_code"),
    "memo": ("memo", "description", "narration"),
    "asset_id": ("asset_id", "equipment_id", "unit_id", "fleet_id", "iron_id", "rig_asset_id"),
    "asset_class": ("asset_class", "equipment_class", "asset_type", "category"),
    "unit_name": ("unit_name", "asset_name", "equipment_name", "unit_desc"),
    "event_type": ("event_type", "inspection_type", "maint_event", "work_type"),
    "event_date": ("event_date", "inspection_date", "service_event_date", "log_date"),
    "serial_number": ("serial_number", "serial_no", "vin", "vin_serial"),
    "usdot_number": ("usdot_number", "usdot", "dot_number", "dot_no"),
    "expiration_date": ("expiration_date", "exp_date", "expires_on", "valid_until", "renewal_due"),
    "downtime_start": ("downtime_start", "out_of_service_start", "oos_start"),
    "downtime_end": ("downtime_end", "out_of_service_end", "oos_end"),
    "work_order_id": ("work_order_id", "wo_id", "work_order_no", "cmms_wo"),
    "inspection_standard": ("inspection_standard", "standard", "spec_code"),
    "compliance_profile": ("compliance_profile", "safety_profile"),
    "profile_id": ("profile_id", "operator_profile", "client_profile"),
    "requirement_code": ("requirement_code", "cert_code", "training_code", "qualification_code"),
    "requirement_name": ("requirement_name", "cert_name", "training_name"),
    "issued_date": ("issued_date", "issue_date", "completed_date", "cert_date"),
    "credential_id": ("credential_id", "cert_id", "license_no", "card_number"),
    "issuer": ("issuer", "issuing_body", "provider"),
    "status_note": ("status_note", "cert_note"),
}

_PII_HEADER_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"ssn|social[_\-\s]?sec(?:urity)?(?:[_\-\s]?(?:num|number|no|id))?|"
    r"dob|date[_\-\s]?of[_\-\s]?birth|birth[_\-\s]?date|birthdate|"
    r"(?:aba[_\-\s]?)?routing(?:[_\-\s]?(?:num|number|no))?|"
    r"bank[_\-\s]?(?:acct|account)(?:[_\-\s]?(?:num|number|no))?|"
    r"account[_\-\s]?(?:num|number)|acct[_\-\s]?num|iban|swift|tin|tax[_\-\s]?id"
    r")(?:$|[_\-\s])",
    re.IGNORECASE,
)

_PII_VALUE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("SSN_PATTERN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    (
        "BANK_ROUTING_OR_ACCOUNT_PATTERN",
        re.compile(r"\b(?:routing|aba|acct|account|bank[\s_-]?acct)[\s:#=-]*\d{6,17}\b", re.IGNORECASE),
    ),
    (
        "DOB_INLINE_PATTERN",
        re.compile(
            r"\b(?:dob|birth(?:date)?|date[\s_-]?of[\s_-]?birth)[\s:#=-]*(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})\b",
            re.IGNORECASE,
        ),
    ),
)

_NAME_PII_HEADER_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"(?:employee|emp|worker|operator|driver|staff|person|crew|member|full|first|last)[_\-\s]?name|"
    r"worker[_\-\s]?full[_\-\s]?name|employee[_\-\s]?full[_\-\s]?name"
    r")(?:$|[_\-\s])",
    re.IGNORECASE,
)

_ID_HEADER_RE = re.compile(
    r"(?:^|[_\-\s])(id|no|num|number|badge|ticket|code|ref|serial|vin|usdot|dot|wo|po|invoice|entry|voucher|credential|job)(?:$|[_\-\s])",
    re.IGNORECASE,
)
_USD_HEADER_RE = re.compile(
    r"(?:^|[_\-\s])(usd|rate|pay|wage|salary|amount|cost|price|gross|net|balance|total|fee)(?:$|[_\-\s])",
    re.IGNORECASE,
)
_QTY_HEADER_RE = re.compile(
    r"(?:^|[_\-\s])(hours|hrs|hr|qty|quantity|units|count|reg|regular|ot|overtime|standby)(?:$|[_\-\s])",
    re.IGNORECASE,
)
_DATE_HEADER_RE = re.compile(
    r"(?:^|[_\-\s])(date|day|issued|exp|expiration|expires|start|end|posting|post)(?:$|[_\-\s])",
    re.IGNORECASE,
)

_SCIENTIFIC_NOTATION_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$")
_LEADING_ZERO_ID_RE = re.compile(r"^0[0-9A-Za-z_-]+$")
_DECIMAL_STR_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_KNOWN_SLASH_DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")


def _canonical_digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_header_token(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")


def _sanitize_filename(filename: str) -> str:
    cleaned = str(filename or "unknown.csv").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in cleaned if ch.isprintable() and ch not in "\r\n\t").strip()
    return (cleaned or "unknown.csv")[:128]


def _has_formula_prefix(value: str) -> bool:
    if not value:
        return False
    if value[0] in _FORMULA_PREFIXES:
        return True
    stripped = value.lstrip(" \t\r\n")
    return bool(stripped) and stripped[0] in ("=", "+", "-", "@")


def _detect_delimiter(text: str) -> tuple[str, str]:
    sample_lines = [line for line in text.splitlines()[:10] if line.strip()]
    sample = "\n".join(sample_lines)
    if sample:
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            for delim, name in _SAFE_DELIMITERS:
                if dialect.delimiter == delim:
                    return delim, name
        except csv.Error:
            pass
    first = sample_lines[0] if sample_lines else ""
    best_delim, best_name, best_count = ",", "COMMA", 0
    for delim, name in _SAFE_DELIMITERS:
        cnt = first.count(delim)
        if cnt > best_count:
            best_delim, best_name, best_count = delim, name, cnt
    return best_delim, best_name


def _detect_line_ending(raw_bytes: bytes) -> str:
    has_crlf = b"\r\n" in raw_bytes
    stripped = raw_bytes.replace(b"\r\n", b"")
    has_lf = b"\n" in stripped
    has_cr = b"\r" in stripped
    if has_crlf and not has_lf and not has_cr:
        return "CRLF"
    if has_lf and not has_crlf and not has_cr:
        return "LF"
    if not has_crlf and not has_lf and not has_cr:
        return "NONE"
    return "MIXED"


def _is_valid_iso_or_known_date(value: str) -> bool:
    cleaned = value.strip()
    if _ISO_DATE_RE.fullmatch(cleaned):
        try:
            date.fromisoformat(cleaned)
            return True
        except ValueError:
            return False
    if _KNOWN_SLASH_DATE_RE.fullmatch(cleaned):
        mm_s, dd_s, yyyy_s = cleaned.split("/")
        try:
            date(int(yyyy_s), int(mm_s), int(dd_s))
            return True
        except ValueError:
            return False
    return False


def _validate_decimal_text(value: str, *, allow_currency_symbol: bool = False) -> tuple[bool, str]:
    cleaned = value.strip()
    if allow_currency_symbol and cleaned.startswith("$"):
        cleaned = cleaned[1:].strip()
    if not cleaned or not _DECIMAL_STR_RE.fullmatch(cleaned):
        return False, "MALFORMED_DECIMAL"
    try:
        dec = Decimal(cleaned)
    except InvalidOperation:
        return False, "MALFORMED_DECIMAL"
    if not dec.is_finite():
        return False, "MALFORMED_DECIMAL"
    if dec < Decimal("0"):
        return False, "NEGATIVE_VALUE_NOT_ALLOWED"
    cents = dec * Decimal("100")
    if cents != cents.to_integral_value():
        return False, "SUB_CENT_PRECISION_REJECTED"
    return True, "OK"


def _match_pii_value(value: str) -> str | None:
    for pat_name, pat_re in _PII_VALUE_PATTERNS:
        if pat_re.search(value):
            return pat_name
    return None


def _classify_column(header: str, sample_values: list[str]) -> dict[str, Any]:
    """Deterministically classify one column without leaking any suspected PII."""
    norm = _normalize_header_token(header)
    non_empty = [v.strip() for v in sample_values if v.strip()]

    # 1. Suspected PII header or value pattern -> block immediately
    if _PII_HEADER_RE.search(header) or _PII_HEADER_RE.search(norm):
        return {
            "classification": "SUSPECTED_PII_BLOCKED",
            "blocked_pii": True,
            "pii_reason": "BLOCKED_HEADER",
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": False,
            "scientific_notation_detected": False,
            "leading_zero_detected": False,
        }
    for val in non_empty:
        pat = _match_pii_value(val)
        if pat is not None:
            return {
                "classification": "SUSPECTED_PII_BLOCKED",
                "blocked_pii": True,
                "pii_reason": pat,
                "pii_guard_mode": PII_GUARD_MODE,
                "restricted_test_data": False,
                "scientific_notation_detected": False,
                "leading_zero_detected": False,
            }

    # 2. Employee / person name PII (explicitly restricted test data tag)
    if _NAME_PII_HEADER_RE.search(header) or _NAME_PII_HEADER_RE.search(norm):
        return {
            "classification": "CONTAINS_NAME_PII_RESTRICTED_TEST_DATA",
            "blocked_pii": False,
            "pii_reason": "NAME_PII_COLUMN",
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": True,
            "scientific_notation_detected": False,
            "leading_zero_detected": False,
        }

    sci_hit = any(_SCIENTIFIC_NOTATION_RE.fullmatch(v) for v in non_empty)
    lz_hit = any(_LEADING_ZERO_ID_RE.fullmatch(v) for v in non_empty)
    date_hits = sum(1 for v in non_empty if _is_valid_iso_or_known_date(v))
    dec_hits = sum(1 for v in non_empty if _validate_decimal_text(v, allow_currency_symbol=True)[0])
    usd_prefix_hits = sum(1 for v in non_empty if v.startswith("$"))

    # 3. String-locked ID columns
    if _ID_HEADER_RE.search(header) or _ID_HEADER_RE.search(norm) or lz_hit:
        return {
            "classification": "STRING_LOCKED_ID",
            "blocked_pii": False,
            "pii_reason": None,
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": False,
            "scientific_notation_detected": sci_hit,
            "leading_zero_detected": lz_hit,
        }

    # 4. Dates
    if _DATE_HEADER_RE.search(header) or _DATE_HEADER_RE.search(norm) or (
        non_empty and date_hits == len(non_empty)
    ):
        return {
            "classification": "ISO_OR_KNOWN_DATE",
            "blocked_pii": False,
            "pii_reason": None,
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": False,
            "scientific_notation_detected": False,
            "leading_zero_detected": False,
        }

    # 5. Decimal USD
    if _USD_HEADER_RE.search(header) or _USD_HEADER_RE.search(norm) or usd_prefix_hits > 0:
        return {
            "classification": "DECIMAL_USD",
            "blocked_pii": False,
            "pii_reason": None,
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": False,
            "scientific_notation_detected": sci_hit,
            "leading_zero_detected": False,
        }

    # 6. Decimal quantity / hours
    if _QTY_HEADER_RE.search(header) or _QTY_HEADER_RE.search(norm) or (
        non_empty and dec_hits == len(non_empty) and not lz_hit
    ):
        return {
            "classification": "DECIMAL_QUANTITY",
            "blocked_pii": False,
            "pii_reason": None,
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": False,
            "scientific_notation_detected": sci_hit,
            "leading_zero_detected": False,
        }

    return {
        "classification": "FREE_TEXT",
        "blocked_pii": False,
        "pii_reason": None,
        "pii_guard_mode": PII_GUARD_MODE,
        "restricted_test_data": False,
        "scientific_notation_detected": sci_hit,
        "leading_zero_detected": lz_hit,
    }


def _match_canonical_field(header: str) -> str | None:
    norm = _normalize_header_token(header)
    if not norm:
        return None
    for canonical, aliases in _FIELD_SYNONYMS.items():
        if norm == canonical or norm in aliases:
            return canonical
    return None


def _select_target_contract(
    filename: str,
    columns: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Propose one of the 5 frozen intake contracts or UNKNOWN_TARGET_HOLD."""
    fname_lower = filename.lower()
    best_kind = "UNKNOWN_TARGET_HOLD"
    best_score: tuple[float, int, int, str] = (0.0, 0, 0, "")
    best_mappings: list[dict[str, Any]] = []
    best_unmapped: list[str] = []

    for contract_kind in sorted(_TARGET_CONTRACTS.keys()):
        spec = _TARGET_CONTRACTS[contract_kind]
        required = spec["required"]
        allowed = set(required) | set(spec["optional"])
        claimed_targets: set[str] = set()
        mappings: list[dict[str, Any]] = []
        matched_required = 0
        matched_optional = 0

        for col in columns:
            if col["blocked_pii"]:
                mappings.append(
                    {
                        "source_header": col["header"],
                        "column_index": col["column_index"],
                        "target_field": None,
                        "classification": col["classification"],
                        "blocked_pii": True,
                        "action": "DROP_BLOCKED_PII",
                    }
                )
                continue
            cand = _match_canonical_field(col["header"])
            if cand is not None and cand in allowed and cand not in claimed_targets:
                claimed_targets.add(cand)
                if cand in required:
                    matched_required += 1
                else:
                    matched_optional += 1
                mappings.append(
                    {
                        "source_header": col["header"],
                        "column_index": col["column_index"],
                        "target_field": cand,
                        "classification": col["classification"],
                        "blocked_pii": False,
                        "action": "MAP_TO_FROZEN_FIELD",
                    }
                )
            else:
                mappings.append(
                    {
                        "source_header": col["header"],
                        "column_index": col["column_index"],
                        "target_field": None,
                        "classification": col["classification"],
                        "blocked_pii": False,
                        "action": "UNMAPPED_DROP_ON_ACTIVATION",
                    }
                )

        coverage = matched_required / len(required)
        # Prefer paycom_timecards only when paycom/roster cues appear; otherwise adp_timecards
        hint_bonus = 0
        if contract_kind == "paycom_timecards" and ("paycom" in fname_lower or "roster_status" in claimed_targets):
            hint_bonus = 2
        elif contract_kind == "adp_timecards" and "paycom" not in fname_lower and "roster_status" not in claimed_targets:
            hint_bonus = 1
        elif contract_kind == "gl_ap_ar" and ("gl" in fname_lower or "ledger" in fname_lower):
            hint_bonus = 1
        elif contract_kind == "maintenance_iron_dot" and any(k in fname_lower for k in ("maint", "iron", "dot", "equip")):
            hint_bonus = 1
        elif contract_kind == "employee_certifications" and any(k in fname_lower for k in ("cert", "safety", "shell", "chevron")):
            hint_bonus = 1

        score = (coverage, matched_required, matched_optional + hint_bonus, contract_kind)
        if matched_required >= 3 and coverage >= 0.5 and score[:3] > best_score[:3]:
            best_score = score
            best_kind = contract_kind
            best_mappings = mappings
            best_unmapped = [req for req in required if req not in claimed_targets]

    if best_kind == "UNKNOWN_TARGET_HOLD":
        fallback_mappings = [
            {
                "source_header": col["header"],
                "column_index": col["column_index"],
                "target_field": None,
                "classification": col["classification"],
                "blocked_pii": col["blocked_pii"],
                "action": "DROP_BLOCKED_PII" if col["blocked_pii"] else "UNMAPPED_HOLD",
            }
            for col in columns
        ]
        return "UNKNOWN_TARGET_HOLD", fallback_mappings, []

    return best_kind, best_mappings, best_unmapped


def sniff_unknown_csv(
    raw_csv: bytes | str,
    *,
    filename: str = "unknown.csv",
    authorize_read_only: bool = False,
    max_sample_rows: int = MAX_SAMPLE_ROWS,
) -> dict[str, Any]:
    """Bounded read-only REA schema sniffer with isolated shadow preview.

    Never writes disk, never mutates live session snapshots, never activates
    any contract, and never opens a live connector.
    """
    if authorize_read_only is not True:
        raise PermissionError("authorize_read_only=True is required for REA schema sniffing")
    if isinstance(max_sample_rows, bool) or not isinstance(max_sample_rows, int) or not (1 <= max_sample_rows <= MAX_SAMPLE_ROWS):
        raise ValueError(f"max_sample_rows must be an integer in 1..{MAX_SAMPLE_ROWS}")

    raw_bytes = raw_csv.encode("utf-8") if isinstance(raw_csv, str) else bytes(raw_csv)
    if len(raw_bytes) > MAX_CSV_PAYLOAD_BYTES:
        raise ValueError(f"CSV payload exceeds {MAX_CSV_PAYLOAD_BYTES} byte limit")
    if not raw_bytes.strip():
        raise ValueError("CSV payload is empty")

    had_bom = raw_bytes.startswith(b"\xef\xbb\xbf")
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV payload must be valid UTF-8") from exc
    if text.startswith("\ufeff"):
        had_bom = True
        text = text.lstrip("\ufeff")

    source_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    safe_filename = _sanitize_filename(filename)
    delimiter, delimiter_name = _detect_delimiter(text)
    line_ending = _detect_line_ending(raw_bytes)

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        raw_headers = next(reader)
    except StopIteration as exc:
        raise ValueError("CSV payload has no header row") from exc

    headers = [h.strip() for h in raw_headers]
    header_anomalies: list[dict[str, Any]] = []
    seen_norm_headers: Counter[str] = Counter()

    for idx, hdr in enumerate(headers, start=1):
        if not hdr:
            header_anomalies.append(
                {
                    "code": "HEADER_ANOMALY_HOLD",
                    "reason": "BLANK_HEADER",
                    "column_index": idx,
                }
            )
            continue
        if _has_formula_prefix(hdr) or any(ord(ch) < 32 or ord(ch) == 127 for ch in hdr):
            header_anomalies.append(
                {
                    "code": "HEADER_ANOMALY_HOLD",
                    "reason": "SUSPICIOUS_HEADER_TOKEN",
                    "column_index": idx,
                }
            )
        norm_h = _normalize_header_token(hdr)
        seen_norm_headers[norm_h] += 1

    for norm_h, cnt in sorted(seen_norm_headers.items()):
        if norm_h and cnt > 1:
            header_anomalies.append(
                {
                    "code": "HEADER_ANOMALY_HOLD",
                    "reason": "DUPLICATE_HEADER",
                    "normalized_header": norm_h,
                    "occurrences": cnt,
                }
            )

    sampled_rows: list[tuple[int, list[str]]] = []
    total_non_empty_rows = 0
    truncated_by_sample_cap = False

    for row_num, raw_row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in raw_row):
            continue
        total_non_empty_rows += 1
        if len(sampled_rows) < max_sample_rows:
            sampled_rows.append((row_num, raw_row))
        else:
            truncated_by_sample_cap = True

    # Classify each column across sampled rows without echoing raw PII
    columns_info: list[dict[str, Any]] = []
    blocked_pii_columns: list[dict[str, Any]] = []
    blocked_pii_fields_count = 0

    for col_idx, hdr in enumerate(headers, start=1):
        col_samples = [
            row[col_idx - 1] if (col_idx - 1) < len(row) else ""
            for _, row in sampled_rows
        ]
        cls_meta = _classify_column(hdr, col_samples)
        col_entry: dict[str, Any] = {
            "column_index": col_idx,
            "header": hdr if not cls_meta["blocked_pii"] else f"[BLOCKED_PII_COL_{col_idx}]",
            "classification": cls_meta["classification"],
            "blocked_pii": cls_meta["blocked_pii"],
            "pii_guard_mode": PII_GUARD_MODE,
            "restricted_test_data": cls_meta["restricted_test_data"],
            "scientific_notation_detected": cls_meta["scientific_notation_detected"],
            "leading_zero_detected": cls_meta["leading_zero_detected"],
        }
        if cls_meta["blocked_pii"]:
            blocked_pii_fields_count += 1  # Header / column block
            blocked_pii_fields_count += sum(1 for v in col_samples if v.strip())
            blocked_pii_columns.append(
                {
                    "column_index": col_idx,
                    "reason": cls_meta["pii_reason"],
                    "code": "SUSPECTED_PII_BLOCKED",
                }
            )
        columns_info.append(col_entry)

    # Use real non-PII headers for target matching (blocked PII columns are already flagged)
    matching_input = [
        {**col, "header": headers[col["column_index"] - 1]}
        for col in columns_info
    ]
    proposed_target, column_mappings, unmapped_required = _select_target_contract(
        safe_filename,
        matching_input,
    )
    # Redact blocked PII header names in emitted column_mappings as well
    sanitized_mappings: list[dict[str, Any]] = []
    for mp in column_mappings:
        if mp["blocked_pii"]:
            sanitized_mappings.append(
                {
                    **mp,
                    "source_header": f"[BLOCKED_PII_COL_{mp['column_index']}]",
                }
            )
        else:
            sanitized_mappings.append(mp)

    # Isolated shadow-test preview on sampled rows (zero mutation of live state)
    target_spec = _TARGET_CONTRACTS.get(proposed_target)
    mapping_by_col = {mp["column_index"]: mp for mp in sanitized_mappings}
    col_by_index = {c["column_index"]: c for c in columns_info}

    would_parse_count = 0
    would_quarantine_count = 0
    quarantine_reasons: list[dict[str, Any]] = []
    leading_zero_ids: list[str] = []
    seen_leading_zeros: set[str] = set()
    row_width_anomalies = 0

    for row_num, raw_row in sampled_rows:
        if len(raw_row) != len(headers):
            row_width_anomalies += 1
            would_quarantine_count += 1
            quarantine_reasons.append(
                {
                    "row_number": row_num,
                    "field": "__row__",
                    "reason": "INCONSISTENT_COLUMN_COUNT",
                    "provenance_ref": f"csv:{row_num}:1",
                }
            )
            continue

        row_quarantined = False
        row_lz_candidates: list[str] = []

        for col_idx in range(1, len(headers) + 1):
            col_meta = col_by_index[col_idx]
            mp = mapping_by_col[col_idx]
            if col_meta["blocked_pii"]:
                continue

            raw_cell = raw_row[col_idx - 1].strip()
            inline_pii = _match_pii_value(raw_cell)
            if inline_pii is not None:
                blocked_pii_fields_count += 1
                raw_cell = "[REDACTED_PII_FIELD_BLOCKED]"

            target_field = mp["target_field"]
            cls_name = col_meta["classification"]
            field_label = target_field or headers[col_idx - 1] or f"col_{col_idx}"

            is_id_field = cls_name == "STRING_LOCKED_ID" or (
                target_spec is not None and target_field in target_spec["id_fields"]
            )
            is_decimal_field = cls_name in ("DECIMAL_USD", "DECIMAL_QUANTITY") or (
                target_spec is not None and target_field in target_spec["decimal_fields"]
            )
            is_required_date = target_spec is not None and target_field in target_spec["date_fields"]
            is_required_target = target_spec is not None and target_field in target_spec["required"]

            if is_id_field:
                if is_required_target and not raw_cell:
                    would_quarantine_count += 1
                    quarantine_reasons.append(
                        {
                            "row_number": row_num,
                            "field": field_label,
                            "reason": "MISSING_REQUIRED_IDENTIFIER",
                            "provenance_ref": f"csv:{row_num}:{col_idx}",
                        }
                    )
                    row_quarantined = True
                    break
                if raw_cell and _SCIENTIFIC_NOTATION_RE.fullmatch(raw_cell):
                    would_quarantine_count += 1
                    quarantine_reasons.append(
                        {
                            "row_number": row_num,
                            "field": field_label,
                            "reason": "SCIENTIFIC_NOTATION_ID_HOLD",
                            "provenance_ref": f"csv:{row_num}:{col_idx}",
                        }
                    )
                    row_quarantined = True
                    break
                if raw_cell and _LEADING_ZERO_ID_RE.fullmatch(raw_cell):
                    row_lz_candidates.append(raw_cell)
            elif is_decimal_field:
                ok_dec, dec_reason = _validate_decimal_text(
                    raw_cell,
                    allow_currency_symbol=(cls_name == "DECIMAL_USD"),
                )
                if not ok_dec:
                    would_quarantine_count += 1
                    quarantine_reasons.append(
                        {
                            "row_number": row_num,
                            "field": field_label,
                            "reason": dec_reason,
                            "provenance_ref": f"csv:{row_num}:{col_idx}",
                        }
                    )
                    row_quarantined = True
                    break
            elif is_required_date:
                if not raw_cell or not _is_valid_iso_or_known_date(raw_cell):
                    would_quarantine_count += 1
                    quarantine_reasons.append(
                        {
                            "row_number": row_num,
                            "field": field_label,
                            "reason": "INVALID_DATE",
                            "provenance_ref": f"csv:{row_num}:{col_idx}",
                        }
                    )
                    row_quarantined = True
                    break

        if not row_quarantined:
            would_parse_count += 1
            for lz_id in row_lz_candidates:
                if lz_id not in seen_leading_zeros:
                    seen_leading_zeros.add(lz_id)
                    leading_zero_ids.append(lz_id)

    if row_width_anomalies > 0:
        header_anomalies.append(
            {
                "code": "HEADER_ANOMALY_HOLD",
                "reason": "INCONSISTENT_COLUMN_COUNT",
                "affected_rows": row_width_anomalies,
            }
        )

    contains_name_pii = any(
        c["classification"] == "CONTAINS_NAME_PII_RESTRICTED_TEST_DATA" for c in columns_info
    )

    hold_reasons: list[str] = ["DRAFT_REQUIRES_HUMAN_APPROVAL"]
    if header_anomalies:
        hold_reasons.append("HEADER_ANOMALY_HOLD")
    if proposed_target == "UNKNOWN_TARGET_HOLD":
        hold_reasons.append("UNKNOWN_TARGET_HOLD")
    if blocked_pii_fields_count > 0:
        hold_reasons.append("SUSPECTED_PII_BLOCKED")
    if would_quarantine_count > 0:
        hold_reasons.append("SHADOW_QUARANTINE_ROWS_PRESENT")
    if contains_name_pii:
        hold_reasons.append("CONTAINS_NAME_PII_RESTRICTED_TEST_DATA")

    draft_contract: dict[str, Any] = {
        "schema": REA_DRAFT_SCHEMA,
        "contract_status": "DRAFT_REQUIRES_HUMAN_APPROVAL",
        "auto_activated": False,
        "live_connector_active": False,
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "proposed_target_contract": proposed_target,
        "source_filename": safe_filename,
        "source_sha256": source_sha256,
        "delimiter": delimiter,
        "delimiter_name": delimiter_name,
        "pii_guard_mode": PII_GUARD_MODE,
        "contains_name_pii": contains_name_pii,
        "data_scope": DATA_SCOPE,
        "column_mappings": sanitized_mappings,
        "blocked_pii_columns": blocked_pii_columns,
        "unmapped_required_fields": unmapped_required,
        "hold_reasons": hold_reasons,
    }
    draft_contract_sha256 = _canonical_digest(draft_contract)
    draft_contract["draft_contract_sha256"] = draft_contract_sha256

    shadow_preview: dict[str, Any] = {
        "sample_rows_tested": len(sampled_rows),
        "max_sample_rows": max_sample_rows,
        "total_rows_seen": total_non_empty_rows,
        "truncated_by_sample_cap": truncated_by_sample_cap,
        "would_parse_count": would_parse_count,
        "would_quarantine_count": would_quarantine_count,
        "blocked_pii_fields_count": blocked_pii_fields_count,
        "leading_zero_ids_preserved": leading_zero_ids,
        "quarantine_reasons": quarantine_reasons,
        "live_state_mutated": False,
        "financial_math_mutated": False,
    }

    return {
        "schema": REA_DRAFT_SCHEMA,
        "layer": "intake",
        "product": "DISPATER",
        "source_filename": safe_filename,
        "source_sha256": source_sha256,
        "byte_length": len(raw_bytes),
        "dialect": {
            "delimiter": delimiter,
            "delimiter_name": delimiter_name,
            "line_ending": line_ending,
            "had_utf8_bom": had_bom,
        },
        "header_anomalies": header_anomalies,
        "columns": columns_info,
        "proposed_target_contract": proposed_target,
        "contract_status": "DRAFT_REQUIRES_HUMAN_APPROVAL",
        "auto_activated": False,
        "live_connector_active": False,
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "pii_guard_mode": PII_GUARD_MODE,
        "contains_name_pii": contains_name_pii,
        "data_scope": DATA_SCOPE,
        "hold_reasons": hold_reasons,
        "draft_contract_sha256": draft_contract_sha256,
        "draft_contract": draft_contract,
        "shadow_preview": shadow_preview,
    }
