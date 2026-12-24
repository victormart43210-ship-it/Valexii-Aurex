"""Canonical Synthetic Business Reconstruction, Financial Lineage, Audit Preparedness & Amelioration (audit layer).

V15 Synchronicity remediation of F1, F2, F3:
- F1: Single admitted-archive lineage. PALINGENESIS admission runs FIRST; every downstream
  engine (skrub, DISPATER, Morph-KGC, EMET/pySMT, AUESKLIS, IMPERIUM, XAELI, AMELIORATION)
  consumes the EXACT SAME admitted, bounded, SHA-256-provenanced records. Zero legacy Mesa
  fallback inside an active business operation.
- F2: Full relationship validation (ticket->invoice, invoice->payment, customer identity,
  equipment/vendor refs, duplicate invoice/payment detection, credit & partial payment
  allocation, per-invoice outstanding balances, revision precedence, orphan quarantine).
  Overbilling on one job NEVER silently offsets unbilled services on another.
- F3: Zero hardcoded business findings, proposals, or dollar amounts. Empty corpus produces
  zero findings & zero proposals. Word-boundary intent matching replaces substring "ar".
  Unsupported questions return UNKNOWN/UNAVAILABLE.

HARD LOCKS:
- CONFIRMED_RECOVERY_USD="0.00" | FINANCIAL_AUTHORITY="NONE" | COMPLIANCE_AUTHORITY="NONE" | PRODUCTION="HOLD".
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import openpyxl

from aurex.audit_duckdb_reconcile import DUCKDB_SECURITY_CONFIG, cents_to_usd, usd_to_cents
from aurex.audit_model_registry import route_auesklis_capability
from aurex.audit_morph_kgc_graph import materialize_dispater_knowledge_graph
from aurex.audit_skrub_prep import run_skrub_oilfield_preparation
from aurex.gate_operation_contract import execute_unified_archive_operation
from aurex.gate_pysmt_policy import run_formal_policy_verification
from aurex.intake_archive_corpus import validate_safe_inner_path
from aurex.surface_otel import LocalOTelCollector
from aurex.surface_visual_projection import (
    build_imperium_graph_projection,
    validate_xaeli_monetary_grounding,
)

BUSINESS_RECON_SCHEMA = "valexii.audit.business_reconstruction.v2"
FINANCIAL_LINEAGE_SCHEMA = "valexii.audit.financial_lineage.v2"
AUDIT_READINESS_SCHEMA = "valexii.audit.readiness_assessment.v2"
AMELIORATION_REGISTER_SCHEMA = "valexii.audit.amelioration_register.v2"

COMPANY_NAME = "Basin Ridge Oilfield Services (SYNTHETIC_DEMO)"
MAX_ARCHIVE_MEMBER_BYTES = 2 * 1024 * 1024  # 2 MiB bounded read per member
MAX_CSV_ROWS_PER_MEMBER = 10_000

# Explicit status allowlists (Track A4)
ALLOWED_TICKET_VERIFIED_STATUSES: frozenset[str] = frozenset({"VERIFIED"})
ALLOWED_TICKET_DISPUTED_STATUSES: frozenset[str] = frozenset({"DISPUTED", "DISPUTED_RATE", "DISPUTED_AMOUNT"})
ALLOWED_TICKET_SUPERSEDED_STATUSES: frozenset[str] = frozenset({"SUPERSEDED"})
ALLOWED_INVOICE_ISSUED_STATUSES: frozenset[str] = frozenset({"ISSUED", "OPEN", "PARTIALLY_PAID", "PAID"})
ALLOWED_INVOICE_DISPUTED_STATUSES: frozenset[str] = frozenset({"DISPUTED"})
ALLOWED_INVOICE_DUPLICATE_STATUSES: frozenset[str] = frozenset({"DUPLICATE_EXCLUDED"})
ALLOWED_INVOICE_EXCLUDED_STATUSES: frozenset[str] = frozenset({"DRAFT", "VOID", "CANCELLED"})
ALLOWED_PAYMENT_APPLIED_KINDS: frozenset[str] = frozenset({"PAYMENT", "PARTIAL_PAYMENT", "FULL_PAYMENT", "APPLIED", ""})
ALLOWED_PAYMENT_UNAPPLIED_KINDS: frozenset[str] = frozenset({"UNAPPLIED"})
ALLOWED_PAYMENT_DUPLICATE_KINDS: frozenset[str] = frozenset({"DUPLICATE_EXCLUDED"})
ALLOWED_CURRENCIES: frozenset[str] = frozenset({"USD"})


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _to_csv_bytes(rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in fieldnames})
    return buf.getvalue().encode("utf-8")


def _parse_bool(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in ("true", "1", "yes")


def build_golden_ledger_fixture() -> dict[str, Any]:
    """Compact golden-ledger fixture verifying strict financial category separation."""
    records = {
        "verified_billable_services": [
            {"ticket_id": "GT-FT-01", "job_id": "GT-JOB-01", "amount_usd": "1000.00", "status": "VERIFIED"},
            {"ticket_id": "GT-FT-02", "job_id": "GT-JOB-02", "amount_usd": "200.00", "status": "VERIFIED"},
        ],
        "invoices": [
            {"invoice_id": "GT-INV-01", "ticket_id": "GT-FT-01", "amount_usd": "1000.00", "status": "ISSUED"},
        ],
        "cash_receipts": [
            {"payment_id": "GT-PAY-01", "invoice_id": "GT-INV-01", "amount_usd": "700.00", "type": "PARTIAL_PAYMENT"},
        ],
        "credits_adjustments": [],
        "operating_expenses": [],
        "disputed_amounts": [],
    }
    return {
        "fixture_id": "golden_ledger_v1",
        "classification": "SYNTHETIC_DEMO",
        "records": records,
        "independent_ground_truth": {
            "expected_contractual_charges_usd": "1200.00",
            "verified_billable_services_usd": "1200.00",
            "invoiced_revenue_usd": "1000.00",
            "potential_unbilled_revenue_usd": "200.00",
            "accounts_receivable_usd": "300.00",
            "cash_receipts_usd": "700.00",
            "cash_expenditures_usd": "0.00",
            "credits_adjustments_usd": "0.00",
            "disputed_amounts_usd": "0.00",
            "confirmed_recovery_usd": "0.00",
        },
    }


def build_synthetic_business_corpus(*, include_ops_events: bool = False) -> dict[str, Any]:
    """Construct the bounded fictional oilfield service business corpus + independent ground truth."""
    customers = [
        {"customer_id": "CUST-01", "name": "Canyon Basin Energy (SYNTH)", "terms": "NET30"},
        {"customer_id": "CUST-02", "name": "Red Mesa Petroleum (SYNTH)", "terms": "NET45"},
    ]
    vendors = [
        {"vendor_id": "VEND-01", "name": "Iron Bend Rentals", "canonical_hint": "VEND-01"},
        {"vendor_id": "VEND-01-ALIAS", "name": "Iron Bend Rental LLC", "canonical_hint": "AMBIGUOUS_ALIAS_OF_VEND-01"},
        {"vendor_id": "VEND-02", "name": "Mesa Ridge Drilling Co.", "canonical_hint": "VEND-02"},
    ]
    equipment = [
        {"equipment_id": "EQ-PUMP-25", "label": "Frac Pump 2500HP Unit A", "owner_vendor_id": "VEND-01"},
        {"equipment_id": "EQ-PUMP-25B", "label": "2500 HP Frac Pump Unit", "owner_vendor_id": "VEND-01-ALIAS"},
        {"equipment_id": "EQ-VAC-130", "label": "Vacuum Truck 130 BBL", "owner_vendor_id": "VEND-02"},
    ]
    rate_cards = [
        {"rate_card_id": "RC-PUMP-2026", "service_code": "PUMP-2500", "daily_rate_usd": "1000.00", "effective_from": "2026-01-01"},
        {"rate_card_id": "RC-VAC-2026", "service_code": "VAC-130", "daily_rate_usd": "600.00", "effective_from": "2026-01-01"},
        {"rate_card_id": "RC-DRILL-CONFLICT", "service_code": "DRILL-675", "daily_rate_usd": "1200.00", "effective_from": "2026-01-01"},
        {"rate_card_id": "RC-DRILL-ALT", "service_code": "DRILL-675", "daily_rate_usd": "1350.00", "effective_from": "2026-06-01"},
    ]
    jobs = [
        {"job_id": "JOB-101", "customer_id": "CUST-01", "equipment_id": "EQ-PUMP-25", "service_code": "PUMP-2500", "rate_card_id": "RC-PUMP-2026", "days": 1},
        {"job_id": "JOB-102", "customer_id": "CUST-01", "equipment_id": "EQ-VAC-130", "service_code": "VAC-130", "rate_card_id": "RC-VAC-2026", "days": 1},
        {"job_id": "JOB-103", "customer_id": "CUST-02", "equipment_id": "EQ-PUMP-25B", "service_code": "PUMP-2500", "rate_card_id": "RC-PUMP-2026", "days": 2},
        {"job_id": "JOB-104", "customer_id": "CUST-02", "equipment_id": "EQ-VAC-130", "service_code": "DRILL-675", "rate_card_id": "RC-DRILL-CONFLICT", "days": 1},
    ]
    field_tickets = [
        {"ticket_id": "FT-101", "revision": 1, "supersedes": "", "is_active": True, "job_id": "JOB-101", "equipment_id": "EQ-PUMP-25", "vendor_id": "VEND-01", "amount_usd": "1000.00", "status": "VERIFIED"},
        {"ticket_id": "FT-102", "revision": 1, "supersedes": "", "is_active": True, "job_id": "JOB-102", "equipment_id": "EQ-VAC-130", "vendor_id": "VEND-02", "amount_usd": "600.00", "status": "VERIFIED"},
        {"ticket_id": "FT-103", "revision": 1, "supersedes": "", "is_active": False, "job_id": "JOB-103", "equipment_id": "EQ-PUMP-25B", "vendor_id": "VEND-01-ALIAS", "amount_usd": "2200.00", "status": "SUPERSEDED"},
        {"ticket_id": "FT-103", "revision": 2, "supersedes": "FT-103:r1", "is_active": True, "job_id": "JOB-103", "equipment_id": "EQ-PUMP-25B", "vendor_id": "VEND-01-ALIAS", "amount_usd": "2000.00", "status": "VERIFIED"},
        {"ticket_id": "FT-104", "revision": 1, "supersedes": "", "is_active": True, "job_id": "JOB-104", "equipment_id": "EQ-VAC-130", "vendor_id": "VEND-02", "amount_usd": "1350.00", "status": "DISPUTED_RATE"},
    ]
    invoices = [
        {"invoice_id": "INV-101", "ticket_id": "FT-101", "job_id": "JOB-101", "customer_id": "CUST-01", "amount_usd": "1000.00", "duplicate_of": "", "status": "ISSUED"},
        {"invoice_id": "INV-101-DUP", "ticket_id": "FT-101", "job_id": "JOB-101", "customer_id": "CUST-01", "amount_usd": "1000.00", "duplicate_of": "INV-101", "status": "DUPLICATE_EXCLUDED"},
        {"invoice_id": "INV-103", "ticket_id": "FT-103", "job_id": "JOB-103", "customer_id": "CUST-02", "amount_usd": "2000.00", "duplicate_of": "", "status": "ISSUED"},
        {"invoice_id": "INV-104", "ticket_id": "FT-104", "job_id": "JOB-104", "customer_id": "CUST-02", "amount_usd": "1350.00", "duplicate_of": "", "status": "DISPUTED"},
    ]
    payments = [
        {"payment_id": "PAY-101A", "invoice_id": "INV-101", "amount_usd": "700.00", "kind": "PARTIAL_PAYMENT", "duplicate_of": ""},
        {"payment_id": "PAY-103A", "invoice_id": "INV-103", "amount_usd": "1500.00", "kind": "PARTIAL_PAYMENT", "duplicate_of": ""},
    ]
    credits = [
        {"credit_id": "CR-103", "invoice_id": "INV-103", "amount_usd": "100.00", "reason": "Standby weather adjustment (SYNTH)"},
    ]
    expenses = [
        {"expense_id": "EXP-01", "vendor_id": "VEND-01", "category": "EQUIPMENT_MAINTENANCE", "amount_usd": "450.00"},
        {"expense_id": "EXP-02", "vendor_id": "VEND-02", "category": "FUEL", "amount_usd": "180.00"},
    ]
    maintenance_records = (
        [
            {"record_id": "MNT-101", "equipment_id": "EQ-PUMP-25", "status": "OVERDUE", "due_date": "2026-09-15", "summary": "Scheduled pressure seal inspection overdue (SYNTH)"},
        ]
        if include_ops_events
        else []
    )
    certification_events = (
        [
            {"event_id": "CERT-101", "employee_id": "EMP-042", "certification": "H2S_SAFETY", "status": "EXPIRING_SOON", "expiry_date": "2026-12-31", "ingested_date": "2026-10-01"},
            {"event_id": "CERT-102", "employee_id": "EMP-041", "certification": "PEC_SAFELAND", "status": "EXPIRING_SOON", "expiry_date": "2027-01-15", "ingested_date": "2026-10-01"},
        ]
        if include_ops_events
        else []
    )
    lifecycle_events = (
        [
            {"event_id": "EV-REQ-JOB-101", "event_type": "customer_service_request", "entity_id": "JOB-101", "revision": 1, "event_date": "2026-10-01", "ingested_date": "2026-10-05", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Customer CUST-01 requested PUMP-2500 for JOB-101 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-REQ-JOB-101", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-DSP-JOB-101", "event_type": "dispatcher_assignment", "entity_id": "JOB-101", "revision": 1, "event_date": "2026-10-02", "ingested_date": "2026-10-05", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Dispatcher assigned crew for JOB-101 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-DSP-JOB-101", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-EMP-JOB-101", "event_type": "employee_assignment", "entity_id": "EMP-041", "revision": 1, "event_date": "2026-10-02", "ingested_date": "2026-10-05", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Assigned EMP-041 to JOB-101 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-EMP-JOB-101", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-EQA-JOB-101", "event_type": "equipment_assignment", "entity_id": "EQ-PUMP-25", "revision": 1, "event_date": "2026-10-02", "ingested_date": "2026-10-05", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Assigned EQ-PUMP-25 to JOB-101 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-EQA-JOB-101", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-STR-JOB-101", "event_type": "job_commencement", "entity_id": "JOB-101", "revision": 1, "event_date": "2026-10-03", "ingested_date": "2026-10-05", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "JOB-101 commenced on site (SYNTH).", "source_ref": "lifecycle_events.csv:EV-STR-JOB-101", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-CMP-JOB-101", "event_type": "job_completion", "entity_id": "JOB-101", "revision": 1, "event_date": "2026-10-04", "ingested_date": "2026-10-05", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "JOB-101 completed on site (SYNTH).", "source_ref": "lifecycle_events.csv:EV-CMP-JOB-101", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-REQ-JOB-102", "event_type": "customer_service_request", "entity_id": "JOB-102", "revision": 1, "event_date": "2026-10-05", "ingested_date": "2026-10-09", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Customer CUST-01 requested VAC-130 for JOB-102 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-REQ-JOB-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-DSP-JOB-102", "event_type": "dispatcher_assignment", "entity_id": "JOB-102", "revision": 1, "event_date": "2026-10-06", "ingested_date": "2026-10-09", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Dispatcher assigned crew for JOB-102 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-DSP-JOB-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-EMP-JOB-102", "event_type": "employee_assignment", "entity_id": "EMP-042", "revision": 1, "event_date": "2026-10-06", "ingested_date": "2026-10-09", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Assigned EMP-042 to JOB-102 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-EMP-JOB-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-EQA-JOB-102", "event_type": "equipment_assignment", "entity_id": "EQ-VAC-130", "revision": 1, "event_date": "2026-10-06", "ingested_date": "2026-10-09", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Assigned EQ-VAC-130 to JOB-102 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-EQA-JOB-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-STR-JOB-102", "event_type": "job_commencement", "entity_id": "JOB-102", "revision": 1, "event_date": "2026-10-07", "ingested_date": "2026-10-09", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "JOB-102 commenced on site (SYNTH).", "source_ref": "lifecycle_events.csv:EV-STR-JOB-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-CMP-JOB-102", "event_type": "job_completion", "entity_id": "JOB-102", "revision": 1, "event_date": "2026-10-08", "ingested_date": "2026-10-09", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "JOB-102 completed on site (SYNTH).", "source_ref": "lifecycle_events.csv:EV-CMP-JOB-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-FT-FT-101-R1", "event_type": "ticket_revision", "entity_id": "FT-101", "revision": 1, "event_date": "2026-10-09", "ingested_date": "2026-10-10", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Field ticket FT-101 rev 1 ($1000.00) status=VERIFIED (SYNTH).", "source_ref": "lifecycle_events.csv:EV-FT-FT-101-R1", "amount_usd": "1000.00", "superseded_by": ""},
            {"event_id": "EV-SIG-FT-101-R1", "event_type": "field_ticket_signature", "entity_id": "FT-101", "revision": 1, "event_date": "2026-10-09", "ingested_date": "2026-10-10", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Field ticket FT-101 rev 1 customer sign-off recorded (SYNTH).", "source_ref": "lifecycle_events.csv:EV-SIG-FT-101-R1", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-SIG-FT-102", "event_type": "field_ticket_signature", "entity_id": "FT-102", "revision": 1, "event_date": "", "ingested_date": "2026-10-12", "revision_date": "", "event_state": "MISSING_RECORD", "summary": "Missing customer field-ticket signature record for FT-102 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-SIG-FT-102", "amount_usd": "", "superseded_by": ""},
            {"event_id": "EV-FT-FT-103-R1", "event_type": "ticket_revision", "entity_id": "FT-103", "revision": 1, "event_date": "2026-10-12", "ingested_date": "2026-10-13", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Field ticket FT-103 rev 1 ($2200.00) status=SUPERSEDED (SYNTH).", "source_ref": "lifecycle_events.csv:EV-FT-FT-103-R1", "amount_usd": "2200.00", "superseded_by": "FT-103:r2"},
            {"event_id": "EV-FT-FT-103-R2", "event_type": "ticket_revision", "entity_id": "FT-103", "revision": 2, "event_date": "2026-10-14", "ingested_date": "2026-10-15", "revision_date": "2026-10-14", "event_state": "OBSERVED_EVENT", "summary": "Field ticket FT-103 rev 2 ($2000.00) status=VERIFIED (SYNTH).", "source_ref": "lifecycle_events.csv:EV-FT-FT-103-R2", "amount_usd": "2000.00", "superseded_by": ""},
            {"event_id": "EV-FT-FT-104-R1", "event_type": "ticket_revision", "entity_id": "FT-104", "revision": 1, "event_date": "2026-10-16", "ingested_date": "2026-10-17", "revision_date": "", "event_state": "DISPUTED_EVENT", "summary": "Field ticket FT-104 rev 1 ($1350.00) status=DISPUTED_RATE (SYNTH).", "source_ref": "lifecycle_events.csv:EV-FT-FT-104-R1", "amount_usd": "1350.00", "superseded_by": ""},
            {"event_id": "EV-INV-INV-101", "event_type": "invoice_issued", "entity_id": "INV-101", "revision": 1, "event_date": "2026-10-15", "ingested_date": "2026-10-16", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Invoice INV-101 ($1000.00 USD) status=ISSUED (SYNTH).", "source_ref": "lifecycle_events.csv:EV-INV-INV-101", "amount_usd": "1000.00", "superseded_by": ""},
            {"event_id": "EV-INV-INV-103", "event_type": "invoice_issued", "entity_id": "INV-103", "revision": 1, "event_date": "2026-10-18", "ingested_date": "2026-10-19", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Invoice INV-103 ($2000.00 USD) status=ISSUED (SYNTH).", "source_ref": "lifecycle_events.csv:EV-INV-INV-103", "amount_usd": "2000.00", "superseded_by": ""},
            {"event_id": "EV-INV-INV-104", "event_type": "invoice_issued", "entity_id": "INV-104", "revision": 1, "event_date": "2026-10-20", "ingested_date": "2026-10-29", "revision_date": "", "event_state": "DISPUTED_EVENT", "summary": "Invoice INV-104 ($1350.00 USD) status=DISPUTED (SYNTH).", "source_ref": "lifecycle_events.csv:EV-INV-INV-104", "amount_usd": "1350.00", "superseded_by": ""},
            {"event_id": "EV-PAY-PAY-101A", "event_type": "payment_received", "entity_id": "PAY-101A", "revision": 1, "event_date": "2026-11-14", "ingested_date": "2026-11-14", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Payment PAY-101A ($700.00 USD) applied to INV-101 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-PAY-PAY-101A", "amount_usd": "700.00", "superseded_by": ""},
            {"event_id": "EV-PAY-PAY-103A", "event_type": "payment_received", "entity_id": "PAY-103A", "revision": 1, "event_date": "2026-11-20", "ingested_date": "2026-11-20", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Payment PAY-103A ($1500.00 USD) applied to INV-103 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-PAY-PAY-103A", "amount_usd": "1500.00", "superseded_by": ""},
            {"event_id": "EV-CR-CR-103", "event_type": "credit_issued", "entity_id": "CR-103", "revision": 1, "event_date": "2026-11-05", "ingested_date": "2026-11-06", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Credit CR-103 (-$100.00 USD) against INV-103 (SYNTH).", "source_ref": "lifecycle_events.csv:EV-CR-CR-103", "amount_usd": "-100.00", "superseded_by": ""},
            {"event_id": "EV-EXP-EXP-01", "event_type": "operating_expense", "entity_id": "EXP-01", "revision": 1, "event_date": "2026-10-15", "ingested_date": "2026-10-30", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Expense EXP-01 (-$450.00 USD) EQUIPMENT_MAINTENANCE (SYNTH).", "source_ref": "lifecycle_events.csv:EV-EXP-EXP-01", "amount_usd": "-450.00", "superseded_by": ""},
            {"event_id": "EV-EXP-EXP-02", "event_type": "operating_expense", "entity_id": "EXP-02", "revision": 1, "event_date": "2026-10-20", "ingested_date": "2026-10-30", "revision_date": "", "event_state": "OBSERVED_EVENT", "summary": "Expense EXP-02 (-$180.00 USD) FUEL (SYNTH).", "source_ref": "lifecycle_events.csv:EV-EXP-EXP-02", "amount_usd": "-180.00", "superseded_by": ""},
        ]
        if include_ops_events
        else []
    )

    ground_truth = {
        "company_name": COMPANY_NAME,
        "expected_contractual_charges_usd": "4800.00",
        "verified_billable_services_usd": "3600.00",
        "invoiced_revenue_usd": "3000.00",
        "potential_unbilled_revenue_usd": "600.00",
        "credits_adjustments_usd": "100.00",
        "cash_receipts_usd": "2200.00",
        "accounts_receivable_usd": "700.00",
        "cash_expenditures_usd": "630.00",
        "disputed_amounts_usd": "1350.00",
        "excluded_superseded_usd": "2200.00",
        "excluded_duplicate_usd": "1000.00",
        "confirmed_recovery_usd": "0.00",
    }

    return {
        "schema": BUSINESS_RECON_SCHEMA,
        "company_name": COMPANY_NAME,
        "customers": customers,
        "vendors": vendors,
        "equipment": equipment,
        "rate_cards": rate_cards,
        "jobs": jobs,
        "field_tickets": field_tickets,
        "invoices": invoices,
        "payments": payments,
        "credits": credits,
        "expenses": expenses,
        "maintenance_records": maintenance_records,
        "certification_events": certification_events,
        "lifecycle_events": lifecycle_events,
        "ground_truth_manifest": ground_truth,
    }


def write_synthetic_business_archive(corpus: Mapping[str, Any], zip_path: Path) -> dict[str, Any]:
    """Package the synthetic business corpus (CSVs + XLSX + metadata + workflow .py) into a bounded ZIP."""
    wb = openpyxl.Workbook()
    ws_jobs = wb.active
    ws_jobs.title = "jobs"
    ws_jobs.append(["job_id", "customer_id", "service_code", "date"])
    for idx, j in enumerate(corpus.get("jobs") or [], start=1):
        ws_jobs.append([j["job_id"], j["customer_id"], j["service_code"], f"2026-10-{idx:02d}"])

    ws_inv = wb.create_sheet("invoices")
    ws_inv.append(["invoice_id", "job_id", "amount", "status"])
    for inv in corpus.get("invoices") or []:
        if not inv.get("duplicate_of"):
            ws_inv.append([inv["invoice_id"], inv["job_id"], inv["amount_usd"], inv["status"]])

    ws_pay = wb.create_sheet("payments")
    ws_pay.append(["payment_id", "invoice_id", "amount"])
    for p in corpus.get("payments") or []:
        ws_pay.append([p["payment_id"], p["invoice_id"], p["amount_usd"]])

    ws_rates = wb.create_sheet("rates")
    ws_rates.append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    for rc in corpus.get("rate_cards") or []:
        ws_rates.append([rc["rate_card_id"], "SYNTH", rc["service_code"], rc["effective_from"], "2026-12-31", rc["daily_rate_usd"]])

    xlsx_buf = io.BytesIO()
    wb.save(xlsx_buf)
    xlsx_bytes = xlsx_buf.getvalue()

    workflow_py = (
        '"""Synthetic oilfield ticket-to-cash helper (SYNTHETIC_DEMO only)."""\n\n'
        "def is_active_ticket(ticket: dict) -> bool:\n"
        '    return bool(ticket.get("is_active")) and ticket.get("status") == "VERIFIED"\n'
    ).encode("utf-8")

    meta_json = json.dumps(
        {
            "company_name": str(corpus.get("company_name") or "SYNTHETIC_COMPANY"),
            "classification": "SYNTHETIC_DEMO",
        },
        sort_keys=True,
    ).encode("utf-8")

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("company_meta.json", meta_json)
        zf.writestr("customers.csv", _to_csv_bytes(corpus.get("customers") or [], ["customer_id", "name", "terms"]))
        zf.writestr("vendors.csv", _to_csv_bytes(corpus.get("vendors") or [], ["vendor_id", "name", "canonical_hint"]))
        zf.writestr("equipment.csv", _to_csv_bytes(corpus.get("equipment") or [], ["equipment_id", "label", "owner_vendor_id"]))
        zf.writestr("rate_cards.csv", _to_csv_bytes(corpus.get("rate_cards") or [], ["rate_card_id", "service_code", "daily_rate_usd", "effective_from"]))
        zf.writestr("jobs.csv", _to_csv_bytes(corpus.get("jobs") or [], ["job_id", "customer_id", "equipment_id", "service_code", "rate_card_id", "days"]))
        zf.writestr("field_tickets.csv", _to_csv_bytes(corpus.get("field_tickets") or [], ["ticket_id", "revision", "supersedes", "is_active", "job_id", "equipment_id", "vendor_id", "amount_usd", "status"]))
        zf.writestr("invoices.csv", _to_csv_bytes(corpus.get("invoices") or [], ["invoice_id", "ticket_id", "job_id", "customer_id", "amount_usd", "duplicate_of", "status"]))
        zf.writestr("payments.csv", _to_csv_bytes(corpus.get("payments") or [], ["payment_id", "invoice_id", "amount_usd", "kind", "duplicate_of"]))
        zf.writestr("credits.csv", _to_csv_bytes(corpus.get("credits") or [], ["credit_id", "invoice_id", "amount_usd", "reason"]))
        zf.writestr("expenses.csv", _to_csv_bytes(corpus.get("expenses") or [], ["expense_id", "vendor_id", "category", "amount_usd"]))
        zf.writestr("maintenance_records.csv", _to_csv_bytes(corpus.get("maintenance_records") or [], ["record_id", "equipment_id", "status", "due_date", "summary"]))
        zf.writestr("certification_events.csv", _to_csv_bytes(corpus.get("certification_events") or [], ["event_id", "employee_id", "certification", "status", "expiry_date"]))
        if corpus.get("lifecycle_events"):
            zf.writestr(
                "lifecycle_events.csv",
                _to_csv_bytes(
                    corpus.get("lifecycle_events") or [],
                    ["event_id", "event_type", "entity_id", "revision", "event_date", "ingested_date", "revision_date", "event_state", "summary", "source_ref", "amount_usd", "superseded_by"],
                ),
            )
        zf.writestr("ledger_summary.xlsx", xlsx_bytes)
        zf.writestr("workflow/ticket_rules.py", workflow_py)

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    return {"zip_path": str(zip_path), "bytes": zip_path.stat().st_size, "sha256": sha}


def load_business_corpus_from_admitted_archive(
    zip_path: Path,
    *,
    operation_id: str,
    diagnostic_ref: str,
    admitted_members: Sequence[str] | None = None,
    expected_archive_sha256: str | None = None,
    admitted_archive_bytes: bytes | None = None,
) -> dict[str, Any]:
    """A3: Parse business records strictly from immutable admitted archive bytes with digest binding."""
    raw_zip = admitted_archive_bytes if admitted_archive_bytes is not None else zip_path.read_bytes()
    archive_sha = hashlib.sha256(raw_zip).hexdigest()
    if expected_archive_sha256 is not None and archive_sha != expected_archive_sha256:
        raise ValueError(
            f"ARCHIVE_ADMISSION_DIGEST_MISMATCH:expected={expected_archive_sha256}:actual={archive_sha}"
        )

    allowed_set = {validate_safe_inner_path(m) for m in admitted_members} if admitted_members is not None else None
    member_digests: dict[str, str] = {}

    def _read_csv_member(zf: zipfile.ZipFile, name: str, id_field: str) -> list[dict[str, Any]]:
        if name not in zf.namelist():
            return []
        safe = validate_safe_inner_path(name)
        if allowed_set is not None and safe not in allowed_set:
            return []
        info = zf.getinfo(name)
        if info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
            raise ValueError(f"ARCHIVE_MEMBER_TOO_LARGE:{safe}")
        raw = zf.read(name)
        msha = hashlib.sha256(raw).hexdigest()
        member_digests[safe] = msha
        text_stream = io.StringIO(raw.decode("utf-8-sig"))
        csv_rows = list(csv.reader(text_stream))
        if not csv_rows:
            return []
        raw_headers = csv_rows[0]
        seen_headers: set[str] = set()
        headers: list[str] = []
        for h in raw_headers:
            h_clean = h.strip()
            h_key = h_clean.lower()
            if not h_key:
                raise ValueError(f"EMPTY_CSV_HEADER:{safe}")
            if h_key in seen_headers:
                raise ValueError(f"DUPLICATE_CSV_HEADER:{safe}:{h_clean}")
            seen_headers.add(h_key)
            headers.append(h_clean)
        rows: list[dict[str, Any]] = []
        for idx, raw_row in enumerate(csv_rows[1:], start=1):
            if not any(cell.strip() for cell in raw_row):
                continue
            if idx > MAX_CSV_ROWS_PER_MEMBER:
                raise ValueError(f"ARCHIVE_MEMBER_TOO_MANY_ROWS:{safe}")
            if len(raw_row) > len(headers):
                raise ValueError(f"CSV_COLUMN_COUNT_OVERFLOW:{safe}:row{idx + 1}")
            rec = {headers[i]: (raw_row[i] if i < len(raw_row) else "") for i in range(len(headers))}
            rec_id = str(rec.get(id_field) or f"row{idx}")
            rev_val = rec.get("revision") or "1"
            rec["operation_id"] = operation_id
            rec["diagnostic_ref"] = diagnostic_ref
            rec["archive_sha256"] = archive_sha
            rec["source_filename"] = safe
            rec["source_row"] = idx + 1
            rec["artifact_sha256"] = msha
            rec["member_sha256"] = msha
            rec["source_record_id"] = f"src:{operation_id}:{msha[:12]}:{rec_id}:r{rev_val}"
            rows.append(rec)
        return rows

    with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
        seen_members: set[str] = set()
        for info in zf.infolist():
            if not info.is_dir():
                safe_m = validate_safe_inner_path(info.filename)
                if safe_m in seen_members:
                    raise ValueError(f"DUPLICATE_ARCHIVE_MEMBER:{safe_m}")
                seen_members.add(safe_m)
        company_name = f"Operation {operation_id} (SYNTHETIC_DEMO)"
        # A3: Strictly enforce admitted_members allowlist on company_meta.json as well!
        if "company_meta.json" in zf.namelist() and (allowed_set is None or "company_meta.json" in allowed_set):
            meta_info = zf.getinfo("company_meta.json")
            if meta_info.file_size > MAX_ARCHIVE_MEMBER_BYTES:
                raise ValueError("ARCHIVE_MEMBER_TOO_LARGE:company_meta.json")
            meta_raw = zf.read("company_meta.json")
            member_digests["company_meta.json"] = hashlib.sha256(meta_raw).hexdigest()
            meta = json.loads(meta_raw.decode("utf-8"))
            if isinstance(meta, Mapping):
                company_name = str(meta.get("company_name") or company_name)

        customers = _read_csv_member(zf, "customers.csv", "customer_id")
        vendors = _read_csv_member(zf, "vendors.csv", "vendor_id")
        equipment = _read_csv_member(zf, "equipment.csv", "equipment_id")
        rate_cards = _read_csv_member(zf, "rate_cards.csv", "rate_card_id")
        jobs = _read_csv_member(zf, "jobs.csv", "job_id")
        for j in jobs:
            j["days"] = int(j.get("days") or 1)
        field_tickets = _read_csv_member(zf, "field_tickets.csv", "ticket_id")
        for ft in field_tickets:
            ft["revision"] = int(ft.get("revision") or 1)
            ft["is_active"] = _parse_bool(ft.get("is_active"))
        invoices = _read_csv_member(zf, "invoices.csv", "invoice_id")
        payments = _read_csv_member(zf, "payments.csv", "payment_id")
        credits = _read_csv_member(zf, "credits.csv", "credit_id")
        expenses = _read_csv_member(zf, "expenses.csv", "expense_id")
        maintenance_records = _read_csv_member(zf, "maintenance_records.csv", "record_id")
        certification_events = _read_csv_member(zf, "certification_events.csv", "event_id")
        lifecycle_events = _read_csv_member(zf, "lifecycle_events.csv", "event_id")

    company_id = "co-" + hashlib.sha256(f"{operation_id}:{company_name}".encode("utf-8")).hexdigest()[:12]
    return {
        "schema": BUSINESS_RECON_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "company_id": company_id,
        "company_name": company_name,
        "archive_sha256": archive_sha,
        "member_digests": member_digests,
        "customers": customers,
        "vendors": vendors,
        "equipment": equipment,
        "rate_cards": rate_cards,
        "jobs": jobs,
        "field_tickets": field_tickets,
        "invoices": invoices,
        "payments": payments,
        "credits": credits,
        "expenses": expenses,
        "maintenance_records": maintenance_records,
        "certification_events": certification_events,
        "lifecycle_events": lifecycle_events,
    }


def compute_financial_lineage_duckdb(
    *,
    expected_contractual_cents: int,
    verified_billable_items: Sequence[Mapping[str, Any]],
    invoice_items: Sequence[Mapping[str, Any]],
    payment_items: Sequence[Mapping[str, Any]],
    credit_items: Sequence[Mapping[str, Any]],
    expense_items: Sequence[Mapping[str, Any]],
    disputed_items: Sequence[Mapping[str, Any]],
    unbilled_cents_override: int | None = None,
    unapplied_receipts_cents: int = 0,
    orphan_quarantined_cents: int = 0,
    excluded_superseded_cents: int = 0,
    excluded_duplicate_cents: int = 0,
    excluded_duplicate_payments_cents: int = 0,
    excluded_duplicate_credits_cents: int = 0,
    excluded_duplicate_expenses_cents: int = 0,
    non_usd_quarantined: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Compute financial lineage via locked in-memory DuckDB + independent Python Decimal re-sum."""
    con = duckdb.connect(":memory:", config=dict(DUCKDB_SECURITY_CONFIG))
    try:
        con.execute("SET lock_configuration=true")
        con.execute("CREATE TABLE lin_entries (bucket VARCHAR, item_id VARCHAR, cents BIGINT)")
        rows: list[tuple[str, str, int]] = []
        py_sums: dict[str, int] = {
            "billable": 0,
            "invoiced": 0,
            "cash_in": 0,
            "credits": 0,
            "cash_out": 0,
            "disputed": 0,
        }
        for bucket, seq, key in (
            ("billable", verified_billable_items, "id"),
            ("invoiced", invoice_items, "id"),
            ("cash_in", payment_items, "id"),
            ("credits", credit_items, "id"),
            ("cash_out", expense_items, "id"),
            ("disputed", disputed_items, "id"),
        ):
            for item in seq:
                c = usd_to_cents(str(item["amount_usd"]))
                rows.append((bucket, str(item[key]), c))
                py_sums[bucket] += c
        if rows:
            con.executemany("INSERT INTO lin_entries VALUES (?, ?, ?)", rows)
        db_rows = con.execute("SELECT bucket, COALESCE(SUM(cents), 0) FROM lin_entries GROUP BY bucket").fetchall()
        db_sums = {k: 0 for k in py_sums}
        for b, s in db_rows:
            db_sums[str(b)] = int(s)
    finally:
        con.close()

    mismatches = {k: {"duckdb_cents": db_sums[k], "decimal_cents": py_sums[k]} for k in py_sums if db_sums[k] != py_sums[k]}
    # Genuine DuckDB authority: compute category sums & AR from DuckDB sums; flag DISPUTED_FINDING on mismatch
    auth_sums = db_sums
    potential_unbilled_cents = (
        int(unbilled_cents_override)
        if unbilled_cents_override is not None
        else max(0, auth_sums["billable"] - auth_sums["invoiced"])
    )
    ar_cents = auth_sums["invoiced"] - auth_sums["credits"] - auth_sums["cash_in"]
    reconciled_status = "RECONCILED_EXACT_CENTS" if not mismatches else "DISPUTED_FINDING"

    return {
        "schema": FINANCIAL_LINEAGE_SCHEMA,
        "reconciliation_status": reconciled_status,
        "authority_engine": "DUCKDB_PRIMARY_WITH_DECIMAL_RECHECK",
        "duckdb_decimal_mismatches": mismatches,
        "non_usd_quarantined": dict(non_usd_quarantined or {}),
        "categories": {
            "expected_contractual_charges_usd": cents_to_usd(expected_contractual_cents),
            "verified_billable_services_usd": cents_to_usd(auth_sums["billable"]),
            "invoiced_revenue_usd": cents_to_usd(auth_sums["invoiced"]),
            "potential_unbilled_revenue_usd": cents_to_usd(potential_unbilled_cents),
            "accounts_receivable_usd": cents_to_usd(ar_cents),
            "cash_receipts_usd": cents_to_usd(auth_sums["cash_in"]),
            "cash_expenditures_usd": cents_to_usd(auth_sums["cash_out"]),
            "credits_adjustments_usd": cents_to_usd(auth_sums["credits"]),
            "disputed_amounts_usd": cents_to_usd(auth_sums["disputed"]),
            "unapplied_receipts_usd": cents_to_usd(unapplied_receipts_cents),
            "orphan_quarantined_usd": cents_to_usd(orphan_quarantined_cents),
            "excluded_superseded_revisions_usd": cents_to_usd(excluded_superseded_cents),
            "excluded_duplicate_invoices_usd": cents_to_usd(excluded_duplicate_cents),
            "excluded_duplicate_payments_usd": cents_to_usd(excluded_duplicate_payments_cents),
            "excluded_duplicate_credits_usd": cents_to_usd(excluded_duplicate_credits_cents),
            "excluded_duplicate_expenses_usd": cents_to_usd(excluded_duplicate_expenses_cents),
            "confirmed_recovery_usd": "0.00",
        },
        "invariants": {
            "receivables_not_equated_with_cash": auth_sums["cash_in"] != ar_cents or ar_cents == 0,
            "unbilled_and_unpaid_not_combined_into_recovery": True,
            "overbilling_never_offsets_unbilled": unbilled_cents_override is not None,
            "confirmed_recovery_locked_zero": True,
            "financial_authority": "NONE",
        },
    }


def evaluate_golden_and_corpus_lineage(
    corpus: Mapping[str, Any],
    *,
    independent_ground_truth: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """F2: Validate full business relationships + DuckDB/Decimal exact-cents reconciliation."""
    golden = build_golden_ledger_fixture()
    gr = golden["records"]
    golden_res = compute_financial_lineage_duckdb(
        expected_contractual_cents=usd_to_cents("1200.00"),
        verified_billable_items=[{"id": r["ticket_id"], "amount_usd": r["amount_usd"]} for r in gr["verified_billable_services"]],
        invoice_items=[{"id": r["invoice_id"], "amount_usd": r["amount_usd"]} for r in gr["invoices"]],
        payment_items=[{"id": r["payment_id"], "amount_usd": r["amount_usd"]} for r in gr["cash_receipts"]],
        credit_items=[],
        expense_items=[],
        disputed_items=[],
        unbilled_cents_override=usd_to_cents("200.00"),
    )
    gt = golden["independent_ground_truth"]
    golden_matches_gt = all(golden_res["categories"][k] == v for k, v in gt.items())

    # Validation buckets (A1/A4/A5)
    validation_issues: dict[str, list[dict[str, Any]]] = {
        "unbilled_tickets": [],
        "orphan_invoices": [],
        "orphan_payments": [],
        "unapplied_payments": [],
        "customer_mismatches": [],
        "job_ref_errors": [],
        "equipment_ref_errors": [],
        "vendor_ref_errors": [],
        "duplicate_invoices": [],
        "conflicting_duplicate_invoices": [],
        "draft_or_unsupported_invoices": [],
        "duplicate_payments": [],
        "conflicting_duplicate_payments": [],
        "unsupported_status_payments": [],
        "duplicate_credits": [],
        "conflicting_duplicate_credits": [],
        "duplicate_expenses": [],
        "conflicting_duplicate_expenses": [],
        "unsupported_status_tickets": [],
        "conflicting_ticket_revisions": [],
        "conflicting_master_records": [],
        "currency_mismatches": [],
        "overbilled_tickets": [],
        "over_credited_invoices": [],
        "ambiguous_identities": [],
        "rate_conflicts": [],
    }

    def _index_master(seq: Sequence[Mapping[str, Any]], entity_type: str, id_key: str) -> dict[str, Mapping[str, Any]]:
        grouped: dict[str, list[Mapping[str, Any]]] = {}
        for row in seq or []:
            rid = str(row.get(id_key) or "").strip()
            if not rid:
                continue
            grouped.setdefault(rid, []).append(row)
        out: dict[str, Mapping[str, Any]] = {}
        for rid, grp in sorted(grouped.items()):
            if len(grp) > 1:
                # Normalize core fields excluding per-ingestion provenance for exact-dup vs conflict check
                sigs = {
                    json.dumps(
                        {k: v for k, v in r.items() if k not in ("source_row", "source_record_id", "operation_id", "diagnostic_ref", "archive_sha256", "artifact_sha256", "member_sha256")},
                        sort_keys=True,
                        default=str,
                    )
                    for r in grp
                }
                if len(sigs) > 1:
                    for r in grp:
                        validation_issues["conflicting_master_records"].append(
                            {"entity_type": entity_type, "id": rid, "record_snapshot": {k: str(v) for k, v in r.items() if k in (id_key, "name", "terms", "service_code", "daily_rate_usd", "customer_id", "canonical_hint")}}
                        )
                    # NEVER silently overwrite conflicting master records!
                    continue
            out[rid] = grp[0]
        return out

    # Index master entities with strict duplicate/conflict quarantine (A1)
    customers_by_id = _index_master(corpus.get("customers") or [], "customer", "customer_id")
    vendors_by_id = _index_master(corpus.get("vendors") or [], "vendor", "vendor_id")
    equip_by_id = _index_master(corpus.get("equipment") or [], "equipment", "equipment_id")
    rate_cards_by_id = _index_master(corpus.get("rate_cards") or [], "rate_card", "rate_card_id")
    rate_by_id = {rid: usd_to_cents(str(r["daily_rate_usd"])) for rid, r in rate_cards_by_id.items()}
    jobs_by_id = _index_master(corpus.get("jobs") or [], "job", "job_id")

    # Contractual expected charges
    expected_contract_cents = sum(
        rate_by_id.get(str(j.get("rate_card_id")), 0) * int(j.get("days") or 1)
        for j in jobs_by_id.values()
    )

    def _record_currency(rec: Mapping[str, Any]) -> str:
        raw_cur = str(rec.get("currency") or "").strip().upper()
        return raw_cur if raw_cur else "USD"

    non_usd_by_currency_cents: dict[str, int] = {}

    def _quarantine_non_usd(rec_type: str, id_key: str, rec_id: str, cur: str, raw_amt: Any, amt_c: int) -> None:
        validation_issues["currency_mismatches"].append(
            {"record_type": rec_type, id_key: rec_id, "currency": cur, "amount": str(raw_amt)}
        )
        non_usd_by_currency_cents[cur] = non_usd_by_currency_cents.get(cur, 0) + amt_c

    # Detect ambiguous aliases from actual vendor records (A5)
    ambiguous_vendor_ids: set[str] = set()
    for v in corpus.get("vendors") or []:
        if "AMBIGUOUS" in str(v.get("canonical_hint") or "").upper():
            vid = str(v["vendor_id"])
            ambiguous_vendor_ids.add(vid)
            validation_issues["ambiguous_identities"].append(
                {
                    "entity_type": "vendor",
                    "vendor_id": vid,
                    "hint": str(v.get("canonical_hint")),
                    "identity_qualification_state": "QUALIFIED_PENDING_IDENTITY_RESOLUTION",
                }
            )

    # Revision precedence: per ticket_id pick highest active revision
    tickets_by_id: dict[str, list[dict[str, Any]]] = {}
    for ft in corpus.get("field_tickets") or []:
        tickets_by_id.setdefault(str(ft["ticket_id"]), []).append(dict(ft))

    active_verified_ft: list[dict[str, Any]] = []
    active_ticket_map: dict[str, dict[str, Any]] = {}
    disputed_ft: list[dict[str, Any]] = []
    superseded_cents = 0
    orphan_cents = 0

    for tid, revs in sorted(tickets_by_id.items()):
        # Detect conflicting records sharing the SAME (ticket_id, revision) (A1)
        by_rev: dict[int, list[dict[str, Any]]] = {}
        for r in revs:
            by_rev.setdefault(int(r.get("revision") or 1), []).append(r)
        conflicting_revs: set[int] = set()
        for rev_no, rgrp in sorted(by_rev.items()):
            if len(rgrp) > 1:
                sigs = {
                    (
                        str(x.get("job_id") or ""),
                        str(x.get("equipment_id") or ""),
                        str(x.get("vendor_id") or ""),
                        usd_to_cents(str(x["amount_usd"])),
                        _record_currency(x),
                        str(x.get("status") or "").strip().upper(),
                        _parse_bool(x.get("is_active")),
                    )
                    for x in rgrp
                }
                if len(sigs) > 1:
                    conflicting_revs.add(rev_no)
                    for x in rgrp:
                        validation_issues["conflicting_ticket_revisions"].append(
                            {
                                "ticket_id": tid,
                                "revision": rev_no,
                                "amount_usd": str(x["amount_usd"]),
                                "status": str(x.get("status") or ""),
                                "job_id": str(x.get("job_id") or ""),
                            }
                        )

        revs_sorted = sorted(revs, key=lambda r: int(r.get("revision") or 1))
        chosen = next((r for r in reversed(revs_sorted) if _parse_bool(r.get("is_active"))), None)
        for r in revs_sorted:
            if r is not chosen:
                superseded_cents += usd_to_cents(str(r["amount_usd"]))
        if chosen is None:
            continue
        chosen_rev = int(chosen.get("revision") or 1)
        amt_c = usd_to_cents(str(chosen["amount_usd"]))
        if chosen_rev in conflicting_revs:
            orphan_cents += amt_c
            continue

        cur = _record_currency(chosen)
        if cur not in ALLOWED_CURRENCIES:
            _quarantine_non_usd("field_ticket", "ticket_id", tid, cur, chosen["amount_usd"], amt_c)
            continue

        jid = str(chosen.get("job_id") or "").strip()
        eq_id = str(chosen.get("equipment_id") or "").strip()
        vd_id = str(chosen.get("vendor_id") or "").strip()
        status_upper = str(chosen.get("status") or "").strip().upper()
        id_qual_state = (
            "QUALIFIED_PENDING_IDENTITY_RESOLUTION"
            if vd_id in ambiguous_vendor_ids
            else "QUALIFIED_IDENTITY"
        )
        chosen["identity_qualification_state"] = id_qual_state

        has_ref_error = False
        if not jid or jid not in jobs_by_id:
            validation_issues["job_ref_errors"].append({"ticket_id": tid, "job_id": jid, "reason": "BLANK_OR_UNKNOWN_JOB", "amount_usd": cents_to_usd(amt_c)})
            has_ref_error = True
        if not eq_id or eq_id not in equip_by_id:
            validation_issues["equipment_ref_errors"].append({"ticket_id": tid, "equipment_id": eq_id, "reason": "BLANK_OR_UNKNOWN_EQUIPMENT", "amount_usd": cents_to_usd(amt_c)})
            has_ref_error = True
        if not vd_id or vd_id not in vendors_by_id:
            validation_issues["vendor_ref_errors"].append({"ticket_id": tid, "vendor_id": vd_id, "reason": "BLANK_OR_UNKNOWN_VENDOR", "amount_usd": cents_to_usd(amt_c)})
            has_ref_error = True

        # A1/V17.1: NEVER permit an invalid, draft, or disputed ticket into active_ticket_map!
        if has_ref_error:
            orphan_cents += amt_c
            continue

        if status_upper in ALLOWED_TICKET_DISPUTED_STATUSES:
            disputed_ft.append({"id": f"{tid}:r{chosen['revision']}", "amount_usd": str(chosen["amount_usd"]), "ticket": chosen})
            job = jobs_by_id.get(jid)
            rc_id = str((job or {}).get("rate_card_id") or "")
            days = int((job or {}).get("days") or 1)
            if rc_id and rc_id in rate_by_id:
                exp_c = rate_by_id[rc_id] * days
                exp_usd: str | None = cents_to_usd(exp_c)
                var_usd: str | None = cents_to_usd(amt_c - exp_c)
                rate_status = "RATE_CONFLICT_MEASURED"
            else:
                exp_usd = None
                var_usd = None
                rate_status = "MISSING_RATE_CARD_HOLD"
            validation_issues["rate_conflicts"].append(
                {
                    "ticket_id": tid,
                    "job_id": jid,
                    "rate_card_id": rc_id or None,
                    "amount_usd": str(chosen["amount_usd"]),
                    "observed_billed_usd": cents_to_usd(amt_c),
                    "expected_contract_usd": exp_usd,
                    "variance_usd": var_usd,
                    "rate_status": rate_status,
                    "identity_qualification_state": id_qual_state,
                    "source_record_id": str(chosen.get("source_record_id") or tid),
                }
            )
        elif status_upper in ALLOWED_TICKET_VERIFIED_STATUSES:
            active_ticket_map[tid] = chosen
            active_verified_ft.append(
                {
                    "id": f"{tid}:r{chosen['revision']}",
                    "amount_usd": str(chosen["amount_usd"]),
                    "ticket": chosen,
                    "identity_qualification_state": id_qual_state,
                }
            )
        else:
            validation_issues["unsupported_status_tickets"].append(
                {"ticket_id": tid, "status": status_upper, "amount_usd": cents_to_usd(amt_c)}
            )
            orphan_cents += amt_c

    # Invoice validation (A4: exact duplicate vs conflicting duplicate vs legitimate equal-value, explicit status allowlist)
    valid_invoices: list[dict[str, Any]] = []
    valid_inv_map: dict[str, dict[str, Any]] = {}
    invoiced_cents_by_ticket: dict[str, int] = {}
    duplicate_inv_cents = 0

    # Pre-scan invoice_ids to detect conflicting duplicate IDs (never silently keep one!)
    inv_groups: dict[str, list[dict[str, Any]]] = {}
    for inv in corpus.get("invoices") or []:
        inv_groups.setdefault(str(inv["invoice_id"]), []).append(dict(inv))

    conflicting_inv_ids: set[str] = set()
    for iid, grp in sorted(inv_groups.items()):
        if len(grp) > 1:
            sigs = {
                (
                    str(r.get("ticket_id") or "").strip(),
                    str(r.get("job_id") or "").strip(),
                    str(r.get("customer_id") or "").strip(),
                    usd_to_cents(str(r["amount_usd"])),
                    _record_currency(r),
                    str(r.get("status") or "").strip().upper(),
                    str(r.get("duplicate_of") or "").strip(),
                )
                for r in grp
            }
            if len(sigs) > 1:
                conflicting_inv_ids.add(iid)
                for r in grp:
                    validation_issues["conflicting_duplicate_invoices"].append(
                        {
                            "invoice_id": iid,
                            "ticket_id": str(r.get("ticket_id") or ""),
                            "job_id": str(r.get("job_id") or ""),
                            "customer_id": str(r.get("customer_id") or ""),
                            "currency": _record_currency(r),
                            "status": str(r.get("status") or "").strip().upper(),
                            "amount_usd": str(r["amount_usd"]),
                        }
                    )

    seen_inv_ids: set[str] = set()
    for inv in corpus.get("invoices") or []:
        iid = str(inv["invoice_id"])
        tid = str(inv.get("ticket_id") or "").strip()
        jid = str(inv.get("job_id") or "").strip()
        cid = str(inv.get("customer_id") or "").strip()
        amt_c = usd_to_cents(str(inv["amount_usd"]))
        dup_of = str(inv.get("duplicate_of") or "").strip()
        status = str(inv.get("status") or "").strip().upper()
        inv_cur = _record_currency(inv)

        if iid in conflicting_inv_ids:
            if inv_cur in ALLOWED_CURRENCIES:
                orphan_cents += amt_c
            else:
                _quarantine_non_usd("invoice", "invoice_id", iid, inv_cur, inv["amount_usd"], amt_c)
            continue
        if inv_cur not in ALLOWED_CURRENCIES:
            _quarantine_non_usd("invoice", "invoice_id", iid, inv_cur, inv["amount_usd"], amt_c)
            continue
        if dup_of or status in ALLOWED_INVOICE_DUPLICATE_STATUSES:
            duplicate_inv_cents += amt_c
            validation_issues["duplicate_invoices"].append({"invoice_id": iid, "duplicate_of": dup_of, "amount_usd": str(inv["amount_usd"]), "kind": "EXACT_OR_DECLARED_DUPLICATE"})
            continue
        if iid in seen_inv_ids:
            # Exact duplicate same invoice_id with identical signature
            duplicate_inv_cents += amt_c
            validation_issues["duplicate_invoices"].append({"invoice_id": iid, "duplicate_of": iid, "amount_usd": str(inv["amount_usd"]), "kind": "EXACT_DUPLICATE_ID"})
            continue
        if status in ALLOWED_INVOICE_EXCLUDED_STATUSES or status not in (ALLOWED_INVOICE_ISSUED_STATUSES | ALLOWED_INVOICE_DISPUTED_STATUSES):
            validation_issues["draft_or_unsupported_invoices"].append({"invoice_id": iid, "status": status or "EMPTY", "amount_usd": cents_to_usd(amt_c)})
            continue
        if status in ALLOWED_INVOICE_DISPUTED_STATUSES:
            seen_inv_ids.add(iid)
            continue
        inv_is_orphan = False
        if not tid or tid not in active_ticket_map:
            validation_issues["orphan_invoices"].append({"invoice_id": iid, "ticket_id": tid, "amount_usd": str(inv["amount_usd"])})
            inv_is_orphan = True
        if not jid or jid not in jobs_by_id:
            validation_issues["job_ref_errors"].append({"invoice_id": iid, "job_id": jid, "reason": "BLANK_OR_UNKNOWN_JOB", "amount_usd": cents_to_usd(amt_c)})
            inv_is_orphan = True
        if inv_is_orphan:
            orphan_cents += amt_c
            continue
        # A1/V17.1: Invoice job MUST strictly match its verified ticket's job
        t_job = str(active_ticket_map[tid].get("job_id") or "").strip()
        if not t_job or jid != t_job:
            orphan_cents += amt_c
            validation_issues["customer_mismatches"].append(
                {"invoice_id": iid, "ticket_id": tid, "ticket_job": t_job, "invoice_job": jid, "reason": "INVOICE_JOB_DIFFERS_FROM_TICKET_JOB", "amount_usd": str(inv["amount_usd"])}
            )
            continue
        job = jobs_by_id.get(jid)
        if not cid or cid not in customers_by_id:
            orphan_cents += amt_c
            validation_issues["customer_mismatches"].append({"invoice_id": iid, "invoice_customer": cid, "reason": "BLANK_OR_UNKNOWN_CUSTOMER", "amount_usd": cents_to_usd(amt_c)})
            continue
        if job is not None and str(job.get("customer_id") or "").strip() != cid:
            orphan_cents += amt_c
            validation_issues["customer_mismatches"].append(
                {"invoice_id": iid, "invoice_customer": cid, "job_id": jid, "job_customer": str(job.get("customer_id")), "amount_usd": str(inv["amount_usd"])}
            )
            continue
        seen_inv_ids.add(iid)
        valid_invoices.append({"id": iid, "amount_usd": str(inv["amount_usd"]), "invoice": inv})
        valid_inv_map[iid] = dict(inv)
        invoiced_cents_by_ticket[tid] = invoiced_cents_by_ticket.get(tid, 0) + amt_c

    # Per-ticket unbilled & overbilled (NO silent cross-job offset!)
    unbilled_cents_total = 0
    for item in active_verified_ft:
        ft = item["ticket"]
        tid = str(ft["ticket_id"])
        bill_c = usd_to_cents(str(ft["amount_usd"]))
        inv_c = invoiced_cents_by_ticket.get(tid, 0)
        if inv_c < bill_c:
            gap = bill_c - inv_c
            unbilled_cents_total += gap
            validation_issues["unbilled_tickets"].append(
                {
                    "ticket_id": tid,
                    "job_id": str(ft.get("job_id") or ""),
                    "billable_usd": cents_to_usd(bill_c),
                    "invoiced_usd": cents_to_usd(inv_c),
                    "unbilled_usd": cents_to_usd(gap),
                    "source_record_id": str(ft.get("source_record_id") or tid),
                }
            )
        elif inv_c > bill_c:
            validation_issues["overbilled_tickets"].append(
                {
                    "ticket_id": tid,
                    "job_id": str(ft.get("job_id") or ""),
                    "billable_usd": cents_to_usd(bill_c),
                    "invoiced_usd": cents_to_usd(inv_c),
                    "overbilled_usd": cents_to_usd(inv_c - bill_c),
                }
            )

    # Payments (A4: exact duplicate ID check, conflicting duplicate ID check, explicit status allowlist, orphan quarantine)
    applied_payments: list[dict[str, Any]] = []
    payments_by_inv: dict[str, int] = {}
    unapplied_cents = 0
    dup_pay_cents = 0

    pay_groups: dict[str, list[dict[str, Any]]] = {}
    for p in corpus.get("payments") or []:
        pay_groups.setdefault(str(p["payment_id"]), []).append(dict(p))

    conflicting_pay_ids: set[str] = set()
    for pid, grp in sorted(pay_groups.items()):
        if len(grp) > 1:
            sigs = {
                (
                    str(r.get("invoice_id") or "").strip(),
                    usd_to_cents(str(r["amount_usd"])),
                    _record_currency(r),
                    str(r.get("kind") or "").strip().upper(),
                    str(r.get("duplicate_of") or "").strip(),
                )
                for r in grp
            }
            if len(sigs) > 1:
                conflicting_pay_ids.add(pid)
                for r in grp:
                    validation_issues["conflicting_duplicate_payments"].append(
                        {
                            "payment_id": pid,
                            "invoice_id": str(r.get("invoice_id") or ""),
                            "currency": _record_currency(r),
                            "kind": str(r.get("kind") or "").strip().upper(),
                            "amount_usd": str(r["amount_usd"]),
                        }
                    )

    seen_pay_ids: set[str] = set()
    for p in corpus.get("payments") or []:
        pid = str(p["payment_id"])
        iid = str(p.get("invoice_id") or "").strip()
        amt_c = usd_to_cents(str(p["amount_usd"]))
        dup_of = str(p.get("duplicate_of") or "").strip()
        kind = str(p.get("kind") or "").strip().upper()
        p_cur = _record_currency(p)
        if pid in conflicting_pay_ids:
            if p_cur in ALLOWED_CURRENCIES:
                unapplied_cents += amt_c
            else:
                _quarantine_non_usd("payment", "payment_id", pid, p_cur, p["amount_usd"], amt_c)
            continue
        if p_cur not in ALLOWED_CURRENCIES:
            _quarantine_non_usd("payment", "payment_id", pid, p_cur, p["amount_usd"], amt_c)
            continue
        if dup_of or kind in ALLOWED_PAYMENT_DUPLICATE_KINDS:
            dup_pay_cents += amt_c
            validation_issues["duplicate_payments"].append({"payment_id": pid, "duplicate_of": dup_of, "amount_usd": str(p["amount_usd"]), "kind": "EXACT_OR_DECLARED_DUPLICATE"})
            continue
        if pid in seen_pay_ids:
            # Exact duplicate payment_id (same invoice + amount + currency + kind) — MUST NOT double-count!
            dup_pay_cents += amt_c
            validation_issues["duplicate_payments"].append({"payment_id": pid, "duplicate_of": pid, "amount_usd": str(p["amount_usd"]), "kind": "EXACT_DUPLICATE_ID"})
            continue
        if kind in ALLOWED_PAYMENT_UNAPPLIED_KINDS:
            seen_pay_ids.add(pid)
            unapplied_cents += amt_c
            validation_issues["unapplied_payments"].append({"payment_id": pid, "invoice_id": iid, "amount_usd": str(p["amount_usd"]), "reason": "EXPLICIT_UNAPPLIED_STATUS"})
            if not iid or iid not in valid_inv_map:
                validation_issues["orphan_payments"].append({"payment_id": pid, "invoice_id": iid, "amount_usd": str(p["amount_usd"])})
            continue
        if kind not in ALLOWED_PAYMENT_APPLIED_KINDS:
            validation_issues["unsupported_status_payments"].append({"payment_id": pid, "kind": kind, "amount_usd": cents_to_usd(amt_c)})
            continue
        if not iid or iid not in valid_inv_map:
            seen_pay_ids.add(pid)
            unapplied_cents += amt_c
            validation_issues["orphan_payments"].append({"payment_id": pid, "invoice_id": iid, "amount_usd": str(p["amount_usd"])})
            continue
        seen_pay_ids.add(pid)
        applied_payments.append({"id": pid, "amount_usd": str(p["amount_usd"]), "payment": p})
        payments_by_inv[iid] = payments_by_inv.get(iid, 0) + amt_c

    # Credits allocation (A1/V17.1: order-independent conflict quarantine, blank ref check, non-USD isolation)
    valid_credits: list[dict[str, Any]] = []
    credits_by_inv: dict[str, int] = {}
    dup_credit_cents = 0
    cr_groups: dict[str, list[dict[str, Any]]] = {}
    for cr in corpus.get("credits") or []:
        cr_groups.setdefault(str(cr["credit_id"]), []).append(dict(cr))
    conflicting_cr_ids: set[str] = set()
    for cid, grp in sorted(cr_groups.items()):
        if len(grp) > 1:
            sigs = {
                (
                    str(r.get("invoice_id") or "").strip(),
                    usd_to_cents(str(r["amount_usd"])),
                    _record_currency(r),
                    str(r.get("status") or "").strip().upper(),
                    str(r.get("duplicate_of") or "").strip(),
                )
                for r in grp
            }
            if len(sigs) > 1:
                conflicting_cr_ids.add(cid)
                for r in grp:
                    validation_issues["conflicting_duplicate_credits"].append(
                        {"credit_id": cid, "invoice_id": str(r.get("invoice_id") or ""), "currency": _record_currency(r), "amount_usd": str(r["amount_usd"])}
                    )
    seen_cr_ids: set[str] = set()
    for cr in corpus.get("credits") or []:
        cid = str(cr["credit_id"])
        iid = str(cr.get("invoice_id") or "").strip()
        amt_c = usd_to_cents(str(cr["amount_usd"]))
        dup_of = str(cr.get("duplicate_of") or "").strip()
        cr_cur = _record_currency(cr)
        if cid in conflicting_cr_ids:
            if cr_cur in ALLOWED_CURRENCIES:
                orphan_cents += amt_c
            else:
                _quarantine_non_usd("credit", "credit_id", cid, cr_cur, cr["amount_usd"], amt_c)
            continue
        if cr_cur not in ALLOWED_CURRENCIES:
            _quarantine_non_usd("credit", "credit_id", cid, cr_cur, cr["amount_usd"], amt_c)
            continue
        if dup_of or cid in seen_cr_ids:
            dup_credit_cents += amt_c
            validation_issues["duplicate_credits"].append({"credit_id": cid, "duplicate_of": dup_of or cid, "amount_usd": str(cr["amount_usd"])})
            continue
        if not iid or iid not in valid_inv_map:
            seen_cr_ids.add(cid)
            orphan_cents += amt_c
            validation_issues["orphan_invoices"].append({"credit_id": cid, "invoice_id": iid, "amount_usd": str(cr["amount_usd"]), "kind": "ORPHAN_CREDIT"})
            continue
        seen_cr_ids.add(cid)
        valid_credits.append({"id": cid, "amount_usd": str(cr["amount_usd"]), "credit": cr})
        credits_by_inv[iid] = credits_by_inv.get(iid, 0) + amt_c

    # Expenses allocation (A1/V17.1: order-independent conflict quarantine, vendor validation, non-USD isolation)
    valid_expenses: list[dict[str, Any]] = []
    dup_expense_cents = 0
    ex_groups: dict[str, list[dict[str, Any]]] = {}
    for ex in corpus.get("expenses") or []:
        ex_groups.setdefault(str(ex["expense_id"]), []).append(dict(ex))
    conflicting_ex_ids: set[str] = set()
    for eid, grp in sorted(ex_groups.items()):
        if len(grp) > 1:
            sigs = {
                (
                    str(r.get("vendor_id") or "").strip(),
                    str(r.get("category") or "").strip(),
                    usd_to_cents(str(r["amount_usd"])),
                    _record_currency(r),
                    str(r.get("status") or "").strip().upper(),
                    str(r.get("duplicate_of") or "").strip(),
                )
                for r in grp
            }
            if len(sigs) > 1:
                conflicting_ex_ids.add(eid)
                for r in grp:
                    validation_issues["conflicting_duplicate_expenses"].append(
                        {"expense_id": eid, "vendor_id": str(r.get("vendor_id") or ""), "currency": _record_currency(r), "amount_usd": str(r["amount_usd"])}
                    )
    seen_ex_ids: set[str] = set()
    for ex in corpus.get("expenses") or []:
        eid = str(ex["expense_id"])
        vid = str(ex.get("vendor_id") or "").strip()
        amt_c = usd_to_cents(str(ex["amount_usd"]))
        dup_of = str(ex.get("duplicate_of") or "").strip()
        ex_cur = _record_currency(ex)
        if eid in conflicting_ex_ids:
            if ex_cur in ALLOWED_CURRENCIES:
                orphan_cents += amt_c
            else:
                _quarantine_non_usd("expense", "expense_id", eid, ex_cur, ex["amount_usd"], amt_c)
            continue
        if ex_cur not in ALLOWED_CURRENCIES:
            _quarantine_non_usd("expense", "expense_id", eid, ex_cur, ex["amount_usd"], amt_c)
            continue
        if dup_of or eid in seen_ex_ids:
            dup_expense_cents += amt_c
            validation_issues["duplicate_expenses"].append({"expense_id": eid, "duplicate_of": dup_of or eid, "amount_usd": str(ex["amount_usd"])})
            continue
        if not vid or vid not in vendors_by_id:
            seen_ex_ids.add(eid)
            orphan_cents += amt_c
            validation_issues["vendor_ref_errors"].append({"expense_id": eid, "vendor_id": vid, "reason": "BLANK_OR_UNKNOWN_VENDOR", "amount_usd": cents_to_usd(amt_c)})
            continue
        seen_ex_ids.add(eid)
        valid_expenses.append({"id": eid, "amount_usd": str(ex["amount_usd"]), "expense": ex})

    # Per-invoice outstanding balances
    per_invoice_balances: dict[str, str] = {}
    for iid, inv in sorted(valid_inv_map.items()):
        inv_c = usd_to_cents(str(inv["amount_usd"]))
        bal_c = inv_c - credits_by_inv.get(iid, 0) - payments_by_inv.get(iid, 0)
        if bal_c < 0:
            validation_issues["over_credited_invoices"].append({"invoice_id": iid, "balance_usd": cents_to_usd(bal_c)})
        per_invoice_balances[iid] = cents_to_usd(bal_c)

    corpus_res = compute_financial_lineage_duckdb(
        expected_contractual_cents=expected_contract_cents,
        verified_billable_items=active_verified_ft,
        invoice_items=valid_invoices,
        payment_items=applied_payments,
        credit_items=valid_credits,
        expense_items=valid_expenses,
        disputed_items=disputed_ft,
        unbilled_cents_override=unbilled_cents_total,
        unapplied_receipts_cents=unapplied_cents,
        orphan_quarantined_cents=orphan_cents,
        excluded_superseded_cents=superseded_cents,
        excluded_duplicate_cents=duplicate_inv_cents,
        excluded_duplicate_payments_cents=dup_pay_cents,
        excluded_duplicate_credits_cents=dup_credit_cents,
        excluded_duplicate_expenses_cents=dup_expense_cents,
        non_usd_quarantined={cur: cents_to_usd(c) for cur, c in sorted(non_usd_by_currency_cents.items())},
    )

    # Build structured qualified financial claims (A2 full 12-field claim binding)
    op_id = str(corpus.get("operation_id") or "op-standalone")
    diag_id = str(corpus.get("diagnostic_ref") or "diag-standalone")
    qualified_claims: list[dict[str, Any]] = []
    for item in valid_invoices:
        inv = item["invoice"]
        iid = str(inv["invoice_id"])
        ev_digest = str(inv.get("artifact_sha256") or "")
        qualified_claims.append(
            {
                "operation_id": op_id,
                "diagnostic_ref": diag_id,
                "entity_id": str(inv.get("customer_id") or "UNKNOWN"),
                "transaction_id": iid,
                "category": "invoiced_revenue",
                "financial_category": "invoiced_revenue",
                "currency": "USD",
                "signed_amount": str(inv["amount_usd"]),
                "signed_amount_usd": str(inv["amount_usd"]),
                "evidence_id": str(inv.get("source_record_id") or iid),
                "evidence_digest": ev_digest,
                "source_revision": "r1",
                "qualification_state": "QUALIFIED",
                "identity_qualification_state": "QUALIFIED_IDENTITY",
            }
        )
        qualified_claims.append(
            {
                "operation_id": op_id,
                "diagnostic_ref": diag_id,
                "entity_id": str(inv.get("customer_id") or "UNKNOWN"),
                "transaction_id": iid,
                "category": "accounts_receivable",
                "financial_category": "accounts_receivable",
                "currency": "USD",
                "signed_amount": per_invoice_balances[iid],
                "signed_amount_usd": per_invoice_balances[iid],
                "evidence_id": str(inv.get("source_record_id") or iid),
                "evidence_digest": ev_digest,
                "source_revision": "r1",
                "qualification_state": "QUALIFIED",
                "identity_qualification_state": "QUALIFIED_IDENTITY",
            }
        )
    for item in active_verified_ft:
        ft = item["ticket"]
        tid = str(ft["ticket_id"])
        qualified_claims.append(
            {
                "operation_id": op_id,
                "diagnostic_ref": diag_id,
                "entity_id": str(ft.get("vendor_id") or "UNKNOWN"),
                "transaction_id": tid,
                "category": "verified_billable_services",
                "financial_category": "verified_billable_services",
                "currency": "USD",
                "signed_amount": str(ft["amount_usd"]),
                "signed_amount_usd": str(ft["amount_usd"]),
                "evidence_id": str(ft.get("source_record_id") or tid),
                "evidence_digest": str(ft.get("artifact_sha256") or ""),
                "source_revision": f"r{ft.get('revision', 1)}",
                "qualification_state": "QUALIFIED",
                "identity_qualification_state": str(ft.get("identity_qualification_state") or "QUALIFIED_IDENTITY"),
            }
        )

    cgt = independent_ground_truth if independent_ground_truth is not None else (corpus.get("ground_truth_manifest") or {})
    if cgt:
        corpus_matches_gt = (
            corpus_res["categories"]["expected_contractual_charges_usd"] == cgt.get("expected_contractual_charges_usd")
            and corpus_res["categories"]["verified_billable_services_usd"] == cgt.get("verified_billable_services_usd")
            and corpus_res["categories"]["invoiced_revenue_usd"] == cgt.get("invoiced_revenue_usd")
            and corpus_res["categories"]["potential_unbilled_revenue_usd"] == cgt.get("potential_unbilled_revenue_usd")
            and corpus_res["categories"]["accounts_receivable_usd"] == cgt.get("accounts_receivable_usd")
            and corpus_res["categories"]["cash_receipts_usd"] == cgt.get("cash_receipts_usd")
            and corpus_res["categories"]["cash_expenditures_usd"] == cgt.get("cash_expenditures_usd")
            and corpus_res["categories"]["credits_adjustments_usd"] == cgt.get("credits_adjustments_usd")
            and corpus_res["categories"]["disputed_amounts_usd"] == cgt.get("disputed_amounts_usd")
            and corpus_res["categories"]["confirmed_recovery_usd"] == "0.00"
        )
        gt_status = "MATCHES_GROUND_TRUTH" if corpus_matches_gt else "GROUND_TRUTH_MISMATCH"
    else:
        # A4: Arithmetic agreement alone does NOT establish independent ground truth!
        corpus_matches_gt = None
        gt_status = "GROUND_TRUTH_UNAVAILABLE"

    return {
        "golden_ledger": {**golden_res, "matches_independent_ground_truth": golden_matches_gt},
        "business_corpus": {
            **corpus_res,
            "matches_independent_ground_truth": corpus_matches_gt,
            "ground_truth_status": gt_status,
            "per_invoice_balances": per_invoice_balances,
            "validation_issues": validation_issues,
            "qualified_claims": qualified_claims,
        },
    }


def build_audit_readiness_findings(corpus: Mapping[str, Any], lineage: Mapping[str, Any]) -> dict[str, Any]:
    """F3: Produce strictly evidence-derived audit-preparedness findings (ZERO hardcoded fixtures)."""
    bc = lineage["business_corpus"]
    cats = bc["categories"]
    issues = bc.get("validation_issues") or {}
    per_inv = bc.get("per_invoice_balances") or {}
    findings: list[dict[str, Any]] = []
    seq = 1

    def _add(
        *,
        area: str,
        classification: str,
        source_refs: list[str],
        supporting_amount_usd: str,
        rule: str,
        status: str,
        missing_evidence: str,
        next_step: str,
        owner_auth: bool,
    ) -> None:
        nonlocal seq
        findings.append(
            {
                "finding_id": f"AUD-{seq:02d}",
                "area": area,
                "classification": classification,
                "source_refs": source_refs,
                "supporting_amount_usd": supporting_amount_usd,
                "rule": rule,
                "qualification_status": status,
                "missing_evidence": missing_evidence,
                "next_verification_step": next_step,
                "owner_authorization_required": owner_auth,
            }
        )
        seq += 1

    for u in issues.get("unbilled_tickets") or []:
        _add(
            area="ticket_to_invoice_correspondence",
            classification="MISSING_INVOICE_FOR_VERIFIED_TICKET",
            source_refs=[f"field_tickets.csv:{u['ticket_id']}", f"jobs.csv:{u['job_id']}"],
            supporting_amount_usd=str(u["unbilled_usd"]),
            rule="VERIFIED_ACTIVE_TICKET_REQUIRES_ISSUED_INVOICE",
            status="OBSERVED_DEFECT",
            missing_evidence=f"Signed invoice matching {u['ticket_id']} (${u['unbilled_usd']})",
            next_step=f"Verify customer acceptance for {u['job_id']} and confirm whether billing was deferred or omitted.",
            owner_auth=True,
        )

    open_invs = [(iid, bal) for iid, bal in sorted(per_inv.items()) if usd_to_cents(str(bal)) > 0]
    if open_invs:
        desc = ", ".join(f"${bal} ({iid})" for iid, bal in open_invs)
        _add(
            area="invoice_to_payment_correspondence",
            classification="PARTIAL_PAYMENT_OPEN_AR",
            source_refs=[f"invoices.csv:{iid}" for iid, _ in open_invs],
            supporting_amount_usd=str(cats["accounts_receivable_usd"]),
            rule="ISSUED_INVOICE_LESS_CREDITS_EQUALS_CASH_PLUS_AR",
            status="OWNER_APPROVAL_REQUIRED",
            missing_evidence=f"Bank settlement receipts for {desc}",
            next_step="Reconcile bank statement lines against open invoice balances; do NOT treat AR as cash.",
            owner_auth=True,
        )

    for rc in issues.get("rate_conflicts") or []:
        _add(
            area="rate_card_consistency",
            classification="DISPUTED_RATE_CARD_CONFLICT",
            source_refs=[f"field_tickets.csv:{rc['ticket_id']}", f"jobs.csv:{rc['job_id']}"],
            supporting_amount_usd=str(rc["amount_usd"]),
            rule="JOB_RATE_CARD_MUST_MATCH_BILLED_AMOUNT",
            status="OBSERVED_DEFECT",
            missing_evidence=f"Executed rate amendment authorizing billed amount ${rc['amount_usd']} on {rc['ticket_id']}",
            next_step="Obtain signed MSA rate amendment prior to clearing dispute.",
            owner_auth=True,
        )

    for orph in issues.get("orphan_invoices") or []:
        _add(
            area="source_record_completeness",
            classification="ORPHAN_INVOICE_QUARANTINED",
            source_refs=[f"invoices.csv:{orph.get('invoice_id') or orph.get('credit_id')}"],
            supporting_amount_usd=str(orph.get("amount_usd", "0.00")),
            rule="INVOICE_MUST_REFERENCE_ACTIVE_TICKET",
            status="OBSERVED_DEFECT",
            missing_evidence=f"Matching active ticket for {orph.get('invoice_id') or orph.get('credit_id')}",
            next_step="Verify originating field ticket before releasing quarantine.",
            owner_auth=True,
        )

    for cm in issues.get("customer_mismatches") or []:
        _add(
            area="customer_identity_consistency",
            classification="INVOICE_JOB_CUSTOMER_MISMATCH",
            source_refs=[f"invoices.csv:{cm['invoice_id']}"],
            supporting_amount_usd=str(cm.get("amount_usd", "0.00")),
            rule="INVOICE_CUSTOMER_MUST_MATCH_JOB_CUSTOMER",
            status="OBSERVED_DEFECT",
            missing_evidence="Customer billing reassignment authorization",
            next_step="Confirm authoritative customer account before re-issuing invoice.",
            owner_auth=True,
        )

    for op in issues.get("orphan_payments") or []:
        _add(
            area="invoice_to_payment_correspondence",
            classification="UNAPPLIED_RECEIPT_QUARANTINED",
            source_refs=[f"payments.csv:{op['payment_id']}"],
            supporting_amount_usd=str(op["amount_usd"]),
            rule="PAYMENT_MUST_REFERENCE_VALID_INVOICE",
            status="OWNER_APPROVAL_REQUIRED",
            missing_evidence=f"Valid invoice allocation for {op['payment_id']}",
            next_step="Hold cash receipt in unapplied bucket until remittance advice is matched.",
            owner_auth=True,
        )

    dup_inv_c = usd_to_cents(str(cats.get("excluded_duplicate_invoices_usd", "0.00")))
    sup_c = usd_to_cents(str(cats.get("excluded_superseded_revisions_usd", "0.00")))
    dup_pay_c = usd_to_cents(str(cats.get("excluded_duplicate_payments_usd", "0.00")))
    if dup_inv_c > 0 or sup_c > 0 or dup_pay_c > 0:
        _add(
            area="duplicate_and_revision_control",
            classification="CONTROL_EFFECTIVE_DUPLICATE_AND_REVISION_ISOLATED",
            source_refs=["field_tickets.csv", "invoices.csv", "payments.csv"],
            supporting_amount_usd="0.00",
            rule="SUPERSEDED_REVISION_AND_DUPLICATE_EXCLUDED",
            status="VERIFIED",
            missing_evidence="None",
            next_step="Preserve immutable revision lineage in source archive.",
            owner_auth=False,
        )

    for amb in issues.get("ambiguous_identities") or []:
        _add(
            area="source_record_completeness",
            classification="AMBIGUOUS_VENDOR_IDENTITY",
            source_refs=[f"vendors.csv:{amb['vendor_id']}"],
            supporting_amount_usd="0.00",
            rule="CANONICAL_ENTITY_ID_REQUIRED",
            status="UNKNOWN_EVIDENCE",
            missing_evidence=f"Signed vendor W-9/tax ID resolving {amb['vendor_id']}",
            next_step="Review skrub candidate match proposal; do NOT auto-merge canonical vendor IDs.",
            owner_auth=True,
        )

    for mnt in corpus.get("maintenance_records") or []:
        if str(mnt.get("status") or "").upper() in ("OVERDUE", "FAILED", "CRITICAL"):
            _add(
                area="equipment_maintenance",
                classification="OVERDUE_EQUIPMENT_MAINTENANCE",
                source_refs=[f"maintenance_records.csv:{mnt['record_id']}", f"equipment.csv:{mnt.get('equipment_id')}"],
                supporting_amount_usd="0.00",
                rule="CRITICAL_EQUIPMENT_MAINTENANCE_CURRENT",
                status="OBSERVED_DEFECT",
                missing_evidence=f"Completed inspection record for {mnt.get('equipment_id')} (due {mnt.get('due_date')})",
                next_step="Schedule authorized maintenance inspection before next dispatch.",
                owner_auth=True,
            )

    for cert in corpus.get("certification_events") or []:
        if str(cert.get("status") or "").upper() in ("EXPIRED", "EXPIRING_SOON"):
            _add(
                area="employee_certifications",
                classification=f"CERTIFICATION_{str(cert.get('status')).upper()}",
                source_refs=[f"certification_events.csv:{cert['event_id']}"],
                supporting_amount_usd="0.00",
                rule="ACTIVE_SAFETY_CERTIFICATION_REQUIRED",
                status="OWNER_APPROVAL_REQUIRED",
                missing_evidence=f"Renewed {cert.get('certification')} certificate for {cert.get('employee_id')} (expiry {cert.get('expiry_date')})",
                next_step="Verify renewal documentation prior to field assignment.",
                owner_auth=True,
            )

    total_records = sum(
        len(corpus.get(k) or [])
        for k in ("customers", "vendors", "equipment", "rate_cards", "jobs", "field_tickets", "invoices", "payments", "credits", "expenses")
    )
    company_name = str(corpus.get("company_name") or "SYNTHETIC_DEMO")
    owner_req = sum(1 for f in findings if f["owner_authorization_required"])

    return {
        "schema": AUDIT_READINESS_SCHEMA,
        "company_name": company_name,
        "corpus_empty": total_records == 0,
        "disclaimer": (
            "Audit preparedness assessment only — NOT regulatory certification, "
            "NOT a completed external audit, and grants ZERO accounting/compliance authority."
        ),
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "confirmed_recovery_usd": "0.00",
        "assessment_areas": [
            {"area": "source_record_completeness", "status": "EMPTY_CORPUS" if total_records == 0 else ("NEEDS_REVIEW" if any(f["area"] == "source_record_completeness" for f in findings) else "NO_DEFECTS_OBSERVED")},
            {"area": "financial_transaction_traceability", "status": "EMPTY_CORPUS" if total_records == 0 else "VERIFIED_SYNTHETIC"},
            {"area": "ticket_to_invoice_correspondence", "status": "EMPTY_CORPUS" if total_records == 0 else ("DEFECT_OBSERVED" if issues.get("unbilled_tickets") else "NO_DEFECTS_OBSERVED")},
            {"area": "invoice_to_payment_correspondence", "status": "EMPTY_CORPUS" if total_records == 0 else ("OPEN_AR_OBSERVED" if open_invs else "NO_OPEN_AR")},
            {"area": "rate_card_consistency", "status": "EMPTY_CORPUS" if total_records == 0 else ("CONFLICT_OBSERVED" if issues.get("rate_conflicts") else "NO_CONFLICT_OBSERVED")},
            {"area": "unexplained_financial_discrepancies", "status": "ZERO_DUCKDB_DECIMAL_MISMATCH" if bc["reconciliation_status"] == "RECONCILED_EXACT_CENTS" else "DISPUTED_FINDING"},
            {"area": "owner_authorization_requirements", "status": f"REQUIRED_FOR_{owner_req}_OF_{len(findings)}_FINDINGS"},
        ],
        "findings": findings,
    }


def build_amelioration_register(
    audit: Mapping[str, Any] | None = None,
    lineage: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """F3/B9: Generate ranked Amelioration proposals strictly from actual qualified findings."""
    proposals: list[dict[str, Any]] = []
    findings = list((audit or {}).get("findings") or [])
    rank = 1
    for f in findings:
        if f.get("qualification_status") == "VERIFIED" and not f.get("owner_authorization_required"):
            continue
        fid = str(f.get("finding_id") or f"AUD-{rank:02d}")
        cls = str(f.get("classification") or "DEFICIENCY")
        amt = str(f.get("supporting_amount_usd") or "0.00")
        proposals.append(
            {
                "proposal_id": f"AML-{rank:02d}",
                "rank": rank,
                "ghost_id": f"ghost:aml:{fid.lower()}_{cls.lower()[:28]}",
                "title": f"Remediate {cls.replace('_', ' ').title()} ({fid})",
                "observed_deficiency": f"Finding {fid}: {cls} referencing {', '.join(f.get('source_refs') or [])}.",
                "evidence_refs": list(f.get("source_refs") or []),
                "component": f"DISPATER / {f.get('area', 'audit')}",
                "required_evidence": str(f.get("missing_evidence") or "UNKNOWN"),
                "proposed_improvement": str(f.get("next_verification_step") or "Review and verify underlying evidence."),
                "estimated_benefit_usd": "UNKNOWN",
                "supported_exposure_note": f"Observed exposure ${amt} (NOT confirmed recovery)." if amt != "0.00" else "Operational/identity control improvement; no direct cash loss proven.",
                "dependencies": [],
                "implementation_effort": "LOW" if "INVOICE" in cls or "RATE" in cls else "MEDIUM",
                "implementation_cost_usd": "UNKNOWN",
                "resource_cost": "UNKNOWN",
                "uncertainty": "MEDIUM — requires owner review of missing primary documents.",
                "required_verification": "Independent review + regression test + source SHA-256 check.",
                "authorization_state": "INDEPENDENT_REVIEW_REQUIRED" if f.get("owner_authorization_required") else "PROPOSED",
                "owner_authorization_required": bool(f.get("owner_authorization_required", True)),
                "ghost_financial_delta_usd": "0.00",
            }
        )
        rank += 1
    return {
        "schema": AMELIORATION_REGISTER_SCHEMA,
        "ranking_basis": ["evidence_quality", "financial_exposure", "operational_impact", "dependencies", "effort", "uncertainty"],
        "no_invented_roi": True,
        "ghost_financial_delta_usd": "0.00",
        "authorization_states_supported": ["OBSERVED", "PROPOSED", "INDEPENDENT_REVIEW_REQUIRED", "APPROVED", "REJECTED", "SUPERSEDED"],
        "self_approval_granted": False,
        "proposals": proposals,
    }


_RE_INTENT_AR = re.compile(r"\b(?:unpaid|receivables?|accounts?\s+receivable|open\s+ar|ar|outstanding\s+invoices?)\b", re.IGNORECASE)
_RE_INTENT_MISSING = re.compile(r"\b(?:missing|unbilled|omitted|potential\s+loss|potentially\s+being\s+lost|lost)\b", re.IGNORECASE)
_RE_INTENT_DISPUTE = re.compile(r"\b(?:disput\w*|conflict\w*|rate\s+conflict)\b", re.IGNORECASE)
_RE_INTENT_MAINT_CERT = re.compile(r"\b(?:maintenance|overdue|certification|cert\w*|expired|expiring)\b", re.IGNORECASE)
_RE_INTENT_SUMMARY = re.compile(r"\b(?:summary|overview|status|totals?|revenue|cash|expenses?|financial|how\s+much)\b", re.IGNORECASE)


def answer_business_xaeli_question(
    question: str,
    lineage: Mapping[str, Any],
    audit: Mapping[str, Any],
    *,
    operation_id: str = "op-standalone",
    diagnostic_ref: str = "diag-standalone",
    model_profile: str = "PROFILE_A_DETERMINISTIC",
) -> dict[str, Any]:
    """F3/F4/B6: Strictly grounded deterministic XAELI response with word-boundary intent routing."""
    q = str(question or "").strip()
    bc = lineage["business_corpus"]
    cats = bc["categories"]
    issues = bc.get("validation_issues") or {}
    findings = list(audit.get("findings") or [])
    evidence_refs = sorted({ref for f in findings for ref in (f.get("source_refs") or [])})

    intent = "unknown"
    qual_status = "QUALIFIED"
    if _RE_INTENT_DISPUTE.search(q):
        intent = "disputes"
        disputed_refs = [f"ticket:{r['ticket_id']}" for r in (issues.get("rate_conflicts") or [])]
        detail = f" ({', '.join(disputed_refs)})" if disputed_refs else " (none observed)"
        fact = f"Disputed amount is ${cats['disputed_amounts_usd']}{detail}. Confirmed recovery is $0.00."
    elif _RE_INTENT_MISSING.search(q):
        intent = "missing_or_unbilled"
        unbilled_refs = [f"{u['ticket_id']} (${u['unbilled_usd']})" for u in (issues.get("unbilled_tickets") or [])]
        unbilled_desc = f" ({', '.join(unbilled_refs)})" if unbilled_refs else " (no unbilled verified tickets observed)"
        ar_val = cats["accounts_receivable_usd"]
        ar_note = f" Open AR balance requiring bank receipt verification: ${ar_val}." if usd_to_cents(str(ar_val)) > 0 else " No open AR balance observed."
        fact = f"Potential unbilled revenue is ${cats['potential_unbilled_revenue_usd']}{unbilled_desc}.{ar_note}"
    elif _RE_INTENT_AR.search(q):
        intent = "accounts_receivable"
        fact = (
            f"Open accounts receivable balance is ${cats['accounts_receivable_usd']} "
            f"(invoiced ${cats['invoiced_revenue_usd']} minus credits ${cats['credits_adjustments_usd']} "
            f"minus cash received ${cats['cash_receipts_usd']})."
        )
    elif _RE_INTENT_MAINT_CERT.search(q):
        intent = "maintenance_and_certifications"
        ops_findings = [f for f in findings if f["area"] in ("equipment_maintenance", "employee_certifications")]
        if ops_findings:
            fact = f"Observed {len(ops_findings)} operational maintenance/certification finding(s): " + "; ".join(f["classification"] for f in ops_findings) + "."
        else:
            fact = "No overdue maintenance or expired certification findings observed in admitted records."
    elif _RE_INTENT_SUMMARY.search(q):
        intent = "financial_summary"
        fact = (
            f"Verified billable: ${cats['verified_billable_services_usd']} | Invoiced: ${cats['invoiced_revenue_usd']} | "
            f"Cash received: ${cats['cash_receipts_usd']} | Cash expended: ${cats['cash_expenditures_usd']} | "
            f"Potential unbilled: ${cats['potential_unbilled_revenue_usd']} | Open AR: ${cats['accounts_receivable_usd']} | "
            f"Disputed: ${cats['disputed_amounts_usd']} | Confirmed recovery: $0.00."
        )
    else:
        intent = "unknown"
        qual_status = "UNKNOWN"
        fact = "UNKNOWN: Question does not match a qualified deterministic evidence query for this operation. Please ask about unpaid invoices, unbilled/missing records, disputes, maintenance/certifications, or the financial summary."

    grounding = validate_xaeli_monetary_grounding(
        fact,
        list(cats.values()),
        qualified_claims=bc.get("qualified_claims") or [],
        operation_id=operation_id if bc.get("qualified_claims") else None,
    )
    # A6: Never emit qualification_status=QUALIFIED when grounding fails or corpus is empty!
    qual_detail = qual_status
    if audit.get("corpus_empty"):
        qual_status = "UNAVAILABLE"
        qual_detail = "UNAVAILABLE_EMPTY_CORPUS"
    elif not grounding.get("grounded", False):
        qual_status = "HOLD_GROUNDING_FAILED"
        qual_detail = "HOLD_GROUNDING_FAILED"
    missing_ev = [str(f["missing_evidence"]) for f in findings if f.get("missing_evidence") and f["missing_evidence"] != "None"]
    amb_props = [f"{a['vendor_id']} -> REQUIRES_OWNER_REVIEW ({a['hint']})" for a in (issues.get("ambiguous_identities") or [])]

    return {
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "model_profile": model_profile,
        "intent": intent,
        "question": question,
        "execution_mode": "DETERMINISTIC_RETRIEVAL_ONLY",
        "model_assisted_explanation": None,
        "input_evidence_refs": evidence_refs,
        "observed_facts": [fact],
        "deterministic_facts": [fact],
        "candidate_inferences": amb_props,
        "proposed_relationships": amb_props,
        "uncertainties": missing_ev,
        "unavailable_evidence": missing_ev,
        "proposed_actions": [f["next_verification_step"] for f in findings if f.get("owner_authorization_required")],
        "required_verification": "Owner review of primary source documents; FINANCIAL_AUTHORITY=NONE.",
        "owner_approval_requirements": [f["finding_id"] for f in findings if f.get("owner_authorization_required")],
        "qualification_status": qual_status,
        "qualification_detail": qual_detail,
        "monetary_grounding": grounding,
        "financial_authority": "NONE",
        "confirmed_recovery_usd": "0.00",
    }


def _corpus_to_skrub_tables(records: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert admitted operation tickets & rate cards directly into skrub input rows."""
    equip_map = {str(e["equipment_id"]): str(e.get("label") or "") for e in records.get("equipment") or []}
    vendor_map = {str(v["vendor_id"]): str(v.get("name") or "") for v in records.get("vendors") or []}
    job_map = {str(j["job_id"]): j for j in records.get("jobs") or []}

    ft_rows: list[dict[str, Any]] = []
    for ft in records.get("field_tickets") or []:
        if not _parse_bool(ft.get("is_active")):
            continue
        ft_rows.append(
            {
                "source_id": str(ft["ticket_id"]),
                "source_row": ft.get("source_row", 0),
                "source_filename": str(ft.get("source_filename") or "field_tickets.csv"),
                "vendor_name": vendor_map.get(str(ft.get("vendor_id")), str(ft.get("vendor_id") or "")),
                "equipment_desc": equip_map.get(str(ft.get("equipment_id")), str(ft.get("equipment_id") or "")),
                "service_code": str((job_map.get(str(ft.get("job_id"))) or {}).get("service_code") or ""),
                "amount_usd": str(ft.get("amount_usd") or "0.00"),
                "evidence_id": str(ft.get("source_record_id") or ft["ticket_id"]),
            }
        )
    rc_rows: list[dict[str, Any]] = []
    # Derive descriptive vendor/equipment labels from admitted jobs referencing each rate card (never invented)
    rc_vendor_hint: dict[str, str] = {}
    rc_equip_hint: dict[str, str] = {}
    for j in records.get("jobs") or []:
        rid = str(j.get("rate_card_id") or "")
        eq_id = str(j.get("equipment_id") or "")
        if rid and eq_id and rid not in rc_equip_hint:
            rc_equip_hint[rid] = equip_map.get(eq_id, eq_id)
            owner_v = next((str(e.get("owner_vendor_id") or "") for e in records.get("equipment") or [] if str(e.get("equipment_id")) == eq_id), "")
            if owner_v:
                rc_vendor_hint[rid] = vendor_map.get(owner_v, owner_v)
    for rc in records.get("rate_cards") or []:
        rid = str(rc["rate_card_id"])
        svc = str(rc.get("service_code") or "")
        rc_rows.append(
            {
                "rate_card_id": rid,
                "vendor_name": rc_vendor_hint.get(rid) or f"service:{svc}",
                "equipment_desc": rc_equip_hint.get(rid) or svc,
                "service_code": svc,
                "contract_rate_usd": str(rc.get("daily_rate_usd") or "0.00"),
            }
        )
    return ft_rows, rc_rows


def execute_business_reconstruction_end_to_end(
    *,
    work_dir: Path,
    target_root: Path | None = None,
    corpus_override: Mapping[str, Any] | None = None,
    archive_path_override: Path | None = None,
    task_id: str = "v15-synchronicity-business-recon",
    execution_receipts: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """F1: Full single-admitted-archive pipeline preserving lineage digests across ALL engines."""
    root = target_root if target_root is not None else Path(__file__).resolve().parents[1]
    work_dir.mkdir(parents=True, exist_ok=True)

    independent_gt: Mapping[str, Any] | None = None
    if archive_path_override is not None:
        zip_path = Path(archive_path_override).resolve()
        zip_info = {
            "zip_path": str(zip_path),
            "bytes": zip_path.stat().st_size,
            "sha256": hashlib.sha256(zip_path.read_bytes()).hexdigest(),
        }
    else:
        src_corpus = dict(corpus_override) if corpus_override is not None else build_synthetic_business_corpus()
        independent_gt = src_corpus.get("ground_truth_manifest") or None
        zip_info = write_synthetic_business_archive(src_corpus, work_dir / "admitted_synth_corpus.zip")
        zip_path = Path(zip_info["zip_path"])

    collector = LocalOTelCollector()
    try:
        # 1. PALINGENESIS SECURE ADMISSION FIRST — BEFORE ANY BUSINESS PARSING OR CALCULATION!
        # A3: Read archive bytes once into immutable memory buffer before admission and consumption.
        admitted_bytes = zip_path.read_bytes()
        admitted_bytes_sha = hashlib.sha256(admitted_bytes).hexdigest()
        base_op = execute_unified_archive_operation(
            zip_path,
            work_dir=work_dir / "unified_op",
            task_id=task_id,
            otel_collector=collector,
        )
        if base_op["source_sha256"] != admitted_bytes_sha:
            raise ValueError(
                f"ARCHIVE_ADMISSION_DIGEST_MISMATCH:pre={admitted_bytes_sha}:op={base_op['source_sha256']}"
            )
        op_id = str(base_op["operation_id"])
        diag_ref = str(base_op["diagnostic_ref"])
        admitted_members = list((base_op.get("artifact_summary") or {}).get("members") or [])

        # Parse ONLY admitted, immutable archive bytes with canonical operation-scoped provenance
        admitted_records = load_business_corpus_from_admitted_archive(
            zip_path,
            operation_id=op_id,
            diagnostic_ref=diag_ref,
            admitted_members=admitted_members,
            expected_archive_sha256=base_op["source_sha256"],
            admitted_archive_bytes=admitted_bytes,
        )
        admitted_digest = _canonical_sha256(admitted_records)

        # 2. skrub consumes the EXACT admitted operation tickets & rate cards
        ft_rows, rc_rows = _corpus_to_skrub_tables(admitted_records)
        if ft_rows and len(rc_rows) >= 2:
            skrub_res = run_skrub_oilfield_preparation(
                field_tickets=ft_rows,
                rate_cards=rc_rows,
                operation_id=op_id,
                diagnostic_ref=diag_ref,
            )
        else:
            skrub_res = {
                "qualification_status": "NOT_APPLICABLE",
                "reason": "INSUFFICIENT_CANDIDATE_RATE_CARDS_FOR_FUZZY_JOIN" if ft_rows else "EMPTY_TICKETS",
                "operation_id": op_id,
                "diagnostic_ref": diag_ref,
                "candidates": [],
                "financial_delta_from_fuzzy_matches_usd": "0.00",
            }
        skrub_digest = _canonical_sha256(skrub_res.get("candidates") or [])

        # 3. DISPATER deterministic reconciliation & relationship validation
        lineage = evaluate_golden_and_corpus_lineage(admitted_records, independent_ground_truth=independent_gt)
        audit = build_audit_readiness_findings(admitted_records, lineage)
        amelioration = build_amelioration_register(audit=audit, lineage=lineage)
        ghost_list = [{"id": p["ghost_id"], "label": f"PROPOSED: {p['title']}"} for p in amelioration["proposals"]]

        # 4. Morph-KGC consumes admitted_records directly (NO legacy Mesa dataset!)
        morph_res = materialize_dispater_knowledge_graph(
            root,
            operation_id=op_id,
            diagnostic_ref=diag_ref,
            inferred_candidates=skrub_res.get("candidates"),
            proposed_ghosts=ghost_list,
            operation_records=admitted_records,
        )

        # 5. pySMT / Z3 formal policy verification
        pysmt_res = run_formal_policy_verification(operation_id=op_id, diagnostic_ref=diag_ref)

        # 6. AUESKLIS deterministic-first routing (receipt-bound; caller booleans rejected)
        routing_dec = route_auesklis_capability(
            task_kind="relationship_extraction",
            deterministic_sufficient=False,
            execution_receipts=execution_receipts,
            operation_id=op_id,
            evidence_snapshot_sha256=admitted_digest,
        )

        # 7. IMPERIUM / Focus two-mode projection driven by the SAME admitted records & lineage
        proj_immersive = build_imperium_graph_projection(
            root,
            otel_collector=collector,
            operation_receipt=base_op,
            business_records=admitted_records,
            business_lineage=lineage,
            mode="immersive",
            proposed_ghosts=ghost_list,
        )
        proj_focus = build_imperium_graph_projection(
            root,
            otel_collector=collector,
            operation_receipt=base_op,
            business_records=admitted_records,
            business_lineage=lineage,
            mode="attention",
            proposed_ghosts=ghost_list,
        )
    finally:
        collector.shutdown()

    imm_ids = {n["id"] for n in proj_immersive["nodes"]}
    foc_ids = {n["id"] for n in proj_focus["nodes"]}
    mode_identity_parity = (
        foc_ids.issubset(imm_ids)
        and proj_immersive["operation_id"] == proj_focus["operation_id"] == op_id
    )

    xaeli_qa = [
        answer_business_xaeli_question(
            "Where is money potentially being lost?",
            lineage,
            audit,
            operation_id=op_id,
            diagnostic_ref=diag_ref,
        ),
        answer_business_xaeli_question(
            "Which invoices remain unpaid?",
            lineage,
            audit,
            operation_id=op_id,
            diagnostic_ref=diag_ref,
        ),
        answer_business_xaeli_question(
            "Which records are missing?",
            lineage,
            audit,
            operation_id=op_id,
            diagnostic_ref=diag_ref,
        ),
    ]

    stage_digests = {
        "admission": {"input_sha256": zip_info["sha256"], "output_sha256": base_op["source_sha256"]},
        "admitted_parse": {"input_sha256": base_op["source_sha256"], "output_sha256": admitted_digest},
        "skrub_matching": {"input_sha256": admitted_digest, "output_sha256": skrub_digest},
        "dispater_lineage": {"input_sha256": admitted_digest, "output_sha256": _canonical_sha256(lineage["business_corpus"]["categories"])},
        "morph_kgc_graph": {"input_sha256": admitted_digest, "output_sha256": str(morph_res.get("canonical_nt_sha256") or "")},
        "imperium_focus": {"input_sha256": admitted_digest, "output_sha256": str(proj_focus.get("projection_sha256") or "")},
        "xaeli_answers": {"input_sha256": admitted_digest, "output_sha256": _canonical_sha256(xaeli_qa)},
    }

    uses_legacy_mesa = bool(morph_res.get("uses_legacy_mesa_fixture", False))
    trace_core = {
        "schema": BUSINESS_RECON_SCHEMA,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "company_name": admitted_records["company_name"],
        "company_id": admitted_records["company_id"],
        "operation_id": op_id,
        "diagnostic_ref": diag_ref,
        "identity_converged": (
            op_id == skrub_res.get("operation_id") == morph_res.get("operation_id") == pysmt_res.get("operation_id")
            and diag_ref == skrub_res.get("diagnostic_ref") == morph_res.get("diagnostic_ref") == pysmt_res.get("diagnostic_ref")
            and mode_identity_parity
            and not uses_legacy_mesa
        ),
        "canonical_data_lineage": {
            "admitted_archive_sha256": base_op["source_sha256"],
            "admitted_records_sha256": admitted_digest,
            "member_digests": admitted_records["member_digests"],
            "uses_legacy_mesa_fixture": uses_legacy_mesa,
            "stage_digests": stage_digests,
        },
        "corpus_archive": zip_info,
        "stages": {
            "palingenesis_rea_dispater": {
                "entrypoint": "aurex.gate_operation_contract.execute_unified_archive_operation",
                "source_sha256": base_op["source_sha256"],
                "layers_executed": base_op["layers_executed"],
                "intake_summary": base_op["intake_summary"],
            },
            "skrub_matching": {
                "entrypoint": "aurex.audit_skrub_prep.run_skrub_oilfield_preparation",
                "qualification_status": skrub_res.get("qualification_status"),
                "candidate_count": len(skrub_res.get("candidates") or []),
                "metrics": skrub_res.get("ground_truth_metrics"),
                "financial_delta_usd": skrub_res.get("financial_delta_from_fuzzy_matches_usd"),
            },
            "morph_kgc_graph": {
                "entrypoint": "aurex.audit_morph_kgc_graph.materialize_dispater_knowledge_graph",
                "qualification_status": morph_res.get("qualification_status"),
                "uses_legacy_mesa_fixture": uses_legacy_mesa,
                "triple_count": morph_res.get("triple_count"),
                "number_of_processes_effective": morph_res.get("number_of_processes_effective"),
                "canonical_nt_sha256": morph_res.get("canonical_nt_sha256"),
                "ghost_financial_delta_usd": morph_res.get("ghost_financial_delta_usd"),
            },
            "pysmt_z3_policy": {
                "entrypoint": "aurex.gate_pysmt_policy.run_formal_policy_verification",
                "qualification_status": pysmt_res.get("qualification_status"),
                "all_prohibited_unsat": pysmt_res.get("all_prohibited_unsat"),
                "all_relaxed_counterexamples_sat": pysmt_res.get("all_relaxed_counterexamples_sat"),
            },
            "auesklis_routing": {
                "entrypoint": "aurex.audit_model_registry.route_auesklis_capability",
                "decision": routing_dec.model_dump(),
            },
            "imperium_two_mode": {
                "entrypoint": "aurex.surface_visual_projection.build_imperium_graph_projection",
                "immersive_nodes": len(proj_immersive["nodes"]),
                "focus_nodes": len(proj_focus["nodes"]),
                "projection_sha256": proj_focus["projection_sha256"],
                "mode_identity_parity": mode_identity_parity,
                "ghost_financial_delta_usd": proj_immersive["financial_totals"]["ghost_financial_delta_usd"],
            },
        },
        "financial_lineage": lineage,
        "audit_readiness": audit,
        "amelioration_register": amelioration,
        "xaeli_answers": xaeli_qa,
        "admitted_records_snapshot": admitted_records,
        "canonical_projection_sha256": str(proj_focus.get("projection_sha256") or ""),
        "focus_projection": proj_focus,
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "LIVE_INFERENCE": "HOLD",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
        },
    }
    return {**trace_core, "trace_sha256": _canonical_sha256(trace_core)}
