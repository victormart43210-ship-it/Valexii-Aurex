"""Read-only CSV snapshot intake, financial flow, and compliance/iron/DOT reconstruction.

100% Python standard library. Exact Decimal/cents accounting (zero binary floats).

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface. Products: DISPATER, MEDAURUS.
- Evidence -> Qualification -> Reality -> Authority -> Effect.
- UNKNOWN, UNAVAILABLE, or missing evidence NEVER defaults to PASS or COMPLIANT.
- INDEPENDENT_ACCEPTANCE=HOLD | PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE |
  COMPLIANCE_AUTHORITY=NONE | PERMITTED_EFFECT=NONE.
- Imported CSV snapshots are STATIC_EXPORT_SNAPSHOTs (live_connector_active=False);
  never presented as live ADP/Paycom/ERP/CMMS API connections.
- Distinct local file SHA-256 digests NEVER equate to independent multi-system verification.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

RECONSTRUCTION_SCHEMA = "valexii.dispater.intake.csv_reconstruction.v1"
AUDIT_PACKET_SCHEMA = "valexii.dispater.owner_audit_packet.v1"
DATA_SCOPE = "SYNTHETIC_OR_AUTHORIZED_TEST_DATA_ONLY"
PII_GUARD_MODE = "HEURISTIC_ALLOWLIST_NOT_EXHAUSTIVE"
PII_ACKNOWLEDGMENT = (
    "Employee names and workforce identifiers are PII; execute only on synthetic "
    "or explicitly authorized test snapshots."
)
PROFILE_AUTHORITY = "DECLARED_DEMO_PROFILE_UNVERIFIED"
DEFAULT_SYNTHETIC_AS_OF_DATE = "2026-10-31"
EXPIRING_SOON_WINDOW_DAYS = 30
MAX_CSV_PAYLOAD_BYTES = 1_048_576  # 1 MiB

ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC_CSV_PACK_DIR = ROOT / "examples" / "industrial_synthetic" / "csv_pack"

# Explicit frozen declarative contracts matching the 5 intake bays/streams.
CSV_CONTRACTS: dict[str, dict[str, Any]] = {
    "adp_timecards": {
        "contract_kind": "adp_timecards",
        "adapter_id": "adapter:adp",
        "label": "ADP Payroll & Timekeeping CSV Snapshot",
        "required_headers": (
            "employee_id",
            "employee_name",
            "job_id",
            "work_date",
            "regular_hours",
            "overtime_hours",
            "pay_rate_usd",
        ),
        "optional_headers": ("record_id", "role", "cost_center", "shift_code", "department", "notes"),
        "decimal_fields": ("regular_hours", "overtime_hours", "pay_rate_usd"),
        "id_fields": ("employee_id", "job_id", "record_id", "cost_center", "shift_code"),
    },
    "paycom_timecards": {
        "contract_kind": "paycom_timecards",
        "adapter_id": "adapter:paycom",
        "label": "Paycom HR & Time CSV Snapshot",
        "required_headers": (
            "employee_id",
            "employee_name",
            "job_id",
            "work_date",
            "regular_hours",
            "overtime_hours",
            "pay_rate_usd",
        ),
        "optional_headers": ("record_id", "role", "department", "roster_status", "notes"),
        "decimal_fields": ("regular_hours", "overtime_hours", "pay_rate_usd"),
        "id_fields": ("employee_id", "job_id", "record_id"),
    },
    "gl_ap_ar": {
        "contract_kind": "gl_ap_ar",
        "adapter_id": "adapter:financial_records",
        "label": "Financial Records / GL (AP/AR) CSV Snapshot",
        "required_headers": (
            "entry_id",
            "ledger_type",
            "reference_id",
            "counterparty",
            "posting_date",
            "amount_usd",
            "status",
        ),
        "optional_headers": ("job_id", "invoice_id", "purchase_order", "gl_account", "memo"),
        "decimal_fields": ("amount_usd",),
        "id_fields": ("entry_id", "reference_id", "job_id", "invoice_id", "purchase_order", "gl_account"),
    },
    "maintenance_iron_dot": {
        "contract_kind": "maintenance_iron_dot",
        "adapter_id": "adapter:maintenance",
        "label": "Maintenance, Heavy Equipment, DOT & Pressure Iron CSV Snapshot",
        "required_headers": (
            "asset_id",
            "asset_class",
            "unit_name",
            "event_type",
            "event_date",
            "status",
        ),
        "optional_headers": (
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
    },
    "employee_certifications": {
        "contract_kind": "employee_certifications",
        "adapter_id": None,
        "label": "Employee Safety & Operator Certifications CSV Snapshot",
        "required_headers": (
            "employee_id",
            "employee_name",
            "profile_id",
            "requirement_code",
            "issued_date",
            "expiration_date",
        ),
        "optional_headers": ("requirement_name", "issuer", "credential_id", "status_note", "job_id"),
        "decimal_fields": (),
        "id_fields": ("employee_id", "profile_id", "requirement_code", "credential_id", "job_id"),
    },
}

ALLOWED_ASSET_CLASSES: frozenset[str] = frozenset(
    {"HEAVY_EQUIPMENT", "DOT_VEHICLE", "PRESSURE_IRON"}
)

# Declared synthetic compliance profiles (explicitly unverified demo definitions).
DECLARED_COMPLIANCE_PROFILES: dict[str, dict[str, Any]] = {
    "SHELL_DEMO_PROFILE": {
        "profile_id": "SHELL_DEMO_PROFILE",
        "label": "Shell Operator Safety Profile (Declared Demo)",
        "profile_authority": PROFILE_AUTHORITY,
        "compliance_authority": "NONE",
        "subject_kind": "EMPLOYEE",
        "declared_requirements": ("PEC_SAFELAND", "H2S_CLEAR", "SHELL_SITE_ORIENTATION"),
        "search_aliases": ("shell", "pec", "safeland", "h2s"),
    },
    "CHEVRON_DEMO_PROFILE": {
        "profile_id": "CHEVRON_DEMO_PROFILE",
        "label": "Chevron Operator Safety Profile (Declared Demo)",
        "profile_authority": PROFILE_AUTHORITY,
        "compliance_authority": "NONE",
        "subject_kind": "EMPLOYEE",
        "declared_requirements": ("PEC_SAFELAND", "H2S_CLEAR", "CHEVRON_HES_ORIENTATION"),
        "search_aliases": ("chevron", "hes", "pec", "safeland", "h2s"),
    },
    "DOT_DEMO_PROFILE": {
        "profile_id": "DOT_DEMO_PROFILE",
        "label": "DOT Commercial Fleet & Driver Profile (Declared Demo)",
        "profile_authority": PROFILE_AUTHORITY,
        "compliance_authority": "NONE",
        "subject_kind": "EMPLOYEE_OR_EQUIPMENT",
        "declared_requirements": ("CDL_CLASS_A", "DOT_MEDICAL_CARD", "DOT_ANNUAL_INSPECTION"),
        "search_aliases": ("dot", "usdot", "cdl", "fmcsa", "medical"),
    },
    "PRESSURE_IRON_DEMO_PROFILE": {
        "profile_id": "PRESSURE_IRON_DEMO_PROFILE",
        "label": "High-Pressure / Treating Iron Recertification Profile (Declared Demo)",
        "profile_authority": PROFILE_AUTHORITY,
        "compliance_authority": "NONE",
        "subject_kind": "EQUIPMENT",
        "declared_requirements": ("IRON_UT_THICKNESS_CERT", "IRON_HYDROSTATIC_RECERT"),
        "search_aliases": ("iron", "pressure", "treating", "1502", "hydrostatic", "ut"),
    },
}

COMPLIANCE_SEVERITY_ORDER: dict[str, int] = {
    "VALID_WITHIN_DECLARED_WINDOW": 0,
    "EXPIRING_SOON_ADVISORY": 1,
    "UNKNOWN_COMPLIANCE_HOLD": 2,
    "MISSING_EVIDENCE_HOLD": 3,
    "EXPIRED_HOLD": 4,
}

# Heuristic PII header and value blocklists (non-exhaustive; explicitly labeled).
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

_DECIMAL_STR_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SCIENTIFIC_NOTATION_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?[eE][+-]?\d+$")
_FORMULA_PREFIX_CHARS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
CROSSWALK_OVERRIDE_FIELDS: tuple[str, ...] = (
    "raw_alias",
    "canonical_id",
    "entity_kind",
    "approved_by",
    "reason",
)
_REQUIRED_DATE_FIELDS_BY_CONTRACT: dict[str, tuple[str, ...]] = {
    "adp_timecards": ("work_date",),
    "paycom_timecards": ("work_date",),
    "gl_ap_ar": ("posting_date",),
    "maintenance_iron_dot": ("event_date",),
    "employee_certifications": ("issued_date",),
}

SYNTHETIC_CSV_PACK_FILES: tuple[tuple[str, str], ...] = (
    ("adp_timecards", "adp_timecards.csv"),
    ("employee_certifications", "employee_certifications.csv"),
    ("maintenance_iron_dot", "equipment_iron_dot.csv"),
    ("gl_ap_ar", "gl_ap_ar.csv"),
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def has_formula_injection_prefix(value: str) -> bool:
    """Return True if a text cell starts with a CSV/Excel formula-injection prefix."""
    if not isinstance(value, str) or not value:
        return False
    if value[0] in _FORMULA_PREFIX_CHARS:
        return True
    stripped = value.lstrip(" \t\r\n")
    return bool(stripped) and stripped[0] in ("=", "+", "-", "@")


def neutralize_formula_text(value: Any) -> str:
    """Neutralize CSV/Excel formula-injection prefixes (=, +, -, @, \\t, \\r) for exported text.

    Callers should retain raw unmodified values separately inside provenance.
    """
    text = "" if value is None else str(value)
    if not text:
        return ""
    if has_formula_injection_prefix(text):
        return "'" + text
    return text


def _md_escape_cell(value: Any) -> str:
    """Neutralize formula injection, Markdown pipes/newlines, and raw HTML angle brackets."""
    safe = neutralize_formula_text(value)
    safe = safe.replace("\r", "\\r").replace("\n", " ").replace("\t", "\\t")
    safe = safe.replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")
    return safe


def compute_crosswalk_override_sha256(entry: Mapping[str, Any]) -> str:
    """Compute deterministic SHA-256 signature over a signed human crosswalk override."""
    payload = {key: str(entry[key]) for key in CROSSWALK_OVERRIDE_FIELDS}
    return canonical_digest(payload)


def validate_crosswalk_overrides(
    crosswalk_overrides: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None,
) -> list[dict[str, str]]:
    """Validate signed human crosswalk override entries fail-closed."""
    if not crosswalk_overrides:
        return []
    raw_entries: list[Mapping[str, Any]]
    if isinstance(crosswalk_overrides, Mapping):
        raw_entries = list(crosswalk_overrides.values())
    elif isinstance(crosswalk_overrides, Sequence) and not isinstance(crosswalk_overrides, (str, bytes)):
        raw_entries = list(crosswalk_overrides)
    else:
        raise TypeError("crosswalk_overrides must be a sequence or mapping of override records")

    validated: list[dict[str, str]] = []
    seen_targets: dict[tuple[str, str], str] = {}
    for entry in raw_entries:
        if not isinstance(entry, Mapping):
            raise ValueError("INVALID_CROSSWALK_OVERRIDE: entry must be a mapping")
        cleaned: dict[str, str] = {}
        for field_name in CROSSWALK_OVERRIDE_FIELDS:
            val = entry.get(field_name)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"INVALID_CROSSWALK_OVERRIDE: missing {field_name}")
            cleaned[field_name] = val.strip()
        if cleaned["entity_kind"] not in ("EMPLOYEE", "EQUIPMENT"):
            raise ValueError("INVALID_CROSSWALK_OVERRIDE: entity_kind must be EMPLOYEE or EQUIPMENT")
        if _SCIENTIFIC_NOTATION_RE.fullmatch(cleaned["canonical_id"]):
            raise ValueError("INVALID_CROSSWALK_CANONICAL_ID: scientific notation rejected")
        provided_sha = entry.get("override_sha256")
        expected_sha = compute_crosswalk_override_sha256(cleaned)
        if not isinstance(provided_sha, str) or provided_sha != expected_sha:
            raise ValueError("INVALID_CROSSWALK_OVERRIDE_SIGNATURE")
        alias_key = (cleaned["entity_kind"], cleaned["raw_alias"])
        if alias_key in seen_targets and seen_targets[alias_key] != cleaned["canonical_id"]:
            raise ValueError("CONFLICTING_CROSSWALK_OVERRIDES")
        seen_targets[alias_key] = cleaned["canonical_id"]
        cleaned["override_sha256"] = expected_sha
        validated.append(cleaned)
    return validated


def parse_exact_decimal(raw: Any, *, allow_negative: bool = False) -> Decimal:
    """Parse exact Decimal without ever admitting Python binary floats or booleans."""
    if isinstance(raw, bool):
        raise TypeError("BOOLEAN_REJECTED_AS_DECIMAL")
    if isinstance(raw, float):
        raise TypeError("BINARY_FLOAT_REJECTED")
    if isinstance(raw, Decimal):
        if not raw.is_finite():
            raise ValueError("NON_FINITE_DECIMAL")
        dec = raw
    elif isinstance(raw, int):
        dec = Decimal(raw)
    elif isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned or not _DECIMAL_STR_RE.fullmatch(cleaned):
            raise ValueError(f"MALFORMED_DECIMAL: {cleaned!r}")
        try:
            dec = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"MALFORMED_DECIMAL: {cleaned!r}") from exc
    else:
        raise TypeError(f"UNSUPPORTED_DECIMAL_TYPE: {type(raw).__name__}")

    if not allow_negative and dec < Decimal("0"):
        raise ValueError("NEGATIVE_VALUE_NOT_ALLOWED")
    cents = dec * Decimal("100")
    if cents != cents.to_integral_value():
        raise ValueError(f"SUB_CENT_PRECISION_REJECTED: {raw!r}")
    return dec.quantize(Decimal("0.01"))


def decimal_to_cents(value: Decimal | str | int) -> int:
    dec = parse_exact_decimal(value, allow_negative=True)
    return int(dec * 100)


def parse_explicit_as_of_date(as_of_date: str | date) -> date:
    """Require an explicit caller as_of_date; never fabricate wall-clock dates."""
    if isinstance(as_of_date, date):
        return as_of_date
    if not isinstance(as_of_date, str) or not _ISO_DATE_RE.fullmatch(as_of_date.strip()):
        raise ValueError("EXPLICIT_AS_OF_DATE_REQUIRED (expected YYYY-MM-DD)")
    return date.fromisoformat(as_of_date.strip())


def _parse_iso_date_optional(raw: str) -> tuple[date | None, str]:
    text = raw.strip()
    if not text:
        return None, "MISSING"
    if not _ISO_DATE_RE.fullmatch(text):
        return None, "INVALID"
    try:
        return date.fromisoformat(text), "VALID"
    except ValueError:
        return None, "INVALID"


def _normalize_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def _worst_compliance_status(statuses: Sequence[str]) -> str:
    if not statuses:
        return "UNKNOWN_COMPLIANCE_HOLD"
    return max(statuses, key=lambda s: COMPLIANCE_SEVERITY_ORDER.get(s, 3))


@dataclass(frozen=True, slots=True)
class QuarantinedRow:
    contract_kind: str
    filename: str
    file_sha256: str
    row_number: int
    reason: str
    field: str
    provenance_ref: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ComplianceRequirement:
    requirement_id: str
    subject_id: str
    subject_kind: str
    profile_id: str
    profile_authority: str
    compliance_authority: str
    requirement_code: str
    requirement_name: str
    issued_date: str
    expiration_date: str
    as_of_date: str
    days_until_expiration: int | None
    status: str
    file_sha256: str
    provenance_ref: str
    filename: str
    credential_id: str = ""
    inspection_standard: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class TimelineEvent:
    event_id: str
    subject_id: str
    subject_kind: str
    event_date: str
    event_kind: str
    title: str
    status: str
    details: dict[str, Any]
    file_sha256: str
    provenance_ref: str
    filename: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EntityLink:
    link_id: str
    from_id: str
    to_id: str
    link_kind: str
    evidence_provenance: list[str]
    telemetry_class: str = "DERIVED_RELATIONSHIP"
    hold_state: str = "HOLD"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class EmployeeEntity:
    employee_id: str
    display_name: str
    roles: tuple[str, ...]
    compliance_profiles: tuple[str, ...]
    compliance_status: str
    compliance_authority: str
    profile_authority: str
    total_regular_hours: str
    total_overtime_hours: str
    total_paid_hours: str
    total_paid_labor_usd: str
    linked_job_ids: tuple[str, ...]
    hold_flags: tuple[str, ...]
    provenance: tuple[dict[str, str], ...]
    compliance_requirements: tuple[ComplianceRequirement, ...] = field(default_factory=tuple)
    timeline: tuple[TimelineEvent, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "employee_id": self.employee_id,
            "display_name": self.display_name,
            "roles": list(self.roles),
            "compliance_profiles": list(self.compliance_profiles),
            "compliance_status": self.compliance_status,
            "compliance_authority": self.compliance_authority,
            "profile_authority": self.profile_authority,
            "total_regular_hours": self.total_regular_hours,
            "total_overtime_hours": self.total_overtime_hours,
            "total_paid_hours": self.total_paid_hours,
            "total_paid_labor_usd": self.total_paid_labor_usd,
            "linked_job_ids": list(self.linked_job_ids),
            "hold_flags": list(self.hold_flags),
            "provenance": [dict(p) for p in self.provenance],
            "compliance_requirements": [r.to_dict() for r in self.compliance_requirements],
            "timeline": [t.to_dict() for t in self.timeline],
        }


@dataclass(frozen=True, slots=True)
class EquipmentEntity:
    asset_id: str
    asset_class: str
    unit_name: str
    serial_number: str
    usdot_number: str
    compliance_profiles: tuple[str, ...]
    compliance_status: str
    compliance_authority: str
    profile_authority: str
    downtime_windows: tuple[dict[str, str], ...]
    linked_job_ids: tuple[str, ...]
    hold_flags: tuple[str, ...]
    provenance: tuple[dict[str, str], ...]
    compliance_requirements: tuple[ComplianceRequirement, ...] = field(default_factory=tuple)
    timeline: tuple[TimelineEvent, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_class": self.asset_class,
            "unit_name": self.unit_name,
            "serial_number": self.serial_number,
            "usdot_number": self.usdot_number,
            "compliance_profiles": list(self.compliance_profiles),
            "compliance_status": self.compliance_status,
            "compliance_authority": self.compliance_authority,
            "profile_authority": self.profile_authority,
            "downtime_windows": [dict(w) for w in self.downtime_windows],
            "linked_job_ids": list(self.linked_job_ids),
            "hold_flags": list(self.hold_flags),
            "provenance": [dict(p) for p in self.provenance],
            "compliance_requirements": [r.to_dict() for r in self.compliance_requirements],
            "timeline": [t.to_dict() for t in self.timeline],
        }


def parse_csv_snapshot(
    contract_kind: str,
    raw_csv: bytes | str,
    *,
    filename: str,
    authorize_read_only: bool = False,
    synthetic_demo: bool = False,
) -> dict[str, Any]:
    """Parse a single read-only CSV snapshot against its frozen contract.

    Enforces:
    - authorize_read_only=True
    - Strict per-contract column allowlist + heuristic PII header/value blocking
    - FROZEN_CONTRACT_HOLD on missing required headers
    - QuarantinedRow on malformed Decimal fields (never silently coerced to 0.00)
    - String-locked IDs preserving leading zeros
    - Exact file SHA-256 and csv:row:col provenance
    """
    if authorize_read_only is not True:
        raise PermissionError("authorize_read_only=True is required for CSV snapshot intake")
    if contract_kind not in CSV_CONTRACTS:
        raise ValueError(
            f"Unsupported contract_kind {contract_kind!r}; allowed: {', '.join(sorted(CSV_CONTRACTS))}"
        )

    raw_bytes = raw_csv.encode("utf-8") if isinstance(raw_csv, str) else bytes(raw_csv)
    if len(raw_bytes) > MAX_CSV_PAYLOAD_BYTES:
        raise ValueError(f"CSV payload exceeds {MAX_CSV_PAYLOAD_BYTES} byte limit")
    if not raw_bytes.strip():
        raise ValueError("CSV payload is empty")

    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV payload must be valid UTF-8") from exc
    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")

    file_sha256 = sha256_bytes(raw_bytes)
    contract = CSV_CONTRACTS[contract_kind]
    required_headers: tuple[str, ...] = contract["required_headers"]
    optional_headers: tuple[str, ...] = contract["optional_headers"]
    allowlist = set(required_headers) | set(optional_headers)
    decimal_fields: tuple[str, ...] = contract["decimal_fields"]
    id_fields: tuple[str, ...] = contract["id_fields"]
    required_date_fields: tuple[str, ...] = _REQUIRED_DATE_FIELDS_BY_CONTRACT.get(contract_kind, ())

    coupling_state = (
        "COUPLED_SYNTHETIC_CSV_SNAPSHOT"
        if synthetic_demo
        else "IMPORTED_CSV_SNAPSHOT_READ_ONLY"
    )
    telemetry_class = "SYNTHETIC_DEMO" if synthetic_demo else "OBSERVED_EVENT"

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_headers = next(reader)
    except StopIteration as exc:
        raise ValueError("CSV payload has no header row") from exc

    normalized_headers = [h.lstrip("\ufeff").strip() for h in raw_headers]
    header_counts = Counter(normalized_headers)
    header_to_col_index: dict[str, int] = {}
    pii_blocked_events: list[dict[str, Any]] = []
    dropped_unallowlisted_columns = 0

    for idx, header in enumerate(normalized_headers, start=1):
        if _PII_HEADER_RE.search(header):
            pii_blocked_events.append(
                {
                    "code": "PII_FIELD_BLOCKED",
                    "reason": "BLOCKED_HEADER",
                    "column_index": idx,
                    "row": 1,
                }
            )
            continue
        if header in allowlist:
            if header not in header_to_col_index:
                header_to_col_index[header] = idx
        else:
            dropped_unallowlisted_columns += 1

    missing_headers = [h for h in required_headers if h not in header_to_col_index]
    duplicate_required_headers = sorted(h for h in required_headers if header_counts[h] > 1)
    duplicate_allowlisted_headers = sorted(h for h in allowlist if header_counts[h] > 1)
    if missing_headers or duplicate_required_headers or duplicate_allowlisted_headers:
        hold_codes = ["FROZEN_CONTRACT_HOLD"]
        if duplicate_required_headers:
            hold_codes.append("DUPLICATE_REQUIRED_HEADER")
        elif duplicate_allowlisted_headers:
            hold_codes.append("DUPLICATE_ALLOWLISTED_HEADER")
        return {
            "schema": RECONSTRUCTION_SCHEMA,
            "contract_kind": contract_kind,
            "adapter_id": contract["adapter_id"],
            "label": contract["label"],
            "filename": filename,
            "file_sha256": file_sha256,
            "byte_length": len(raw_bytes),
            "status": "FROZEN_CONTRACT_HOLD",
            "hold_reasons": hold_codes,
            "missing_headers": missing_headers,
            "duplicate_headers": duplicate_allowlisted_headers,
            "coupling_state": coupling_state,
            "integration_mode": "STATIC_EXPORT_SNAPSHOT",
            "live_connector_active": False,
            "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
            "telemetry_class": telemetry_class,
            "data_scope": DATA_SCOPE,
            "pii_acknowledgment": PII_ACKNOWLEDGMENT,
            "pii_guard_mode": PII_GUARD_MODE,
            "pii_fields_blocked": len(pii_blocked_events),
            "pii_blocked_events": pii_blocked_events,
            "dropped_unallowlisted_columns": dropped_unallowlisted_columns,
            "accepted_rows": [],
            "quarantined_rows": [],
            "accepted_row_count": 0,
            "quarantined_row_count": 0,
            "authority_state": "HOLD",
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
            "permitted_effect": "NONE",
        }

    accepted_rows: list[dict[str, Any]] = []
    quarantined_rows: list[QuarantinedRow] = []

    for row_num, raw_row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in raw_row):
            continue

        row_values: dict[str, str] = {}
        row_raw_values: dict[str, str] = {}
        row_export_values: dict[str, str] = {}
        row_cells: dict[str, str] = {}
        row_pii_hits = 0
        row_formula_hits = 0

        for field_name, col_idx in header_to_col_index.items():
            raw_cell = raw_row[col_idx - 1] if (col_idx - 1) < len(raw_row) else ""
            cleaned = raw_cell.strip()
            blocked_pattern = None
            for pat_name, pat_re in _PII_VALUE_PATTERNS:
                if pat_re.search(cleaned):
                    blocked_pattern = pat_name
                    break
            if blocked_pattern is not None:
                row_pii_hits += 1
                pii_blocked_events.append(
                    {
                        "code": "PII_FIELD_BLOCKED",
                        "reason": blocked_pattern,
                        "column_index": col_idx,
                        "row": row_num,
                    }
                )
                row_values[field_name] = "[REDACTED_PII_FIELD_BLOCKED]"
                row_raw_values[field_name] = "[REDACTED_PII_FIELD_BLOCKED]"
                row_export_values[field_name] = "[REDACTED_PII_FIELD_BLOCKED]"
            else:
                # Preserve exact string (including leading zeros) & keep raw cell in provenance
                row_values[field_name] = cleaned
                row_raw_values[field_name] = raw_cell
                if field_name not in decimal_fields and has_formula_injection_prefix(raw_cell):
                    row_formula_hits += 1
                    row_export_values[field_name] = neutralize_formula_text(raw_cell)
                else:
                    row_export_values[field_name] = cleaned
            row_cells[field_name] = f"csv:{row_num}:{col_idx}"

        # Detect Excel scientific-notation ID corruption (e.g. 4.12E+02) — never coerce
        sci_failed = False
        for id_field in id_fields:
            id_val = row_values.get(id_field, "")
            if id_val and _SCIENTIFIC_NOTATION_RE.fullmatch(id_val):
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="SCIENTIFIC_NOTATION_ID_HOLD",
                        field=id_field,
                        provenance_ref=row_cells.get(id_field, f"csv:{row_num}:1"),
                    )
                )
                sci_failed = True
                break
        if sci_failed:
            continue

        # Validate required identifier fields are non-empty
        if contract_kind in ("adp_timecards", "paycom_timecards", "employee_certifications"):
            if not row_values.get("employee_id") or not row_values.get("employee_name"):
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="MISSING_REQUIRED_IDENTIFIER",
                        field="employee_id",
                        provenance_ref=row_cells.get("employee_id", f"csv:{row_num}:1"),
                    )
                )
                continue
        elif contract_kind == "maintenance_iron_dot":
            if not row_values.get("asset_id") or row_values.get("asset_class") not in ALLOWED_ASSET_CLASSES:
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="INVALID_ASSET_CLASS_OR_ID",
                        field="asset_class",
                        provenance_ref=row_cells.get("asset_class", f"csv:{row_num}:2"),
                    )
                )
                continue
        elif contract_kind == "gl_ap_ar":
            if not row_values.get("entry_id") or not row_values.get("reference_id"):
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="MISSING_REQUIRED_IDENTIFIER",
                        field="entry_id",
                        provenance_ref=row_cells.get("entry_id", f"csv:{row_num}:1"),
                    )
                )
                continue
            if row_values.get("ledger_type", "").upper() not in ("AP", "AR"):
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="INVALID_LEDGER_TYPE",
                        field="ledger_type",
                        provenance_ref=row_cells.get("ledger_type", f"csv:{row_num}:2"),
                    )
                )
                continue

        # Validate required ISO date columns fail-closed
        date_failed = False
        for date_field in required_date_fields:
            raw_dt = row_values.get(date_field, "")
            _, dt_state = _parse_iso_date_optional(raw_dt)
            if dt_state != "VALID":
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="INVALID_DATE",
                        field=date_field,
                        provenance_ref=row_cells.get(date_field, f"csv:{row_num}:1"),
                    )
                )
                date_failed = True
                break
        if date_failed:
            continue

        # Validate exact Decimal fields; quarantine malformed rows instead of coercing to 0.00
        decimal_failed = False
        for dec_field in decimal_fields:
            raw_dec = row_values.get(dec_field, "")
            try:
                parsed_dec = parse_exact_decimal(raw_dec)
                row_values[dec_field] = f"{parsed_dec:.2f}"
                row_export_values[dec_field] = f"{parsed_dec:.2f}"
            except (ValueError, TypeError):
                quarantined_rows.append(
                    QuarantinedRow(
                        contract_kind=contract_kind,
                        filename=filename,
                        file_sha256=file_sha256,
                        row_number=row_num,
                        reason="MALFORMED_DECIMAL",
                        field=dec_field,
                        provenance_ref=row_cells.get(dec_field, f"csv:{row_num}:1"),
                    )
                )
                decimal_failed = True
                break
        if decimal_failed:
            continue

        row_digest = canonical_digest(
            {
                "contract_kind": contract_kind,
                "file_sha256": file_sha256,
                "row_number": row_num,
                "values": row_values,
            }
        )
        accepted_rows.append(
            {
                "row_number": row_num,
                "values": row_values,
                "raw_values": row_raw_values,
                "export_values": row_export_values,
                "cells": row_cells,
                "file_sha256": file_sha256,
                "filename": filename,
                "record_sha256": row_digest,
                "pii_redactions": row_pii_hits,
                "formula_injection_neutralized": row_formula_hits,
            }
        )

    hold_reasons: list[str] = []
    if quarantined_rows:
        hold_reasons.append("QUARANTINED_ROWS_PRESENT")
    if pii_blocked_events:
        hold_reasons.append("PII_FIELD_BLOCKED")

    return {
        "schema": RECONSTRUCTION_SCHEMA,
        "contract_kind": contract_kind,
        "adapter_id": contract["adapter_id"],
        "label": contract["label"],
        "filename": filename,
        "file_sha256": file_sha256,
        "byte_length": len(raw_bytes),
        "status": "SNAPSHOT_PARSED_HOLD" if hold_reasons else "SNAPSHOT_PARSED_READ_ONLY",
        "hold_reasons": hold_reasons,
        "missing_headers": [],
        "duplicate_headers": [],
        "coupling_state": coupling_state,
        "integration_mode": "STATIC_EXPORT_SNAPSHOT",
        "live_connector_active": False,
        "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
        "telemetry_class": telemetry_class,
        "data_scope": DATA_SCOPE,
        "pii_acknowledgment": PII_ACKNOWLEDGMENT,
        "pii_guard_mode": PII_GUARD_MODE,
        "pii_fields_blocked": len(pii_blocked_events),
        "pii_blocked_events": pii_blocked_events,
        "dropped_unallowlisted_columns": dropped_unallowlisted_columns,
        "accepted_rows": accepted_rows,
        "quarantined_rows": [q.to_dict() for q in quarantined_rows],
        "accepted_row_count": len(accepted_rows),
        "quarantined_row_count": len(quarantined_rows),
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
    }


def evaluate_compliance_requirement(
    *,
    requirement_id: str,
    subject_id: str,
    subject_kind: str,
    profile_id: str,
    requirement_code: str,
    requirement_name: str,
    issued_date: str,
    expiration_date: str,
    as_of_date: date,
    file_sha256: str,
    provenance_ref: str,
    filename: str,
    credential_id: str = "",
    inspection_standard: str = "",
) -> ComplianceRequirement:
    """Fail-closed deterministic compliance evaluation against explicit as_of_date."""
    known_profile = profile_id in DECLARED_COMPLIANCE_PROFILES
    exp_dt, exp_state = _parse_iso_date_optional(expiration_date)
    iss_dt, iss_state = _parse_iso_date_optional(issued_date)
    days_until: int | None = None

    if exp_state == "MISSING":
        status = "MISSING_EVIDENCE_HOLD"
    elif exp_state == "INVALID" or iss_state == "INVALID":
        status = "UNKNOWN_COMPLIANCE_HOLD"
    elif not known_profile:
        status = "UNKNOWN_COMPLIANCE_HOLD"
    else:
        assert exp_dt is not None
        days_until = (exp_dt - as_of_date).days
        if iss_dt is not None and exp_dt < iss_dt:
            status = "UNKNOWN_COMPLIANCE_HOLD"
        elif days_until < 0:
            status = "EXPIRED_HOLD"
        elif days_until <= EXPIRING_SOON_WINDOW_DAYS:
            status = "EXPIRING_SOON_ADVISORY"
        else:
            status = "VALID_WITHIN_DECLARED_WINDOW"

    return ComplianceRequirement(
        requirement_id=requirement_id,
        subject_id=subject_id,
        subject_kind=subject_kind,
        profile_id=profile_id or "UNDECLARED_PROFILE",
        profile_authority=PROFILE_AUTHORITY,
        compliance_authority="NONE",
        requirement_code=requirement_code,
        requirement_name=requirement_name or requirement_code,
        issued_date=issued_date.strip(),
        expiration_date=expiration_date.strip(),
        as_of_date=as_of_date.isoformat(),
        days_until_expiration=days_until,
        status=status,
        file_sha256=file_sha256,
        provenance_ref=provenance_ref,
        filename=filename,
        credential_id=credential_id,
        inspection_standard=inspection_standard,
    )


def _extract_workbook_tables(assessment: Mapping[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    """Reconstruct table rows from live assess_local_workbook citations without modifying assessment."""
    tables: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
    if not assessment:
        return {}
    for cit in assessment.get("workbook_citations", []):
        table = str(cit.get("table") or cit.get("sheet") or "")
        row_num = str(cit.get("row", ""))
        rec_id = str(cit.get("record_id", ""))
        if not table or not row_num:
            continue
        key = (row_num, rec_id)
        entry = tables[table].setdefault(
            key,
            {
                "table": table,
                "row": row_num,
                "record_id": rec_id,
                "record_sha256": str(cit.get("record_sha256", "")),
                "source_filename": str(cit.get("source_filename", "")),
                "values": {},
                "cells": {},
            },
        )
        field_name = str(cit.get("field", ""))
        if field_name:
            entry["values"][field_name] = str(cit.get("value", ""))
            entry["cells"][field_name] = str(cit.get("cell_ref", f"{table}!{cit.get('cell', '')}"))

    out: dict[str, list[dict[str, Any]]] = {}
    for table, rows_map in tables.items():
        ordered = sorted(
            rows_map.values(),
            key=lambda r: (int(r["row"]) if str(r["row"]).isdigit() else 0, r["record_id"]),
        )
        out[table] = ordered
    return out


def compute_owner_financial_flow(
    assessment: Mapping[str, Any] | None,
    *,
    cross_csv_discrepancies: Sequence[Mapping[str, Any]] = (),
    paid_payroll_total_usd: Decimal = Decimal("0.00"),
) -> dict[str, Any]:
    """Compute deterministic Decimal owner financial flow preserving live assessment totals."""
    if not assessment:
        return {
            "billed_invoiced_usd": "0.00",
            "net_expected_after_adjustments_usd": "0.00",
            "collected_usd": "0.00",
            "outstanding_receivables_usd": "0.00",
            "receivable_separation": "SEPARATED",
            "identified_exposure_usd": "0.00",
            "potential_underbilling_usd": "0.00",
            "potential_overbilling_usd": "0.00",
            "potential_duplicate_expense_usd": "0.00",
            "unverified_exposure_usd": "0.00",
            "withheld_unresolved_usd": "0.00",
            "unverified_withheld_usd": "0.00",
            "confirmed_recovery_usd": "0.00",
            "snapshot_paid_payroll_usd": f"{paid_payroll_total_usd:.2f}",
            "cross_csv_discrepancy_count": len(cross_csv_discrepancies),
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
            "permitted_effect": "NONE",
        }

    summary = assessment["financial_summary"]
    recon_rows = assessment.get("payment_reconciliation", [])
    billed = sum(
        (parse_exact_decimal(str(r.get("gross_usd", "0.00")), allow_negative=True) for r in recon_rows),
        Decimal("0.00"),
    )
    net_expected = sum(
        (parse_exact_decimal(str(r.get("expected_usd", "0.00")), allow_negative=True) for r in recon_rows),
        Decimal("0.00"),
    )
    collected = sum(
        (parse_exact_decimal(str(r.get("received_net_usd", "0.00")), allow_negative=True) for r in recon_rows),
        Decimal("0.00"),
    )
    unverified_exp = parse_exact_decimal(str(summary.get("unverified_exposure_usd", "0.00")))
    withheld_unres = parse_exact_decimal(str(summary.get("withheld_unresolved_usd", "0.00")))
    unverified_withheld = (unverified_exp + withheld_unres).quantize(Decimal("0.01"))

    return {
        "billed_invoiced_usd": f"{billed:.2f}",
        "net_expected_after_adjustments_usd": f"{net_expected:.2f}",
        "collected_usd": f"{collected:.2f}",
        "outstanding_receivables_usd": str(summary.get("outstanding_receivables_usd", "0.00")),
        "receivable_separation": str(summary.get("receivable_separation", "SEPARATED")),
        "identified_exposure_usd": str(summary.get("identified_exposure_usd", "0.00")),
        "potential_underbilling_usd": str(summary.get("potential_underbilling_usd", "0.00")),
        "potential_overbilling_usd": str(summary.get("potential_overbilling_usd", "0.00")),
        "potential_duplicate_expense_usd": str(summary.get("potential_duplicate_expense_usd", "0.00")),
        "unverified_exposure_usd": f"{unverified_exp:.2f}",
        "withheld_unresolved_usd": f"{withheld_unres:.2f}",
        "unverified_withheld_usd": f"{unverified_withheld:.2f}",
        "confirmed_recovery_usd": "0.00",
        "snapshot_paid_payroll_usd": f"{paid_payroll_total_usd:.2f}",
        "cross_csv_discrepancy_count": len(cross_csv_discrepancies),
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
    }


def load_synthetic_csv_pack(
    *,
    pack_dir: Path | None = None,
    authorize_read_only: bool = False,
) -> list[dict[str, Any]]:
    """Load the 4 synthetic CSV demo files in read-only mode (returns raw inputs for reconstruction)."""
    if authorize_read_only is not True:
        raise PermissionError("authorize_read_only=True is required to load synthetic CSV pack")
    base = pack_dir if pack_dir is not None else SYNTHETIC_CSV_PACK_DIR
    loaded: list[dict[str, Any]] = []
    for contract_kind, filename in SYNTHETIC_CSV_PACK_FILES:
        path = base / filename
        raw = path.read_bytes()
        loaded.append(
            {
                "contract_kind": contract_kind,
                "filename": filename,
                "raw_csv": raw,
                "synthetic_demo": True,
            }
        )
    return loaded


def verify_exposure_conservation(
    live_assessment: Mapping[str, Any] | None,
    reconstruction: Mapping[str, Any],
) -> dict[str, Any]:
    """Double-entry exposure conservation verifier across live workbook and coupled CSV snapshots.

    Proves that coupling any subset of CSV snapshots NEVER double-counts or mutates
    live workbook exposure/receivables totals, and preserves confirmed_recovery_usd == "0.00"
    and independent_source_verification == "UNVERIFIED". Raises ValueError("DISPUTED_REPORT")
    on any violation.
    """
    flow = reconstruction.get("owner_financial_flow", {})
    if flow.get("confirmed_recovery_usd") != "0.00":
        raise ValueError("DISPUTED_REPORT: confirmed_recovery_usd must remain 0.00")
    if reconstruction.get("independent_source_verification") != "UNVERIFIED":
        raise ValueError("DISPUTED_REPORT: independent_source_verification must remain UNVERIFIED")
    if flow.get("financial_authority") != "NONE" or flow.get("compliance_authority") != "NONE":
        raise ValueError("DISPUTED_REPORT: financial/compliance authority must remain NONE")

    if not live_assessment:
        return {
            "status": "NO_LIVE_WORKBOOK_ASSESSMENT",
            "conserved": True,
            "coupled_csv_snapshots_count": len(reconstruction.get("snapshots", [])),
            "cross_csv_discrepancies_segregated": len(reconstruction.get("cross_csv_discrepancies", [])),
            "cross_csv_excluded_from_exposure": True,
            "confirmed_recovery_usd": "0.00",
            "independent_source_verification": "UNVERIFIED",
        }

    live_summary = live_assessment["financial_summary"]
    findings = live_assessment.get("findings", [])
    recon_rows = live_assessment.get("payment_reconciliation", [])

    resummed_exposure_cents = sum(
        (decimal_to_cents(str(f.get("exposure_usd", "0.00"))) for f in findings),
        0,
    )
    declared_exposure_cents = decimal_to_cents(str(live_summary.get("identified_exposure_usd", "0.00")))
    flow_exposure_cents = decimal_to_cents(str(flow.get("identified_exposure_usd", "0.00")))

    resummed_receivables_cents = sum(
        (decimal_to_cents(str(r.get("outstanding_usd", "0.00"))) for r in recon_rows),
        0,
    )
    declared_receivables_cents = decimal_to_cents(str(live_summary.get("outstanding_receivables_usd", "0.00")))
    flow_receivables_cents = decimal_to_cents(str(flow.get("outstanding_receivables_usd", "0.00")))

    # Per-invoice double-entry arithmetic verification
    for row in recon_rows:
        gross_c = decimal_to_cents(str(row.get("gross_usd", "0.00")))
        adj_c = decimal_to_cents(str(row.get("adjustment_usd", "0.00")))
        exp_c = int(row.get("expected_cents", gross_c + adj_c))
        rec_c = int(row.get("received_cents", 0))
        diff_c = int(row.get("difference_cents", rec_c - exp_c))
        if gross_c + adj_c != exp_c or (rec_c - exp_c) != diff_c:
            raise ValueError(
                f"DISPUTED_REPORT: double-entry invoice mismatch on {row.get('invoice_id')}"
            )

    if (
        resummed_exposure_cents != declared_exposure_cents
        or flow_exposure_cents != declared_exposure_cents
        or resummed_receivables_cents != declared_receivables_cents
        or flow_receivables_cents != declared_receivables_cents
        or flow.get("identified_exposure_usd") != str(live_summary.get("identified_exposure_usd"))
        or flow.get("outstanding_receivables_usd") != str(live_summary.get("outstanding_receivables_usd"))
        or flow.get("potential_underbilling_usd") != str(live_summary.get("potential_underbilling_usd"))
        or flow.get("potential_overbilling_usd") != str(live_summary.get("potential_overbilling_usd"))
        or flow.get("potential_duplicate_expense_usd") != str(live_summary.get("potential_duplicate_expense_usd", "0.00"))
        or str(live_summary.get("confirmed_recovery_usd")) != "0.00"
        or flow.get("receivable_separation") != str(live_summary.get("receivable_separation", "SEPARATED"))
    ):
        raise ValueError("DISPUTED_REPORT: exposure conservation violation across coupled CSV snapshots")

    return {
        "status": "VERIFIED_CONSERVED",
        "conserved": True,
        "live_identified_exposure_usd": str(live_summary["identified_exposure_usd"]),
        "live_identified_exposure_cents": declared_exposure_cents,
        "flow_identified_exposure_usd": str(flow["identified_exposure_usd"]),
        "live_outstanding_receivables_usd": str(live_summary.get("outstanding_receivables_usd", "0.00")),
        "live_outstanding_receivables_cents": declared_receivables_cents,
        "flow_outstanding_receivables_usd": str(flow["outstanding_receivables_usd"]),
        "double_entry_invoice_rows_checked": len(recon_rows),
        "coupled_csv_snapshots_count": len(reconstruction.get("snapshots", [])),
        "cross_csv_discrepancies_segregated": len(reconstruction.get("cross_csv_discrepancies", [])),
        "cross_csv_excluded_from_exposure": True,
        "confirmed_recovery_usd": "0.00",
        "independent_source_verification": "UNVERIFIED",
    }


def reconstruct_intake_snapshots(
    snapshots: Sequence[Mapping[str, Any]],
    *,
    as_of_date: str | date,
    authorize_read_only: bool = False,
    live_assessment: Mapping[str, Any] | None = None,
    crosswalk_overrides: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Parse CSV snapshots, build canonical entities/timelines, and run cross-CSV checks.

    Each item in ``snapshots`` is either:
    - a raw descriptor ``{"contract_kind", "filename", "raw_csv", "synthetic_demo"?}``, or
    - a pre-parsed snapshot dict returned by :func:`parse_csv_snapshot`.
    """
    if authorize_read_only is not True:
        raise PermissionError("authorize_read_only=True is required for intake reconstruction")
    as_of = parse_explicit_as_of_date(as_of_date)
    validated_overrides = validate_crosswalk_overrides(crosswalk_overrides)
    emp_overrides_by_alias = {
        ov["raw_alias"]: ov for ov in validated_overrides if ov["entity_kind"] == "EMPLOYEE"
    }
    equip_overrides_by_alias = {
        ov["raw_alias"]: ov for ov in validated_overrides if ov["entity_kind"] == "EQUIPMENT"
    }
    applied_overrides_by_sha: dict[str, dict[str, str]] = {}
    resolved_emp_name_aliases: set[tuple[str, str]] = set()
    resolved_equip_name_aliases: set[tuple[str, str]] = set()
    emp_direct_names: dict[str, set[str]] = defaultdict(set)
    emp_remapped_rows: dict[str, set[str]] = defaultdict(set)

    parsed_snapshots: list[dict[str, Any]] = []
    for item in snapshots:
        if "accepted_rows" in item and "file_sha256" in item and "contract_kind" in item:
            parsed_snapshots.append(dict(item))
        else:
            parsed_snapshots.append(
                parse_csv_snapshot(
                    str(item["contract_kind"]),
                    item["raw_csv"],
                    filename=str(item.get("filename") or f"{item['contract_kind']}.csv"),
                    authorize_read_only=True,
                    synthetic_demo=bool(item.get("synthetic_demo", False)),
                )
            )

    # Distinct local file SHA-256 digests (explicitly separate from independent verification!)
    file_digests: set[str] = set()
    if live_assessment and live_assessment.get("source_sha256"):
        file_digests.add(str(live_assessment["source_sha256"]))
    for snap in parsed_snapshots:
        if snap.get("file_sha256"):
            file_digests.add(str(snap["file_sha256"]))

    # Identity collision detection (zero silent fuzzy merging)
    emp_id_to_names: dict[str, set[str]] = defaultdict(set)
    emp_name_to_ids: dict[str, set[str]] = defaultdict(set)
    asset_id_to_meta: dict[str, set[tuple[str, str]]] = defaultdict(set)

    # Accumulators
    emp_roles: dict[str, set[str]] = defaultdict(set)
    emp_jobs: dict[str, set[str]] = defaultdict(set)
    emp_profiles: dict[str, set[str]] = defaultdict(set)
    emp_reg_hours: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    emp_ot_hours: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    emp_paid_usd: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    emp_prov: dict[str, list[dict[str, str]]] = defaultdict(list)
    emp_reqs: dict[str, list[ComplianceRequirement]] = defaultdict(list)
    emp_timeline: dict[str, list[TimelineEvent]] = defaultdict(list)

    equip_class: dict[str, str] = {}
    equip_name: dict[str, str] = {}
    equip_serial: dict[str, str] = {}
    equip_usdot: dict[str, str] = {}
    equip_profiles: dict[str, set[str]] = defaultdict(set)
    equip_jobs: dict[str, set[str]] = defaultdict(set)
    equip_downtime: dict[str, list[dict[str, str]]] = defaultdict(list)
    equip_prov: dict[str, list[dict[str, str]]] = defaultdict(list)
    equip_reqs: dict[str, list[ComplianceRequirement]] = defaultdict(list)
    equip_timeline: dict[str, list[TimelineEvent]] = defaultdict(list)

    payroll_by_job: dict[str, list[dict[str, Any]]] = defaultdict(list)
    gl_ap_rows: list[dict[str, Any]] = []
    gl_ar_rows: list[dict[str, Any]] = []
    links: list[EntityLink] = []
    seen_links: set[tuple[str, str, str]] = set()
    all_quarantined: list[dict[str, Any]] = []
    total_pii_blocked = 0
    contract_holds: list[dict[str, Any]] = []

    def _add_link(from_id: str, to_id: str, link_kind: str, prov_ref: str) -> None:
        key = (from_id, to_id, link_kind)
        if key in seen_links:
            return
        seen_links.add(key)
        links.append(
            EntityLink(
                link_id=f"link:{link_kind.lower()}:{from_id}->{to_id}",
                from_id=from_id,
                to_id=to_id,
                link_kind=link_kind,
                evidence_provenance=[prov_ref],
            )
        )

    for snap in parsed_snapshots:
        total_pii_blocked += int(snap.get("pii_fields_blocked", 0))
        all_quarantined.extend(snap.get("quarantined_rows", []))
        if snap.get("status") == "FROZEN_CONTRACT_HOLD":
            contract_holds.append(
                {
                    "code": "FROZEN_CONTRACT_HOLD",
                    "contract_kind": snap["contract_kind"],
                    "filename": snap["filename"],
                    "missing_headers": snap.get("missing_headers", []),
                }
            )
            continue

        kind = snap["contract_kind"]
        f_sha = snap["file_sha256"]
        fname = snap["filename"]

        for row in snap.get("accepted_rows", []):
            vals = row["values"]
            cells = row["cells"]
            rnum = row["row_number"]

            if kind in ("adp_timecards", "paycom_timecards"):
                raw_eid = vals["employee_id"]
                raw_ename = vals["employee_name"]
                eid = raw_eid
                ename = raw_ename
                applied_ov_sha = ""
                id_ov = emp_overrides_by_alias.get(raw_eid)
                if id_ov is not None:
                    eid = id_ov["canonical_id"]
                    applied_ov_sha = id_ov["override_sha256"]
                    applied_overrides_by_sha[applied_ov_sha] = id_ov
                    emp_remapped_rows[eid].add(ename)
                else:
                    emp_direct_names[eid].add(ename)
                name_ov = emp_overrides_by_alias.get(raw_ename)
                if name_ov is not None and name_ov["canonical_id"] == eid:
                    resolved_emp_name_aliases.add((eid, raw_ename))
                    applied_ov_sha = name_ov["override_sha256"]
                    applied_overrides_by_sha[applied_ov_sha] = name_ov

                job_id = vals["job_id"]
                wdate = vals["work_date"]
                reg_h = parse_exact_decimal(vals["regular_hours"])
                ot_h = parse_exact_decimal(vals["overtime_hours"])
                rate = parse_exact_decimal(vals["pay_rate_usd"])
                # Overtime paid at 1.5x base rate in exact Decimal for payroll cost tracking
                pay_usd = ((reg_h * rate) + (ot_h * rate * Decimal("1.5"))).quantize(Decimal("0.01"))

                emp_id_to_names[eid].add(ename)
                emp_name_to_ids[_normalize_name(ename)].add(eid)
                if vals.get("role"):
                    emp_roles[eid].add(vals["role"])
                if job_id:
                    emp_jobs[eid].add(job_id)
                emp_reg_hours[eid] += reg_h
                emp_ot_hours[eid] += ot_h
                emp_paid_usd[eid] += pay_usd

                prov_ref = cells.get("employee_id", f"csv:{rnum}:1")
                prov_entry: dict[str, str] = {
                    "filename": fname,
                    "contract_kind": kind,
                    "provenance_ref": prov_ref,
                    "file_sha256": f_sha,
                    "raw_employee_id": raw_eid,
                    "raw_employee_name": raw_ename,
                }
                if applied_ov_sha:
                    prov_entry["crosswalk_override_sha256"] = applied_ov_sha
                emp_prov[eid].append(prov_entry)
                emp_timeline[eid].append(
                    TimelineEvent(
                        event_id=f"tl:{kind}:{eid}:r{rnum}",
                        subject_id=eid,
                        subject_kind="EMPLOYEE",
                        event_date=wdate,
                        event_kind="TIMECARD_SHIFT",
                        title=f"{kind.upper()} shift on {job_id} ({reg_h:.2f} reg + {ot_h:.2f} OT hrs)",
                        status="OBSERVED_SNAPSHOT",
                        details={
                            "contract_kind": kind,
                            "job_id": job_id,
                            "regular_hours": f"{reg_h:.2f}",
                            "overtime_hours": f"{ot_h:.2f}",
                            "total_hours": f"{(reg_h + ot_h):.2f}",
                            "pay_rate_usd": f"{rate:.2f}",
                            "computed_pay_usd": f"{pay_usd:.2f}",
                        },
                        file_sha256=f_sha,
                        provenance_ref=prov_ref,
                        filename=fname,
                    )
                )
                payroll_by_job[job_id].append(
                    {
                        "employee_id": eid,
                        "employee_name": ename,
                        "contract_kind": kind,
                        "work_date": wdate,
                        "regular_hours": reg_h,
                        "overtime_hours": ot_h,
                        "total_hours": (reg_h + ot_h).quantize(Decimal("0.01")),
                        "pay_rate_usd": rate,
                        "computed_pay_usd": pay_usd,
                        "filename": fname,
                        "file_sha256": f_sha,
                        "provenance_ref": prov_ref,
                    }
                )
                if job_id:
                    _add_link(f"entity:employee:{eid}", f"job:{job_id}", "EMPLOYEE_WORKED_JOB", f"{fname}:{prov_ref}")

            elif kind == "employee_certifications":
                raw_eid = vals["employee_id"]
                raw_ename = vals["employee_name"]
                eid = raw_eid
                ename = raw_ename
                applied_ov_sha = ""
                id_ov = emp_overrides_by_alias.get(raw_eid)
                if id_ov is not None:
                    eid = id_ov["canonical_id"]
                    applied_ov_sha = id_ov["override_sha256"]
                    applied_overrides_by_sha[applied_ov_sha] = id_ov
                    emp_remapped_rows[eid].add(ename)
                else:
                    emp_direct_names[eid].add(ename)
                name_ov = emp_overrides_by_alias.get(raw_ename)
                if name_ov is not None and name_ov["canonical_id"] == eid:
                    resolved_emp_name_aliases.add((eid, raw_ename))
                    applied_ov_sha = name_ov["override_sha256"]
                    applied_overrides_by_sha[applied_ov_sha] = name_ov

                prof = vals["profile_id"]
                req_code = vals["requirement_code"]
                req_name = vals.get("requirement_name") or req_code
                iss = vals["issued_date"]
                exp = vals["expiration_date"]
                prov_ref = cells.get("expiration_date", f"csv:{rnum}:6")

                emp_id_to_names[eid].add(ename)
                emp_name_to_ids[_normalize_name(ename)].add(eid)
                if prof:
                    emp_profiles[eid].add(prof)
                if vals.get("job_id"):
                    emp_jobs[eid].add(vals["job_id"])

                cert_prov_entry: dict[str, str] = {
                    "filename": fname,
                    "contract_kind": kind,
                    "provenance_ref": prov_ref,
                    "file_sha256": f_sha,
                    "raw_employee_id": raw_eid,
                    "raw_employee_name": raw_ename,
                }
                if applied_ov_sha:
                    cert_prov_entry["crosswalk_override_sha256"] = applied_ov_sha
                emp_prov[eid].append(cert_prov_entry)
                req = evaluate_compliance_requirement(
                    requirement_id=f"comp:emp:{eid}:{prof}:{req_code}:r{rnum}",
                    subject_id=eid,
                    subject_kind="EMPLOYEE",
                    profile_id=prof,
                    requirement_code=req_code,
                    requirement_name=req_name,
                    issued_date=iss,
                    expiration_date=exp,
                    as_of_date=as_of,
                    file_sha256=f_sha,
                    provenance_ref=prov_ref,
                    filename=fname,
                    credential_id=vals.get("credential_id", ""),
                )
                emp_reqs[eid].append(req)
                emp_timeline[eid].append(
                    TimelineEvent(
                        event_id=f"tl:cert:{eid}:{req_code}:r{rnum}",
                        subject_id=eid,
                        subject_kind="EMPLOYEE",
                        event_date=exp or iss,
                        event_kind="COMPLIANCE_CERTIFICATION",
                        title=f"{prof} · {req_code} ({req.status})",
                        status=req.status,
                        details={
                            "profile_id": prof,
                            "profile_authority": PROFILE_AUTHORITY,
                            "compliance_authority": "NONE",
                            "requirement_code": req_code,
                            "issued_date": iss,
                            "expiration_date": exp,
                            "days_until_expiration": req.days_until_expiration,
                        },
                        file_sha256=f_sha,
                        provenance_ref=prov_ref,
                        filename=fname,
                    )
                )

            elif kind == "maintenance_iron_dot":
                raw_aid = vals["asset_id"]
                aid = raw_aid
                aclass = vals["asset_class"]
                uname = vals["unit_name"]
                applied_eq_sha = ""
                eq_id_ov = equip_overrides_by_alias.get(raw_aid)
                if eq_id_ov is not None:
                    aid = eq_id_ov["canonical_id"]
                    applied_eq_sha = eq_id_ov["override_sha256"]
                    applied_overrides_by_sha[applied_eq_sha] = eq_id_ov
                eq_name_ov = equip_overrides_by_alias.get(uname)
                if eq_name_ov is not None and eq_name_ov["canonical_id"] == aid:
                    resolved_equip_name_aliases.add((aid, uname))
                    applied_eq_sha = eq_name_ov["override_sha256"]
                    applied_overrides_by_sha[applied_eq_sha] = eq_name_ov

                ev_type = vals["event_type"]
                ev_date = vals["event_date"]
                ev_status = vals["status"]
                prov_ref = cells.get("asset_id", f"csv:{rnum}:1")

                asset_id_to_meta[aid].add((aclass, uname))
                equip_class.setdefault(aid, aclass)
                equip_name.setdefault(aid, uname)
                if vals.get("serial_number"):
                    equip_serial[aid] = vals["serial_number"]
                if vals.get("usdot_number"):
                    equip_usdot[aid] = vals["usdot_number"]
                if vals.get("job_id"):
                    equip_jobs[aid].add(vals["job_id"])
                    _add_link(f"entity:equipment:{aid}", f"job:{vals['job_id']}", "ASSET_ASSIGNED_JOB", f"{fname}:{prov_ref}")

                eq_prov_entry: dict[str, str] = {
                    "filename": fname,
                    "contract_kind": kind,
                    "provenance_ref": prov_ref,
                    "file_sha256": f_sha,
                    "raw_asset_id": raw_aid,
                }
                if applied_eq_sha:
                    eq_prov_entry["crosswalk_override_sha256"] = applied_eq_sha
                equip_prov[aid].append(eq_prov_entry)

                # Downtime work orders
                if ev_type == "DOWNTIME_WORK_ORDER" or vals.get("downtime_start"):
                    d_start = vals.get("downtime_start") or ev_date
                    d_end = vals.get("downtime_end") or d_start
                    equip_downtime[aid].append(
                        {
                            "work_order_id": vals.get("work_order_id", f"WO-r{rnum}"),
                            "downtime_start": d_start,
                            "downtime_end": d_end,
                            "status": ev_status,
                            "job_id": vals.get("job_id", ""),
                            "notes": vals.get("notes", ""),
                            "filename": fname,
                            "file_sha256": f_sha,
                            "provenance_ref": cells.get("downtime_start", prov_ref),
                        }
                    )
                    equip_timeline[aid].append(
                        TimelineEvent(
                            event_id=f"tl:maint:{aid}:wo:r{rnum}",
                            subject_id=aid,
                            subject_kind="EQUIPMENT",
                            event_date=d_start,
                            event_kind="CMMS_DOWNTIME_WORK_ORDER",
                            title=f"CMMS Downtime {vals.get('work_order_id', '')} ({d_start}..{d_end})",
                            status="HOLD",
                            details={
                                "asset_class": aclass,
                                "work_order_id": vals.get("work_order_id", ""),
                                "downtime_start": d_start,
                                "downtime_end": d_end,
                                "job_id": vals.get("job_id", ""),
                                "notes": vals.get("notes", ""),
                            },
                            file_sha256=f_sha,
                            provenance_ref=cells.get("downtime_start", prov_ref),
                            filename=fname,
                        )
                    )
                else:
                    # DOT or High-Pressure/Treating Iron compliance inspection
                    prof = vals.get("compliance_profile") or (
                        "DOT_DEMO_PROFILE"
                        if aclass == "DOT_VEHICLE"
                        else "PRESSURE_IRON_DEMO_PROFILE"
                        if aclass == "PRESSURE_IRON"
                        else "HEAVY_EQUIPMENT_UNDECLARED"
                    )
                    equip_profiles[aid].add(prof)
                    exp_ref = cells.get("expiration_date", prov_ref)
                    req = evaluate_compliance_requirement(
                        requirement_id=f"comp:eq:{aid}:{prof}:{ev_type}:r{rnum}",
                        subject_id=aid,
                        subject_kind="EQUIPMENT",
                        profile_id=prof,
                        requirement_code=ev_type,
                        requirement_name=f"{ev_type} ({vals.get('inspection_standard', aclass)})",
                        issued_date=ev_date,
                        expiration_date=vals.get("expiration_date", ""),
                        as_of_date=as_of,
                        file_sha256=f_sha,
                        provenance_ref=exp_ref,
                        filename=fname,
                        inspection_standard=vals.get("inspection_standard", ""),
                    )
                    equip_reqs[aid].append(req)
                    equip_timeline[aid].append(
                        TimelineEvent(
                            event_id=f"tl:insp:{aid}:{ev_type}:r{rnum}",
                            subject_id=aid,
                            subject_kind="EQUIPMENT",
                            event_date=vals.get("expiration_date") or ev_date,
                            event_kind="EQUIPMENT_INSPECTION",
                            title=f"{ev_type} [{req.status}]",
                            status=req.status,
                            details={
                                "asset_class": aclass,
                                "profile_id": prof,
                                "profile_authority": PROFILE_AUTHORITY,
                                "compliance_authority": "NONE",
                                "inspection_standard": vals.get("inspection_standard", ""),
                                "event_date": ev_date,
                                "expiration_date": vals.get("expiration_date", ""),
                                "days_until_expiration": req.days_until_expiration,
                                "job_id": vals.get("job_id", ""),
                            },
                            file_sha256=f_sha,
                            provenance_ref=exp_ref,
                            filename=fname,
                        )
                    )

            elif kind == "gl_ap_ar":
                ledger = vals["ledger_type"].upper()
                entry_obj = {
                    "entry_id": vals["entry_id"],
                    "ledger_type": ledger,
                    "reference_id": vals["reference_id"],
                    "counterparty": vals["counterparty"],
                    "posting_date": vals["posting_date"],
                    "amount_usd": parse_exact_decimal(vals["amount_usd"]),
                    "status": vals["status"],
                    "job_id": vals.get("job_id", ""),
                    "invoice_id": vals.get("invoice_id", ""),
                    "purchase_order": vals.get("purchase_order", ""),
                    "gl_account": vals.get("gl_account", ""),
                    "memo": vals.get("memo", ""),
                    "filename": fname,
                    "file_sha256": f_sha,
                    "provenance_ref": cells.get("amount_usd", f"csv:{rnum}:6"),
                }
                if ledger == "AP":
                    gl_ap_rows.append(entry_obj)
                elif ledger == "AR":
                    gl_ar_rows.append(entry_obj)

    # Detect AMBIGUOUS_IDENTITY_HOLD (zero silent fuzzy merging; signed overrides resolve exact targets only)
    ambiguous_identities: list[dict[str, Any]] = []
    ambiguous_emp_ids: set[str] = set()
    ambiguous_asset_ids: set[str] = set()
    resolved_emp_display_name: dict[str, str] = {}

    for eid, names in sorted(emp_id_to_names.items()):
        if len(names) > 1:
            # Exclude explicitly signed name aliases for this canonical ID
            remaining = sorted(n for n in names if (eid, n) not in resolved_emp_name_aliases)
            # If a signed ID-remap merged rows whose normalized name matches a direct canonical name, coalesce cleanly
            if len(remaining) > 1 and emp_remapped_rows.get(eid) and emp_direct_names.get(eid):
                direct_norms = {_normalize_name(n) for n in emp_direct_names[eid]}
                filtered = [
                    n for n in remaining
                    if n in emp_direct_names[eid] or _normalize_name(n) not in direct_norms
                ]
                if len(filtered) == 1:
                    remaining = filtered
            if len(remaining) == 1:
                resolved_emp_display_name[eid] = remaining[0]
            else:
                ambiguous_emp_ids.add(eid)
                ambiguous_identities.append(
                    {
                        "code": "AMBIGUOUS_IDENTITY_HOLD",
                        "entity_kind": "EMPLOYEE",
                        "reason": "CONFLICTING_NAMES_FOR_ID",
                        "employee_id": eid,
                        "observed_names": sorted(names),
                    }
                )
    for norm_name, ids in sorted(emp_name_to_ids.items()):
        if len(ids) > 1:
            ambiguous_emp_ids.update(ids)
            ambiguous_identities.append(
                {
                    "code": "AMBIGUOUS_IDENTITY_HOLD",
                    "entity_kind": "EMPLOYEE",
                    "reason": "DUPLICATE_NAME_ACROSS_IDS",
                    "normalized_name": norm_name,
                    "employee_ids": sorted(ids),
                }
            )
    for aid, metas in sorted(asset_id_to_meta.items()):
        if len(metas) > 1:
            remaining_metas = sorted(
                m for m in metas if (aid, m[1]) not in resolved_equip_name_aliases
            )
            if len(remaining_metas) == 1:
                equip_class[aid] = remaining_metas[0][0]
                equip_name[aid] = remaining_metas[0][1]
            else:
                ambiguous_asset_ids.add(aid)
                ambiguous_identities.append(
                    {
                        "code": "AMBIGUOUS_IDENTITY_HOLD",
                        "entity_kind": "EQUIPMENT",
                        "reason": "CONFLICTING_ASSET_METADATA_FOR_ID",
                        "asset_id": aid,
                        "observed_metadata": [list(m) for m in sorted(metas)],
                    }
                )

    # Build canonical EmployeeEntity records
    all_emp_ids = sorted(emp_id_to_names.keys())
    employee_entities: list[EmployeeEntity] = []
    for eid in all_emp_ids:
        names = sorted(emp_id_to_names[eid])
        reqs = sorted(
            emp_reqs[eid],
            key=lambda r: (r.profile_id, r.requirement_code, r.expiration_date, r.requirement_id),
        )
        tl = sorted(
            emp_timeline[eid],
            key=lambda e: (e.event_date or "9999-99-99", e.event_kind, e.event_id),
        )
        comp_status = (
            _worst_compliance_status([r.status for r in reqs])
            if reqs
            else "MISSING_EVIDENCE_HOLD"
        )
        hflags: list[str] = []
        if eid in ambiguous_emp_ids:
            hflags.append("AMBIGUOUS_IDENTITY_HOLD")
        if comp_status != "VALID_WITHIN_DECLARED_WINDOW":
            hflags.append(comp_status)

        reg_h = emp_reg_hours[eid].quantize(Decimal("0.01"))
        ot_h = emp_ot_hours[eid].quantize(Decimal("0.01"))
        tot_h = (reg_h + ot_h).quantize(Decimal("0.01"))
        paid = emp_paid_usd[eid].quantize(Decimal("0.01"))
        display_name = (
            resolved_emp_display_name[eid]
            if eid in resolved_emp_display_name
            else (names[0] if len(names) == 1 else " / ".join(names))
        )

        employee_entities.append(
            EmployeeEntity(
                employee_id=eid,
                display_name=display_name,
                roles=tuple(sorted(emp_roles[eid])),
                compliance_profiles=tuple(sorted(emp_profiles[eid])),
                compliance_status=comp_status,
                compliance_authority="NONE",
                profile_authority=PROFILE_AUTHORITY,
                total_regular_hours=f"{reg_h:.2f}",
                total_overtime_hours=f"{ot_h:.2f}",
                total_paid_hours=f"{tot_h:.2f}",
                total_paid_labor_usd=f"{paid:.2f}",
                linked_job_ids=tuple(sorted(emp_jobs[eid])),
                hold_flags=tuple(sorted(set(hflags))),
                provenance=tuple(emp_prov[eid]),
                compliance_requirements=tuple(reqs),
                timeline=tuple(tl),
            )
        )

    # Build canonical EquipmentEntity records
    all_asset_ids = sorted(asset_id_to_meta.keys())
    equipment_entities: list[EquipmentEntity] = []
    for aid in all_asset_ids:
        reqs = sorted(
            equip_reqs[aid],
            key=lambda r: (r.profile_id, r.requirement_code, r.expiration_date, r.requirement_id),
        )
        tl = sorted(
            equip_timeline[aid],
            key=lambda e: (e.event_date or "9999-99-99", e.event_kind, e.event_id),
        )
        comp_status = (
            _worst_compliance_status([r.status for r in reqs])
            if reqs
            else ("HOLD" if equip_downtime[aid] else "UNKNOWN_COMPLIANCE_HOLD")
        )
        hflags = []
        if aid in ambiguous_asset_ids:
            hflags.append("AMBIGUOUS_IDENTITY_HOLD")
        if equip_downtime[aid]:
            hflags.append("CMMS_DOWNTIME_RECORDED")
        if comp_status not in ("VALID_WITHIN_DECLARED_WINDOW",):
            hflags.append(comp_status)

        equipment_entities.append(
            EquipmentEntity(
                asset_id=aid,
                asset_class=equip_class[aid],
                unit_name=equip_name[aid],
                serial_number=equip_serial.get(aid, ""),
                usdot_number=equip_usdot.get(aid, ""),
                compliance_profiles=tuple(sorted(equip_profiles[aid])),
                compliance_status=comp_status,
                compliance_authority="NONE",
                profile_authority=PROFILE_AUTHORITY,
                downtime_windows=tuple(equip_downtime[aid]),
                linked_job_ids=tuple(sorted(equip_jobs[aid])),
                hold_flags=tuple(sorted(set(hflags))),
                provenance=tuple(equip_prov[aid]),
                compliance_requirements=tuple(reqs),
                timeline=tuple(tl),
            )
        )

    # ------------------------------------------------------------------
    # Cross-CSV Discrepancies against Live .xlsx Assessment
    # ------------------------------------------------------------------
    wb_tables = _extract_workbook_tables(live_assessment)
    cross_csv_discrepancies: list[dict[str, Any]] = []

    # 1. Paid labor (ADP/Paycom CSV) vs. Billed ticket labor (.xlsx labor sheet)
    wb_labor_by_job: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in wb_tables.get("labor", []):
        jid = row["values"].get("job_id", "")
        if jid:
            wb_labor_by_job[jid].append(row)

    for job_id, pay_rows in sorted(payroll_by_job.items()):
        wb_rows = wb_labor_by_job.get(job_id, [])
        if not wb_rows:
            continue
        paid_hours = sum((r["total_hours"] for r in pay_rows), Decimal("0.00"))
        billed_hours = sum(
            (parse_exact_decimal(r["values"].get("billed_hours", "0.00")) for r in wb_rows),
            Decimal("0.00"),
        )
        delta_hours = (paid_hours - billed_hours).quantize(Decimal("0.01"))
        if delta_hours != Decimal("0.00"):
            emp_ids = sorted({r["employee_id"] for r in pay_rows})
            disc_id = f"XCSV-LABOR-{job_id}"
            cross_csv_discrepancies.append(
                {
                    "discrepancy_id": disc_id,
                    "code": "LABOR_PAYROLL_VS_TICKET_VARIANCE",
                    "subject_id": job_id,
                    "related_employee_ids": emp_ids,
                    "paid_hours": f"{paid_hours:.2f}",
                    "billed_ticket_hours": f"{billed_hours:.2f}",
                    "hours_variance": f"{delta_hours:.2f}",
                    "authority_state": "HOLD",
                    "financial_authority": "NONE",
                    "independent_source_verification": "UNVERIFIED",
                    "csv_provenance": [
                        {
                            "filename": r["filename"],
                            "file_sha256": r["file_sha256"],
                            "provenance_ref": r["provenance_ref"],
                        }
                        for r in pay_rows
                    ],
                    "xlsx_provenance": [
                        {
                            "source_filename": r["source_filename"],
                            "record_id": r["record_id"],
                            "row": r["row"],
                            "cells": r["cells"],
                        }
                        for r in wb_rows
                    ],
                    "summary": (
                        f"Paid payroll hours ({paid_hours:.2f}h) differ from billed ticket labor "
                        f"({billed_hours:.2f}h) on {job_id} by {delta_hours:.2f}h."
                    ),
                }
            )
            for eid in emp_ids:
                _add_link(f"entity:employee:{eid}", f"discrepancy:{disc_id}", "CROSS_CSV_DISCREPANCY", f"job:{job_id}")

    # 2. Billed equipment (.xlsx equipment sheet) overlapping CMMS downtime window
    wb_equip_by_asset: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in wb_tables.get("equipment", []):
        aid = row["values"].get("equipment_id", "")
        if aid:
            wb_equip_by_asset[aid].append(row)

    for aid, dt_windows in sorted(equip_downtime.items()):
        wb_rows = wb_equip_by_asset.get(aid, [])
        for win in dt_windows:
            w_start, s_state = _parse_iso_date_optional(win["downtime_start"])
            w_end, e_state = _parse_iso_date_optional(win["downtime_end"])
            if s_state != "VALID" or e_state != "VALID" or w_start is None or w_end is None:
                continue
            for wb_row in wb_rows:
                svc_dt, svc_state = _parse_iso_date_optional(wb_row["values"].get("service_date", ""))
                if svc_state != "VALID" or svc_dt is None:
                    continue
                if w_start <= svc_dt <= w_end:
                    job_id = wb_row["values"].get("job_id", "")
                    disc_id = f"XCSV-DOWNTIME-{aid}-{job_id or wb_row['record_id']}"
                    cross_csv_discrepancies.append(
                        {
                            "discrepancy_id": disc_id,
                            "code": "EQUIPMENT_DOWNTIME_BILLING_COLLISION",
                            "subject_id": aid,
                            "job_id": job_id,
                            "ticket_id": wb_row["record_id"],
                            "service_date": svc_dt.isoformat(),
                            "downtime_start": w_start.isoformat(),
                            "downtime_end": w_end.isoformat(),
                            "work_order_id": win["work_order_id"],
                            "billed_invoiced_hours": wb_row["values"].get("invoiced_hours", ""),
                            "authority_state": "HOLD",
                            "financial_authority": "NONE",
                            "compliance_authority": "NONE",
                            "independent_source_verification": "UNVERIFIED",
                            "csv_provenance": [
                                {
                                    "filename": win["filename"],
                                    "file_sha256": win["file_sha256"],
                                    "provenance_ref": win["provenance_ref"],
                                }
                            ],
                            "xlsx_provenance": [
                                {
                                    "source_filename": wb_row["source_filename"],
                                    "record_id": wb_row["record_id"],
                                    "row": wb_row["row"],
                                    "cells": wb_row["cells"],
                                }
                            ],
                            "summary": (
                                f"Asset {aid} billed on {svc_dt.isoformat()} ({job_id} / {wb_row['record_id']}) "
                                f"overlaps CMMS downtime {win['work_order_id']} "
                                f"({w_start.isoformat()}..{w_end.isoformat()})."
                            ),
                        }
                    )
                    _add_link(f"entity:equipment:{aid}", f"discrepancy:{disc_id}", "CROSS_CSV_DISCREPANCY", win["provenance_ref"])

    # 3. Expired DOT / high-pressure iron inspection overlapping active billed job
    wb_jobs_by_id = {
        row["values"].get("job_id", ""): row for row in wb_tables.get("jobs", []) if row["values"].get("job_id")
    }
    for eq in equipment_entities:
        for req in eq.compliance_requirements:
            if req.status not in ("EXPIRED_HOLD", "MISSING_EVIDENCE_HOLD"):
                continue
            for job_id in eq.linked_job_ids:
                wb_job = wb_jobs_by_id.get(job_id)
                if not wb_job:
                    continue
                job_dt_str = wb_job["values"].get("date", "")
                job_dt, j_state = _parse_iso_date_optional(job_dt_str)
                exp_dt, exp_state = _parse_iso_date_optional(req.expiration_date)
                is_overlap = (req.status == "MISSING_EVIDENCE_HOLD") or (
                    j_state == "VALID" and exp_state == "VALID" and job_dt is not None and exp_dt is not None and exp_dt < job_dt
                )
                if is_overlap:
                    disc_id = f"XCSV-COMP-{eq.asset_id}-{req.requirement_code}-{job_id}"
                    cross_csv_discrepancies.append(
                        {
                            "discrepancy_id": disc_id,
                            "code": "EXPIRED_DOT_OR_IRON_ACTIVE_DISPATCH",
                            "subject_id": eq.asset_id,
                            "asset_class": eq.asset_class,
                            "job_id": job_id,
                            "job_date": job_dt_str,
                            "requirement_code": req.requirement_code,
                            "expiration_date": req.expiration_date,
                            "compliance_status": req.status,
                            "profile_authority": PROFILE_AUTHORITY,
                            "compliance_authority": "NONE",
                            "authority_state": "HOLD",
                            "independent_source_verification": "UNVERIFIED",
                            "csv_provenance": [
                                {
                                    "filename": req.filename,
                                    "file_sha256": req.file_sha256,
                                    "provenance_ref": req.provenance_ref,
                                }
                            ],
                            "xlsx_provenance": [
                                {
                                    "source_filename": wb_job["source_filename"],
                                    "record_id": wb_job["record_id"],
                                    "row": wb_job["row"],
                                    "cells": wb_job["cells"],
                                }
                            ],
                            "summary": (
                                f"{eq.asset_class} {eq.asset_id} dispatched on {job_id} ({job_dt_str}) "
                                f"with {req.requirement_code} in {req.status} (exp={req.expiration_date or 'MISSING'})."
                            ),
                        }
                    )
                    _add_link(f"entity:equipment:{eq.asset_id}", f"discrepancy:{disc_id}", "CROSS_CSV_DISCREPANCY", req.provenance_ref)

    # 4. GL AP duplicate voucher & AR open receivable cross-check
    ap_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for ap in gl_ap_rows:
        ap_groups[(ap["counterparty"], ap["reference_id"], f"{ap['amount_usd']:.2f}")].append(ap)

    for (vendor, ref_id, amt_str), group in sorted(ap_groups.items()):
        if len(group) > 1:
            disc_id = f"XCSV-GL-AP-DUP-{ref_id}"
            cross_csv_discrepancies.append(
                {
                    "discrepancy_id": disc_id,
                    "code": "GL_AP_DUPLICATE_VOUCHER_CROSS_CHECK",
                    "subject_id": ref_id,
                    "counterparty": vendor,
                    "amount_usd": amt_str,
                    "duplicate_entry_ids": [g["entry_id"] for g in group],
                    "authority_state": "HOLD",
                    "financial_authority": "NONE",
                    "independent_source_verification": "UNVERIFIED",
                    "csv_provenance": [
                        {
                            "filename": g["filename"],
                            "file_sha256": g["file_sha256"],
                            "provenance_ref": g["provenance_ref"],
                        }
                        for g in group
                    ],
                    "summary": (
                        f"GL AP snapshot contains {len(group)} postings for {vendor} "
                        f"reference {ref_id} at ${amt_str}."
                    ),
                }
            )

    recon_by_inv = {
        str(r["invoice_id"]): r
        for r in (live_assessment.get("payment_reconciliation", []) if live_assessment else [])
    }
    for ar in gl_ar_rows:
        inv_id = ar["invoice_id"] or ar["reference_id"]
        wb_rec = recon_by_inv.get(inv_id)
        if wb_rec is None:
            continue
        wb_out = parse_exact_decimal(str(wb_rec.get("outstanding_usd", "0.00")), allow_negative=True)
        gl_out = ar["amount_usd"]
        match_state = "EXACT_MATCH_HOLD" if gl_out == wb_out else "OPEN_AR_BALANCE_MISMATCH_HOLD"
        disc_id = f"XCSV-GL-AR-{inv_id}"
        cross_csv_discrepancies.append(
            {
                "discrepancy_id": disc_id,
                "code": "GL_AR_OPEN_RECEIVABLE_CROSS_CHECK",
                "subject_id": inv_id,
                "gl_open_amount_usd": f"{gl_out:.2f}",
                "workbook_outstanding_usd": f"{wb_out:.2f}",
                "variance_usd": f"{(gl_out - wb_out):.2f}",
                "reconciliation_state": match_state,
                "receivable_separation": "SEPARATED",
                "authority_state": "HOLD",
                "financial_authority": "NONE",
                "independent_source_verification": "UNVERIFIED",
                "csv_provenance": [
                    {
                        "filename": ar["filename"],
                        "file_sha256": ar["file_sha256"],
                        "provenance_ref": ar["provenance_ref"],
                    }
                ],
                "summary": (
                    f"GL AR snapshot reports ${gl_out:.2f} open on {inv_id} vs. "
                    f"${wb_out:.2f} separated receivable in workbook ({match_state})."
                ),
            }
        )

    total_paid_payroll = sum(emp_paid_usd.values(), Decimal("0.00")).quantize(Decimal("0.01"))
    owner_flow = compute_owner_financial_flow(
        live_assessment,
        cross_csv_discrepancies=cross_csv_discrepancies,
        paid_payroll_total_usd=total_paid_payroll,
    )

    # Summarize compliance statuses across all requirements
    all_reqs: list[ComplianceRequirement] = [
        *(r for e in employee_entities for r in e.compliance_requirements),
        *(r for eq in equipment_entities for r in eq.compliance_requirements),
    ]
    compliance_counts = dict(sorted(Counter(r.status for r in all_reqs).items()))

    # Adapter snapshot bindings keyed by adapter_id (only populated for uploaded CSVs)
    adapter_snapshots: dict[str, dict[str, Any]] = {}
    for snap in parsed_snapshots:
        aid = snap.get("adapter_id")
        if aid:
            adapter_snapshots[str(aid)] = {
                "contract_kind": snap["contract_kind"],
                "filename": snap["filename"],
                "file_sha256": snap["file_sha256"],
                "coupling_state": snap["coupling_state"],
                "integration_mode": "STATIC_EXPORT_SNAPSHOT",
                "live_connector_active": False,
                "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
                "telemetry_class": snap["telemetry_class"],
                "status": snap["status"],
                "accepted_row_count": snap["accepted_row_count"],
                "quarantined_row_count": snap["quarantined_row_count"],
                "pii_fields_blocked": snap["pii_fields_blocked"],
            }

    result: dict[str, Any] = {
        "schema": RECONSTRUCTION_SCHEMA,
        "layer": "intake",
        "product": "DISPATER",
        "as_of_date": as_of.isoformat(),
        "data_scope": DATA_SCOPE,
        "pii_acknowledgment": PII_ACKNOWLEDGMENT,
        "pii_guard_mode": PII_GUARD_MODE,
        "pii_fields_blocked": total_pii_blocked,
        "distinct_source_file_digests": len(file_digests),
        "source_file_digests": sorted(file_digests),
        "independent_source_verification": "UNVERIFIED",
        "independence_notice": (
            "Distinct local file SHA-256 digests prove byte-distinct snapshots only "
            "and NEVER equate to independent multi-system corroboration."
        ),
        "governance": {
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "PRODUCTION": "HOLD",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "PERMITTED_EFFECT": "NONE",
            "PROFILE_AUTHORITY": PROFILE_AUTHORITY,
        },
        "snapshots": [
            {
                k: v
                for k, v in snap.items()
                if k != "accepted_rows"
            }
            for snap in parsed_snapshots
        ],
        "adapter_snapshots": adapter_snapshots,
        "declared_profiles": {
            k: {
                **v,
                "declared_requirements": list(v["declared_requirements"]),
                "search_aliases": list(v["search_aliases"]),
            }
            for k, v in DECLARED_COMPLIANCE_PROFILES.items()
        },
        "contract_holds": contract_holds,
        "quarantined_rows": all_quarantined,
        "ambiguous_identities": ambiguous_identities,
        "applied_crosswalk_overrides": [
            applied_overrides_by_sha[k] for k in sorted(applied_overrides_by_sha.keys())
        ],
        "employees": [e.to_dict() for e in employee_entities],
        "equipment": [eq.to_dict() for eq in equipment_entities],
        "compliance_summary": {
            "as_of_date": as_of.isoformat(),
            "profile_authority": PROFILE_AUTHORITY,
            "compliance_authority": "NONE",
            "total_requirements": len(all_reqs),
            "status_counts": compliance_counts,
        },
        "links": [lk.to_dict() for lk in links],
        "cross_csv_discrepancies": cross_csv_discrepancies,
        "owner_financial_flow": owner_flow,
    }
    result["exposure_conservation"] = verify_exposure_conservation(live_assessment, result)
    result["reconstruction_sha256"] = canonical_digest(result)
    return result


def build_reconstruction_packet(
    dataset: str,
    scene_payload: Mapping[str, Any],
    *,
    include_markdown: bool = True,
) -> dict[str, Any]:
    """Build a deterministic SHA-256 sealed JSON + Markdown owner audit packet.

    Covers:
    1. Governance & provenance locks (workbook SHA-256, distinct_source_file_digests,
       independent_source_verification="UNVERIFIED", stale_artifact_guard, HOLD/NONE locks).
    2. Exact Decimal owner_financial_flow conservation table + cross-CSV discrepancies.
    3. Findings in strict NOW -> CHANGED -> NEXT -> WHY -> PROOF format with cell/row
       provenance (formula-injection neutralized in Markdown output; raw retained in provenance).
    4. Employee cert, heavy equipment, high-pressure iron, and DOT timelines
       (DECLARED_DEMO_PROFILE_UNVERIFIED, COMPLIANCE_AUTHORITY=NONE).
    5. Adapter bay ledger (live_connector_active=False) + ledger_projection status.
    """
    source_hashes = dict(scene_payload.get("source_hashes") or {})
    stale_guard = dict(scene_payload.get("stale_data_guard") or {})
    resum_verif = dict(scene_payload.get("resum_verification") or {})
    recon = dict(scene_payload.get("intake_reconstruction") or {})
    owner_flow = dict(scene_payload.get("owner_financial_flow") or recon.get("owner_financial_flow") or {})
    conservation = dict(
        scene_payload.get("exposure_conservation")
        or recon.get("exposure_conservation")
        or {}
    )
    adapters_block = dict(scene_payload.get("adapters") or {})
    ledger_projection = dict(
        scene_payload.get("ledger_projection")
        or {
            "status": "NO_LEDGER_MOUNTED",
            "event_count": 0,
            "consumer_contract": "aurex.imperium.consumer_projection.v1",
            "projection_mode": "DERIVED_REPLAY_ONLY",
        }
    )

    locks = {
        "INDEPENDENT_ACCEPTANCE": "HOLD",
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "PERMITTED_EFFECT": "NONE",
        "STATUS": "ADVISORY_ONLY",
        "CONFIRMED_RECOVERY_USD": "0.00",
    }

    governance_section: dict[str, Any] = {
        "dataset": str(dataset),
        "source_filename": str(scene_payload.get("source_filename") or ""),
        "tenant_id": str(scene_payload.get("tenant_id") or ""),
        "dataset_type": str(scene_payload.get("dataset_type") or ""),
        "workbook_sha256": str(source_hashes.get("workbook_sha256") or ""),
        "dataset_sha256": str(source_hashes.get("dataset_sha256") or ""),
        "receipt_sha256": str(source_hashes.get("receipt_sha256") or ""),
        "assessment_sha256": str(source_hashes.get("assessment_sha256") or ""),
        "scene_sha256": str(scene_payload.get("scene_sha256") or ""),
        "distinct_source_file_digests": int(recon.get("distinct_source_file_digests", 1)),
        "source_file_digests": list(recon.get("source_file_digests") or ([source_hashes["workbook_sha256"]] if source_hashes.get("workbook_sha256") else [])),
        "independent_source_verification": "UNVERIFIED",
        "stale_artifact_guard": {
            "status": stale_guard.get("status", "NO_STORED_ARTIFACT"),
            "admitted": bool(stale_guard.get("admitted", False)),
            "workbook_sha256_match": bool(stale_guard.get("workbook_sha256_match", False)),
            "algorithm_freshness_verified": bool(stale_guard.get("algorithm_freshness_verified", False)),
            "stored_identified_exposure_usd": stale_guard.get("stored_identified_exposure_usd"),
            "live_identified_exposure_usd": stale_guard.get("live_identified_exposure_usd"),
            "conflict_count": int(stale_guard.get("conflict_count", 0)),
        },
        "locks": locks,
    }

    # Extract findings & detached receivables in deterministic order
    findings_records: list[dict[str, Any]] = []
    equipment_hints_by_id: dict[str, dict[str, Any]] = {}
    for ent in scene_payload.get("entities") or []:
        info = ent.get("inspector") or {}
        kind = info.get("kind")
        if kind == "RECONSTRUCTED_EQUIPMENT_ENTITY" and info.get("asset_id") and info.get("threejs_model_hint"):
            equipment_hints_by_id[str(info["asset_id"])] = dict(info["threejs_model_hint"])
        if kind not in ("AUDIT_FINDING_BLOCK", "DETACHED_RECEIVABLE_BLOCK"):
            continue
        raw_expl = dict(info.get("explanation") or {})
        workflow_raw = {
            step: str(raw_expl.get(step) or "")
            for step in ("now", "changed", "next", "why", "proof")
        }
        workflow_safe = {step: neutralize_formula_text(val) for step, val in workflow_raw.items()}
        findings_records.append(
            {
                "entity_id": str(ent.get("id") or ""),
                "kind": str(kind),
                "finding_id": str(info.get("finding_id") or ent.get("id") or ""),
                "code": str(info.get("code") or ""),
                "subject": str(info.get("subject") or info.get("invoice_id") or ""),
                "exposure_usd": str(info.get("exposure_usd") or info.get("finding_exposure_usd") or "0.00"),
                "outstanding_usd": str(info.get("outstanding_usd")) if kind == "DETACHED_RECEIVABLE_BLOCK" else None,
                "confirmed_recovery_usd": "0.00",
                "qualification": info.get("qualification"),
                "emet_claim_state": info.get("emet_claim_state"),
                "finding_sha256": info.get("finding_sha256"),
                "authority": "NONE",
                "effect": "NONE",
                "workflow": workflow_safe,
                "raw_workflow_provenance": workflow_raw,
                "source_rows": list(info.get("source_rows") or []),
            }
        )
    findings_records.sort(key=lambda item: (item["finding_id"], item["entity_id"]))

    cross_csv_items: list[dict[str, Any]] = []
    for disc in recon.get("cross_csv_discrepancies") or []:
        raw_summary = str(disc.get("summary") or "")
        cross_csv_items.append(
            {
                **dict(disc),
                "summary_export_safe": neutralize_formula_text(raw_summary),
                "raw_summary_provenance": raw_summary,
            }
        )

    equipment_records: list[dict[str, Any]] = []
    for eq in recon.get("equipment") or []:
        aid = str(eq.get("asset_id") or "")
        eq_copy = dict(eq)
        if aid in equipment_hints_by_id:
            eq_copy["threejs_model_hint"] = equipment_hints_by_id[aid]
        equipment_records.append(eq_copy)

    adapter_ledger: list[dict[str, Any]] = []
    for c in adapters_block.get("contracts") or []:
        adapter_ledger.append(
            {
                "id": c.get("id"),
                "label": c.get("label"),
                "coupling_state": c.get("coupling_state"),
                "integration_mode": c.get("integration_mode"),
                "live_connector_active": False,
                "connector_activity_state": c.get("connector_activity_state", "LIVE_CONNECTOR_NOT_ACTIVE"),
                "live_records_count": int(c.get("live_records_count", 0)),
                "monetary_value": c.get("monetary_value", "NOT_APPLICABLE"),
                "file_sha256": c.get("file_sha256") or c.get("workbook_sha256"),
            }
        )

    # Render deterministic, formula-neutralized, raw-HTML-free Markdown body
    md_lines: list[str] = [
        f"# VALEXII / DISPATER Owner Audit Packet — `{_md_escape_cell(dataset)}`",
        "",
        "## 1. Governance & Provenance Locks",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Product / Layer | DISPATER / surface+intake |",
        f"| Source Filename | `{_md_escape_cell(governance_section['source_filename'])}` |",
        f"| Workbook SHA-256 | `{governance_section['workbook_sha256']}` |",
        f"| Dataset SHA-256 | `{governance_section['dataset_sha256']}` |",
        f"| Receipt SHA-256 | `{governance_section['receipt_sha256']}` |",
        f"| Assessment SHA-256 | `{governance_section['assessment_sha256']}` |",
        f"| Distinct Source File Digests | {governance_section['distinct_source_file_digests']} |",
        f"| Independent Source Verification | `{governance_section['independent_source_verification']}` |",
        f"| Stale Artifact Guard | `{_md_escape_cell(governance_section['stale_artifact_guard']['status'])}` (workbook_sha256_match={governance_section['stale_artifact_guard']['workbook_sha256_match']}) |",
        "| Locks | `INDEPENDENT_ACCEPTANCE=HOLD` · `PRODUCTION=HOLD` · `FINANCIAL_AUTHORITY=NONE` · `COMPLIANCE_AUTHORITY=NONE` · `PERMITTED_EFFECT=NONE` · `CONFIRMED_RECOVERY_USD=0.00` |",
        "",
        "## 2. Exact Decimal Owner Financial Flow & Exposure Conservation",
        "",
        "| Metric | Exact Decimal USD |",
        "|---|---|",
        f"| Billed / Invoiced | ${_md_escape_cell(owner_flow.get('billed_invoiced_usd', '0.00'))} |",
        f"| Net Expected After Adjustments | ${_md_escape_cell(owner_flow.get('net_expected_after_adjustments_usd', '0.00'))} |",
        f"| Collected | ${_md_escape_cell(owner_flow.get('collected_usd', '0.00'))} |",
        f"| Outstanding Receivables (SEPARATED) | ${_md_escape_cell(owner_flow.get('outstanding_receivables_usd', '0.00'))} |",
        f"| Identified Exposure | ${_md_escape_cell(owner_flow.get('identified_exposure_usd', '0.00'))} |",
        f"| Potential Underbilling | ${_md_escape_cell(owner_flow.get('potential_underbilling_usd', '0.00'))} |",
        f"| Potential Overbilling | ${_md_escape_cell(owner_flow.get('potential_overbilling_usd', '0.00'))} |",
        f"| Potential Duplicate Expense | ${_md_escape_cell(owner_flow.get('potential_duplicate_expense_usd', '0.00'))} |",
        f"| Unverified / Withheld | ${_md_escape_cell(owner_flow.get('unverified_withheld_usd', '0.00'))} |",
        f"| Confirmed Recovery | ${_md_escape_cell(owner_flow.get('confirmed_recovery_usd', '0.00'))} |",
        f"| Snapshot Paid Payroll | ${_md_escape_cell(owner_flow.get('snapshot_paid_payroll_usd', '0.00'))} |",
        f"| Exposure Conservation Guard | `{_md_escape_cell(conservation.get('status', 'UNAVAILABLE'))}` |",
        f"| Surface Re-Sum Verification | `{_md_escape_cell(resum_verif.get('status', 'UNAVAILABLE'))}` |",
        "",
        f"### Cross-CSV Discrepancies ({len(cross_csv_items)})",
        "",
    ]

    if not cross_csv_items:
        md_lines.append("_No cross-CSV discrepancies loaded in this snapshot._")
    else:
        md_lines.extend([
            "| ID | Code | Subject | Authority | Summary | Provenance |",
            "|---|---|---|---|---|---|",
        ])
        for disc in cross_csv_items:
            prov_parts = [
                f"{_md_escape_cell(p.get('filename', ''))}:{_md_escape_cell(p.get('provenance_ref', ''))}"
                for p in (disc.get("csv_provenance") or [])
            ]
            md_lines.append(
                f"| `{_md_escape_cell(disc.get('discrepancy_id'))}` | `{_md_escape_cell(disc.get('code'))}` "
                f"| `{_md_escape_cell(disc.get('subject_id'))}` | `HOLD/NONE` "
                f"| {_md_escape_cell(disc.get('summary_export_safe'))} | {', '.join(prov_parts) or 'N/A'} |"
            )

    md_lines.extend([
        "",
        f"## 3. Audit Findings (`NOW -> CHANGED -> NEXT -> WHY -> PROOF`, count={len(findings_records)})",
        "",
    ])
    for item in findings_records:
        amt_desc = (
            f"exposure=${item['exposure_usd']}, detached_outstanding=${item['outstanding_usd']}"
            if item["outstanding_usd"] is not None
            else f"exposure=${item['exposure_usd']}"
        )
        md_lines.extend([
            f"### `{_md_escape_cell(item['finding_id'])}` — `{_md_escape_cell(item['code'])}` ({_md_escape_cell(item['subject'])}; {amt_desc})",
            f"- **Qualification / EMET**: `{_md_escape_cell(item['qualification'])}` / `{_md_escape_cell(item['emet_claim_state'])}` · `authority=NONE` · `confirmed_recovery_usd=0.00`",
            f"- **NOW**: {_md_escape_cell(item['workflow']['now'])}",
            f"- **CHANGED**: {_md_escape_cell(item['workflow']['changed'])}",
            f"- **NEXT**: {_md_escape_cell(item['workflow']['next'])}",
            f"- **WHY**: {_md_escape_cell(item['workflow']['why'])}",
            f"- **PROOF**: {_md_escape_cell(item['workflow']['proof'])}",
        ])
        if item["source_rows"]:
            prov_refs = []
            for sr in item["source_rows"]:
                cells = ", ".join(
                    f"{_md_escape_cell(k)}:{_md_escape_cell(sr.get('sheet'))}!{_md_escape_cell(v)}"
                    for k, v in sorted((sr.get("cells") or {}).items())
                )
                prov_refs.append(
                    f"{_md_escape_cell(sr.get('sheet'))}!row{_md_escape_cell(sr.get('row'))} "
                    f"(id={_md_escape_cell(sr.get('record_id'))}; {cells}; sha256={_md_escape_cell(sr.get('record_sha256'))})"
                )
            md_lines.append(f"- **Cell/Row Provenance**: {'; '.join(prov_refs)}")
        md_lines.append("")

    emps = list(recon.get("employees") or [])
    md_lines.extend([
        "## 4. Employee Cert, Heavy Equipment, High-Pressure Iron & DOT Timelines",
        "",
        f"- **Profile Authority**: `{PROFILE_AUTHORITY}` · **Compliance Authority**: `NONE` · **As-Of Date**: `{_md_escape_cell(recon.get('as_of_date', DEFAULT_SYNTHETIC_AS_OF_DATE))}`",
        "",
        f"### Employees ({len(emps)})",
        "",
    ])
    if not emps:
        md_lines.append("_No employee certification or timecard CSV snapshots loaded._")
    else:
        md_lines.extend([
            "| Employee ID | Display Name | Compliance Status | Paid Hours | Timeline Events |",
            "|---|---|---|---|---|",
        ])
        for emp in emps:
            tl_brief = "; ".join(
                f"{_md_escape_cell(ev.get('event_date') or 'MISSING')} {_md_escape_cell(ev.get('event_kind'))} "
                f"({_md_escape_cell(ev.get('status'))} @ {_md_escape_cell(ev.get('filename'))}:{_md_escape_cell(ev.get('provenance_ref'))})"
                for ev in (emp.get("timeline") or [])
            )
            md_lines.append(
                f"| `{_md_escape_cell(emp.get('employee_id'))}` | {_md_escape_cell(emp.get('display_name'))} "
                f"| `{_md_escape_cell(emp.get('compliance_status'))}` | {_md_escape_cell(emp.get('total_paid_hours'))} "
                f"| {tl_brief or 'None'} |"
            )

    md_lines.extend([
        "",
        f"### Heavy Equipment, DOT Vehicles & High-Pressure Iron ({len(equipment_records)})",
        "",
    ])
    if not equipment_records:
        md_lines.append("_No equipment, DOT, or pressure-iron CSV snapshots loaded._")
    else:
        md_lines.extend([
            "| Asset ID | Asset Class | Unit Name | USDOT / Serial | Three.js Hint | Compliance Status | Timeline Events |",
            "|---|---|---|---|---|---|---|",
        ])
        for eq in equipment_records:
            hint_key = (eq.get("threejs_model_hint") or {}).get("model_key", "UNMAPPED_PRISM_FALLBACK")
            id_meta = " / ".join(p for p in (eq.get("usdot_number"), eq.get("serial_number")) if p) or "N/A"
            tl_brief = "; ".join(
                f"{_md_escape_cell(ev.get('event_date') or 'MISSING')} {_md_escape_cell(ev.get('event_kind'))} "
                f"({_md_escape_cell(ev.get('status'))} @ {_md_escape_cell(ev.get('filename'))}:{_md_escape_cell(ev.get('provenance_ref'))})"
                for ev in (eq.get("timeline") or [])
            )
            md_lines.append(
                f"| `{_md_escape_cell(eq.get('asset_id'))}` | `{_md_escape_cell(eq.get('asset_class'))}` "
                f"| {_md_escape_cell(eq.get('unit_name'))} | {_md_escape_cell(id_meta)} "
                f"| `{_md_escape_cell(hint_key)}` | `{_md_escape_cell(eq.get('compliance_status'))}` "
                f"| {tl_brief or 'None'} |"
            )

    md_lines.extend([
        "",
        "## 5. Adapter Bay Ledger & EMET Ledger Projection Status",
        "",
        "| Adapter ID | Coupling State | Integration Mode | Live Connector Active | Records |",
        "|---|---|---|---|---|",
    ])
    for ad in adapter_ledger:
        md_lines.append(
            f"| `{_md_escape_cell(ad.get('id'))}` | `{_md_escape_cell(ad.get('coupling_state'))}` "
            f"| `{_md_escape_cell(ad.get('integration_mode'))}` | `False` | {int(ad.get('live_records_count', 0))} |"
        )
    md_lines.extend([
        "",
        f"- **Ledger Projection Status**: `{_md_escape_cell(ledger_projection.get('status'))}`",
        f"- **Projection Mode**: `{_md_escape_cell(ledger_projection.get('projection_mode'))}`",
        f"- **Consumer Contract**: `{_md_escape_cell(ledger_projection.get('consumer_contract'))}`",
        f"- **Projected EMET Events**: `{int(ledger_projection.get('event_count', 0))}`",
    ])

    markdown_body = "\n".join(md_lines) + "\n"
    markdown_body_sha256 = sha256_bytes(markdown_body.encode("utf-8"))

    packet_core: dict[str, Any] = {
        "schema": AUDIT_PACKET_SCHEMA,
        "product": "DISPATER",
        "umbrella": "VALEXII",
        "layer": "surface",
        "dataset": str(dataset),
        "governance_and_provenance": governance_section,
        "financial_flow_and_conservation": {
            "owner_financial_flow": owner_flow,
            "exposure_conservation": conservation,
            "resum_verification": resum_verif,
            "cross_csv_discrepancies": cross_csv_items,
        },
        "findings": findings_records,
        "compliance_and_asset_timelines": {
            "profile_authority": PROFILE_AUTHORITY,
            "compliance_authority": "NONE",
            "as_of_date": recon.get("as_of_date", DEFAULT_SYNTHETIC_AS_OF_DATE),
            "compliance_summary": recon.get("compliance_summary", {}),
            "employees": emps,
            "equipment": equipment_records,
            "quarantined_rows": list(recon.get("quarantined_rows") or []),
            "ambiguous_identities": list(recon.get("ambiguous_identities") or []),
            "applied_crosswalk_overrides": list(recon.get("applied_crosswalk_overrides") or []),
        },
        "adapter_and_ledger_status": {
            "live_connector_active": False,
            "adapters": adapter_ledger,
            "ledger_projection": ledger_projection,
        },
        "markdown_body_sha256": markdown_body_sha256,
    }
    packet_sha256 = canonical_digest(packet_core)
    sealed_markdown = (
        markdown_body
        + "\n---\n"
        + f"- **Packet SHA-256**: `{packet_sha256}`\n"
        + f"- **Markdown Body SHA-256**: `{markdown_body_sha256}`\n"
    )

    packet: dict[str, Any] = {
        **packet_core,
        "packet_sha256": packet_sha256,
    }
    if include_markdown:
        packet["markdown"] = sealed_markdown
    return packet
