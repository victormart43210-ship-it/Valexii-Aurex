#!/usr/bin/env python3
"""Zero-Server CFO/Controller Executive Audit Packet Exporter (surface layer / DISPATER).

Exports a portable, air-gap-safe executive audit packet from V24 forensic REA outputs
(`valexii.audit.business_forensic_rea.v1`):
- `executive_summary.html`: standalone offline HTML (inline CSS only, zero external URLs,
  zero external fonts, zero scripts, zero network calls, full HTML escaping).
- `findings.csv`: formula-safe CSV blocking or neutralizing (=, +, -, @, \\t, \\r,
  including after leading whitespace). Legitimate negative USD strings are permitted
  strictly inside declared numeric columns.
- `forensic_report.json`: canonical V24 forensic REA JSON preserving exact Decimal strings.
- `audit_findings.sarif`: applicable SARIF 2.1.0 ONLY for findings matching static-analysis
  semantics (missing evidence, unavailable verification runtime, authenticity hold,
  inferred heuristic alias clustering). Business/financial anomalies are never coerced
  into static-analysis alerts.
- `source_manifest.json`: SHA-256 inventory of all packet artifacts, governance locks,
  SARIF scoping summary, and canonical `valexii.gate.signed_receipt_manifest.v1` ready
  for external offline signing via `scripts/ed25519_trust_cli.py`.

NON-DELEGABLE INVARIANTS:
- Layer: surface. Product: DISPATER.
- `financial_authority == "NONE"`, `compliance_authority == "NONE"`, `permitted_effect == "NONE"`.
- `confirmed_recovery_usd == "0.00"`, `PRODUCTION == "HOLD"`, `INDEPENDENT_ACCEPTANCE == "HOLD"`.
- `mnemosyne_tier2_unlocked == False` (exporting or signing a packet never unlocks Tier-2 memory).
- Zero edits to `aurex/` (stays strictly at 172/172 modules).
"""

from __future__ import annotations

import argparse
import csv
import html
import importlib.util
import io
import json
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_duckdb_reconcile import (  # noqa: E402
    FORENSIC_REA_SCHEMA,
    GOVERNANCE_LOCKS,
    run_business_forensic_rea,
)
from aurex.audit_oss_capabilities import (  # noqa: E402
    build_canonical_receipt_manifest,
)
from aurex.audit_sarif import (  # noqa: E402
    EngineeringFinding,
    export_sarif_document,
    validate_sarif_document,
)
from aurex.intake_reconstruction import (  # noqa: E402
    canonical_digest,
    has_formula_injection_prefix,
    neutralize_formula_text,
    sha256_bytes,
)

CFO_PACKET_SCHEMA = "valexii.surface.cfo_audit_packet.v1"
DEFAULT_PACKET_SCOPE = "dispater.cfo_audit_packet.v1"
MAX_INPUT_JSON_BYTES = 16 * 1024 * 1024  # 16 MiB bounded CLI input
_SAFE_TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

CSV_HEADERS: tuple[str, ...] = (
    "finding_id",
    "layer",
    "category",
    "finding_type",
    "severity",
    "subject_id",
    "vendor_cluster",
    "amount_usd",
    "detail",
    "qualification_state",
    "sarif_mapped",
    "formula_safety_status",
)
NUMERIC_CSV_COLUMNS: frozenset[str] = frozenset({"amount_usd"})
_NUMERIC_DECIMAL_RE = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")
_EXTERNAL_URL_RE = re.compile(r"(?i)(?:https?://|ftp://|ws://|wss://|//(?=[A-Za-z0-9\-]+\.))")

_EXCLUDED_FINANCIAL_KEYS: tuple[tuple[str, str], ...] = (
    ("negative_space", "mobilization_without_ticket"),
    ("negative_space", "ticket_without_invoice"),
    ("negative_space", "invoice_without_approval"),
    ("negative_space", "orphan_invoices"),
    ("negative_space", "orphan_payments"),
    ("negative_space", "duplicate_invoices"),
    ("negative_space", "duplicate_payments"),
    ("negative_space", "impossible_rental_windows"),
    ("negative_space", "split_payment_masking"),
    ("negative_space", "quarantined_non_usd"),
    ("rate_card", "standby_alerts"),
    ("rate_card", "price_creep_findings"),
    ("rate_card", "rate_variance_findings"),
    ("topology", "shadow_cost_centers"),
    ("topology", "multi_cost_center_wells"),
    ("workflow", "rework_loops"),
    ("workflow", "revision_cycles"),
)


def _utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _check_safe_output_dir(out_dir: Path) -> Path:
    if out_dir.is_symlink():
        raise ValueError(f"UNSAFE_OUTPUT_PATH: output directory is a symlink: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir.resolve()


def _write_safe_bytes(out_dir: Path, filename: str, payload: bytes) -> dict[str, Any]:
    if "/" in filename or "\\" in filename or ".." in filename or not filename:
        raise ValueError(f"UNSAFE_OUTPUT_FILENAME: {filename!r}")
    target = out_dir / filename
    if target.is_symlink():
        raise ValueError(f"UNSAFE_OUTPUT_PATH: refusing to overwrite symlink: {target}")
    resolved = target.resolve()
    if resolved.parent != out_dir.resolve():
        raise ValueError(f"UNSAFE_OUTPUT_PATH: path traversal blocked: {target}")
    target.write_bytes(payload)
    return {
        "path": filename,
        "sha256": sha256_bytes(payload),
        "bytes": len(payload),
    }


def _canonical_json_bytes(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8")


def _validate_forensic_report(report: Mapping[str, Any]) -> None:
    if not isinstance(report, Mapping):
        raise ValueError("INVALID_FORENSIC_REPORT: expected mapping")
    if report.get("schema") != FORENSIC_REA_SCHEMA:
        raise ValueError(f"INVALID_FORENSIC_REPORT_SCHEMA: expected {FORENSIC_REA_SCHEMA!r}")
    if report.get("financial_authority") != "NONE":
        raise ValueError("GOVERNANCE_LOCK_VIOLATION: financial_authority must be 'NONE'")
    if report.get("compliance_authority") != "NONE":
        raise ValueError("GOVERNANCE_LOCK_VIOLATION: compliance_authority must be 'NONE'")
    if report.get("permitted_effect") != "NONE":
        raise ValueError("GOVERNANCE_LOCK_VIOLATION: permitted_effect must be 'NONE'")
    totals = report.get("totals")
    if not isinstance(totals, Mapping) or str(totals.get("confirmed_recovery_usd")) != "0.00":
        raise ValueError("GOVERNANCE_LOCK_VIOLATION: confirmed_recovery_usd must be '0.00'")
    locks = report.get("governance_locks")
    if not isinstance(locks, Mapping) or locks.get("PRODUCTION") != "HOLD":
        raise ValueError("GOVERNANCE_LOCK_VIOLATION: PRODUCTION must be 'HOLD'")
    tenant_id = report.get("tenant_id")
    if not isinstance(tenant_id, str) or not _SAFE_TENANT_ID_RE.fullmatch(tenant_id):
        raise ValueError(f"INVALID_TENANT_ID: unsafe or missing tenant_id {tenant_id!r}")


def _sanitize_csv_cell(col: str, value: Any, *, formula_mode: str) -> tuple[str, str | None, str]:
    """Sanitize a single CSV cell against formula injection.

    Returns ``(safe_text, status_tag_or_None, raw_text)``.
    """
    raw = "" if value is None else str(value)
    if not raw:
        return "", None, ""
    if col in NUMERIC_CSV_COLUMNS and _NUMERIC_DECIMAL_RE.fullmatch(raw):
        return raw, None, raw
    if has_formula_injection_prefix(raw):
        if formula_mode == "block":
            return "", "FORMULA_INJECTION_BLOCKED", raw
        return neutralize_formula_text(raw), "FORMULA_INJECTION_NEUTRALIZED", raw
    return raw, None, raw


def _collect_finding_rows(report: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    idx = 0

    def _add(
        *,
        layer: str,
        category: str,
        finding_type: str,
        severity: str,
        subject_id: str,
        vendor_cluster: str = "",
        amount_usd: str = "",
        detail: str = "",
        qualification_state: str = "ADVISORY_FINDING",
        sarif_mapped: bool = False,
    ) -> None:
        nonlocal idx
        idx += 1
        rows.append(
            {
                "finding_id": f"F-{idx:04d}",
                "layer": layer,
                "category": category,
                "finding_type": finding_type,
                "severity": severity,
                "subject_id": subject_id,
                "vendor_cluster": vendor_cluster,
                "amount_usd": amount_usd,
                "detail": detail,
                "qualification_state": qualification_state,
                "sarif_mapped": "true" if sarif_mapped else "false",
            }
        )

    topo = report.get("topology") or {}
    for item in topo.get("shadow_cost_centers", ()):
        _add(
            layer="audit",
            category="topology",
            finding_type="SHADOW_COST_CENTER",
            severity="warning",
            subject_id=str(item.get("cost_center", "")),
            amount_usd=str(item.get("observed_spend_usd", "")),
            detail=str(item.get("reason", "")),
            qualification_state="ADVISORY_FINDING",
        )
    for item in topo.get("multi_cost_center_wells", ()):
        _add(
            layer="audit",
            category="topology",
            finding_type="MULTI_COST_CENTER_WELL",
            severity="note",
            subject_id=str(item.get("well_id", "")),
            detail=",".join(str(x) for x in item.get("cost_centers", ())),
            qualification_state="ADVISORY_FINDING",
        )
    for item in topo.get("ambiguous_vendor_aliases", ()):
        _add(
            layer="audit",
            category="topology",
            finding_type="AMBIGUOUS_VENDOR_ALIAS",
            severity="note",
            subject_id=str(item.get("vendor_cluster", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            detail=" | ".join(str(x) for x in item.get("raw_variants", ())),
            qualification_state="UNQUALIFIED_HYPOTHESIS",
            sarif_mapped=True,
        )

    wf = report.get("workflow") or {}
    for item in wf.get("rework_loops", ()):
        _add(
            layer="audit",
            category="workflow",
            finding_type=str(item.get("kind", "REWORK_LOOP")),
            severity="note",
            subject_id=str(item.get("ticket_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            detail=str(item.get("supersedes_ticket_id", "")),
            qualification_state="ADVISORY_FINDING",
        )
    for cyc in wf.get("revision_cycles", ()):
        _add(
            layer="audit",
            category="workflow",
            finding_type="REVISION_CYCLE",
            severity="warning",
            subject_id=" -> ".join(str(x) for x in cyc),
            detail="Cyclic supersedes_ticket_id reference",
            qualification_state="ADVISORY_FINDING",
        )

    rc = report.get("rate_card") or {}
    for item in rc.get("standby_alerts", ()):
        _add(
            layer="audit",
            category="rate_card",
            finding_type="HIGH_STANDBY_RATIO",
            severity="warning",
            subject_id=str(item.get("service_code", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            detail=f"standby_ratio={item.get('standby_ratio')} threshold={item.get('threshold')}",
            qualification_state="ADVISORY_FINDING",
        )
    for item in rc.get("price_creep_findings", ()):
        _add(
            layer="audit",
            category="rate_card",
            finding_type="PRICE_CREEP",
            severity="warning",
            subject_id=str(item.get("service_code", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("latest_rate_usd", "")),
            detail=f"baseline={item.get('baseline_rate_usd')} increase_bps={item.get('increase_bps')}",
            qualification_state="ADVISORY_FINDING",
        )
    for item in rc.get("rate_variance_findings", ()):
        _add(
            layer="audit",
            category="rate_card",
            finding_type="RATE_CARD_VARIANCE",
            severity="warning",
            subject_id=str(item.get("ticket_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("variance_exposure_usd", "")),
            detail=f"billed={item.get('billed_rate_usd')} contracted={item.get('contracted_rate_usd')} rate_id={item.get('rate_id')}",
            qualification_state="ADVISORY_FINDING",
        )

    ns = report.get("negative_space") or {}
    for item in ns.get("mobilization_without_ticket", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="MOBILIZATION_WITHOUT_TICKET",
            severity="warning",
            subject_id=str(item.get("dispatch_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            detail=f"well={item.get('well_id')} eq={item.get('equipment_id')} date={item.get('dispatch_date')}",
        )
    for item in ns.get("ticket_without_invoice", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="TICKET_WITHOUT_INVOICE",
            severity="warning",
            subject_id=str(item.get("ticket_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("exposure_usd", "")),
            detail=f"service_date={item.get('service_date')}",
        )
    for item in ns.get("invoice_without_approval", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="INVOICE_WITHOUT_APPROVAL",
            severity="warning",
            subject_id=str(item.get("invoice_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("amount_usd", "")),
            detail=f"ticket_id={item.get('ticket_id')}",
        )
    for item in ns.get("orphan_invoices", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="ORPHAN_INVOICE",
            severity="warning",
            subject_id=str(item.get("invoice_id", "")),
            amount_usd=str(item.get("amount_usd", "")),
            detail=f"missing_ticket_id={item.get('missing_ticket_id')}",
        )
    for item in ns.get("orphan_payments", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="ORPHAN_PAYMENT",
            severity="warning",
            subject_id=str(item.get("payment_id", "")),
            amount_usd=str(item.get("amount_usd", "")),
            detail=f"missing_invoice_id={item.get('missing_invoice_id')}",
        )
    for item in ns.get("duplicate_invoices", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="DUPLICATE_INVOICE",
            severity="warning",
            subject_id=str(item.get("invoice_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("amount_usd", "")),
            detail=f"duplicate_of={item.get('duplicate_of', '')} reason={item.get('reason', '')}",
        )
    for item in ns.get("duplicate_payments", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="DUPLICATE_PAYMENT",
            severity="warning",
            subject_id=str(item.get("payment_id", "")),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("amount_usd", "")),
            detail=f"duplicate_of={item.get('duplicate_of', '')} reason={item.get('reason', '')}",
        )
    for item in ns.get("impossible_rental_windows", ()):
        subj = str(item.get("ticket_id") or f"{item.get('ticket_a')}/{item.get('ticket_b')}")
        _add(
            layer="audit",
            category="negative_space",
            finding_type=str(item.get("kind", "IMPOSSIBLE_RENTAL_WINDOW")),
            severity="warning",
            subject_id=subj,
            detail=f"equipment_id={item.get('equipment_id')}",
        )
    for item in ns.get("split_payment_masking", ()):
        _add(
            layer="audit",
            category="negative_space",
            finding_type="SPLIT_PAYMENT_MASKING",
            severity="warning",
            subject_id=",".join(str(x) for x in item.get("payment_ids", ())),
            vendor_cluster=str(item.get("vendor_cluster", "")),
            amount_usd=str(item.get("combined_usd", "")),
            detail=f"threshold={item.get('threshold_usd')} window_days={item.get('window_days')}",
        )
    for item in ns.get("quarantined_non_usd", ()):
        _add(
            layer="intake",
            category="negative_space",
            finding_type="NON_USD_QUARANTINED",
            severity="warning",
            subject_id=str(item.get("id", "")),
            detail=f"table={item.get('table')} currency={item.get('currency')}",
            qualification_state="HOLD",
        )
    for item in ns.get("unknown_hold_records", ()):
        _add(
            layer="intake",
            category="negative_space",
            finding_type="UNKNOWN_HOLD_RECORD",
            severity="note",
            subject_id=str(item.get("id", "")),
            detail=f"table={item.get('table')} reason={item.get('reason')}",
            qualification_state="MISSING_EVIDENCE",
            sarif_mapped=True,
        )

    if report.get("duckdb_status") == "UNAVAILABLE":
        _add(
            layer="audit",
            category="runtime",
            finding_type="DUCKDB_RUNTIME_UNAVAILABLE",
            severity="warning",
            subject_id="duckdb",
            detail="Locked DuckDB cross-check runtime unavailable; Decimal-only path executed.",
            qualification_state="MISSING_EVIDENCE",
            sarif_mapped=True,
        )
    if report.get("report_integrity_status") == "DISPUTED_REPORT":
        _add(
            layer="gate",
            category="integrity",
            finding_type="DISPUTED_REPORT_DIGEST",
            severity="warning",
            subject_id="report_integrity_status",
            detail="Dataset SHA-256 did not match expected_manifest_sha256.",
            qualification_state="HOLD",
            sarif_mapped=True,
        )
    if report.get("reconciliation_status") == "DISPUTED_FINDING":
        _add(
            layer="audit",
            category="integrity",
            finding_type="DISPUTED_FINDING_DUCKDB_MISMATCH",
            severity="warning",
            subject_id="duckdb_decimal_mismatches",
            detail=json.dumps(report.get("duckdb_decimal_mismatches", {}), sort_keys=True),
            qualification_state="HOLD",
        )
    return rows


def _render_csv(
    finding_rows: Sequence[Mapping[str, Any]],
    *,
    formula_mode: str,
) -> tuple[bytes, dict[str, Any]]:
    if formula_mode not in ("block", "neutralize"):
        raise ValueError(f"INVALID_FORMULA_MODE: {formula_mode!r}")
    for header in CSV_HEADERS:
        if has_formula_injection_prefix(header):
            raise ValueError(f"FORMULA_INJECTION_BLOCKED: header {header!r}")

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_HEADERS)

    blocked_cells: list[dict[str, str]] = []
    neutralized_cells: list[dict[str, str]] = []
    sanitized_rows: list[dict[str, str]] = []

    for row in finding_rows:
        row_statuses: list[str] = []
        out_row: dict[str, str] = {}
        for col in CSV_HEADERS:
            if col == "formula_safety_status":
                continue
            safe_val, status_tag, raw_val = _sanitize_csv_cell(col, row.get(col, ""), formula_mode=formula_mode)
            out_row[col] = safe_val
            if status_tag == "FORMULA_INJECTION_BLOCKED":
                row_statuses.append(status_tag)
                blocked_cells.append(
                    {
                        "finding_id": str(row.get("finding_id", "")),
                        "column": col,
                        "raw_sha256": sha256_bytes(raw_val.encode("utf-8")),
                        "action": "BLOCKED",
                    }
                )
            elif status_tag == "FORMULA_INJECTION_NEUTRALIZED":
                row_statuses.append(status_tag)
                neutralized_cells.append(
                    {
                        "finding_id": str(row.get("finding_id", "")),
                        "column": col,
                        "raw_sha256": sha256_bytes(raw_val.encode("utf-8")),
                        "action": "NEUTRALIZED",
                    }
                )
        out_row["formula_safety_status"] = ",".join(sorted(set(row_statuses))) if row_statuses else "CLEAN"
        sanitized_rows.append(out_row)
        writer.writerow([out_row[col] for col in CSV_HEADERS])

    return buf.getvalue().encode("utf-8"), {
        "formula_mode": formula_mode,
        "row_count": len(finding_rows),
        "blocked_formula_cell_count": len(blocked_cells),
        "neutralized_formula_cell_count": len(neutralized_cells),
        "blocked_formula_cells": blocked_cells,
        "neutralized_formula_cells": neutralized_cells,
        "sanitized_rows": sanitized_rows,
    }


def _extract_applicable_sarif_findings(
    report: Mapping[str, Any],
    *,
    report_artifact_sha256: str,
) -> tuple[list[EngineeringFinding], int]:
    """Map ONLY static-analysis-matching findings into `aurex.audit_sarif.EngineeringFinding`."""
    findings: list[EngineeringFinding] = []
    report_uri = "forensic_report.json"

    # 1. Authenticity hold: local self-digest never equates to externally signed acceptance.
    findings.append(
        EngineeringFinding(
            rule_id="GATE-AUTH-004",
            message=(
                "Local report SHA-256 digest provides tamper detection only; "
                "no externally controlled Ed25519 signature has verified this packet."
            ),
            level="warning",
            observation_class="HOLD",
            qualification_state="HOLD",
            artifact_uri=report_uri,
            start_line=1,
            artifact_sha256=report_artifact_sha256,
            evidence_refs=(str(report.get("report_sha256", "")),),
            layer="gate",
            product="DISPATER",
            extra_properties={"authenticityStatus": "AUTHENTICITY_HOLD"},
        )
    )

    if report.get("report_integrity_status") == "DISPUTED_REPORT":
        findings.append(
            EngineeringFinding(
                rule_id="GATE-AUTH-004",
                message="Report dataset SHA-256 did not match expected_manifest_sha256 (DISPUTED_REPORT).",
                level="warning",
                observation_class="HOLD",
                qualification_state="HOLD",
                artifact_uri=report_uri,
                start_line=1,
                artifact_sha256=report_artifact_sha256,
                evidence_refs=(str(report.get("dataset_sha256", "")),),
                layer="gate",
                product="DISPATER",
                extra_properties={"reportIntegrityStatus": "DISPUTED_REPORT"},
            )
        )

    # 2. Verification runtime availability gap.
    if report.get("duckdb_status") == "UNAVAILABLE":
        findings.append(
            EngineeringFinding(
                rule_id="GATE-COLL-007",
                message="Locked DuckDB cross-check runtime is unavailable; Decimal-only path ran.",
                level="warning",
                observation_class="MISSING_EVIDENCE",
                qualification_state="MISSING_EVIDENCE",
                artifact_uri=report_uri,
                start_line=1,
                artifact_sha256=report_artifact_sha256,
                layer="audit",
                product="DISPATER",
                extra_properties={"duckdbStatus": "UNAVAILABLE"},
            )
        )

    # 3. Missing/unparseable evidence records (bounded coverage gap).
    ns = report.get("negative_space") or {}
    for rec in ns.get("unknown_hold_records", ()):
        findings.append(
            EngineeringFinding(
                rule_id="REA-SCOPE-002",
                message=(
                    f"Record held from reconciliation due to missing/unparsed evidence "
                    f"(table={rec.get('table')}, id={rec.get('id')}, reason={rec.get('reason')})."
                ),
                level="note",
                observation_class="MISSING_EVIDENCE",
                qualification_state="MISSING_EVIDENCE",
                artifact_uri=report_uri,
                start_line=1,
                artifact_sha256=report_artifact_sha256,
                evidence_refs=(str(rec.get("id", "")),),
                layer="intake",
                product="DISPATER",
            )
        )

    # 4. Heuristic entity-alias clustering (inferred relation requiring human review).
    topo = report.get("topology") or {}
    for alias in topo.get("ambiguous_vendor_aliases", ()):
        findings.append(
            EngineeringFinding(
                rule_id="REA-INF-003",
                message=(
                    f"Heuristic vendor alias cluster {alias.get('vendor_cluster')} grouped "
                    f"{len(alias.get('raw_variants', ()))} raw variants; human confirmation required."
                ),
                level="note",
                observation_class="INFERRED_RELATION",
                qualification_state="UNQUALIFIED_HYPOTHESIS",
                artifact_uri=report_uri,
                start_line=1,
                artifact_sha256=report_artifact_sha256,
                evidence_refs=tuple(str(v) for v in alias.get("raw_variants", ())),
                layer="audit",
                product="DISPATER",
            )
        )

    excluded_financial = 0
    for section_key, list_key in _EXCLUDED_FINANCIAL_KEYS:
        section = report.get(section_key) or {}
        if isinstance(section, Mapping):
            items = section.get(list_key)
            if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
                excluded_financial += len(items)

    return findings, excluded_financial


def _render_offline_html(
    report: Mapping[str, Any],
    *,
    sanitized_rows: Sequence[Mapping[str, str]],
    sarif_summary: Mapping[str, Any],
    csv_summary: Mapping[str, Any],
) -> bytes:
    """Render standalone offline HTML with ZERO external URLs, fonts, scripts, or network calls."""
    esc = lambda v: html.escape("" if v is None else str(v), quote=True)  # noqa: E731
    totals = report.get("totals") or {}
    workflow = report.get("workflow") or {}
    rate_card = report.get("rate_card") or {}
    locks = report.get("governance_locks") or {}

    total_rows_html = "\n".join(
        f"<tr><th>{esc(label)}</th><td class=\"num\">{esc(val)}</td></tr>"
        for label, val in (
            ("Ticket Billed (USD)", totals.get("ticket_billed_usd", "0.00")),
            ("Invoiced (USD)", totals.get("invoiced_usd", "0.00")),
            ("Paid (USD)", totals.get("paid_usd", "0.00")),
            ("Unbilled Ticket Exposure (USD)", totals.get("unbilled_ticket_exposure_usd", "0.00")),
            ("Rate Variance Exposure (USD)", totals.get("rate_variance_exposure_usd", "0.00")),
            ("Dispatch Mobilization (USD)", totals.get("dispatch_mobilization_usd", "0.00")),
            ("Confirmed Recovery (USD) — Locked", totals.get("confirmed_recovery_usd", "0.00")),
        )
    )

    stage_lags = workflow.get("stage_lags") or {}
    lag_rows_html = "\n".join(
        f"<tr><td>{esc(stage)}</td>"
        f"<td class=\"num\">{esc(stats.get('count', 0))}</td>"
        f"<td class=\"num\">{esc(stats.get('min_days'))}</td>"
        f"<td class=\"num\">{esc(stats.get('median_days'))}</td>"
        f"<td class=\"num\">{esc(stats.get('p90_days'))}</td>"
        f"<td class=\"num\">{esc(stats.get('max_days'))}</td></tr>"
        for stage, stats in sorted(stage_lags.items())
        if isinstance(stats, Mapping)
    )

    finding_rows_html = "\n".join(
        "<tr>"
        f"<td>{esc(r['finding_id'])}</td>"
        f"<td>{esc(r['finding_type'])}</td>"
        f"<td>{esc(r['severity'])}</td>"
        f"<td>{esc(r['subject_id'])}</td>"
        f"<td>{esc(r['vendor_cluster'])}</td>"
        f"<td class=\"num\">{esc(r['amount_usd'])}</td>"
        f"<td>{esc(r['detail'])}</td>"
        f"<td>{esc(r['qualification_state'])}</td>"
        f"<td>{esc(r['formula_safety_status'])}</td>"
        "</tr>"
        for r in sanitized_rows
    )
    if not finding_rows_html:
        finding_rows_html = '<tr><td colspan="9">No findings recorded.</td></tr>'

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DISPATER CFO Executive Audit Packet — {esc(report.get('tenant_id', 'UNKNOWN'))}</title>
<style>
  :root {{
    color-scheme: light;
    --bg: #f7f8fa;
    --card: #ffffff;
    --ink: #182026;
    --muted: #52606d;
    --border: #d9e2ec;
    --accent: #1f4b7a;
    --hold-bg: #fff4e5;
    --hold-border: #d97706;
  }}
  body {{
    margin: 0;
    padding: 24px;
    background: var(--bg);
    color: var(--ink);
    font-family: system-ui, -apple-system, "Segoe UI", Arial, sans-serif;
    font-size: 14px;
    line-height: 1.45;
  }}
  .wrap {{ max-width: 1120px; margin: 0 auto; }}
  .card {{
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 16px 20px;
    margin-bottom: 16px;
  }}
  .banner {{
    background: var(--hold-bg);
    border: 1px solid var(--hold-border);
    border-left: 5px solid var(--hold-border);
    border-radius: 6px;
    padding: 12px 16px;
    margin-bottom: 16px;
  }}
  h1 {{ margin: 0 0 6px 0; font-size: 22px; color: var(--accent); }}
  h2 {{ margin: 0 0 10px 0; font-size: 16px; color: var(--accent); }}
  .meta {{ color: var(--muted); font-size: 12px; word-break: break-all; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }}
  .pill {{
    display: inline-block;
    padding: 2px 8px;
    border: 1px solid var(--border);
    border-radius: 4px;
    font-family: ui-monospace, Menlo, Consolas, monospace;
    font-size: 12px;
    margin-right: 6px;
    margin-top: 4px;
    background: #f0f4f8;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ border: 1px solid var(--border); padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #eef2f6; font-weight: 600; }}
  td.num {{ text-align: right; font-family: ui-monospace, Menlo, Consolas, monospace; white-space: nowrap; }}
  .scroll {{ overflow-x: auto; }}
  .mono {{ font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      color-scheme: dark;
      --bg: #070B12;
      --card: #0c1420;
      --ink: #e4ecf3;
      --muted: #8899a8;
      --border: #1e293b;
      --accent: #38BDF8;
      --hold-bg: #1f1606;
      --hold-border: #F59E0B;
      --ok: #22C55E;
      --err: #EF4444;
    }}
    .pill {{ background: #0f1a28; border-color: #334155; color: #e4ecf3; }}
    th {{ background: #101b2c; color: #7dd3fc; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>DISPATER CFO &amp; Controller Executive Audit Packet</h1>
    <div class="meta">
      Product: DISPATER &bull; Layer: surface &bull; Schema: {esc(CFO_PACKET_SCHEMA)} &bull;
      Tenant: <strong>{esc(report.get('tenant_id', ''))}</strong><br>
      Dataset SHA-256: <span class="mono">{esc(report.get('dataset_sha256', ''))}</span><br>
      Report SHA-256: <span class="mono">{esc(report.get('report_sha256', ''))}</span>
    </div>
  </div>

  <div class="banner">
    <strong>GOVERNANCE &amp; AUTHORITY LOCKS (NON-DELEGABLE):</strong><br>
    <span class="pill">PRODUCTION={esc(locks.get('PRODUCTION', 'HOLD'))}</span>
    <span class="pill">FINANCIAL_AUTHORITY={esc(report.get('financial_authority', 'NONE'))}</span>
    <span class="pill">COMPLIANCE_AUTHORITY={esc(report.get('compliance_authority', 'NONE'))}</span>
    <span class="pill">PERMITTED_EFFECT={esc(report.get('permitted_effect', 'NONE'))}</span>
    <span class="pill">INDEPENDENT_ACCEPTANCE=HOLD</span>
    <span class="pill">MNEMOSYNE_TIER2=LOCKED</span>
    <span class="pill">CONFIRMED_RECOVERY_USD={esc(totals.get('confirmed_recovery_usd', '0.00'))}</span>
    <p class="meta">This standalone offline document is ADVISORY_ONLY. Cryptographic signatures or SHA-256 digests do not release PRODUCTION=HOLD, confirm recovery dollars, or unlock MNEMOSYNE Tier-2 memory.</p>
  </div>

  <div class="card">
    <h2>Reconciliation &amp; Verification Status</h2>
    <div class="grid">
      <div><strong>Reconciliation:</strong> <span class="mono">{esc(report.get('reconciliation_status', 'UNKNOWN'))}</span></div>
      <div><strong>DuckDB Status:</strong> <span class="mono">{esc(report.get('duckdb_status', 'UNAVAILABLE'))}</span></div>
      <div><strong>Integrity Status:</strong> <span class="mono">{esc(report.get('report_integrity_status', 'UNKNOWN'))}</span></div>
      <div><strong>Bottleneck Stage:</strong> <span class="mono">{esc(workflow.get('bottleneck_stage', 'NONE'))}</span></div>
      <div><strong>Overall Standby Ratio:</strong> <span class="mono">{esc(rate_card.get('overall_standby_ratio', '0.0000'))}</span></div>
      <div><strong>Overall Mobilization Ratio:</strong> <span class="mono">{esc(rate_card.get('overall_mobilization_ratio', '0.0000'))}</span></div>
    </div>
  </div>

  <div class="card">
    <h2>Exact Decimal Financial Totals</h2>
    <table>
      <thead><tr><th>Bucket</th><th style="text-align:right">USD (Exact Decimal)</th></tr></thead>
      <tbody>{total_rows_html}</tbody>
    </table>
  </div>

  <div class="card">
    <h2>Workflow Stage Lag Distribution (Days)</h2>
    <div class="scroll">
      <table>
        <thead><tr><th>Stage</th><th>Count</th><th>Min</th><th>Median</th><th>P90</th><th>Max</th></tr></thead>
        <tbody>{lag_rows_html}</tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>CSV Export Safety &amp; SARIF Scoping Summary</h2>
    <p>
      CSV formula mode: <span class="mono">{esc(csv_summary.get('formula_mode', 'block'))}</span> &bull;
      Rows: {esc(csv_summary.get('row_count', 0))} &bull;
      Blocked formula cells: {esc(csv_summary.get('blocked_formula_cell_count', 0))} &bull;
      Neutralized formula cells: {esc(csv_summary.get('neutralized_formula_cell_count', 0))}
    </p>
    <p>
      SARIF status: <span class="mono">{esc(sarif_summary.get('status', 'NOT_APPLICABLE'))}</span> &bull;
      Mapped static-analysis findings: {esc(sarif_summary.get('finding_count', 0))} &bull;
      Financial/business findings intentionally excluded from SARIF: {esc(sarif_summary.get('excluded_financial_finding_count', 0))} &bull;
      Schema validation: <span class="mono">{esc(sarif_summary.get('schema_validation_status', 'UNVALIDATED'))}</span>
    </p>
  </div>

  <div class="card">
    <h2>Findings Register (Formula-Safe &amp; HTML-Escaped)</h2>
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>ID</th><th>Type</th><th>Severity</th><th>Subject</th><th>Vendor</th>
            <th>USD</th><th>Detail</th><th>Qualification</th><th>CSV Safety</th>
          </tr>
        </thead>
        <tbody>{finding_rows_html}</tbody>
      </table>
    </div>
  </div>
</div>
</body>
</html>
"""
    raw = doc.encode("utf-8")
    if _EXTERNAL_URL_RE.search(doc):
        raise ValueError("OFFLINE_HTML_VIOLATION: external URL detected in rendered HTML")
    return raw


def export_cfo_audit_packet(
    report: Mapping[str, Any],
    *,
    out_dir: Path,
    formula_mode: str = "block",
    issued_at_utc: str | None = None,
    expires_at_utc: str | None = None,
    version: int = 1,
) -> dict[str, Any]:
    """Export standalone CFO/controller audit packet from a V24 forensic REA report."""
    _validate_forensic_report(report)
    safe_dir = _check_safe_output_dir(Path(out_dir))

    issued = issued_at_utc or _utc_now_iso()
    expires = expires_at_utc or (
        (datetime.fromisoformat(issued.replace("Z", "+00:00")) + timedelta(days=90))
        .astimezone(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    # 1. Canonical forensic_report.json
    report_bytes = _canonical_json_bytes(report)
    report_entry = _write_safe_bytes(safe_dir, "forensic_report.json", report_bytes)

    # 2. Formula-safe findings.csv
    finding_rows = _collect_finding_rows(report)
    csv_bytes, csv_summary = _render_csv(finding_rows, formula_mode=formula_mode)
    csv_entry = _write_safe_bytes(safe_dir, "findings.csv", csv_bytes)

    # 3. Applicable SARIF 2.1.0 (static-analysis semantics ONLY)
    sarif_findings, excluded_financial_count = _extract_applicable_sarif_findings(
        report,
        report_artifact_sha256=report_entry["sha256"],
    )
    artifacts: list[dict[str, Any]] = [report_entry, csv_entry]
    sarif_entry: dict[str, Any] | None = None
    if sarif_findings:
        has_jsonschema = importlib.util.find_spec("jsonschema") is not None
        sarif_doc = export_sarif_document(
            sarif_findings,
            tool_name="DISPATER-CFO-AUDIT-PACKET",
            tool_version="25.0.0",
            validate_schema=False,
        )
        validate_sarif_document(sarif_doc, verify_pinned_schema=has_jsonschema)
        schema_status = (
            "VALIDATED_OASIS_SCHEMA" if has_jsonschema else "SEMANTIC_ONLY_JSONSCHEMA_UNAVAILABLE"
        )
        sarif_bytes = _canonical_json_bytes(sarif_doc)
        sarif_entry = _write_safe_bytes(safe_dir, "audit_findings.sarif", sarif_bytes)
        artifacts.append(sarif_entry)
        sarif_summary: dict[str, Any] = {
            "status": "EXPORTED_STATIC_ANALYSIS_SUBSET",
            "path": sarif_entry["path"],
            "sha256": sarif_entry["sha256"],
            "finding_count": len(sarif_findings),
            "excluded_financial_finding_count": excluded_financial_count,
            "schema_validation_status": schema_status,
            "scope_note": (
                "Only missing-evidence, unavailable-runtime, authenticity-hold, and "
                "inferred-alias findings are mapped to SARIF 2.1.0. Financial anomalies "
                "remain strictly in forensic_report.json, findings.csv, and executive_summary.html."
            ),
        }
    else:
        sarif_summary = {
            "status": "NOT_APPLICABLE",
            "path": None,
            "sha256": None,
            "finding_count": 0,
            "excluded_financial_finding_count": excluded_financial_count,
            "schema_validation_status": "NOT_APPLICABLE",
            "scope_note": "No findings matched static-analysis SARIF semantics.",
        }

    # 4. Standalone offline HTML
    html_bytes = _render_offline_html(
        report,
        sanitized_rows=csv_summary["sanitized_rows"],
        sarif_summary=sarif_summary,
        csv_summary=csv_summary,
    )
    html_entry = _write_safe_bytes(safe_dir, "executive_summary.html", html_bytes)
    artifacts.append(html_entry)

    # 5. Canonical source_manifest.json + receipt_manifest for external Ed25519 signing
    artifacts_sorted = sorted(artifacts, key=lambda a: a["path"])
    receipt_manifest = build_canonical_receipt_manifest(
        subject_id=f"cfo-audit-packet:{report['tenant_id']}",
        version=version,
        payload_sha256=report_entry["sha256"],
        scope=DEFAULT_PACKET_SCOPE,
        issued_at_utc=issued,
        expires_at_utc=expires,
        artifacts=[{"path": a["path"], "sha256": a["sha256"]} for a in artifacts_sorted],
        metadata={
            "packet_schema": CFO_PACKET_SCHEMA,
            "tenant_id": str(report["tenant_id"]),
            "dataset_sha256": str(report["dataset_sha256"]),
            "report_sha256": str(report["report_sha256"]),
            "sarif_status": sarif_summary["status"],
            "mnemosyne_tier2_unlocked": False,
        },
    )

    manifest_core: dict[str, Any] = {
        "schema": CFO_PACKET_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "tenant_id": str(report["tenant_id"]),
        "dataset_sha256": str(report["dataset_sha256"]),
        "report_sha256": str(report["report_sha256"]),
        "reconciliation_status": str(report["reconciliation_status"]),
        "duckdb_status": str(report["duckdb_status"]),
        "report_integrity_status": str(report["report_integrity_status"]),
        "offline_html_external_urls": 0,
        "csv_safety": {
            k: v for k, v in csv_summary.items() if k != "sanitized_rows"
        },
        "sarif": sarif_summary,
        "artifacts": artifacts_sorted,
        "receipt_manifest": receipt_manifest,
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "confirmed_recovery_usd": "0.00",
        "mnemosyne_tier2_unlocked": False,
        "governance_locks": {
            **dict(GOVERNANCE_LOCKS),
            "LIVE_INFERENCE": "HOLD",
            "MNEMOSYNE_TIER2": "LOCKED",
        },
        "authenticity_status": "AUTHENTICITY_HOLD",
    }
    source_manifest = {**manifest_core, "source_manifest_sha256": canonical_digest(manifest_core)}
    manifest_bytes = _canonical_json_bytes(source_manifest)
    _write_safe_bytes(safe_dir, "source_manifest.json", manifest_bytes)
    return source_manifest


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export zero-server CFO/controller audit packet from V24 REA output.")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--report-json", type=Path, help="Path to existing V24 forensic REA report JSON.")
    src.add_argument("--records-json", type=Path, help="Path to raw records JSON to run through V24 REA engine.")
    p.add_argument("--tenant-id", help="Required when --records-json is supplied.")
    p.add_argument("--out-dir", type=Path, required=True, help="Output directory for the audit packet.")
    p.add_argument("--formula-mode", choices=("block", "neutralize"), default="block")
    p.add_argument("--version", type=int, default=1)
    p.add_argument("--issued-at-utc", default=None)
    p.add_argument("--expires-at-utc", default=None)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.report_json is not None:
        if args.report_json.is_symlink() or not args.report_json.is_file():
            raise SystemExit("ERROR: --report-json must be a regular non-symlink file")
        if args.report_json.stat().st_size > MAX_INPUT_JSON_BYTES:
            raise SystemExit(f"ERROR: --report-json exceeds {MAX_INPUT_JSON_BYTES} byte limit")
        report = json.loads(args.report_json.read_text(encoding="utf-8"))
    else:
        if not args.tenant_id:
            raise SystemExit("ERROR: --tenant-id is required with --records-json")
        if not _SAFE_TENANT_ID_RE.fullmatch(args.tenant_id):
            raise SystemExit("ERROR: --tenant-id contains invalid characters")
        if args.records_json.is_symlink() or not args.records_json.is_file():
            raise SystemExit("ERROR: --records-json must be a regular non-symlink file")
        if args.records_json.stat().st_size > MAX_INPUT_JSON_BYTES:
            raise SystemExit(f"ERROR: --records-json exceeds {MAX_INPUT_JSON_BYTES} byte limit")
        records = json.loads(args.records_json.read_text(encoding="utf-8"))
        report = run_business_forensic_rea(records, tenant_id=args.tenant_id)

    manifest = export_cfo_audit_packet(
        report,
        out_dir=args.out_dir,
        formula_mode=args.formula_mode,
        issued_at_utc=args.issued_at_utc,
        expires_at_utc=args.expires_at_utc,
        version=args.version,
    )
    print(json.dumps({
        "ok": True,
        "out_dir": str(args.out_dir),
        "source_manifest_sha256": manifest["source_manifest_sha256"],
        "receipt_manifest_sha256": manifest["receipt_manifest"]["manifest_sha256"],
        "sarif_status": manifest["sarif"]["status"],
        "financial_authority": manifest["financial_authority"],
        "mnemosyne_tier2_unlocked": manifest["mnemosyne_tier2_unlocked"],
        "production": manifest["governance_locks"]["PRODUCTION"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
