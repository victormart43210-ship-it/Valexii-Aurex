"""Locked in-memory DuckDB reconciliation against authorized synthetic DISPATER fixtures (audit layer).

NON-DELEGABLE INVARIANTS:
- Fixed query-ID templates ONLY; arbitrary SQL, external file access, ATTACH/COPY,
  unapproved extensions, and network access are strictly rejected.
- Threads=1, memory_limit=128MB, max_temp_directory_size=0B, lock_configuration=true.
- Exact Decimal -> BIGINT integer cents conversion (zero float arithmetic).
- Independent Python Decimal re-sum cross-check detects any single-cent mismatch
  as ``DISPUTED_FINDING``.
- ``confirmed_recovery_usd`` strictly ``"0.00"``; ``financial_authority`` strictly ``"NONE"``.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

DUCKDB_RECONCILE_SCHEMA = "valexii.audit.duckdb_reconciliation.v1"

AUTHORIZED_FIXTURES: dict[str, dict[str, str]] = {
    "mesa_october": {
        "rel_path": "examples/industrial_synthetic/results/mesa_october.json",
        "expected_sha256": "ca5bc834981c96dba153db586b3a37c2b1292ad7a5a340d0144abd0aa7874977",
    },
    "mesa_revised": {
        "rel_path": "examples/industrial_synthetic/results/mesa_revised.json",
        "expected_sha256": "6665c7a3554db0e9ff36b3747026a2cb4216b7300d0981528be984fa4988560f",
    },
}

FIXTURE_QUERY_TEMPLATES: Mapping[str, str] = {
    "fixture_totals_v1": (
        "SELECT COUNT(*) AS finding_count, "
        "COALESCE(SUM(exposure_cents), 0) AS total_exposure_cents "
        "FROM dispater_findings"
    ),
    "fixture_by_exposure_class_v1": (
        "SELECT exposure_class, COUNT(*) AS cnt, "
        "COALESCE(SUM(exposure_cents), 0) AS exposure_cents "
        "FROM dispater_findings GROUP BY exposure_class ORDER BY exposure_class"
    ),
    "fixture_nonzero_findings_v1": (
        "SELECT finding_id, code, exposure_class, exposure_cents, qualification "
        "FROM dispater_findings WHERE exposure_cents > 0 ORDER BY finding_id"
    ),
}
_ALLOWED_TEMPLATE_SQL = frozenset(FIXTURE_QUERY_TEMPLATES.values())
_USD_RE = re.compile(r"^-?[0-9]{1,12}\.[0-9]{2}$")

DUCKDB_SECURITY_CONFIG: dict[str, Any] = {
    "threads": 1,
    "memory_limit": "128MB",
    "max_temp_directory_size": "0B",
    "enable_external_access": False,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "allow_community_extensions": False,
    "allow_unsigned_extensions": False,
}

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
}


class DuckDBReconcileError(ValueError):
    """Fail-closed validation or integrity error in locked DuckDB reconciliation."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def resolve_fixture_query_template(query_id: str) -> str:
    if not isinstance(query_id, str) or query_id not in FIXTURE_QUERY_TEMPLATES:
        raise DuckDBReconcileError("UNKNOWN_QUERY_TEMPLATE_ID", f"{query_id!r} not in allowlist")
    return FIXTURE_QUERY_TEMPLATES[query_id]


def reject_arbitrary_sql(sql: str) -> str:
    cleaned = str(sql or "").strip()
    if not cleaned:
        raise DuckDBReconcileError("EMPTY_SQL_REJECTED", "SQL string must be non-empty")
    if cleaned not in _ALLOWED_TEMPLATE_SQL:
        raise DuckDBReconcileError("ARBITRARY_SQL_REJECTED", "Only verbatim allowlisted query templates are permitted")
    return cleaned


def usd_to_cents(value: object) -> int:
    """Strict Decimal USD -> exact integer cents (rejects float/bool/NaN)."""
    if isinstance(value, (bool, float)) or not isinstance(value, str):
        raise DuckDBReconcileError("INVALID_USD_TYPE", f"Expected exact USD string, got {type(value).__name__}")
    if _USD_RE.fullmatch(value) is None:
        raise DuckDBReconcileError("INVALID_USD_FORMAT", f"Malformed USD string: {value!r}")
    try:
        dec = Decimal(value)
    except InvalidOperation as exc:
        raise DuckDBReconcileError("INVALID_USD_DECIMAL", str(exc)) from exc
    return int((dec * 100).to_integral_exact())


def cents_to_usd(cents: int) -> str:
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise DuckDBReconcileError("INVALID_CENTS", f"Expected int cents, got {type(cents).__name__}")
    sign = "-" if cents < 0 else ""
    abs_cents = abs(cents)
    return f"{sign}{abs_cents // 100}.{abs_cents % 100:02d}"


def load_authorized_fixture(dataset: str, *, root_dir: Path | None = None) -> tuple[dict[str, Any], str]:
    """Load an allowlisted synthetic fixture after verifying its protected SHA-256."""
    if not isinstance(dataset, str) or dataset not in AUTHORIZED_FIXTURES:
        raise DuckDBReconcileError("UNAUTHORIZED_FIXTURE", f"{dataset!r} not in {sorted(AUTHORIZED_FIXTURES)}")
    spec = AUTHORIZED_FIXTURES[dataset]
    base = root_dir if root_dir is not None else ROOT
    raw_path = base / spec["rel_path"]
    if raw_path.is_symlink():
        raise DuckDBReconcileError("FIXTURE_SYMLINK_REJECTED", spec["rel_path"])
    base_resolved = base.resolve()
    fpath = raw_path.resolve()
    try:
        fpath.relative_to(base_resolved)
    except ValueError as exc:
        raise DuckDBReconcileError("FIXTURE_PATH_ESCAPE", spec["rel_path"]) from exc
    if not fpath.is_file():
        raise DuckDBReconcileError("FIXTURE_MISSING", spec["rel_path"])
    raw = fpath.read_bytes()
    actual_sha = hashlib.sha256(raw).hexdigest()
    if actual_sha != spec["expected_sha256"]:
        raise DuckDBReconcileError(
            "DISPUTED_FIXTURE_HASH",
            f"expected {spec['expected_sha256']}, got {actual_sha}",
        )
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("dataset_type") != "SYNTHETIC_ONLY":
        raise DuckDBReconcileError("NON_SYNTHETIC_FIXTURE_REJECTED", dataset)
    return data, actual_sha


def _open_locked_duckdb() -> tuple[Any, str]:
    try:
        ddb = importlib.import_module("duckdb")
    except ImportError as exc:
        raise DuckDBReconcileError("UPSTREAM_RUNTIME_ABSENT", "duckdb is not installed") from exc
    con = ddb.connect(database=":memory:", config=dict(DUCKDB_SECURITY_CONFIG))
    con.execute("SET lock_configuration = true")
    ver = str(getattr(ddb, "__version__", importlib.metadata.version("duckdb")))
    return con, ver


def _probe_locked_rejections(con: Any) -> list[dict[str, Any]]:
    probes = (
        ("external_file_read_rejected", "SELECT * FROM read_csv_auto('/etc/hostname')"),
        ("attach_external_db_rejected", "ATTACH '/tmp/forbidden_duckdb_probe.db' AS x"),
        ("install_extension_rejected", "INSTALL httpfs"),
        ("load_extension_rejected", "LOAD httpfs"),
        ("unlock_config_rejected", "SET enable_external_access = true"),
        ("copy_external_file_rejected", "COPY dispater_findings TO '/tmp/forbidden_out.csv'"),
    )
    results: list[dict[str, Any]] = []
    for case, sql in probes:
        try:
            con.execute(sql)
            results.append({"case": case, "rejected": False, "error_type": None})
        except Exception as exc:
            results.append({"case": case, "rejected": True, "error_type": type(exc).__name__})
    return results


def reconcile_fixture_with_duckdb(
    dataset: str = "mesa_october",
    *,
    query_id: str = "fixture_by_exposure_class_v1",
    root_dir: Path | None = None,
    run_security_probes: bool = False,
) -> dict[str, Any]:
    """Run locked in-memory DuckDB analytics and cross-check against deterministic Decimal re-sum."""
    fixed_sql = resolve_fixture_query_template(query_id)
    reject_arbitrary_sql(fixed_sql)
    fixture, fixture_sha = load_authorized_fixture(dataset, root_dir=root_dir)
    findings = fixture.get("findings", [])
    if not isinstance(findings, list):
        raise DuckDBReconcileError("MALFORMED_FIXTURE", "findings must be a list")

    # Deterministic Python Decimal reference reconciliation (independent witness)
    py_by_class: dict[str, int] = {}
    py_total_cents = 0
    rows_for_db: list[tuple[str, str, str, int, str]] = []
    for item in findings:
        fid = str(item["finding_id"])
        code = str(item["code"])
        eclass = str(item["exposure_class"])
        qual = str(item["qualification"])
        cents = usd_to_cents(item["exposure_usd"])
        py_total_cents += cents
        py_by_class[eclass] = py_by_class.get(eclass, 0) + cents
        rows_for_db.append((fid, code, eclass, cents, qual))

    fin_summary = fixture.get("financial_summary", {})
    fixture_reported_cents = usd_to_cents(fin_summary["identified_exposure_usd"])
    fixture_confirmed_usd = str(fin_summary.get("confirmed_recovery_usd", "0.00"))
    if fixture_confirmed_usd != "0.00":
        raise DuckDBReconcileError("UNEXPECTED_CONFIRMED_RECOVERY", fixture_confirmed_usd)

    con, ver = _open_locked_duckdb()
    try:
        con.execute(
            "CREATE TABLE dispater_findings ("
            "finding_id VARCHAR, code VARCHAR, exposure_class VARCHAR, "
            "exposure_cents BIGINT, qualification VARCHAR)"
        )
        con.executemany(
            "INSERT INTO dispater_findings VALUES (?, ?, ?, ?, ?)",
            rows_for_db,
        )
        raw_rows = con.execute(fixed_sql).fetchall()
        totals_row = con.execute(FIXTURE_QUERY_TEMPLATES["fixture_totals_v1"]).fetchone()
        by_class_rows = con.execute(FIXTURE_QUERY_TEMPLATES["fixture_by_exposure_class_v1"]).fetchall()
        security_probes = _probe_locked_rejections(con) if run_security_probes else []
    finally:
        con.close()

    ddb_count = int(totals_row[0]) if totals_row else 0
    ddb_total_cents = int(totals_row[1]) if totals_row else 0
    ddb_by_class = {str(r[0]): int(r[2]) for r in by_class_rows}

    total_match = (ddb_total_cents == py_total_cents) and (ddb_total_cents == fixture_reported_cents)
    count_match = ddb_count == len(findings)
    class_match = ddb_by_class == py_by_class
    reconciled = total_match and count_match and class_match

    if query_id == "fixture_totals_v1":
        query_rows = [{"finding_count": ddb_count, "total_exposure_cents": ddb_total_cents, "total_exposure_usd": cents_to_usd(ddb_total_cents)}]
    elif query_id == "fixture_by_exposure_class_v1":
        query_rows = [
            {"exposure_class": str(r[0]), "count": int(r[1]), "exposure_cents": int(r[2]), "exposure_usd": cents_to_usd(int(r[2]))}
            for r in raw_rows
        ]
    else:
        query_rows = [
            {"finding_id": str(r[0]), "code": str(r[1]), "exposure_class": str(r[2]), "exposure_cents": int(r[3]), "exposure_usd": cents_to_usd(int(r[3])), "qualification": str(r[4])}
            for r in raw_rows
        ]

    return {
        "schema": DUCKDB_RECONCILE_SCHEMA,
        "dataset": dataset,
        "fixture_sha256": fixture_sha,
        "query_id": query_id,
        "upstream_executed": True,
        "duckdb_version": ver,
        "security_config": dict(DUCKDB_SECURITY_CONFIG),
        "configuration_locked": True,
        "reconciliation_status": "RECONCILED_EXACT_CENTS" if reconciled else "DISPUTED_FINDING",
        "reconciled": reconciled,
        "duckdb_finding_count": ddb_count,
        "duckdb_total_cents": ddb_total_cents,
        "duckdb_total_usd": cents_to_usd(ddb_total_cents),
        "decimal_reference_cents": py_total_cents,
        "decimal_reference_usd": cents_to_usd(py_total_cents),
        "fixture_reported_cents": fixture_reported_cents,
        "fixture_reported_usd": cents_to_usd(fixture_reported_cents),
        "by_exposure_class_match": class_match,
        "confirmed_recovery_usd": "0.00",
        "financial_authority": "NONE",
        "rows": query_rows,
        "security_probes": security_probes,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


# =============================================================================
# V24 5-Layer Business-Financial Forensic REA Engine
# (Pure Decimal + lazy locked DuckDB + existing crosswalk/graph helpers)
# =============================================================================

FORENSIC_REA_SCHEMA = "valexii.audit.business_forensic_rea.v1"

FORENSIC_QUERY_TEMPLATES: Mapping[str, str] = {
    "forensic_totals_v1": (
        "SELECT bucket, COUNT(*) AS item_count, COALESCE(SUM(cents), 0) AS total_cents "
        "FROM forensic_amounts GROUP BY bucket ORDER BY bucket"
    ),
    "forensic_by_vendor_v1": (
        "SELECT vendor_cluster, bucket, COUNT(*) AS item_count, COALESCE(SUM(cents), 0) AS total_cents "
        "FROM forensic_amounts GROUP BY vendor_cluster, bucket ORDER BY vendor_cluster, bucket"
    ),
    "forensic_ticket_count_v1": (
        "SELECT COUNT(*) AS cnt FROM forensic_amounts WHERE bucket = 'ticket_billed'"
    ),
}
_FORENSIC_ALLOWED_SQL = frozenset(FORENSIC_QUERY_TEMPLATES.values())


def _forensic_parse_iso_date(raw: Any) -> date | None:
    if not raw:
        return None
    from aurex.intake_reconstruction import parse_dirty_date

    if isinstance(raw, date):
        return raw
    res = parse_dirty_date(raw, allow_ocr_repair=False)
    if res["status"] == "PARSED" and res["iso_date"]:
        return date.fromisoformat(res["iso_date"])
    return None


def _forensic_parse_cents(raw: Any) -> tuple[int | None, str, str]:
    """Return (cents_or_none, currency, status) without ever admitting floats or bools."""
    from aurex.intake_reconstruction import parse_dirty_currency_cents

    if isinstance(raw, bool | float):
        return None, "UNKNOWN", "INVALID_AMOUNT_HOLD"
    if isinstance(raw, int):
        return raw, "USD", "PARSED"
    res = parse_dirty_currency_cents(raw, allow_negative=True, allow_ocr_repair=False)
    return res["cents"], res["currency"], res["status"]


def _forensic_parse_hours_hundredths(raw: Any) -> int | None:
    """Parse hours as exact hundredths integer (zero binary float)."""
    if raw is None or isinstance(raw, bool | float):
        return None
    txt = str(raw).strip()
    if not txt:
        return None
    try:
        dec = Decimal(txt)
    except InvalidOperation:
        return None
    if not dec.is_finite() or dec < 0:
        return None
    scaled = dec * Decimal(100)
    if scaled != scaled.to_integral_value():
        return None
    return int(scaled)


def _forensic_lag_stats(values: list[int]) -> dict[str, int | None]:
    if not values:
        return {"count": 0, "min_days": None, "median_days": None, "p90_days": None, "max_days": None}
    s = sorted(values)
    n = len(s)
    mid = n // 2
    median = s[mid] if n % 2 == 1 else (s[mid - 1] + s[mid]) // 2
    p90_idx = min(n - 1, (90 * n + 99) // 100 - 1)
    return {
        "count": n,
        "min_days": s[0],
        "median_days": median,
        "p90_days": s[p90_idx],
        "max_days": s[-1],
    }


def _forensic_check_tenant(rows: Sequence[Mapping[str, Any]], expected_tenant: str, table_name: str) -> None:
    for idx, row in enumerate(rows):
        row_tenant = row.get("tenant_id")
        if row_tenant is None or not isinstance(row_tenant, str) or not row_tenant.strip():
            raise DuckDBReconcileError(
                "MISSING_TENANT_SCOPE",
                f"{table_name}[{idx}] missing tenant_id for tenant {expected_tenant!r}",
            )
        if row_tenant.strip() != expected_tenant:
            raise DuckDBReconcileError(
                "CROSS_TENANT_BLEED_DETECTED",
                f"{table_name}[{idx}] tenant_id={row_tenant!r} != expected {expected_tenant!r}",
            )


def _forensic_validate_crosswalk(
    crosswalk_overrides: Sequence[Mapping[str, Any]] | None,
) -> dict[str, str]:
    """Validate signed crosswalk overrides (supports EMPLOYEE, EQUIPMENT, and VENDOR)."""
    if not crosswalk_overrides:
        return {}
    from aurex.intake_reconstruction import (
        canonical_digest,
        validate_crosswalk_overrides,
    )

    std_entries: list[Mapping[str, Any]] = []
    vendor_entries: list[Mapping[str, Any]] = []
    for entry in crosswalk_overrides:
        if not isinstance(entry, Mapping):
            raise DuckDBReconcileError("INVALID_CROSSWALK_OVERRIDE", "override entry must be a mapping")
        kind = str(entry.get("entity_kind", "")).strip()
        if kind == "VENDOR":
            vendor_entries.append(entry)
        else:
            std_entries.append(entry)

    # Reuse existing fail-closed validator for EMPLOYEE / EQUIPMENT
    if std_entries:
        validate_crosswalk_overrides(std_entries)

    vendor_map: dict[str, str] = {}
    req_fields = ("raw_alias", "canonical_id", "entity_kind", "approved_by", "reason")
    for entry in vendor_entries:
        cleaned: dict[str, str] = {}
        for fn in req_fields:
            v = entry.get(fn)
            if not isinstance(v, str) or not v.strip():
                raise DuckDBReconcileError("INVALID_CROSSWALK_OVERRIDE", f"missing {fn}")
            cleaned[fn] = v.strip()
        expected_sha = canonical_digest(cleaned)
        if entry.get("override_sha256") != expected_sha:
            raise DuckDBReconcileError("INVALID_CROSSWALK_OVERRIDE_SIGNATURE", cleaned["raw_alias"])
        key = cleaned["raw_alias"].casefold()
        if key in vendor_map and vendor_map[key] != cleaned["canonical_id"]:
            raise DuckDBReconcileError("CONFLICTING_CROSSWALK_OVERRIDES", cleaned["raw_alias"])
        vendor_map[key] = cleaned["canonical_id"]
    return vendor_map


def _forensic_pct_change_bps(baseline_cents: int, latest_cents: int) -> int:
    """Return integer basis-point change (100 bps = 1.00%) using pure Decimal."""
    if baseline_cents <= 0:
        return 0
    diff = Decimal(latest_cents - baseline_cents)
    bps = (diff * Decimal(10_000)) / Decimal(baseline_cents)
    return int(bps.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def run_business_forensic_rea(
    records: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    tenant_id: str,
    crosswalk_overrides: Sequence[Mapping[str, Any]] | None = None,
    split_payment_threshold_usd: str = "10000.00",
    split_payment_window_days: int = 7,
    standby_ratio_alert: Decimal = Decimal("0.30"),
    price_creep_pct_alert: Decimal = Decimal("0.08"),
    expected_manifest_sha256: str | None = None,
    inject_duckdb_mismatch_cents: int = 0,
    use_duckdb: bool = True,
) -> dict[str, Any]:
    """Execute the 5-layer Business-Financial Forensic REA engine on messy oilfield records.

    Layers:
      1. Shadow org/asset topology (wells, crews, equipment, vendors, hidden cost centers)
      2. Hidden workflow/bottleneck REA (dispatch->ticket->approval->invoice->payment lags & rework loops)
      3. Implicit rate-card & margin leakage REA (effective rates, standby/mobilization ratios, price creep)
      4. Negative-space missing-event REA (mobilization w/o ticket, overlapping rental windows, split payments)
      5. Locked DuckDB + independent Python Decimal re-sum & tenant/hash integrity seal

    Non-delegable invariants:
      - Exact Decimal / integer cents accounting (zero float arithmetic).
      - UNKNOWN/UNAVAILABLE never defaults to PASS.
      - confirmed_recovery_usd == "0.00", financial_authority == "NONE", PRODUCTION == "HOLD".
    """
    from aurex.intake_reconstruction import (
        canonical_digest,
        neutralize_formula_text,
        normalize_ocr_text,
    )
    from aurex.relationships.contracts import object_id

    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise DuckDBReconcileError("MISSING_TENANT_ID", "tenant_id must be a non-empty string")
    tid = tenant_id.strip()

    if not isinstance(records, Mapping):
        raise DuckDBReconcileError("INVALID_RECORDS_PAYLOAD", "records must be a mapping")

    threshold_cents = usd_to_cents(split_payment_threshold_usd)
    vendor_override_map = _forensic_validate_crosswalk(crosswalk_overrides)

    dispatches = list(records.get("dispatches") or ())
    tickets = list(records.get("tickets") or ())
    approvals = list(records.get("approvals") or ())
    invoices = list(records.get("invoices") or ())
    payments = list(records.get("payments") or ())
    rate_cards = list(records.get("rate_cards") or ())
    declared_cost_centers = {
        str(cc).strip().upper()
        for cc in (records.get("cost_centers") or ())
        if str(cc).strip()
    }

    # Strict tenant isolation check across every table (fail-closed)
    for tname, trows in (
        ("dispatches", dispatches),
        ("tickets", tickets),
        ("approvals", approvals),
        ("invoices", invoices),
        ("payments", payments),
    ):
        _forensic_check_tenant(trows, tid, tname)
    for rc_idx, rc in enumerate(rate_cards):
        rc_tid = rc.get("tenant_id")
        if rc_tid is not None and str(rc_tid).strip() != tid:
            raise DuckDBReconcileError(
                "CROSS_TENANT_BLEED_DETECTED",
                f"rate_cards[{rc_idx}] tenant_id={rc_tid!r} != expected {tid!r}",
            )

    dataset_sha256 = canonical_digest({
        "tenant_id": tid,
        "dispatches": dispatches,
        "tickets": tickets,
        "approvals": approvals,
        "invoices": invoices,
        "payments": payments,
        "rate_cards": rate_cards,
        "cost_centers": sorted(declared_cost_centers),
    })

    # Helpers to resolve vendor clusters without silently merging ambiguous names
    vendor_raw_to_cluster: dict[str, str] = {}
    cluster_to_raw_variants: dict[str, set[str]] = defaultdict(set)
    quarantined_non_usd: list[dict[str, Any]] = []
    unknown_hold_records: list[dict[str, Any]] = []

    def _resolve_vendor(raw_name: Any) -> str:
        raw_str = str(raw_name or "").strip()
        if not raw_str:
            return "UNKNOWN_VENDOR"
        cached = vendor_raw_to_cluster.get(raw_str)
        if cached is not None:
            return cached
        override = vendor_override_map.get(raw_str.casefold())
        if override:
            vendor_raw_to_cluster[raw_str] = override
            cluster_to_raw_variants[override].add(raw_str)
            return override
        ocr = normalize_ocr_text(raw_str, kind="vendor")
        ckey = ocr["cluster_key"] or f"RAW:{raw_str.upper()}"
        vendor_raw_to_cluster[raw_str] = ckey
        cluster_to_raw_variants[ckey].add(raw_str)
        return ckey

    # ------------------------------------------------------------------
    # Layer 1: Shadow Org / Asset Topology
    # ------------------------------------------------------------------
    nodes: dict[str, dict[str, Any]] = {}
    edges: set[tuple[str, str, str]] = set()
    well_cost_centers: dict[str, set[str]] = defaultdict(set)
    observed_cost_centers: dict[str, int] = defaultdict(int)
    shadow_cost_centers: list[dict[str, Any]] = []

    def _add_node(otype: str, raw_id: str, extra: Mapping[str, Any] | None = None) -> str:
        oid = object_id(otype, raw_id) if otype in (
            "company", "job", "well", "equipment", "crew", "contract",
            "field_ticket", "invoice", "rate_schedule", "approval", "payment",
        ) else f"{otype}:{raw_id}"
        if oid not in nodes:
            nodes[oid] = {
                "object_id": oid,
                "object_type": otype,
                "tenant_id": tid,
                "label": neutralize_formula_text(raw_id),
                **(dict(extra) if extra else {}),
            }
        return oid

    def _record_cc(cc_raw: Any, well_id: str, amount_cents: int) -> None:
        cc = str(cc_raw or "").strip().upper()
        if not cc:
            return
        observed_cost_centers[cc] += max(0, amount_cents)
        if well_id:
            well_cost_centers[well_id].add(cc)
        is_hidden = bool(declared_cost_centers) and cc not in declared_cost_centers
        _add_node("cost_center", cc, {"declared": cc in declared_cost_centers, "shadow": is_hidden})
        if well_id:
            edges.add((object_id("well", well_id), f"cost_center:{cc}", "charged_to"))

    # Pre-index dispatches, tickets, approvals, invoices, payments
    dispatch_by_id: dict[str, Mapping[str, Any]] = {}
    dispatch_match_keys: set[tuple[str, str, str]] = set()
    ticket_by_id: dict[str, Mapping[str, Any]] = {}
    superseded_ticket_ids: set[str] = set()
    invoice_by_id: dict[str, Mapping[str, Any]] = {}
    approvals_by_invoice: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    approvals_by_ticket: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    invoices_by_ticket: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    payments_by_invoice: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    duckdb_rows: list[tuple[str, str, str, int]] = []
    py_bucket_totals: dict[str, int] = defaultdict(int)

    for d in dispatches:
        did = str(d.get("dispatch_id", "")).strip()
        if not did:
            unknown_hold_records.append({"table": "dispatches", "reason": "MISSING_DISPATCH_ID"})
            continue
        dispatch_by_id[did] = d
        vcluster = _resolve_vendor(d.get("vendor_name"))
        well = str(d.get("well_id", "")).strip()
        crew = str(d.get("crew_id", "")).strip()
        equip = str(d.get("equipment_id", "")).strip()
        ddate = _forensic_parse_iso_date(d.get("dispatch_date"))
        if well and equip and ddate:
            dispatch_match_keys.add((well.upper(), equip.upper(), ddate.isoformat()))
        if well:
            wn = _add_node("well", well)
            cn = _add_node("company", vcluster, {"role": "vendor"})
            edges.add((cn, wn, "dispatched_to"))
        if crew and well:
            crn = _add_node("crew", crew)
            edges.add((crn, object_id("well", well), "assigned_to"))
        if equip and well:
            eqn = _add_node("equipment", equip)
            edges.add((eqn, object_id("well", well), "located_at"))
        mob_raw = d.get("mobilization_amount_usd")
        if mob_raw is not None and str(mob_raw).strip() != "":
            mcents, mcur, mstat = _forensic_parse_cents(mob_raw)
            if mstat == "NON_USD_QUARANTINED":
                quarantined_non_usd.append({"table": "dispatches", "id": did, "currency": mcur})
            elif mcents is not None and mcents > 0:
                py_bucket_totals["dispatch_mobilization"] += mcents
                duckdb_rows.append(("dispatch_mobilization", did, vcluster, mcents))
                _record_cc(d.get("cost_center"), well, mcents)

    ticket_parsed: dict[str, dict[str, Any]] = {}
    for t in tickets:
        tk_id = str(t.get("ticket_id", "")).strip()
        if not tk_id:
            unknown_hold_records.append({"table": "tickets", "reason": "MISSING_TICKET_ID"})
            continue
        ticket_by_id[tk_id] = t
        sup = str(t.get("supersedes_ticket_id") or "").strip()
        if sup:
            superseded_ticket_ids.add(sup)
        vcluster = _resolve_vendor(t.get("vendor_name"))
        well = str(t.get("well_id", "")).strip()
        crew = str(t.get("crew_id", "")).strip()
        equip = str(t.get("equipment_id", "")).strip()
        svc_code = str(t.get("service_code") or "UNKNOWN").strip().upper()
        sdate = _forensic_parse_iso_date(t.get("service_date"))
        sub_date = _forensic_parse_iso_date(t.get("submitted_date")) or sdate
        r_start = _forensic_parse_iso_date(t.get("rental_start"))
        r_end = _forensic_parse_iso_date(t.get("rental_end"))

        tcents, tcur, tstat = _forensic_parse_cents(t.get("total_amount_usd"))
        if tstat == "NON_USD_QUARANTINED":
            quarantined_non_usd.append({"table": "tickets", "id": tk_id, "currency": tcur})
            tcents = None
        elif tstat != "PARSED" or tcents is None:
            unknown_hold_records.append({"table": "tickets", "id": tk_id, "reason": tstat})

        mob_cents = 0
        if t.get("mobilization_amount_usd") not in (None, ""):
            mc, mcur, mstat = _forensic_parse_cents(t.get("mobilization_amount_usd"))
            if mstat == "NON_USD_QUARANTINED":
                quarantined_non_usd.append({"table": "tickets", "id": tk_id, "currency": mcur})
            elif mc is not None and mc >= 0:
                mob_cents = mc

        rate_cents: int | None = None
        if t.get("rate_usd") not in (None, ""):
            rc, rcur, rstat = _forensic_parse_cents(t.get("rate_usd"))
            if rstat == "PARSED" and rc is not None and rc >= 0:
                rate_cents = rc

        bill_h = _forensic_parse_hours_hundredths(t.get("billable_hours", "0"))
        stby_h = _forensic_parse_hours_hundredths(t.get("standby_hours", "0"))
        status = str(t.get("status") or "ACTIVE").strip().upper()

        ticket_parsed[tk_id] = {
            "ticket_id": tk_id,
            "dispatch_id": str(t.get("dispatch_id") or "").strip(),
            "vendor_cluster": vcluster,
            "well_id": well,
            "crew_id": crew,
            "equipment_id": equip,
            "service_code": svc_code,
            "service_date": sdate,
            "submitted_date": sub_date,
            "rental_start": r_start,
            "rental_end": r_end,
            "total_cents": tcents,
            "mobilization_cents": mob_cents,
            "rate_cents": rate_cents,
            "billable_h100": bill_h if bill_h is not None else 0,
            "standby_h100": stby_h if stby_h is not None else 0,
            "status": status,
            "supersedes": sup,
            "cost_center": str(t.get("cost_center") or "").strip().upper(),
        }

        if tcents is not None and tcents >= 0 and status != "SUPERSEDED":
            # Exclude superseded tickets from active billed totals when replaced
            py_bucket_totals["ticket_billed"] += tcents
            duckdb_rows.append(("ticket_billed", tk_id, vcluster, tcents))
            if mob_cents > 0:
                py_bucket_totals["ticket_mobilization"] += mob_cents
                duckdb_rows.append(("ticket_mobilization", tk_id, vcluster, mob_cents))
            _record_cc(t.get("cost_center"), well, tcents)

        tn = _add_node("field_ticket", tk_id, {"vendor_cluster": vcluster, "status": status})
        cn = _add_node("company", vcluster, {"role": "vendor"})
        edges.add((cn, tn, "bills"))
        if well:
            edges.add((tn, _add_node("well", well), "located_at"))
        if crew:
            edges.add((_add_node("crew", crew), tn, "assigns"))
        if equip:
            edges.add((_add_node("equipment", equip), tn, "uses"))

    for a in approvals:
        inv_id = str(a.get("invoice_id") or "").strip()
        tk_id = str(a.get("ticket_id") or "").strip()
        if inv_id:
            approvals_by_invoice[inv_id].append(a)
        if tk_id:
            approvals_by_ticket[tk_id].append(a)

    duplicate_invoices: list[dict[str, Any]] = []
    seen_invoice_ids: set[str] = set()
    seen_invoice_sigs: dict[tuple[str, str, int], str] = {}
    invoice_parsed: dict[str, dict[str, Any]] = {}
    for inv in invoices:
        inv_id = str(inv.get("invoice_id", "")).strip()
        if not inv_id:
            unknown_hold_records.append({"table": "invoices", "reason": "MISSING_INVOICE_ID"})
            continue
        if inv_id in seen_invoice_ids:
            duplicate_invoices.append({"invoice_id": inv_id, "reason": "DUPLICATE_INVOICE_ID"})
            continue
        seen_invoice_ids.add(inv_id)
        vcluster = _resolve_vendor(inv.get("vendor_name"))
        tk_id = str(inv.get("ticket_id") or "").strip()
        idate = _forensic_parse_iso_date(inv.get("invoice_date"))
        icur_decl = str(inv.get("currency") or "USD").strip().upper()
        if icur_decl != "USD":
            quarantined_non_usd.append({"table": "invoices", "id": inv_id, "currency": icur_decl})
            continue
        icents, icur, istat = _forensic_parse_cents(inv.get("amount_usd"))
        if istat == "NON_USD_QUARANTINED":
            quarantined_non_usd.append({"table": "invoices", "id": inv_id, "currency": icur})
            continue
        if istat != "PARSED" or icents is None:
            unknown_hold_records.append({"table": "invoices", "id": inv_id, "reason": istat})
            continue

        sig = (vcluster, tk_id, icents)
        is_dup = False
        if tk_id and sig in seen_invoice_sigs:
            duplicate_invoices.append({
                "invoice_id": inv_id,
                "duplicate_of": seen_invoice_sigs[sig],
                "vendor_cluster": vcluster,
                "ticket_id": tk_id,
                "amount_usd": cents_to_usd(icents),
                "reason": "DUPLICATE_INVOICE_SIGNATURE",
            })
            is_dup = True
        elif tk_id:
            seen_invoice_sigs[sig] = inv_id

        invoice_by_id[inv_id] = inv
        invoice_parsed[inv_id] = {
            "invoice_id": inv_id,
            "ticket_id": tk_id,
            "vendor_cluster": vcluster,
            "invoice_date": idate,
            "amount_cents": icents,
            "is_duplicate": is_dup,
            "cost_center": str(inv.get("cost_center") or "").strip().upper(),
        }
        if tk_id:
            invoices_by_ticket[tk_id].append(inv)
        if not is_dup and icents >= 0:
            py_bucket_totals["invoiced"] += icents
            duckdb_rows.append(("invoiced", inv_id, vcluster, icents))
            well_ref = ticket_parsed.get(tk_id, {}).get("well_id", "") if tk_id else ""
            _record_cc(inv.get("cost_center"), well_ref, icents)
        in_node = _add_node("invoice", inv_id, {"vendor_cluster": vcluster, "duplicate": is_dup})
        edges.add((_add_node("company", vcluster, {"role": "vendor"}), in_node, "bills"))

    duplicate_payments: list[dict[str, Any]] = []
    seen_payment_ids: set[str] = set()
    seen_payment_sigs: dict[tuple[str, str, str, int], str] = {}
    payment_parsed: list[dict[str, Any]] = []
    for p in payments:
        pid = str(p.get("payment_id", "")).strip()
        if not pid:
            unknown_hold_records.append({"table": "payments", "reason": "MISSING_PAYMENT_ID"})
            continue
        if pid in seen_payment_ids:
            duplicate_payments.append({"payment_id": pid, "reason": "DUPLICATE_PAYMENT_ID"})
            continue
        seen_payment_ids.add(pid)
        vcluster = _resolve_vendor(p.get("vendor_name"))
        inv_id = str(p.get("invoice_id") or "").strip()
        pdate = _forensic_parse_iso_date(p.get("payment_date"))
        pcents, pcur, pstat = _forensic_parse_cents(p.get("amount_usd"))
        if pstat == "NON_USD_QUARANTINED":
            quarantined_non_usd.append({"table": "payments", "id": pid, "currency": pcur})
            continue
        if pstat != "PARSED" or pcents is None:
            unknown_hold_records.append({"table": "payments", "id": pid, "reason": pstat})
            continue
        psig = (vcluster, inv_id, pdate.isoformat() if pdate else "", pcents)
        is_dup = False
        if psig in seen_payment_sigs:
            duplicate_payments.append({
                "payment_id": pid,
                "duplicate_of": seen_payment_sigs[psig],
                "vendor_cluster": vcluster,
                "invoice_id": inv_id,
                "amount_usd": cents_to_usd(pcents),
                "reason": "DUPLICATE_PAYMENT_SIGNATURE",
            })
            is_dup = True
        else:
            seen_payment_sigs[psig] = pid

        rec = {
            "payment_id": pid,
            "invoice_id": inv_id,
            "vendor_cluster": vcluster,
            "payment_date": pdate,
            "amount_cents": pcents,
            "is_duplicate": is_dup,
        }
        payment_parsed.append(rec)
        if inv_id:
            payments_by_invoice[inv_id].append(p)
        if not is_dup and pcents >= 0:
            py_bucket_totals["paid"] += pcents
            duckdb_rows.append(("paid", pid, vcluster, pcents))
        pn = _add_node("payment", pid, {"vendor_cluster": vcluster, "duplicate": is_dup})
        if inv_id and inv_id in invoice_by_id:
            edges.add((pn, object_id("invoice", inv_id), "settles"))

    # Identify hidden / shadow cost centers
    for cc, total_c in sorted(observed_cost_centers.items()):
        if declared_cost_centers and cc not in declared_cost_centers:
            shadow_cost_centers.append({
                "cost_center": cc,
                "reason": "UNDECLARED_COST_CENTER",
                "observed_spend_usd": cents_to_usd(total_c),
            })
    multi_cc_wells = [
        {"well_id": w, "cost_centers": sorted(ccs)}
        for w, ccs in sorted(well_cost_centers.items())
        if len(ccs) > 1
    ]
    ambiguous_aliases = [
        {"vendor_cluster": ck, "raw_variants": sorted(vs)}
        for ck, vs in sorted(cluster_to_raw_variants.items())
        if len(vs) > 1
    ]

    # ------------------------------------------------------------------
    # Layer 2: Hidden Workflow / Bottleneck REA
    # ------------------------------------------------------------------
    lag_dispatch_ticket: list[int] = []
    lag_ticket_approval: list[int] = []
    lag_approval_invoice: list[int] = []
    lag_invoice_payment: list[int] = []
    lag_dispatch_payment: list[int] = []
    rework_loops: list[dict[str, Any]] = []

    for tk_id, tp in sorted(ticket_parsed.items()):
        d_date: date | None = None
        if tp["dispatch_id"] and tp["dispatch_id"] in dispatch_by_id:
            d_date = _forensic_parse_iso_date(dispatch_by_id[tp["dispatch_id"]].get("dispatch_date"))
        tk_date = tp["service_date"]
        if d_date and tk_date and tk_date >= d_date:
            lag_dispatch_ticket.append((tk_date - d_date).days)

        # Check ticket approval lags & rework rejections
        tk_apps = list(approvals_by_ticket.get(tk_id, ()))
        for inv in invoices_by_ticket.get(tk_id, ()):
            tk_apps.extend(approvals_by_invoice.get(str(inv.get("invoice_id", "")), ()))
        saw_reject = False
        saw_approve_after = False
        earliest_app_date: date | None = None
        for ap in sorted(tk_apps, key=lambda x: str(x.get("approval_date") or "")):
            disp = str(ap.get("disposition") or "").strip().upper()
            ad = _forensic_parse_iso_date(ap.get("approval_date"))
            if disp in ("REJECTED", "RECORDED_REJECTION"):
                saw_reject = True
            elif disp in ("APPROVED", "RECORDED_APPROVAL"):
                if saw_reject:
                    saw_approve_after = True
                if ad and (earliest_app_date is None or ad < earliest_app_date):
                    earliest_app_date = ad
        if saw_reject and saw_approve_after:
            rework_loops.append({
                "kind": "REJECT_RESUBMIT_LOOP",
                "ticket_id": tk_id,
                "vendor_cluster": tp["vendor_cluster"],
            })
        if earliest_app_date and tk_date and earliest_app_date >= tk_date:
            lag_ticket_approval.append((earliest_app_date - tk_date).days)

        for inv in invoices_by_ticket.get(tk_id, ()):
            inv_id = str(inv.get("invoice_id", ""))
            ip = invoice_parsed.get(inv_id)
            if not ip or ip["is_duplicate"]:
                continue
            inv_date = ip["invoice_date"]
            if earliest_app_date and inv_date and inv_date >= earliest_app_date:
                lag_approval_invoice.append((inv_date - earliest_app_date).days)
            for p in payments_by_invoice.get(inv_id, ()):
                pd = _forensic_parse_iso_date(p.get("payment_date"))
                if pd and inv_date and pd >= inv_date:
                    lag_invoice_payment.append((pd - inv_date).days)
                if pd and d_date and pd >= d_date:
                    lag_dispatch_payment.append((pd - d_date).days)

        if tp["supersedes"]:
            rework_loops.append({
                "kind": "SUPERSEDED_REVISION",
                "ticket_id": tk_id,
                "supersedes_ticket_id": tp["supersedes"],
                "vendor_cluster": tp["vendor_cluster"],
            })

    # Detect revision cycles
    revision_cycles: list[list[str]] = []
    for tk_id in sorted(ticket_parsed):
        seen_chain: list[str] = []
        cur = tk_id
        while cur and cur in ticket_parsed:
            if cur in seen_chain:
                revision_cycles.append([*seen_chain, cur])
                break
            seen_chain.append(cur)
            cur = ticket_parsed[cur]["supersedes"]

    stage_lags = {
        "dispatch_to_ticket": _forensic_lag_stats(lag_dispatch_ticket),
        "ticket_to_approval": _forensic_lag_stats(lag_ticket_approval),
        "approval_to_invoice": _forensic_lag_stats(lag_approval_invoice),
        "invoice_to_payment": _forensic_lag_stats(lag_invoice_payment),
        "dispatch_to_payment": _forensic_lag_stats(lag_dispatch_payment),
    }
    bottleneck_stage = None
    best_key = (-1, -1)
    for st_name in ("dispatch_to_ticket", "ticket_to_approval", "approval_to_invoice", "invoice_to_payment"):
        st = stage_lags[st_name]
        if st["p90_days"] is not None and st["median_days"] is not None:
            k = (int(st["p90_days"]), int(st["median_days"]))
            if k > best_key:
                best_key = k
                bottleneck_stage = st_name

    # ------------------------------------------------------------------
    # Layer 3: Implicit Rate-Card & Margin Leakage REA
    # ------------------------------------------------------------------
    group_tickets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for tp in ticket_parsed.values():
        if tp["status"] == "SUPERSEDED" or tp["ticket_id"] in superseded_ticket_ids:
            continue
        if tp["total_cents"] is None:
            continue
        group_tickets[(tp["vendor_cluster"], tp["service_code"])].append(tp)

    rate_card_index: dict[tuple[str, str], list[tuple[int, date | None, date | None, str]]] = defaultdict(list)
    for rc in rate_cards:
        vc = _resolve_vendor(rc.get("vendor_name"))
        sc = str(rc.get("service_code") or "").strip().upper()
        rcents, _, rstat = _forensic_parse_cents(rc.get("contracted_rate_usd"))
        if rstat == "PARSED" and rcents is not None and rcents >= 0:
            rate_card_index[(vc, sc)].append((
                rcents,
                _forensic_parse_iso_date(rc.get("effective_start")),
                _forensic_parse_iso_date(rc.get("effective_end")),
                str(rc.get("rate_id") or ""),
            ))

    effective_rates: list[dict[str, Any]] = []
    standby_alerts: list[dict[str, Any]] = []
    price_creep_findings: list[dict[str, Any]] = []
    rate_variance_findings: list[dict[str, Any]] = []
    total_rate_variance_cents = 0
    total_billable_h100_all = 0
    total_standby_h100_all = 0
    total_mob_cents_all = 0
    total_billed_cents_all = 0

    for (vc, sc), gticks in sorted(group_tickets.items()):
        gticks.sort(key=lambda x: (x["service_date"] or date.min, x["ticket_id"]))
        g_billed_c = sum(int(x["total_cents"]) for x in gticks)
        g_mob_c = sum(int(x["mobilization_cents"]) for x in gticks)
        g_bill_h100 = sum(int(x["billable_h100"]) for x in gticks)
        g_stby_h100 = sum(int(x["standby_h100"]) for x in gticks)
        total_billed_cents_all += g_billed_c
        total_mob_cents_all += g_mob_c
        total_billable_h100_all += g_bill_h100
        total_standby_h100_all += g_stby_h100

        eff_rate_cents: int | None = None
        if g_bill_h100 > 0:
            eff_rate_dec = (Decimal(g_billed_c - g_mob_c) * Decimal(100)) / Decimal(g_bill_h100)
            eff_rate_cents = int(eff_rate_dec.quantize(Decimal("1"), rounding=ROUND_HALF_UP))

        stby_denom = g_bill_h100 + g_stby_h100
        stby_ratio = (
            (Decimal(g_stby_h100) / Decimal(stby_denom)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if stby_denom > 0 else Decimal("0.0000")
        )
        mob_ratio = (
            (Decimal(g_mob_c) / Decimal(g_billed_c)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            if g_billed_c > 0 else Decimal("0.0000")
        )
        effective_rates.append({
            "vendor_cluster": vc,
            "service_code": sc,
            "ticket_count": len(gticks),
            "total_billed_usd": cents_to_usd(g_billed_c),
            "effective_hourly_rate_usd": cents_to_usd(eff_rate_cents) if eff_rate_cents is not None else None,
            "standby_ratio": str(stby_ratio),
            "mobilization_ratio": str(mob_ratio),
        })
        if stby_ratio >= standby_ratio_alert and stby_denom > 0:
            standby_alerts.append({
                "vendor_cluster": vc,
                "service_code": sc,
                "standby_ratio": str(stby_ratio),
                "threshold": str(standby_ratio_alert),
                "standby_hours": str((Decimal(g_stby_h100) / Decimal(100)).quantize(Decimal("0.01"))),
            })

        # Price creep detection on ticket unit rates (or derived hourly rates)
        unit_series: list[tuple[date, int, str]] = []
        for x in gticks:
            r_c: int | None = x["rate_cents"]
            if r_c is None and x["billable_h100"] > 0:
                r_c = int(((Decimal(int(x["total_cents"]) - int(x["mobilization_cents"])) * Decimal(100)) / Decimal(x["billable_h100"])).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if r_c is not None and r_c > 0 and x["service_date"] is not None:
                unit_series.append((x["service_date"], r_c, x["ticket_id"]))
        if len(unit_series) >= 4:
            window = max(2, min(5, len(unit_series) // 4))
            early_rates = sorted(r for _, r, _ in unit_series[:window])
            late_rates = sorted(r for _, r, _ in unit_series[-window:])
            base_med = early_rates[len(early_rates) // 2]
            late_med = late_rates[len(late_rates) // 2]
            creep_bps = _forensic_pct_change_bps(base_med, late_med)
            alert_bps = int((price_creep_pct_alert * Decimal(10_000)).to_integral_value())
            if creep_bps >= alert_bps:
                price_creep_findings.append({
                    "vendor_cluster": vc,
                    "service_code": sc,
                    "baseline_rate_usd": cents_to_usd(base_med),
                    "latest_rate_usd": cents_to_usd(late_med),
                    "increase_bps": creep_bps,
                    "window_size": window,
                    "latest_ticket_ids": [tid_i for _, _, tid_i in unit_series[-window:]],
                })

        # Contracted rate-card variance
        rc_list = rate_card_index.get((vc, sc), [])
        if rc_list:
            for x in gticks:
                if x["rate_cents"] is None:
                    continue
                matched_rc = None
                for rc_cents, rc_start, rc_end, rc_id in rc_list:
                    if x["service_date"] and rc_start and x["service_date"] < rc_start:
                        continue
                    if x["service_date"] and rc_end and x["service_date"] > rc_end:
                        continue
                    matched_rc = (rc_cents, rc_id)
                    break
                if matched_rc and x["rate_cents"] > matched_rc[0]:
                    diff_per_h = x["rate_cents"] - matched_rc[0]
                    hours_used = x["billable_h100"] if x["billable_h100"] > 0 else 100
                    var_c = int((Decimal(diff_per_h) * Decimal(hours_used) / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    total_rate_variance_cents += var_c
                    rate_variance_findings.append({
                        "ticket_id": x["ticket_id"],
                        "vendor_cluster": vc,
                        "service_code": sc,
                        "rate_id": matched_rc[1],
                        "billed_rate_usd": cents_to_usd(x["rate_cents"]),
                        "contracted_rate_usd": cents_to_usd(matched_rc[0]),
                        "variance_exposure_usd": cents_to_usd(var_c),
                    })

    if total_rate_variance_cents > 0:
        py_bucket_totals["rate_variance"] = total_rate_variance_cents
        duckdb_rows.append(("rate_variance", "AGG_RATE_VAR", "ALL", total_rate_variance_cents))

    # ------------------------------------------------------------------
    # Layer 4: Negative-Space Missing-Event REA
    # ------------------------------------------------------------------
    ticket_dispatch_ids = {tp["dispatch_id"] for tp in ticket_parsed.values() if tp["dispatch_id"]}
    ticket_match_keys = {
        (tp["well_id"].upper(), tp["equipment_id"].upper(), tp["service_date"].isoformat())
        for tp in ticket_parsed.values()
        if tp["well_id"] and tp["equipment_id"] and tp["service_date"]
    }

    mob_without_ticket: list[dict[str, Any]] = []
    for did, d in sorted(dispatch_by_id.items()):
        if did in ticket_dispatch_ids:
            continue
        dd = _forensic_parse_iso_date(d.get("dispatch_date"))
        mk = (str(d.get("well_id") or "").strip().upper(), str(d.get("equipment_id") or "").strip().upper(), dd.isoformat() if dd else "")
        if mk in ticket_match_keys:
            continue
        mob_without_ticket.append({
            "dispatch_id": did,
            "vendor_cluster": _resolve_vendor(d.get("vendor_name")),
            "well_id": str(d.get("well_id") or ""),
            "equipment_id": str(d.get("equipment_id") or ""),
            "dispatch_date": dd.isoformat() if dd else None,
        })

    ticket_without_invoice: list[dict[str, Any]] = []
    total_unbilled_cents = 0
    for tk_id, tp in sorted(ticket_parsed.items()):
        if tp["status"] == "SUPERSEDED" or tk_id in superseded_ticket_ids:
            continue
        if not invoices_by_ticket.get(tk_id):
            tc = tp["total_cents"] or 0
            total_unbilled_cents += tc
            ticket_without_invoice.append({
                "ticket_id": tk_id,
                "vendor_cluster": tp["vendor_cluster"],
                "service_date": tp["service_date"].isoformat() if tp["service_date"] else None,
                "exposure_usd": cents_to_usd(tc),
            })

    invoice_without_approval: list[dict[str, Any]] = []
    orphan_invoices: list[dict[str, Any]] = []
    for inv_id, ip in sorted(invoice_parsed.items()):
        if ip["is_duplicate"]:
            continue
        if ip["ticket_id"] and ip["ticket_id"] not in ticket_by_id:
            orphan_invoices.append({
                "invoice_id": inv_id,
                "missing_ticket_id": ip["ticket_id"],
                "amount_usd": cents_to_usd(ip["amount_cents"]),
            })
        apps = list(approvals_by_invoice.get(inv_id, ()))
        if ip["ticket_id"]:
            apps.extend(approvals_by_ticket.get(ip["ticket_id"], ()))
        has_approved = any(str(a.get("disposition") or "").strip().upper() in ("APPROVED", "RECORDED_APPROVAL") for a in apps)
        if not has_approved:
            invoice_without_approval.append({
                "invoice_id": inv_id,
                "ticket_id": ip["ticket_id"],
                "vendor_cluster": ip["vendor_cluster"],
                "amount_usd": cents_to_usd(ip["amount_cents"]),
            })

    orphan_payments: list[dict[str, Any]] = []
    for p in payment_parsed:
        if p["is_duplicate"]:
            continue
        if p["invoice_id"] and p["invoice_id"] not in invoice_by_id:
            orphan_payments.append({
                "payment_id": p["payment_id"],
                "missing_invoice_id": p["invoice_id"],
                "amount_usd": cents_to_usd(p["amount_cents"]),
            })

    # Impossible / overlapping rental windows per equipment_id
    equip_windows: dict[str, list[tuple[date, date, str]]] = defaultdict(list)
    impossible_rental_windows: list[dict[str, Any]] = []
    for tk_id, tp in sorted(ticket_parsed.items()):
        if tp["status"] == "SUPERSEDED" or tk_id in superseded_ticket_ids:
            continue
        eq = tp["equipment_id"].upper()
        rs, re_d = tp["rental_start"], tp["rental_end"]
        if not eq or not rs or not re_d:
            continue
        if re_d < rs:
            impossible_rental_windows.append({
                "kind": "INVERTED_RENTAL_WINDOW",
                "equipment_id": tp["equipment_id"],
                "ticket_id": tk_id,
                "rental_start": rs.isoformat(),
                "rental_end": re_d.isoformat(),
            })
            continue
        equip_windows[eq].append((rs, re_d, tk_id))

    for eq, wins in sorted(equip_windows.items()):
        wins.sort(key=lambda w: (w[0], w[1], w[2]))
        for i in range(len(wins)):
            s1, e1, t1 = wins[i]
            for j in range(i + 1, len(wins)):
                s2, e2, t2 = wins[j]
                if s2 > e1:
                    break
                impossible_rental_windows.append({
                    "kind": "OVERLAPPING_RENTAL_WINDOW",
                    "equipment_id": eq,
                    "ticket_a": t1,
                    "ticket_b": t2,
                    "window_a": [s1.isoformat(), e1.isoformat()],
                    "window_b": [s2.isoformat(), e2.isoformat()],
                })

    # Split-payment masking: payments strictly below threshold summing >= threshold within window
    split_payments_detected: list[dict[str, Any]] = []
    vendor_payments: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in payment_parsed:
        if p["is_duplicate"] or p["payment_date"] is None:
            continue
        if 0 < p["amount_cents"] < threshold_cents:
            vendor_payments[p["vendor_cluster"]].append(p)

    seen_split_sets: set[tuple[str, ...]] = set()
    for vc, plist in sorted(vendor_payments.items()):
        plist.sort(key=lambda x: (x["payment_date"], x["payment_id"]))
        for i in range(len(plist)):
            anchor_date = plist[i]["payment_date"]
            cluster = [plist[i]]
            running = plist[i]["amount_cents"]
            for j in range(i + 1, len(plist)):
                if (plist[j]["payment_date"] - anchor_date).days > split_payment_window_days:
                    break
                cluster.append(plist[j])
                running += plist[j]["amount_cents"]
            if len(cluster) >= 2 and running >= threshold_cents:
                pids = tuple(sorted(x["payment_id"] for x in cluster))
                if pids not in seen_split_sets:
                    seen_split_sets.add(pids)
                    split_payments_detected.append({
                        "vendor_cluster": vc,
                        "payment_ids": list(pids),
                        "combined_usd": cents_to_usd(running),
                        "threshold_usd": cents_to_usd(threshold_cents),
                        "window_days": (cluster[-1]["payment_date"] - cluster[0]["payment_date"]).days,
                    })

    # ------------------------------------------------------------------
    # Layer 5: Locked DuckDB + Independent Python Decimal Re-Sum
    # ------------------------------------------------------------------
    duckdb_executed = False
    duckdb_status = "UNAVAILABLE"
    duckdb_version = "ABSENT"
    duckdb_totals: dict[str, int] = {}
    duckdb_mismatches: dict[str, dict[str, int]] = {}

    if use_duckdb:
        try:
            con, ver = _open_locked_duckdb()
            try:
                con.execute(
                    "CREATE TABLE forensic_amounts ("
                    "bucket VARCHAR, item_id VARCHAR, vendor_cluster VARCHAR, cents BIGINT)"
                )
                if duckdb_rows:
                    con.executemany("INSERT INTO forensic_amounts VALUES (?, ?, ?, ?)", duckdb_rows)
                sql = FORENSIC_QUERY_TEMPLATES["forensic_totals_v1"]
                if sql not in _FORENSIC_ALLOWED_SQL:
                    raise DuckDBReconcileError("ARBITRARY_SQL_REJECTED", "template mismatch")
                db_out = con.execute(sql).fetchall()
                for b, _cnt, s in db_out:
                    duckdb_totals[str(b)] = int(s)
            finally:
                con.close()
            duckdb_executed = True
            duckdb_status = "EXECUTED_LOCKED"
            duckdb_version = ver
        except DuckDBReconcileError as exc:
            if exc.code == "UPSTREAM_RUNTIME_ABSENT":
                duckdb_status = "UNAVAILABLE"
            else:
                raise

    if inject_duckdb_mismatch_cents != 0:
        # Explicit fault-injection hook for verifying DISPUTED_FINDING detection
        base_val = duckdb_totals.get("ticket_billed", py_bucket_totals.get("ticket_billed", 0))
        duckdb_totals = dict(duckdb_totals or py_bucket_totals)
        duckdb_totals["ticket_billed"] = base_val + int(inject_duckdb_mismatch_cents)
        duckdb_executed = True
        duckdb_status = "FAULT_INJECTED_CHECK"

    if duckdb_executed:
        all_keys = sorted(set(py_bucket_totals) | set(duckdb_totals))
        for k in all_keys:
            pv = int(py_bucket_totals.get(k, 0))
            dv = int(duckdb_totals.get(k, 0))
            if pv != dv:
                duckdb_mismatches[k] = {"python_decimal_cents": pv, "duckdb_cents": dv}
        reconciliation_status = "RECONCILED_EXACT_CENTS" if not duckdb_mismatches else "DISPUTED_FINDING"
    else:
        reconciliation_status = "UNAVAILABLE" if unknown_hold_records else "DECIMAL_ONLY_DUCKDB_UNAVAILABLE"

    report_integrity_status = "VERIFIED"
    if expected_manifest_sha256 is not None and expected_manifest_sha256 != dataset_sha256:
        report_integrity_status = "DISPUTED_REPORT"

    overall_standby_denom = total_billable_h100_all + total_standby_h100_all
    overall_standby_ratio = (
        (Decimal(total_standby_h100_all) / Decimal(overall_standby_denom)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if overall_standby_denom > 0 else Decimal("0.0000")
    )
    overall_mob_ratio = (
        (Decimal(total_mob_cents_all) / Decimal(total_billed_cents_all)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if total_billed_cents_all > 0 else Decimal("0.0000")
    )

    core_report: dict[str, Any] = {
        "schema": FORENSIC_REA_SCHEMA,
        "product": "DISPATER",
        "layer": "audit",
        "status": "ADVISORY_ONLY",
        "tenant_id": tid,
        "dataset_sha256": dataset_sha256,
        "report_integrity_status": report_integrity_status,
        "reconciliation_status": reconciliation_status,
        "duckdb_executed": duckdb_executed,
        "duckdb_status": duckdb_status,
        "duckdb_version": duckdb_version,
        "duckdb_decimal_mismatches": duckdb_mismatches,
        "security_config": dict(DUCKDB_SECURITY_CONFIG),
        "topology": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "nodes": [nodes[k] for k in sorted(nodes)],
            "edges": [{"source": s, "target": t, "qualifier": q} for s, t, q in sorted(edges)],
            "shadow_cost_centers": shadow_cost_centers,
            "multi_cost_center_wells": multi_cc_wells,
            "ambiguous_vendor_aliases": ambiguous_aliases,
        },
        "workflow": {
            "stage_lags": stage_lags,
            "bottleneck_stage": bottleneck_stage,
            "rework_loops": rework_loops,
            "revision_cycles": revision_cycles,
        },
        "rate_card": {
            "effective_rates": effective_rates,
            "overall_standby_ratio": str(overall_standby_ratio),
            "overall_mobilization_ratio": str(overall_mob_ratio),
            "standby_alerts": standby_alerts,
            "price_creep_findings": price_creep_findings,
            "rate_variance_findings": rate_variance_findings,
            "total_rate_variance_exposure_usd": cents_to_usd(total_rate_variance_cents),
        },
        "negative_space": {
            "mobilization_without_ticket": mob_without_ticket,
            "ticket_without_invoice": ticket_without_invoice,
            "invoice_without_approval": invoice_without_approval,
            "orphan_invoices": orphan_invoices,
            "orphan_payments": orphan_payments,
            "duplicate_invoices": duplicate_invoices,
            "duplicate_payments": duplicate_payments,
            "impossible_rental_windows": impossible_rental_windows,
            "split_payment_masking": split_payments_detected,
            "quarantined_non_usd": quarantined_non_usd,
            "unknown_hold_records": unknown_hold_records,
        },
        "totals": {
            "ticket_billed_usd": cents_to_usd(py_bucket_totals.get("ticket_billed", 0)),
            "invoiced_usd": cents_to_usd(py_bucket_totals.get("invoiced", 0)),
            "paid_usd": cents_to_usd(py_bucket_totals.get("paid", 0)),
            "unbilled_ticket_exposure_usd": cents_to_usd(total_unbilled_cents),
            "rate_variance_exposure_usd": cents_to_usd(total_rate_variance_cents),
            "dispatch_mobilization_usd": cents_to_usd(py_bucket_totals.get("dispatch_mobilization", 0)),
            "confirmed_recovery_usd": "0.00",
        },
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    return {**core_report, "report_sha256": canonical_digest(core_report)}


# =============================================================================
# V30 Operation Golden Catch: 5 Deterministic Leakage-Detection Mechanisms
# (Pure Decimal / integer-cents math ONLY — ZERO floats, ZERO external calls)
# =============================================================================

LEAKAGE_DETECTION_SCHEMA = "valexii.audit.leakage_detection_suite.v1"
LEAKAGE_ADAPTER_HOOKS_SCHEMA = "valexii.audit.leakage_adapter_hooks.v1"
LEAKAGE_EXPOSURE_LABEL = "CANDIDATE_EXPOSURE"

LEAKAGE_GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "LIVE_INFERENCE": "HOLD",
    "MNEMOSYNE_TIER2": "LOCKED",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
    "STATUS": "ADVISORY_ONLY",
    "EXPOSURE_LABEL": LEAKAGE_EXPOSURE_LABEL,
    "CONFIRMED_RECOVERY_USD": "0.00",
}

# Exact fixed-point 12-dp Benford's Law first-digit probabilities: log10(1 + 1/d)
# Digit 9 absorbs the 1e-12 rounding remainder so sum(BENFORD_FIRST_DIGIT_PROBS.values()) == Decimal("1.000000000000").
BENFORD_FIRST_DIGIT_PROBS: Mapping[int, Decimal] = {
    1: Decimal("0.301029995664"),
    2: Decimal("0.176091259056"),
    3: Decimal("0.124938736608"),
    4: Decimal("0.096910013008"),
    5: Decimal("0.079181246048"),
    6: Decimal("0.066946789631"),
    7: Decimal("0.057991946978"),
    8: Decimal("0.051152522447"),
    9: Decimal("0.045757490560"),
}

_LEAKAGE_TOKEN_RE = re.compile(r"[a-z0-9]+")
_LEAKAGE_STOPWORDS: frozenset[str] = frozenset({"the", "and", "for", "with", "per", "of", "to", "in", "on", "a", "an"})
_MAX_LEVENSHTEIN_LEN = 128
_BENFORD_MIN_SAMPLE = 20
_OUTLIER_MIN_SAMPLE = 4
_DEFAULT_APPROVAL_CAPS_CENTS: tuple[int, ...] = (500_000, 1_000_000)  # $5,000.00 / $10,000.00
_LEAKAGE_QTY_RE = re.compile(r"^[0-9]{1,9}(?:\.[0-9]{1,2})?$")
_LEAKAGE_SHARED_ATTRS: tuple[str, ...] = (
    "phone",
    "address",
    "bank_last4",
    "tax_id_last4",
    "email",
    "purchase_order",
    "po_number",
    "well_id",
    "rig_id",
    "crew_id",
)


def _leakage_canonical_digest(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _leakage_parse_decimal_strict(raw: Any, *, field: str = "value") -> Decimal:
    """Parse exact finite Decimal; reject bool, float, NaN, Inf."""
    if isinstance(raw, (bool, float)):
        raise DuckDBReconcileError("INVALID_DECIMAL_TYPE", f"{field} must not be {type(raw).__name__}")
    if isinstance(raw, Decimal):
        val = raw
    elif isinstance(raw, int):
        val = Decimal(raw)
    elif isinstance(raw, str):
        txt = raw.strip()
        if not txt:
            raise DuckDBReconcileError("INVALID_DECIMAL_EMPTY", f"{field} must be non-empty")
        try:
            val = Decimal(txt)
        except InvalidOperation as exc:
            raise DuckDBReconcileError("INVALID_DECIMAL_FORMAT", f"{field}: {txt!r}") from exc
    else:
        raise DuckDBReconcileError("INVALID_DECIMAL_TYPE", f"{field} unsupported type {type(raw).__name__}")
    if not val.is_finite():
        raise DuckDBReconcileError("NON_FINITE_DECIMAL", f"{field} must be finite")
    return val


def _leakage_money_to_cents(raw: Any, *, field: str = "amount") -> int:
    """Strict money -> integer cents (rejects float/bool/fractional cents)."""
    if isinstance(raw, (bool, float)):
        raise DuckDBReconcileError("INVALID_USD_TYPE", f"{field} must not be {type(raw).__name__}")
    if isinstance(raw, str):
        cleaned = raw.strip()
        if _USD_RE.fullmatch(cleaned) is not None:
            return usd_to_cents(cleaned)
        if _LEAKAGE_QTY_RE.fullmatch(cleaned) is not None:
            dec = Decimal(cleaned).quantize(Decimal("0.01"))
            return int((dec * 100).to_integral_exact())
        raise DuckDBReconcileError("INVALID_USD_FORMAT", f"{field}: {cleaned!r}")
    if isinstance(raw, Decimal):
        if not raw.is_finite():
            raise DuckDBReconcileError("NON_FINITE_DECIMAL", f"{field} must be finite")
        scaled = raw * 100
        if scaled != scaled.to_integral_value():
            raise DuckDBReconcileError("FRACTIONAL_CENTS_REJECTED", f"{field}: {raw}")
        return int(scaled)
    if isinstance(raw, int):
        return raw * 100
    raise DuckDBReconcileError("INVALID_USD_TYPE", f"{field} unsupported type {type(raw).__name__}")


def _leakage_qty_hundredths(raw: Any) -> int:
    if raw is None or raw == "":
        return 100
    dec = _leakage_parse_decimal_strict(raw, field="quantity")
    if dec < 0:
        raise DuckDBReconcileError("NEGATIVE_QUANTITY_REJECTED", f"quantity must be >= 0, got {dec}")
    scaled = (dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(scaled)


def _leakage_norm_text(raw: Any) -> str:
    txt = str(raw or "").strip().lower()
    return " ".join(_LEAKAGE_TOKEN_RE.findall(txt))


def _leakage_norm_id(raw: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(raw or "").lower())


def _leakage_tokens(raw: Any) -> frozenset[str]:
    return frozenset(tok for tok in _LEAKAGE_TOKEN_RE.findall(str(raw or "").lower()) if tok and tok not in _LEAKAGE_STOPWORDS)


def _leakage_token_jaccard(a: frozenset[str], b: frozenset[str]) -> Decimal:
    if not a and not b:
        return Decimal("0.0000")
    union_len = len(a | b)
    if union_len == 0:
        return Decimal("0.0000")
    return (Decimal(len(a & b)) / Decimal(union_len)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _leakage_edit_similarity(a: str, b: str) -> Decimal:
    """Bounded Levenshtein similarity strictly in Decimal (0.0000..1.0000)."""
    sa = a[:_MAX_LEVENSHTEIN_LEN]
    sb = b[:_MAX_LEVENSHTEIN_LEN]
    if sa == sb:
        return Decimal("1.0000") if sa else Decimal("0.0000")
    la, lb = len(sa), len(sb)
    if la == 0 or lb == 0:
        return Decimal("0.0000")
    prev = list(range(lb + 1))
    for i, ca in enumerate(sa, 1):
        curr = [i] + [0] * lb
        for j, cb in enumerate(sb, 1):
            cost = 0 if ca == cb else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    dist = prev[lb]
    max_len = max(la, lb)
    return (Decimal(max_len - dist) / Decimal(max_len)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _leakage_decimal_median(sorted_vals: Sequence[Decimal]) -> Decimal:
    n = len(sorted_vals)
    if n == 0:
        return Decimal("0.0000")
    mid = n // 2
    if n % 2 == 1:
        return sorted_vals[mid].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    return ((sorted_vals[mid - 1] + sorted_vals[mid]) / Decimal(2)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _leakage_decimal_quantile(sorted_vals: Sequence[Decimal], p_num: int, p_den: int) -> Decimal:
    """Linear-interpolated exact Decimal quantile for sorted non-empty sequence."""
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    pos = (Decimal(n - 1) * Decimal(p_num)) / Decimal(p_den)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - Decimal(lo)
    val = sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac
    return val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def build_leakage_adapter_hooks() -> dict[str, Any]:
    """Disabled-by-default OptiPlex adapter hooks for the 5 upstream leakage engines."""
    adapters: list[dict[str, Any]] = [
        {
            "id": "splink",
            "display_name": "Splink (UK Ministry of Justice)",
            "layer": "audit",
            "product": "DISPATER",
            "role": "Probabilistic Fellegi-Sunter blocking & disguised duplicate linkage (OptiPlex)",
            "local_deterministic_mode": "ACTIVE_STDLIB_BLOCKING_AND_WEIGHTED_SIMILARITY",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "license_spdx": "MIT",
        },
        {
            "id": "rapidfuzz",
            "display_name": "RapidFuzz (Germany)",
            "layer": "audit",
            "product": "DISPATER",
            "role": "C++-accelerated token-set & edit-distance rate-creep line matching (OptiPlex)",
            "local_deterministic_mode": "ACTIVE_STDLIB_TOKEN_JACCARD_AND_LEVENSHTEIN",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "license_spdx": "MIT",
        },
        {
            "id": "followthemoney",
            "display_name": "FollowTheMoney (OCCRP)",
            "layer": "audit",
            "product": "DISPATER",
            "role": "Entity-graph schema & Ticket->Labor->Invoice unbilled-job tracing (OptiPlex)",
            "local_deterministic_mode": "ACTIVE_STDLIB_BIPARTITE_GRAPH_TRACER",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "license_spdx": "MIT",
        },
        {
            "id": "pyod",
            "display_name": "PyOD (Global Outlier Detection)",
            "layer": "audit",
            "product": "DISPATER",
            "role": "Multivariate anomaly scoring for standby/mobilization/OT spikes (OptiPlex)",
            "local_deterministic_mode": "ACTIVE_STDLIB_DECIMAL_MEDIAN_MAD_IQR",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "license_spdx": "BSD-2-Clause",
        },
        {
            "id": "benford_law_forensics",
            "display_name": "Benford's Law & Threshold-Split Forensics (MIT)",
            "layer": "audit",
            "product": "DISPATER",
            "role": "First-digit conformity & approval-cap split clustering (OptiPlex)",
            "local_deterministic_mode": "ACTIVE_STDLIB_FIXED_POINT_DECIMAL_BENFORD",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "license_spdx": "MIT",
        },
    ]
    return {
        "schema": LEAKAGE_ADAPTER_HOOKS_SCHEMA,
        "status": "ALL_HOOKS_DISABLED_ABSENT_LOCAL",
        "upstream_integrated": False,
        "cdn_allowed": False,
        "execution_authority": "NONE",
        "adapter_count": len(adapters),
        "adapters": adapters,
    }


def detect_disguised_duplicates(
    records: Sequence[Mapping[str, Any]],
    *,
    date_window_days: int = 7,
    min_similarity: Decimal = Decimal("0.7000"),
) -> dict[str, Any]:
    """Splink-inspired blocking + multi-field similarity for disguised duplicate tickets/invoices.

    Blocks on ``(normalized_vendor, exact_cents)`` and flags distinct-ID pairs within
    ``date_window_days`` (or missing date kept as UNKNOWN_DATE candidate, never silently passed).
    """
    if isinstance(date_window_days, bool) or date_window_days < 0:
        raise DuckDBReconcileError("INVALID_DATE_WINDOW", "date_window_days must be non-negative int")
    min_sim = _leakage_parse_decimal_strict(min_similarity, field="min_similarity")

    blocks: dict[tuple[str, int, str], list[dict[str, Any]]] = defaultdict(list)
    skipped_invalid = 0
    for idx, row in enumerate(records):
        if not isinstance(row, Mapping):
            skipped_invalid += 1
            continue
        rec_id = str(row.get("record_id") or row.get("invoice_id") or row.get("ticket_id") or row.get("entry_id") or f"ROW-{idx}").strip()
        vendor_raw = str(row.get("vendor_id") or row.get("vendor") or "").strip()
        vendor_norm = _leakage_norm_text(vendor_raw)
        if not vendor_norm:
            skipped_invalid += 1
            continue
        amt_raw = row.get("amount_usd") if row.get("amount_usd") is not None else row.get("amount")
        if amt_raw is None:
            skipped_invalid += 1
            continue
        cents = _leakage_money_to_cents(amt_raw, field=f"records[{idx}].amount")
        if cents <= 0:
            continue
        kind = str(row.get("kind") or ("TICKET" if ("ticket_id" in row and "invoice_number" not in row and "invoice_id" not in row) else "INVOICE")).upper()
        blocks[(vendor_norm, cents, kind)].append(
            {
                "record_id": rec_id,
                "norm_id": _leakage_norm_id(rec_id),
                "invoice_number": str(row.get("invoice_number") or row.get("ticket_number") or rec_id).strip(),
                "vendor": vendor_raw,
                "vendor_norm": vendor_norm,
                "cents": cents,
                "date": _forensic_parse_iso_date(row.get("date") or row.get("service_date")),
                "date_raw": str(row.get("date") or row.get("service_date") or ""),
                "po": _leakage_norm_id(row.get("purchase_order") or row.get("po_number") or ""),
                "well": _leakage_norm_id(row.get("well_id") or ""),
                "desc_tokens": _leakage_tokens(row.get("description") or row.get("service_code") or ""),
                "kind": kind,
            }
        )

    findings: list[dict[str, Any]] = []
    seen_excess_ids: set[str] = set()
    for (_vendor_norm, cents, _kind), group in sorted(blocks.items()):
        if len(group) < 2:
            continue
        group_sorted = sorted(group, key=lambda r: (r["date_raw"], r["record_id"]))
        for i in range(len(group_sorted)):
            a = group_sorted[i]
            for j in range(i + 1, len(group_sorted)):
                b = group_sorted[j]
                if a["record_id"] == b["record_id"]:
                    continue
                if a["date"] is not None and b["date"] is not None:
                    day_gap = abs((b["date"] - a["date"]).days)
                    if day_gap > date_window_days:
                        continue
                    date_score = (Decimal(date_window_days - day_gap) / Decimal(max(1, date_window_days))) if date_window_days > 0 else Decimal("1")
                    date_state = "OBSERVED_DATE_MATCH"
                else:
                    day_gap = None
                    date_score = Decimal("0.5")
                    date_state = "UNKNOWN_DATE_HOLD"

                id_sim = _leakage_edit_similarity(_leakage_norm_id(a["invoice_number"]), _leakage_norm_id(b["invoice_number"]))
                po_match = Decimal("1") if (a["po"] and a["po"] == b["po"]) else Decimal("0")
                well_match = Decimal("1") if (a["well"] and a["well"] == b["well"]) else Decimal("0")
                desc_sim = _leakage_token_jaccard(a["desc_tokens"], b["desc_tokens"])
                # Weights sum strictly to 1.00: vendor+cents exact block (0.45) + date (0.20) + po/well/desc (0.20) + id similarity (0.15)
                aux = max(po_match, well_match, desc_sim)
                similarity = (
                    Decimal("0.45")
                    + Decimal("0.20") * date_score
                    + Decimal("0.20") * aux
                    + Decimal("0.15") * id_sim
                ).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

                if similarity < min_sim:
                    continue
                altered_id = a["norm_id"] != b["norm_id"] or _leakage_norm_id(a["invoice_number"]) != _leakage_norm_id(b["invoice_number"])
                # Conserve excess postings: charge b's cents once per unique excess record ID
                incremental_cents = 0 if b["record_id"] in seen_excess_ids else cents
                seen_excess_ids.add(b["record_id"])
                findings.append(
                    {
                        "finding_id": f"LEAK-DUP-{a['record_id']}-{b['record_id']}",
                        "detector": "splink_disguised_duplicate",
                        "bucket": "disguised_duplicates",
                        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                        "status": "ADVISORY_ONLY",
                        "hold_state": "HOLD",
                        "qualification": "DISPUTED_FINDING" if altered_id else "SUSPECTED_DISCREPANCY",
                        "primary_id": a["record_id"],
                        "duplicate_id": b["record_id"],
                        "vendor": a["vendor"],
                        "altered_id_detected": altered_id,
                        "day_gap": day_gap,
                        "date_state": date_state,
                        "similarity_score": str(similarity),
                        "candidate_exposure_cents": incremental_cents,
                        "candidate_exposure_usd": cents_to_usd(incremental_cents),
                        "root_cause_stage": "audit",
                        "select_id": f"audit:finding:{a['record_id']}",
                    }
                )

    total_cents = sum(f["candidate_exposure_cents"] for f in findings)
    return {
        "detector": "splink_disguised_duplicate",
        "bucket": "disguised_duplicates",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "finding_count": len(findings),
        "skipped_invalid_records": skipped_invalid,
        "candidate_exposure_cents": total_cents,
        "candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "findings": findings,
    }


def detect_rate_creep_lines(
    line_items: Sequence[Mapping[str, Any]],
    *,
    min_desc_similarity: Decimal = Decimal("0.6500"),
    min_increase_bps: int = 500,
) -> dict[str, Any]:
    """RapidFuzz-inspired token-set + edit-distance rate-creep detector across line descriptions."""
    min_sim = _leakage_parse_decimal_strict(min_desc_similarity, field="min_desc_similarity")
    if isinstance(min_increase_bps, bool) or min_increase_bps < 0:
        raise DuckDBReconcileError("INVALID_BPS", "min_increase_bps must be non-negative int")

    parsed: list[dict[str, Any]] = []
    for idx, row in enumerate(line_items):
        if not isinstance(row, Mapping):
            continue
        desc_raw = str(row.get("description") or row.get("service_description") or row.get("item") or "").strip()
        desc_norm = _leakage_norm_text(desc_raw)
        if not desc_norm:
            continue
        rate_raw = row.get("unit_rate_usd") if row.get("unit_rate_usd") is not None else row.get("unit_rate")
        if rate_raw is None:
            continue
        rate_cents = _leakage_money_to_cents(rate_raw, field=f"line_items[{idx}].unit_rate")
        if rate_cents <= 0:
            continue
        qty_h100 = _leakage_qty_hundredths(row.get("quantity") if row.get("quantity") is not None else row.get("hours"))
        parsed.append(
            {
                "line_id": str(row.get("line_id") or row.get("record_id") or f"LINE-{idx}").strip(),
                "vendor_norm": _leakage_norm_text(row.get("vendor_id") or row.get("vendor") or "ANY"),
                "vendor": str(row.get("vendor_id") or row.get("vendor") or "ANY").strip(),
                "desc_raw": desc_raw,
                "desc_norm": desc_norm,
                "tokens": _leakage_tokens(desc_raw),
                "rate_cents": rate_cents,
                "qty_h100": qty_h100,
                "date_raw": str(row.get("date") or row.get("service_date") or ""),
            }
        )

    parsed.sort(key=lambda r: (r["vendor_norm"], r["date_raw"], r["line_id"]))
    baselines: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []

    for item in parsed:
        best_base: dict[str, Any] | None = None
        best_sim = Decimal("0.0000")
        for base in baselines:
            if base["vendor_norm"] != item["vendor_norm"]:
                continue
            jacc = _leakage_token_jaccard(base["tokens"], item["tokens"])
            edit = _leakage_edit_similarity(base["desc_norm"], item["desc_norm"])
            combined = max(jacc, ((jacc + edit) / Decimal(2)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), edit)
            if combined >= min_sim and combined > best_sim:
                best_sim = combined
                best_base = base
        if best_base is None:
            baselines.append(item)
            continue
        if item["rate_cents"] > best_base["rate_cents"]:
            delta_rate = item["rate_cents"] - best_base["rate_cents"]
            bps = int((Decimal(delta_rate) * Decimal(10000) / Decimal(best_base["rate_cents"])).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if bps >= min_increase_bps:
                # Exact integer-cents delta: round(delta_rate_cents * qty_hundredths / 100)
                exposure_cents = int((Decimal(delta_rate * item["qty_h100"]) / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                findings.append(
                    {
                        "finding_id": f"LEAK-RATE-{item['line_id']}",
                        "detector": "rapidfuzz_rate_creep",
                        "bucket": "rate_creep",
                        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                        "status": "ADVISORY_ONLY",
                        "hold_state": "HOLD",
                        "qualification": "SUSPECTED_DISCREPANCY",
                        "vendor": item["vendor"],
                        "baseline_line_id": best_base["line_id"],
                        "flagged_line_id": item["line_id"],
                        "baseline_description": best_base["desc_raw"],
                        "flagged_description": item["desc_raw"],
                        "similarity_score": str(best_sim),
                        "baseline_unit_rate_usd": cents_to_usd(best_base["rate_cents"]),
                        "flagged_unit_rate_usd": cents_to_usd(item["rate_cents"]),
                        "increase_bps": bps,
                        "quantity": f"{item['qty_h100'] // 100}.{item['qty_h100'] % 100:02d}",
                        "candidate_exposure_cents": exposure_cents,
                        "candidate_exposure_usd": cents_to_usd(exposure_cents),
                        "root_cause_stage": "audit",
                        "select_id": f"audit:finding:{item['line_id']}",
                    }
                )
        elif item["rate_cents"] < best_base["rate_cents"]:
            # Lower observed rate stays tracked as new lower baseline only if explicitly cheaper;
            # keep earliest baseline to avoid suppressing creep across noisy lines.
            pass

    total_cents = sum(f["candidate_exposure_cents"] for f in findings)
    return {
        "detector": "rapidfuzz_rate_creep",
        "bucket": "rate_creep",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "finding_count": len(findings),
        "candidate_exposure_cents": total_cents,
        "candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "findings": findings,
    }


def trace_unbilled_and_entity_links(
    *,
    tickets: Sequence[Mapping[str, Any]] = (),
    labor: Sequence[Mapping[str, Any]] = (),
    invoices: Sequence[Mapping[str, Any]] = (),
    entities: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """FollowTheMoney-inspired Ticket -> Labor -> Invoice graph check & shared-attribute overlap tracer."""
    invoiced_ticket_ids: set[str] = set()
    invoiced_labor_ids: set[str] = set()
    for inv in invoices:
        if not isinstance(inv, Mapping):
            continue
        for tkey in ("ticket_id", "source_ticket_id", "job_id"):
            val = str(inv.get(tkey) or "").strip()
            if val:
                invoiced_ticket_ids.add(val)
        for tid in (inv.get("ticket_ids") or ()):
            s = str(tid).strip()
            if s:
                invoiced_ticket_ids.add(s)
        for lkey in ("labor_id", "timesheet_id"):
            val = str(inv.get(lkey) or "").strip()
            if val:
                invoiced_labor_ids.add(val)
        for lid in (inv.get("labor_ids") or ()):
            s = str(lid).strip()
            if s:
                invoiced_labor_ids.add(s)

    labor_by_ticket: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unbilled_labor: list[dict[str, Any]] = []
    for idx, lab in enumerate(labor):
        if not isinstance(lab, Mapping):
            continue
        lid = str(lab.get("labor_id") or lab.get("record_id") or f"LAB-{idx}").strip()
        tid = str(lab.get("ticket_id") or lab.get("job_id") or "").strip()
        status = str(lab.get("status") or "COMPLETED").upper()
        amt_raw = lab.get("amount_usd") if lab.get("amount_usd") is not None else lab.get("amount")
        cents = _leakage_money_to_cents(amt_raw, field=f"labor[{idx}].amount") if amt_raw is not None else 0
        if tid:
            labor_by_ticket[tid].append({"labor_id": lid, "cents": cents, "status": status})
        if status in ("COMPLETED", "APPROVED", "CLOSED", "SIGNED") and lid not in invoiced_labor_ids and (not tid or tid not in invoiced_ticket_ids):
            unbilled_labor.append(
                {
                    "finding_id": f"LEAK-UNBILLED-LAB-{lid}",
                    "detector": "followthemoney_unbilled_tracer",
                    "bucket": "unbilled_jobs",
                    "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                    "status": "ADVISORY_ONLY",
                    "hold_state": "HOLD",
                    "qualification": "SUSPECTED_DISCREPANCY",
                    "entity_kind": "LABOR",
                    "entity_id": lid,
                    "ticket_id": tid or None,
                    "candidate_exposure_cents": cents,
                    "candidate_exposure_usd": cents_to_usd(cents),
                    "root_cause_stage": "intake",
                    "select_id": f"audit:finding:{lid}",
                }
            )

    unbilled_tickets: list[dict[str, Any]] = []
    linked_edges: list[dict[str, str]] = []
    for idx, tkt in enumerate(tickets):
        if not isinstance(tkt, Mapping):
            continue
        tid = str(tkt.get("ticket_id") or tkt.get("job_id") or tkt.get("record_id") or f"TKT-{idx}").strip()
        status = str(tkt.get("status") or "COMPLETED").upper()
        amt_raw = tkt.get("amount_usd") if tkt.get("amount_usd") is not None else tkt.get("amount")
        tkt_cents = _leakage_money_to_cents(amt_raw, field=f"tickets[{idx}].amount") if amt_raw is not None else 0
        for lab_ref in labor_by_ticket.get(tid, ()):
            linked_edges.append({"source": f"ticket:{tid}", "target": f"labor:{lab_ref['labor_id']}", "relation": "TICKET_TO_LABOR"})
        if tid in invoiced_ticket_ids:
            linked_edges.append({"source": f"ticket:{tid}", "target": f"invoice_ref:{tid}", "relation": "TICKET_TO_INVOICE"})
            continue
        if status in ("COMPLETED", "APPROVED", "CLOSED", "SIGNED"):
            # Avoid double-counting labor already counted under the same ticket when ticket carries explicit amount
            unbilled_tickets.append(
                {
                    "finding_id": f"LEAK-UNBILLED-TKT-{tid}",
                    "detector": "followthemoney_unbilled_tracer",
                    "bucket": "unbilled_jobs",
                    "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                    "status": "ADVISORY_ONLY",
                    "hold_state": "HOLD",
                    "qualification": "SUSPECTED_DISCREPANCY",
                    "entity_kind": "TICKET",
                    "entity_id": tid,
                    "linked_labor_count": len(labor_by_ticket.get(tid, ())),
                    "candidate_exposure_cents": tkt_cents,
                    "candidate_exposure_usd": cents_to_usd(tkt_cents),
                    "root_cause_stage": "intake",
                    "select_id": f"audit:finding:{tid}",
                }
            )

    # Deduplicate labor linked to an unbilled ticket that already reports non-zero amount
    unbilled_ticket_ids_with_amt = {f["entity_id"] for f in unbilled_tickets if f["candidate_exposure_cents"] > 0}
    filtered_labor = [f for f in unbilled_labor if f["ticket_id"] not in unbilled_ticket_ids_with_amt]
    findings = unbilled_tickets + filtered_labor

    # Shared-attribute overlap links (FollowTheMoney style, never merges identities)
    attr_index: dict[tuple[str, str], list[str]] = defaultdict(list)
    pool = list(entities) if entities else (list(tickets) + list(invoices))
    for idx, row in enumerate(pool):
        if not isinstance(row, Mapping):
            continue
        eid = str(row.get("entity_id") or row.get("vendor_id") or row.get("record_id") or row.get("invoice_id") or row.get("ticket_id") or f"ENT-{idx}").strip()
        for attr in _LEAKAGE_SHARED_ATTRS:
            val = row.get(attr)
            if val is None or not str(val).strip():
                continue
            norm_val = _leakage_norm_id(val)
            if not norm_val:
                continue
            bucket = attr_index[(attr, norm_val)]
            if eid not in bucket:
                bucket.append(eid)

    shared_overlaps: list[dict[str, Any]] = []
    for (attr, norm_val), eids in sorted(attr_index.items()):
        if len(eids) >= 2:
            shared_overlaps.append(
                {
                    "attribute": attr,
                    "normalized_value_sha256": hashlib.sha256(norm_val.encode("utf-8")).hexdigest()[:16],
                    "entity_ids": sorted(eids),
                    "link_classification": "SHARED_ATTRIBUTE_ADVISORY_ONLY",
                    "identity_merged": False,
                }
            )

    total_cents = sum(f["candidate_exposure_cents"] for f in findings)
    return {
        "detector": "followthemoney_unbilled_tracer",
        "bucket": "unbilled_jobs",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "finding_count": len(findings),
        "shared_overlap_count": len(shared_overlaps),
        "graph_edge_count": len(linked_edges),
        "candidate_exposure_cents": total_cents,
        "candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "findings": findings,
        "shared_attribute_overlaps": shared_overlaps,
        "graph_edges": linked_edges,
    }


def detect_billing_spike_outliers(
    metrics: Sequence[Mapping[str, Any]],
    *,
    metric_fields: Sequence[str] = ("standby_hours", "mobilization_fee", "overtime_ratio"),
    mad_z_threshold: Decimal = Decimal("3.5000"),
    iqr_multiplier: Decimal = Decimal("1.5000"),
) -> dict[str, Any]:
    """PyOD-inspired parameter-free robust median/MAD + IQR outlier scorer strictly in Decimal."""
    z_thresh = _leakage_parse_decimal_strict(mad_z_threshold, field="mad_z_threshold")
    iqr_mult = _leakage_parse_decimal_strict(iqr_multiplier, field="iqr_multiplier")
    findings: list[dict[str, Any]] = []
    field_summaries: dict[str, dict[str, Any]] = {}
    seen_exposure_ids: set[tuple[str, str]] = set()

    for mfield in metric_fields:
        samples: list[tuple[str, Decimal, int]] = []
        for idx, row in enumerate(metrics):
            if not isinstance(row, Mapping):
                continue
            raw_val = row.get(mfield)
            if raw_val is None or raw_val == "":
                continue
            val = _leakage_parse_decimal_strict(raw_val, field=f"metrics[{idx}].{mfield}")
            rec_id = str(row.get("record_id") or row.get("ticket_id") or row.get("invoice_id") or f"MET-{idx}").strip()
            exp_raw = row.get("candidate_exposure_usd") if row.get("candidate_exposure_usd") is not None else row.get("amount_usd")
            exp_cents = _leakage_money_to_cents(exp_raw, field=f"metrics[{idx}].amount") if exp_raw is not None else 0
            samples.append((rec_id, val, exp_cents))

        if len(samples) < _OUTLIER_MIN_SAMPLE:
            field_summaries[mfield] = {
                "sample_count": len(samples),
                "status": "INSUFFICIENT_SAMPLE",
                "outlier_count": 0,
            }
            continue

        sorted_vals = sorted(s[1] for s in samples)
        med = _leakage_decimal_median(sorted_vals)
        abs_devs = sorted(abs(v - med) for v in sorted_vals)
        mad = _leakage_decimal_median(abs_devs)
        q1 = _leakage_decimal_quantile(sorted_vals, 1, 4)
        q3 = _leakage_decimal_quantile(sorted_vals, 3, 4)
        iqr = (q3 - q1).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        upper_iqr = (q3 + iqr_mult * iqr).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        field_outliers = 0

        for rec_id, val, exp_cents in samples:
            if val <= med:
                continue
            method = "MEDIAN_MAD"
            if mad > Decimal("0"):
                # Exact Decimal modified Z-score: 0.6745 * (val - med) / mad
                mod_z = (Decimal("0.6745") * (val - med) / mad).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                is_outlier = mod_z >= z_thresh
                score = mod_z
            elif iqr > Decimal("0"):
                method = "IQR_FALLBACK"
                is_outlier = val > upper_iqr
                score = ((val - q3) / iqr).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
            else:
                # Zero spread across population: any strictly elevated value is flagged relative to zero-spread median
                method = "ZERO_SPREAD_HIGH"
                is_outlier = val > med
                score = (val - med).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)

            if is_outlier:
                field_outliers += 1
                key = (rec_id, mfield)
                cents_val = 0 if key in seen_exposure_ids else exp_cents
                seen_exposure_ids.add(key)
                findings.append(
                    {
                        "finding_id": f"LEAK-OUTLIER-{mfield}-{rec_id}",
                        "detector": "pyod_robust_outlier",
                        "bucket": "outlier_spikes",
                        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                        "status": "ADVISORY_ONLY",
                        "hold_state": "HOLD",
                        "qualification": "SUSPECTED_DISCREPANCY",
                        "record_id": rec_id,
                        "metric": mfield,
                        "observed_value": str(val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
                        "median_value": str(med),
                        "mad_value": str(mad),
                        "iqr_upper_fence": str(upper_iqr),
                        "anomaly_score": str(score),
                        "scoring_method": method,
                        "candidate_exposure_cents": cents_val,
                        "candidate_exposure_usd": cents_to_usd(cents_val),
                        "root_cause_stage": "audit",
                        "select_id": f"audit:finding:{rec_id}",
                    }
                )

        field_summaries[mfield] = {
            "sample_count": len(samples),
            "status": "EVALUATED_DECIMAL",
            "median": str(med),
            "mad": str(mad),
            "q1": str(q1),
            "q3": str(q3),
            "iqr": str(iqr),
            "upper_iqr_fence": str(upper_iqr),
            "outlier_count": field_outliers,
        }

    total_cents = sum(f["candidate_exposure_cents"] for f in findings)
    return {
        "detector": "pyod_robust_outlier",
        "bucket": "outlier_spikes",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "finding_count": len(findings),
        "field_summaries": field_summaries,
        "candidate_exposure_cents": total_cents,
        "candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "findings": findings,
    }


def detect_benford_and_threshold_splits(
    records: Sequence[Mapping[str, Any]],
    *,
    approval_caps_usd: Sequence[str] = ("5000.00", "10000.00"),
    band_pct: Decimal = Decimal("0.10"),
    split_window_days: int = 7,
    min_benford_sample: int = _BENFORD_MIN_SAMPLE,
    chi_square_alert: Decimal = Decimal("15.5073"),  # df=8, p=0.05
    mad_alert: Decimal = Decimal("0.0150"),  # Nigrini nonconformity threshold
) -> dict[str, Any]:
    """Benford's Law first-digit Chi-Squared/MAD conformity + approval-cap threshold split detector."""
    cap_cents_list = sorted(usd_to_cents(c) for c in approval_caps_usd)
    band = _leakage_parse_decimal_strict(band_pct, field="band_pct")
    chi_thresh = _leakage_parse_decimal_strict(chi_square_alert, field="chi_square_alert")
    mad_thresh = _leakage_parse_decimal_strict(mad_alert, field="mad_alert")

    digit_counts: dict[int, int] = {d: 0 for d in range(1, 10)}
    parsed_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(records):
        if not isinstance(row, Mapping):
            continue
        amt_raw = row.get("amount_usd") if row.get("amount_usd") is not None else row.get("amount")
        if amt_raw is None:
            continue
        cents = _leakage_money_to_cents(amt_raw, field=f"records[{idx}].amount")
        if cents <= 0:
            continue
        first_char = str(cents).lstrip("0")[:1]
        if first_char and first_char in "123456789":
            digit_counts[int(first_char)] += 1
        parsed_rows.append(
            {
                "record_id": str(row.get("record_id") or row.get("invoice_id") or row.get("ticket_id") or f"REC-{idx}").strip(),
                "vendor_norm": _leakage_norm_text(row.get("vendor_id") or row.get("vendor") or "UNKNOWN_VENDOR"),
                "vendor": str(row.get("vendor_id") or row.get("vendor") or "UNKNOWN_VENDOR").strip(),
                "kind": str(row.get("kind") or ("TICKET" if ("ticket_id" in row and "invoice_number" not in row and "invoice_id" not in row) else "INVOICE")).upper(),
                "cents": cents,
                "date": _forensic_parse_iso_date(row.get("date") or row.get("service_date")),
                "date_raw": str(row.get("date") or row.get("service_date") or ""),
            }
        )

    n = sum(digit_counts.values())
    if n < min_benford_sample:
        benford_result: dict[str, Any] = {
            "status": "INSUFFICIENT_SAMPLE",
            "sample_count": n,
            "min_required_sample": min_benford_sample,
            "chi_squared": None,
            "mad": None,
            "conformity": "UNKNOWN",
            "digit_counts": {str(d): digit_counts[d] for d in range(1, 10)},
        }
    else:
        n_dec = Decimal(n)
        chi_sq = Decimal("0")
        mad_sum = Decimal("0")
        for d in range(1, 10):
            obs = Decimal(digit_counts[d])
            exp_prob = BENFORD_FIRST_DIGIT_PROBS[d]
            exp_cnt = n_dec * exp_prob
            diff = obs - exp_cnt
            chi_sq += (diff * diff) / exp_cnt
            obs_prob = obs / n_dec
            mad_sum += abs(obs_prob - exp_prob)
        chi_sq_q = chi_sq.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        mad_q = (mad_sum / Decimal(9)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        nonconforming = chi_sq_q > chi_thresh or mad_q > mad_thresh
        benford_result = {
            "status": "EVALUATED_DECIMAL",
            "sample_count": n,
            "min_required_sample": min_benford_sample,
            "chi_squared": str(chi_sq_q),
            "chi_square_threshold": str(chi_thresh),
            "mad": str(mad_q),
            "mad_threshold": str(mad_thresh),
            "conformity": "NONCONFORMING_CANDIDATE_HOLD" if nonconforming else "WITHIN_EXPECTED_BAND",
            "digit_counts": {str(d): digit_counts[d] for d in range(1, 10)},
            "expected_probabilities": {str(d): str(BENFORD_FIRST_DIGIT_PROBS[d]) for d in range(1, 10)},
        }

    # Threshold-split clustering just below approval caps ($5,000 / $10,000) within same vendor & document kind
    findings: list[dict[str, Any]] = []
    by_vendor_kind: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in parsed_rows:
        by_vendor_kind[(row["vendor_norm"], row["kind"])].append(row)

    for cap_cents in cap_cents_list:
        floor_cents = int((Decimal(cap_cents) * (Decimal("1") - band)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        for (_vendor_norm, _kind), vrows in sorted(by_vendor_kind.items()):
            near_cap = [r for r in vrows if floor_cents <= r["cents"] < cap_cents]
            near_cap.sort(key=lambda r: (r["date_raw"], r["record_id"]))
            if len(near_cap) >= 2:
                # Check pairs/clusters within split_window_days
                cluster: list[dict[str, Any]] = []
                for item in near_cap:
                    if not cluster:
                        cluster = [item]
                        continue
                    prev = cluster[-1]
                    within = True
                    if prev["date"] is not None and item["date"] is not None:
                        within = abs((item["date"] - prev["date"]).days) <= split_window_days
                    if within:
                        cluster.append(item)
                    else:
                        if len(cluster) >= 2:
                            cluster_sum = sum(c["cents"] for c in cluster)
                            if cluster_sum > cap_cents:
                                findings.append(
                                    {
                                        "finding_id": f"LEAK-SPLIT-{cap_cents}-{cluster[0]['record_id']}",
                                        "detector": "benford_threshold_split",
                                        "bucket": "threshold_splits",
                                        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                                        "status": "ADVISORY_ONLY",
                                        "hold_state": "HOLD",
                                        "qualification": "SUSPECTED_DISCREPANCY",
                                        "vendor": cluster[0]["vendor"],
                                        "approval_cap_usd": cents_to_usd(cap_cents),
                                        "cluster_count": len(cluster),
                                        "record_ids": [c["record_id"] for c in cluster],
                                        "candidate_exposure_cents": cluster_sum,
                                        "candidate_exposure_usd": cents_to_usd(cluster_sum),
                                        "root_cause_stage": "gate",
                                        "select_id": f"audit:finding:{cluster[0]['record_id']}",
                                    }
                                )
                        cluster = [item]
                if len(cluster) >= 2:
                    cluster_sum = sum(c["cents"] for c in cluster)
                    if cluster_sum > cap_cents:
                        findings.append(
                            {
                                "finding_id": f"LEAK-SPLIT-{cap_cents}-{cluster[0]['record_id']}",
                                "detector": "benford_threshold_split",
                                "bucket": "threshold_splits",
                                "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                                "status": "ADVISORY_ONLY",
                                "hold_state": "HOLD",
                                "qualification": "SUSPECTED_DISCREPANCY",
                                "vendor": cluster[0]["vendor"],
                                "approval_cap_usd": cents_to_usd(cap_cents),
                                "cluster_count": len(cluster),
                                "record_ids": [c["record_id"] for c in cluster],
                                "candidate_exposure_cents": cluster_sum,
                                "candidate_exposure_usd": cents_to_usd(cluster_sum),
                                "root_cause_stage": "gate",
                                "select_id": f"audit:finding:{cluster[0]['record_id']}",
                            }
                        )

    total_cents = sum(f["candidate_exposure_cents"] for f in findings)
    return {
        "detector": "benford_threshold_split",
        "bucket": "threshold_splits",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "benford": benford_result,
        "approval_caps_usd": [cents_to_usd(c) for c in cap_cents_list],
        "finding_count": len(findings),
        "candidate_exposure_cents": total_cents,
        "candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "findings": findings,
    }


def run_leakage_detection_suite(
    payload: Mapping[str, Any] | None = None,
    *,
    dataset: str = "synthetic",
    use_duckdb: bool = False,
) -> dict[str, Any]:
    """Run all 5 deterministic leakage detectors with exact Decimal conservation & SHA-256 seal."""
    data = payload if isinstance(payload, Mapping) else {}
    invoices = list(data.get("invoices") or ())
    tickets = list(data.get("tickets") or ())
    labor = list(data.get("labor") or ())
    line_items = list(data.get("line_items") or ())
    metrics = list(data.get("metrics") or ())
    entities = list(data.get("entities") or ())

    tagged_invoices = [
        {"kind": "INVOICE", **dict(r)} for r in invoices if isinstance(r, Mapping)
    ]
    tagged_tickets = [
        {"kind": "TICKET", **dict(r)} for r in tickets if isinstance(r, Mapping)
    ]
    combined_docs = tagged_invoices + tagged_tickets

    dup_res = detect_disguised_duplicates(combined_docs)
    rate_res = detect_rate_creep_lines(line_items)
    unbilled_res = trace_unbilled_and_entity_links(
        tickets=tickets, labor=labor, invoices=invoices, entities=entities
    )
    outlier_res = detect_billing_spike_outliers(metrics)
    benford_res = detect_benford_and_threshold_splits(combined_docs)

    bucket_cents: dict[str, int] = {
        "unbilled_jobs": int(unbilled_res["candidate_exposure_cents"]),
        "disguised_duplicates": int(dup_res["candidate_exposure_cents"]),
        "rate_creep": int(rate_res["candidate_exposure_cents"]),
        "threshold_splits": int(benford_res["candidate_exposure_cents"]),
        "outlier_spikes": int(outlier_res["candidate_exposure_cents"]),
    }
    py_total_cents = sum(bucket_cents.values())

    # Optional lazy locked in-memory DuckDB cross-check (never claims execution when absent)
    duckdb_executed = False
    duckdb_status = "SKIPPED_STDLIB_MODE"
    reconciliation_status = "RECONCILED_EXACT_CENTS"
    if use_duckdb:
        try:
            con, _ver = _open_locked_duckdb()
            try:
                con.execute("CREATE TABLE leakage_buckets (bucket VARCHAR, cents BIGINT)")
                con.executemany(
                    "INSERT INTO leakage_buckets VALUES (?, ?)",
                    [(k, v) for k, v in sorted(bucket_cents.items())],
                )
                row = con.execute("SELECT COALESCE(SUM(cents), 0) FROM leakage_buckets").fetchone()
                ddb_total_cents = int(row[0]) if row else 0
                duckdb_executed = True
                duckdb_status = "EXECUTED_LOCKED_MEMORY"
                if ddb_total_cents != py_total_cents:
                    reconciliation_status = "DISPUTED_FINDING"
            finally:
                con.close()
        except DuckDBReconcileError as exc:
            duckdb_status = exc.code

    core: dict[str, Any] = {
        "schema": LEAKAGE_DETECTION_SCHEMA,
        "dataset": str(dataset or "synthetic")[:64],
        "product": "DISPATER",
        "layer": "audit",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "confirmed_recovery_usd": "0.00",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "reconciliation_status": reconciliation_status,
        "duckdb_executed": duckdb_executed,
        "duckdb_status": duckdb_status,
        "total_candidate_exposure_cents": py_total_cents,
        "total_candidate_exposure_usd": cents_to_usd(py_total_cents),
        "buckets": {
            k: {
                "candidate_exposure_cents": v,
                "candidate_exposure_usd": cents_to_usd(v),
                "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                "hold_state": "HOLD",
            }
            for k, v in bucket_cents.items()
        },
        "detectors": {
            "splink_disguised_duplicate": dup_res,
            "rapidfuzz_rate_creep": rate_res,
            "followthemoney_unbilled_tracer": unbilled_res,
            "pyod_robust_outlier": outlier_res,
            "benford_threshold_split": benford_res,
        },
        "adapter_hooks": build_leakage_adapter_hooks(),
        "governance_locks": dict(LEAKAGE_GOVERNANCE_LOCKS),
    }
    return {**core, "report_sha256": _leakage_canonical_digest(core)}
