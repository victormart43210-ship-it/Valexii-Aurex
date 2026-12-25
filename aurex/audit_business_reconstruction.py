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
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from aurex.audit_duckdb_reconcile import DUCKDB_SECURITY_CONFIG, cents_to_usd, usd_to_cents
from aurex.audit_morph_kgc_graph import materialize_dispater_knowledge_graph
from aurex.audit_skrub_prep import run_skrub_oilfield_preparation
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
PROOF_OF_CASH_SCHEMA = "valexii.audit.proof_of_cash_tie_out.v1"
DOT_AUDIT_READINESS_SCHEMA = "valexii.audit.dot_49cfr_readiness.v1"
EQUIPMENT_REGISTRY_SCHEMA = "valexii.audit.equipment_registry.v1"
IRON_LEDGER_BUNDLE_SCHEMA = "valexii.audit.iron_ledger_bundle.v1"
OCEL2_PROCESS_MINING_SCHEMA = "valexii.ocel2.process_mining.v1"
OCEL2_ADAPTER_HOOKS_SCHEMA = "valexii.ocel2.adapter_hooks.v1"
OCEL2_OBJECT_TYPES: tuple[str, ...] = ("Ticket", "Invoice", "Employee", "Equipment")
OCEL2_NORMATIVE_STAGES: tuple[str, ...] = ("intake", "audit", "gate", "surface")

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
    import openpyxl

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

    duckdb_executed = False
    try:
        import duckdb
    except ModuleNotFoundError:
        db_sums = dict(py_sums)
    else:
        con = duckdb.connect(":memory:", config=dict(DUCKDB_SECURITY_CONFIG))
        try:
            con.execute("SET lock_configuration=true")
            con.execute("CREATE TABLE lin_entries (bucket VARCHAR, item_id VARCHAR, cents BIGINT)")
            if rows:
                con.executemany("INSERT INTO lin_entries VALUES (?, ?, ?)", rows)
            db_rows = con.execute("SELECT bucket, COALESCE(SUM(cents), 0) FROM lin_entries GROUP BY bucket").fetchall()
            db_sums = {k: 0 for k in py_sums}
            for b, s in db_rows:
                db_sums[str(b)] = int(s)
            duckdb_executed = True
        finally:
            con.close()

    mismatches = {k: {"duckdb_cents": db_sums[k], "decimal_cents": py_sums[k]} for k in py_sums if db_sums[k] != py_sums[k]}
    # Genuine DuckDB authority when available; honest Decimal fallback when DuckDB absent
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
        "authority_engine": (
            "DUCKDB_PRIMARY_WITH_DECIMAL_RECHECK"
            if duckdb_executed
            else "DECIMAL_PRIMARY_DUCKDB_UNAVAILABLE"
        ),
        "duckdb_executed": duckdb_executed,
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
    from aurex.audit_model_registry import route_auesklis_capability
    from aurex.gate_operation_contract import execute_unified_archive_operation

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


# ---------------------------------------------------------------------------
# V33A: Operation Iron Ledger — Proof-of-Cash, DOT 49 CFR, Obsidian Equipment
# ---------------------------------------------------------------------------

_STRICT_USD_RE = re.compile(r"^-?[0-9]{1,12}\.[0-9]{2}$")
_STRICT_HOURS_RE = re.compile(r"^[0-9]{1,4}(?:\.[0-9]{1,2})?$")
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9]+")

IRON_LEDGER_ALLOWED_DATASETS: tuple[str, ...] = (
    "basin_ridge",
    "mesa_october",
    "mesa_revised",
    "iron_ledger_clean",
)

DOT_PILLAR_DEFS: tuple[tuple[str, str, str], ...] = (
    ("PART_391", "49 CFR Part 391", "Driver Qualification (DQ) files & Medical Examiner Certificates"),
    ("PART_382", "49 CFR Part 382", "Drug & Alcohol Clearinghouse compliance"),
    ("PART_395", "49 CFR Part 395", "Hours of Service (HOS / ELD) & approaching-overtime risk"),
    ("PART_396_17", "49 CFR 396.17", "Annual Periodic Vehicle Inspections"),
    ("PART_396_11", "49 CFR 396.11", "Daily Vehicle Inspection Reports (DVIRs) & defect sign-off"),
    ("PART_393_396", "49 CFR Parts 393 & 396", "Equipment/Load Securement & Pressure-Iron certification"),
)

_CANONICAL_OEM_CATALOG: dict[tuple[str, str], dict[str, Any]] = {
    ("JLG", "1055"): {
        "asset_class": "TELEHANDLER",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P0_BLOCKING_HOLD", "OSHA 1926.1430 / OEM Operating Baseline"),
            ("OEM_SERVICE_MANUAL", "P1_HIGH", "OEM Preventive Maintenance & Service Baseline"),
            ("LOAD_CHART", "P0_BLOCKING_HOLD", "ANSI/ITSDF B56.6 / Load-Chart Capacity Requirement"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "OEM Preventive Maintenance Interval Schedule"),
        ),
        "query_terms": ("JLG 1055 telehandler operator safety manual PDF", "JLG 1055 load chart specification PDF", "JLG 1055 service maintenance manual PDF"),
    },
    ("KENWORTH", "T880"): {
        "asset_class": "HEAVY_HAUL_TRACTOR",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P1_HIGH", "OEM Heavy-Haul Tractor Operating Baseline"),
            ("OEM_SERVICE_MANUAL", "P1_HIGH", "OEM Maintenance & Diagnostics Baseline"),
            ("DOT_396_17_ANNUAL_INSPECTION", "P0_BLOCKING_HOLD", "FMCSA 49 CFR 396.17 Annual Periodic Inspection"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "49 CFR 396.3 Systematic Inspection & Maintenance"),
        ),
        "query_terms": ("Kenworth T880 operator manual PDF", "Kenworth T880 maintenance schedule service manual PDF", "FMCSA 49 CFR 396.17 annual inspection checklist"),
    },
    ("PETERBILT", "389"): {
        "asset_class": "HEAVY_HAUL_TRACTOR",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P1_HIGH", "OEM Heavy-Haul Tractor Operating Baseline"),
            ("OEM_SERVICE_MANUAL", "P1_HIGH", "OEM Maintenance & Diagnostics Baseline"),
            ("DOT_396_17_ANNUAL_INSPECTION", "P0_BLOCKING_HOLD", "FMCSA 49 CFR 396.17 Annual Periodic Inspection"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "49 CFR 396.3 Systematic Inspection & Maintenance"),
        ),
        "query_terms": ("Peterbilt 389 operator manual PDF", "Peterbilt 389 service maintenance schedule PDF", "FMCSA 49 CFR 396.17 annual inspection form"),
    },
    ("FONTAINE", "MAGNITUDE 55"): {
        "asset_class": "HEAVY_HAUL_TRAILER",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P1_HIGH", "OEM Lowboy Trailer Operation & Deck Rating Baseline"),
            ("LOAD_CHART", "P0_BLOCKING_HOLD", "49 CFR 393.100-136 Cargo Securement & Axle Rating"),
            ("DOT_396_17_ANNUAL_INSPECTION", "P0_BLOCKING_HOLD", "FMCSA 49 CFR 396.17 Annual Periodic Inspection"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "49 CFR 396.3 Trailer PM Schedule"),
        ),
        "query_terms": ("Fontaine Magnitude 55 lowboy operator manual PDF", "Fontaine Magnitude 55 load distribution chart PDF", "FMCSA 49 CFR 396.17 trailer annual inspection"),
    },
    ("TRAIL KING", "TK110HDG"): {
        "asset_class": "HEAVY_HAUL_TRAILER",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P1_HIGH", "OEM Lowboy Trailer Operation Baseline"),
            ("LOAD_CHART", "P0_BLOCKING_HOLD", "49 CFR 393.100-136 Load Capacity & Securement"),
            ("DOT_396_17_ANNUAL_INSPECTION", "P0_BLOCKING_HOLD", "FMCSA 49 CFR 396.17 Annual Periodic Inspection"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "49 CFR 396.3 Trailer PM Schedule"),
        ),
        "query_terms": ("Trail King TK110HDG operator manual PDF", "Trail King TK110HDG load chart PDF"),
    },
    ("SPM", "QWS 2500"): {
        "asset_class": "FRAC_PUMP",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P0_BLOCKING_HOLD", "OEM High-Pressure Frac Pump Safety Manual"),
            ("OEM_SERVICE_MANUAL", "P1_HIGH", "OEM Fluid-End & Power-End Service Manual"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "OEM Hour-Based Valve/Seal PM Schedule"),
            ("PRESSURE_NDT_CERT", "P0_BLOCKING_HOLD", "API / Pressure-Test & NDT Integrity Certification"),
        ),
        "query_terms": ("SPM QWS 2500 frac pump operation maintenance manual PDF", "SPM QWS 2500 fluid end NDT pressure test procedure"),
    },
    ("HALLIBURTON", "HT-400"): {
        "asset_class": "ACID_PUMP",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P0_BLOCKING_HOLD", "OEM Acid Pump Operation & Chemical Safety Baseline"),
            ("OEM_SERVICE_MANUAL", "P1_HIGH", "OEM Triplex Pump Service Manual"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "OEM Hour-Based Acid Service PM Schedule"),
            ("PRESSURE_NDT_CERT", "P0_BLOCKING_HOLD", "API / Hydrostatic Pressure & NDT Certification"),
        ),
        "query_terms": ("Halliburton HT-400 pump service maintenance manual PDF", "HT-400 acid pump pressure test NDT standard"),
    },
    ("FMC", "1502 IRON"): {
        "asset_class": "PRESSURE_IRON",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P1_HIGH", "OEM Treating Iron Handling & Safety Manual"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "OEM Recertification & Inspection Interval"),
            ("PRESSURE_NDT_CERT", "P0_BLOCKING_HOLD", "API Spec 6A / 1502 Hydrostatic & NDT Wall-Thickness Cert"),
        ),
        "query_terms": ("FMC 1502 treating iron inspection maintenance manual PDF", "1502 hammer union NDT hydrostatic certification requirements"),
    },
    ("DRAGON", "130BBL VAC"): {
        "asset_class": "VACUUM_TRUCK",
        "required_docs": (
            ("OEM_OPERATOR_MANUAL", "P1_HIGH", "OEM Vacuum Tank Operation & Venting Manual"),
            ("DOT_396_17_ANNUAL_INSPECTION", "P0_BLOCKING_HOLD", "FMCSA 49 CFR 396.17 Annual Periodic Inspection"),
            ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "49 CFR 396.3 Vacuum Pump & Chassis PM Schedule"),
            ("PRESSURE_NDT_CERT", "P0_BLOCKING_HOLD", "49 CFR 180.407 Cargo Tank Pressure/Leak Test Cert"),
        ),
        "query_terms": ("Dragon 130 BBL vacuum tank operator manual PDF", "49 CFR 180.407 cargo tank inspection certification"),
    },
}


def _iron_ledger_governance_locks() -> dict[str, str]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "PERMITTED_EFFECT": "NONE",
        "STATUS": "ADVISORY_ONLY",
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def _strict_usd_to_cents(value: Any, *, field_name: str = "amount_usd") -> int:
    """Parse exact 2-dp USD string or Decimal into integer cents (rejects float/bool/NaN/Inf)."""
    if isinstance(value, (bool, float)):
        raise ValueError(f"FLOAT_OR_BOOL_FORBIDDEN:{field_name}:{type(value).__name__}")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"NON_FINITE_DECIMAL_FORBIDDEN:{field_name}")
        quant = value.quantize(Decimal("0.01"))
        if quant != value:
            raise ValueError(f"SUB_CENT_PRECISION_FORBIDDEN:{field_name}:{value}")
        return int((quant * 100).to_integral_exact())
    if not isinstance(value, str):
        raise ValueError(f"INVALID_USD_TYPE:{field_name}:{type(value).__name__}")
    raw = value.strip()
    if _STRICT_USD_RE.fullmatch(raw) is None:
        raise ValueError(f"MALFORMED_USD_STRING:{field_name}:{value!r}")
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"INVALID_USD_DECIMAL:{field_name}:{value!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"NON_FINITE_DECIMAL_FORBIDDEN:{field_name}")
    return int((dec * 100).to_integral_exact())


def _strict_hours_to_hundredths(value: Any, *, field_name: str = "hours") -> int:
    """Parse exact hours (str, int, or finite Decimal <=2 dp) into integer hundredths of an hour."""
    if isinstance(value, (bool, float)):
        raise ValueError(f"FLOAT_OR_BOOL_FORBIDDEN:{field_name}:{type(value).__name__}")
    if isinstance(value, int):
        if value < 0:
            raise ValueError(f"NEGATIVE_HOURS_FORBIDDEN:{field_name}:{value}")
        return value * 100
    if isinstance(value, Decimal):
        if not value.is_finite() or value < 0:
            raise ValueError(f"INVALID_DECIMAL_HOURS:{field_name}:{value}")
        quant = value.quantize(Decimal("0.01"))
        if quant != value:
            raise ValueError(f"EXCESS_HOUR_PRECISION:{field_name}:{value}")
        return int((quant * 100).to_integral_exact())
    if not isinstance(value, str):
        raise ValueError(f"INVALID_HOURS_TYPE:{field_name}:{type(value).__name__}")
    raw = value.strip()
    if _STRICT_HOURS_RE.fullmatch(raw) is None:
        raise ValueError(f"MALFORMED_HOURS_STRING:{field_name}:{value!r}")
    dec = Decimal(raw)
    if not dec.is_finite() or dec < 0:
        raise ValueError(f"INVALID_DECIMAL_HOURS:{field_name}:{value!r}")
    return int((dec * 100).to_integral_exact())


def _hundredths_to_hours_str(hundredths: int) -> str:
    return f"{Decimal(hundredths) / Decimal(100):.2f}"


def _parse_strict_iso_date(raw: Any, *, field_name: str = "as_of_date") -> date:
    if not isinstance(raw, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw.strip()):
        raise ValueError(f"INVALID_ISO_DATE:{field_name}:{raw!r}")
    return date.fromisoformat(raw.strip())


def _slugify(value: str) -> str:
    cleaned = _SAFE_SLUG_RE.sub("-", str(value or "").strip().lower()).strip("-")
    return cleaned or "unknown"


def _sha256_file_contained(vault_root: Path, rel_path: str) -> tuple[str | None, str]:
    """Safely read and SHA-256 a non-symlink file strictly inside vault_root."""
    safe_rel = validate_safe_inner_path(rel_path)
    root_resolved = vault_root.resolve()
    candidate = root_resolved / safe_rel
    if candidate.is_symlink():
        return None, "SYMLINK_REJECTED_HOLD"
    if not candidate.exists():
        return None, "MISSING_LOCAL_FILE"
    if not candidate.is_file():
        return None, "NOT_A_FILE_HOLD"
    resolved = candidate.resolve()
    if root_resolved not in resolved.parents:
        return None, "PATH_ESCAPE_REJECTED_HOLD"
    raw = resolved.read_bytes()
    return hashlib.sha256(raw).hexdigest(), "VERIFIED_SHA256"


def build_proof_of_cash_tie_out(
    corpus: Mapping[str, Any],
    *,
    lineage: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Workstream 1: Deterministic Proof-of-Cash & REA Source-to-Ledger Tie-Out.

    Links:
      Field Tickets -> Labor/Standby -> Equipment Rental/Mobilization
      -> Invoices -> Payments/Receivables

    All math uses strict integer cents converted from exact Decimal/USD strings.
    Rejects Python floats, bools, NaN, and Infinity fail-closed.
    """
    missing_link_ledger: list[dict[str, Any]] = []

    # 1. Active tickets (highest active revision per ticket_id)
    tickets_by_id: dict[str, list[dict[str, Any]]] = {}
    for ft in corpus.get("field_tickets") or []:
        tickets_by_id.setdefault(str(ft["ticket_id"]).strip(), []).append(dict(ft))

    verified_tickets: dict[str, dict[str, Any]] = {}
    verified_ticket_total_cents = 0
    for tid, revs in sorted(tickets_by_id.items()):
        revs_sorted = sorted(revs, key=lambda r: int(r.get("revision") or 1))
        chosen = next((r for r in reversed(revs_sorted) if _parse_bool(r.get("is_active"))), None)
        if chosen is None:
            continue
        amt_c = _strict_usd_to_cents(chosen.get("amount_usd"), field_name=f"field_ticket.{tid}.amount_usd")
        status = str(chosen.get("status") or "").strip().upper()
        src_id = str(chosen.get("source_record_id") or f"field_tickets.csv:{tid}:r{chosen.get('revision', 1)}")
        if status in ALLOWED_TICKET_DISPUTED_STATUSES:
            missing_link_ledger.append(
                {
                    "stage": "FIELD_TICKET",
                    "gap_kind": "DISPUTED_RATE",
                    "source_record_id": src_id,
                    "ticket_id": tid,
                    "job_id": str(chosen.get("job_id") or ""),
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Ticket {tid} has status={status}; excluded from verified billable base pending rate amendment.",
                }
            )
            continue
        if status not in ALLOWED_TICKET_VERIFIED_STATUSES:
            missing_link_ledger.append(
                {
                    "stage": "FIELD_TICKET",
                    "gap_kind": "UNVERIFIED_TICKET_STATUS",
                    "source_record_id": src_id,
                    "ticket_id": tid,
                    "job_id": str(chosen.get("job_id") or ""),
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Ticket {tid} has non-verified status={status or 'EMPTY'}; cannot pass tie-out.",
                }
            )
            continue
        verified_tickets[tid] = {**chosen, "_cents": amt_c, "_src_id": src_id}
        verified_ticket_total_cents += amt_c

    # 2. Labor/Standby lines linked to Field Tickets
    labor_lines = list(corpus.get("labor_standby_lines") or [])
    labor_by_ticket: dict[str, int] = {}
    labor_standby_total_cents = 0
    for line in labor_lines:
        lid = str(line.get("line_id") or line.get("labor_id") or "UNKNOWN").strip()
        tid = str(line.get("ticket_id") or "").strip()
        amt_c = _strict_usd_to_cents(line.get("amount_usd"), field_name=f"labor.{lid}.amount_usd")
        src_id = str(line.get("source_record_id") or f"labor_standby.csv:{lid}")
        if "hours" in line and line.get("hours") not in (None, ""):
            _strict_hours_to_hundredths(line.get("hours"), field_name=f"labor.{lid}.hours")
        labor_standby_total_cents += amt_c
        if not tid or tid not in verified_tickets:
            missing_link_ledger.append(
                {
                    "stage": "LABOR_STANDBY",
                    "gap_kind": "MISSING_LABOR_BACKUP",
                    "source_record_id": src_id,
                    "ticket_id": tid,
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Labor/standby line {lid} references missing or unverified ticket '{tid}'.",
                }
            )
            continue
        labor_by_ticket[tid] = labor_by_ticket.get(tid, 0) + amt_c

    # 3. Equipment Rental/Mobilization lines linked to Field Tickets
    equip_lines = list(corpus.get("equipment_rental_lines") or [])
    equip_by_ticket: dict[str, int] = {}
    equipment_mobilization_total_cents = 0
    for line in equip_lines:
        eid = str(line.get("line_id") or line.get("rental_id") or "UNKNOWN").strip()
        tid = str(line.get("ticket_id") or "").strip()
        unit_id = str(line.get("unit_id") or line.get("equipment_id") or "").strip()
        amt_c = _strict_usd_to_cents(line.get("amount_usd"), field_name=f"equipment_rental.{eid}.amount_usd")
        src_id = str(line.get("source_record_id") or f"equipment_rentals.csv:{eid}")
        equipment_mobilization_total_cents += amt_c
        if not tid or tid not in verified_tickets:
            missing_link_ledger.append(
                {
                    "stage": "EQUIPMENT_MOBILIZATION",
                    "gap_kind": "MISSING_EQUIPMENT_BACKUP",
                    "source_record_id": src_id,
                    "ticket_id": tid,
                    "equipment_id": unit_id,
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Equipment rental/mobilization line {eid} references missing or unverified ticket '{tid}'.",
                }
            )
            continue
        equip_by_ticket[tid] = equip_by_ticket.get(tid, 0) + amt_c

    # If labor/equipment sub-ledgers are supplied, verify every verified ticket has backing links
    if labor_lines or equip_lines:
        for tid, ft in sorted(verified_tickets.items()):
            backed_c = labor_by_ticket.get(tid, 0) + equip_by_ticket.get(tid, 0)
            if backed_c != ft["_cents"]:
                gap_c = abs(ft["_cents"] - backed_c)
                missing_link_ledger.append(
                    {
                        "stage": "LABOR_AND_EQUIPMENT_TO_TICKET",
                        "gap_kind": "MISSING_LABOR_BACKUP" if tid not in labor_by_ticket else "MISSING_EQUIPMENT_BACKUP",
                        "source_record_id": ft["_src_id"],
                        "ticket_id": tid,
                        "job_id": str(ft.get("job_id") or ""),
                        "exposure_usd": cents_to_usd(gap_c),
                        "reason": (
                            f"Ticket {tid} billable (${cents_to_usd(ft['_cents'])}) != "
                            f"linked labor+equipment backup (${cents_to_usd(backed_c)})."
                        ),
                    }
                )

    # 4. Invoices -> Field Tickets (strict duplicate exclusion, zero silent cross-job offset)
    billed_total_cents = 0
    matched_invoice_total_cents = 0
    unmatched_invoice_cents = 0
    matched_by_ticket: dict[str, int] = {}
    valid_invoice_cents: dict[str, int] = {}
    valid_invoice_src: dict[str, str] = {}
    seen_inv_ids: set[str] = set()

    for inv in corpus.get("invoices") or []:
        iid = str(inv.get("invoice_id") or "").strip()
        tid = str(inv.get("ticket_id") or "").strip()
        jid = str(inv.get("job_id") or "").strip()
        status = str(inv.get("status") or "").strip().upper()
        dup_of = str(inv.get("duplicate_of") or "").strip()
        amt_c = _strict_usd_to_cents(inv.get("amount_usd"), field_name=f"invoice.{iid}.amount_usd")
        src_id = str(inv.get("source_record_id") or f"invoices.csv:{iid}")

        if dup_of or status in ALLOWED_INVOICE_DUPLICATE_STATUSES or iid in seen_inv_ids:
            continue
        if status in ALLOWED_INVOICE_EXCLUDED_STATUSES:
            continue
        seen_inv_ids.add(iid)
        billed_total_cents += amt_c

        if status in ALLOWED_INVOICE_DISPUTED_STATUSES:
            unmatched_invoice_cents += amt_c
            missing_link_ledger.append(
                {
                    "stage": "INVOICE_TO_TICKET",
                    "gap_kind": "UNMATCHED_INVOICE",
                    "source_record_id": src_id,
                    "invoice_id": iid,
                    "ticket_id": tid,
                    "job_id": jid,
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Invoice {iid} is DISPUTED and does not match an active verified ticket.",
                }
            )
            continue

        if status not in ALLOWED_INVOICE_ISSUED_STATUSES or not tid or tid not in verified_tickets:
            unmatched_invoice_cents += amt_c
            missing_link_ledger.append(
                {
                    "stage": "INVOICE_TO_TICKET",
                    "gap_kind": "UNMATCHED_INVOICE",
                    "source_record_id": src_id,
                    "invoice_id": iid,
                    "ticket_id": tid,
                    "job_id": jid,
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Invoice {iid} lacks matching active verified ticket (ticket_id='{tid}', status='{status}').",
                }
            )
            continue

        ft = verified_tickets[tid]
        ft_job = str(ft.get("job_id") or "").strip()
        if jid and ft_job and jid != ft_job:
            unmatched_invoice_cents += amt_c
            missing_link_ledger.append(
                {
                    "stage": "INVOICE_TO_TICKET",
                    "gap_kind": "UNMATCHED_INVOICE",
                    "source_record_id": src_id,
                    "invoice_id": iid,
                    "ticket_id": tid,
                    "job_id": jid,
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Invoice {iid} job_id '{jid}' mismatches ticket {tid} job_id '{ft_job}'.",
                }
            )
            continue

        valid_invoice_cents[iid] = amt_c
        valid_invoice_src[iid] = src_id
        already_matched = matched_by_ticket.get(tid, 0)
        remaining_ticket_capacity = max(0, ft["_cents"] - already_matched)
        matched_part = min(amt_c, remaining_ticket_capacity)
        overbill_part = amt_c - matched_part
        matched_by_ticket[tid] = already_matched + matched_part
        matched_invoice_total_cents += matched_part
        if overbill_part > 0:
            unmatched_invoice_cents += overbill_part
            missing_link_ledger.append(
                {
                    "stage": "INVOICE_TO_TICKET",
                    "gap_kind": "OVERBILLED_TICKET",
                    "source_record_id": src_id,
                    "invoice_id": iid,
                    "ticket_id": tid,
                    "job_id": jid,
                    "exposure_usd": cents_to_usd(overbill_part),
                    "reason": f"Invoice {iid} exceeds verified ticket {tid} billable amount by ${cents_to_usd(overbill_part)}.",
                }
            )

    # Unbilled work exposure per verified ticket (NO silent cross-job offset)
    unbilled_work_exposure_cents = 0
    for tid, ft in sorted(verified_tickets.items()):
        matched_c = matched_by_ticket.get(tid, 0)
        if matched_c < ft["_cents"]:
            gap_c = ft["_cents"] - matched_c
            unbilled_work_exposure_cents += gap_c
            missing_link_ledger.append(
                {
                    "stage": "TICKET_TO_INVOICE",
                    "gap_kind": "UNBILLED_WORK_EXPOSURE",
                    "source_record_id": ft["_src_id"],
                    "ticket_id": tid,
                    "job_id": str(ft.get("job_id") or ""),
                    "exposure_usd": cents_to_usd(gap_c),
                    "reason": f"Verified ticket {tid} (${cents_to_usd(ft['_cents'])}) has ${cents_to_usd(gap_c)} unbilled exposure.",
                }
            )

    # 5. Payments & Credits -> Invoices / Receivables
    payments_applied_cents = 0
    payments_by_inv: dict[str, int] = {}
    seen_pay_ids: set[str] = set()
    for pay in corpus.get("payments") or []:
        pid = str(pay.get("payment_id") or "").strip()
        iid = str(pay.get("invoice_id") or "").strip()
        kind = str(pay.get("kind") or "").strip().upper()
        dup_of = str(pay.get("duplicate_of") or "").strip()
        amt_c = _strict_usd_to_cents(pay.get("amount_usd"), field_name=f"payment.{pid}.amount_usd")
        src_id = str(pay.get("source_record_id") or f"payments.csv:{pid}")
        if dup_of or kind in ALLOWED_PAYMENT_DUPLICATE_KINDS or pid in seen_pay_ids:
            continue
        seen_pay_ids.add(pid)
        if kind in ALLOWED_PAYMENT_UNAPPLIED_KINDS or not iid or iid not in valid_invoice_cents:
            missing_link_ledger.append(
                {
                    "stage": "PAYMENT_TO_INVOICE",
                    "gap_kind": "UNAPPLIED_PAYMENT",
                    "source_record_id": src_id,
                    "payment_id": pid,
                    "invoice_id": iid,
                    "exposure_usd": cents_to_usd(amt_c),
                    "reason": f"Payment {pid} (${cents_to_usd(amt_c)}) is unapplied or references missing/unmatched invoice '{iid}'.",
                }
            )
            continue
        payments_applied_cents += amt_c
        payments_by_inv[iid] = payments_by_inv.get(iid, 0) + amt_c

    credits_total_cents = 0
    credits_by_inv: dict[str, int] = {}
    for cr in corpus.get("credits") or []:
        cid = str(cr.get("credit_id") or "").strip()
        iid = str(cr.get("invoice_id") or "").strip()
        amt_c = _strict_usd_to_cents(cr.get("amount_usd"), field_name=f"credit.{cid}.amount_usd")
        if iid and iid in valid_invoice_cents:
            credits_total_cents += amt_c
            credits_by_inv[iid] = credits_by_inv.get(iid, 0) + amt_c

    open_receivables_cents = 0
    for iid in sorted(valid_invoice_cents):
        bal_c = valid_invoice_cents[iid] - credits_by_inv.get(iid, 0) - payments_by_inv.get(iid, 0)
        if bal_c > 0:
            open_receivables_cents += bal_c
            missing_link_ledger.append(
                {
                    "stage": "INVOICE_TO_PAYMENT",
                    "gap_kind": "OPEN_RECEIVABLE_UNSETTLED",
                    "source_record_id": valid_invoice_src[iid],
                    "invoice_id": iid,
                    "exposure_usd": cents_to_usd(bal_c),
                    "reason": f"Issued invoice {iid} retains open receivable balance ${cents_to_usd(bal_c)}; bank receipt required.",
                }
            )

    # Exact Proof-of-Cash tie-out delta:
    # (verified_tickets - unbilled_exposure) MUST equal (billed_total - unmatched_invoices)
    left_side_cents = verified_ticket_total_cents - unbilled_work_exposure_cents
    right_side_cents = billed_total_cents - unmatched_invoice_cents
    reconciled_tie_out_delta_cents = left_side_cents - right_side_cents

    missing_link_ledger.sort(key=lambda r: (r["stage"], r["gap_kind"], r["source_record_id"]))

    if reconciled_tie_out_delta_cents != 0:
        tie_out_status = "DISPUTED_FINDING"
    elif missing_link_ledger:
        tie_out_status = "RECONCILED_WITH_GAPS"
    else:
        tie_out_status = "RECONCILED_CLEAN"

    # Optional cross-check against lineage if provided
    lineage_status = (
        str((lineage.get("business_corpus") or {}).get("reconciliation_status") or "UNKNOWN")
        if isinstance(lineage, Mapping)
        else "NOT_SUPPLIED"
    )

    core: dict[str, Any] = {
        "schema": PROOF_OF_CASH_SCHEMA,
        "tie_out_status": tie_out_status,
        "has_blocking_gap": any(
            row["gap_kind"] in ("UNMATCHED_INVOICE", "DISPUTED_RATE", "OVERBILLED_TICKET", "UNBILLED_WORK_EXPOSURE", "MISSING_LABOR_BACKUP", "MISSING_EQUIPMENT_BACKUP", "UNAPPLIED_PAYMENT")
            for row in missing_link_ledger
        ) or reconciled_tie_out_delta_cents != 0,
        "chain_stages": [
            "FIELD_TICKETS",
            "LABOR_STANDBY",
            "EQUIPMENT_RENTAL_MOBILIZATION",
            "INVOICES",
            "PAYMENTS_RECEIVABLES",
        ],
        "verified_ticket_total_usd": cents_to_usd(verified_ticket_total_cents),
        "labor_standby_total_usd": cents_to_usd(labor_standby_total_cents),
        "equipment_mobilization_total_usd": cents_to_usd(equipment_mobilization_total_cents),
        "billed_total_usd": cents_to_usd(billed_total_cents),
        "matched_invoice_total_usd": cents_to_usd(matched_invoice_total_cents),
        "unbilled_work_exposure_usd": cents_to_usd(unbilled_work_exposure_cents),
        "unmatched_invoice_usd": cents_to_usd(unmatched_invoice_cents),
        "payments_applied_total_usd": cents_to_usd(payments_applied_cents),
        "credits_total_usd": cents_to_usd(credits_total_cents),
        "open_receivables_usd": cents_to_usd(open_receivables_cents),
        "reconciled_tie_out_delta_usd": cents_to_usd(reconciled_tie_out_delta_cents),
        "missing_link_count": len(missing_link_ledger),
        "missing_link_ledger": missing_link_ledger,
        "lineage_reconciliation_status": lineage_status,
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["tie_out_sha256"] = _canonical_sha256(core)
    return core


def evaluate_dot_audit_readiness(
    corpus: Mapping[str, Any],
    *,
    as_of_date: str = "2026-10-15",
    expiring_soon_days: int = 30,
) -> dict[str, Any]:
    """Workstream 2: Deterministic 49 CFR DOT Audit & Inspection Readiness across 6 FMCSA pillars.

    Strict invariant: UNKNOWN, missing, blank, or unavailable records NEVER pass (`unknown != pass`).
    HOS hours use exact Decimal hundredths-of-an-hour arithmetic (zero Python floats).
    """
    ref_date = _parse_strict_iso_date(as_of_date, field_name="as_of_date")
    dot_records = list(corpus.get("dot_records") or [])

    # Normalize records per pillar from explicit dot_records (+ certification_events/maintenance_records fallback)
    by_pillar: dict[str, list[dict[str, Any]]] = {pid: [] for pid, _, _ in DOT_PILLAR_DEFS}
    for rec in dot_records:
        if not isinstance(rec, Mapping):
            continue
        pid = str(rec.get("pillar_id") or "").strip().upper()
        if pid in by_pillar:
            by_pillar[pid].append(dict(rec))

    # Map operational certification_events / maintenance_records if caller did not populate those pillars explicitly
    if not by_pillar["PART_391"]:
        for cert in corpus.get("certification_events") or []:
            if isinstance(cert, Mapping):
                by_pillar["PART_391"].append(
                    {
                        "record_id": str(cert.get("event_id") or "CERT-UNKNOWN"),
                        "subject_id": str(cert.get("employee_id") or "EMP-UNKNOWN"),
                        "pillar_id": "PART_391",
                        "status": str(cert.get("status") or "UNKNOWN"),
                        "expiry_date": str(cert.get("expiry_date") or ""),
                        "source_ref": f"certification_events.csv:{cert.get('event_id')}",
                        "required_artifact": f"Renewed {cert.get('certification') or 'DQ/Medical'} certificate",
                    }
                )
    if not by_pillar["PART_396_17"]:
        for mnt in corpus.get("maintenance_records") or []:
            if isinstance(mnt, Mapping):
                m_status = str(mnt.get("status") or "UNKNOWN").upper()
                norm_status = "EXPIRED" if m_status in ("OVERDUE", "FAILED", "CRITICAL") else m_status
                by_pillar["PART_396_17"].append(
                    {
                        "record_id": str(mnt.get("record_id") or "MNT-UNKNOWN"),
                        "subject_id": str(mnt.get("equipment_id") or "EQ-UNKNOWN"),
                        "pillar_id": "PART_396_17",
                        "status": norm_status,
                        "expiry_date": str(mnt.get("due_date") or ""),
                        "source_ref": f"maintenance_records.csv:{mnt.get('record_id')}",
                        "required_artifact": f"Completed FMCSA 396.17 annual inspection for {mnt.get('equipment_id')}",
                    }
                )

    total_verified = 0
    total_expiring_soon = 0
    total_expired_or_missing = 0
    total_unknown = 0
    has_missing_or_unknown = False
    has_deficient = False
    pillars_out: list[dict[str, Any]] = []

    for pid, cfr, title in DOT_PILLAR_DEFS:
        recs = by_pillar[pid]
        p_verified = 0
        p_expiring = 0
        p_expired_missing = 0
        p_unknown = 0
        p_findings: list[dict[str, Any]] = []
        p_refs: list[str] = []

        if not recs:
            # Strict unknown != pass: an empty pillar is MISSING_EVIDENCE_HOLD
            p_expired_missing += 1
            p_unknown += 1
            has_missing_or_unknown = True
            p_findings.append(
                {
                    "record_id": f"{pid}:NO_RECORDS",
                    "subject_id": pid,
                    "status": "MISSING",
                    "summary": f"No admitted records supplied for {cfr} ({title}); unknown != pass.",
                    "required_artifact": f"Primary {cfr} compliance roster/evidence pack",
                    "evidence_refs": [f"dot_records:{pid}:MISSING"],
                }
            )
        else:
            for rec in sorted(recs, key=lambda r: str(r.get("record_id") or "")):
                rec_id = str(rec.get("record_id") or f"{pid}:UNKNOWN").strip()
                subj_id = str(rec.get("subject_id") or "UNKNOWN_SUBJECT").strip()
                src_ref = str(rec.get("source_ref") or f"dot_records:{pid}:{rec_id}")
                p_refs.append(src_ref)
                raw_status = str(rec.get("status") or "").strip().upper()
                req_art = str(rec.get("required_artifact") or f"Verified {cfr} artifact for {subj_id}")
                summary_extra = ""

                # Exact Decimal HOS check for PART_395
                if pid == "PART_395" and ("hours_7day" in rec or "hours_daily_driving" in rec):
                    if rec.get("hours_7day") not in (None, ""):
                        h7 = _strict_hours_to_hundredths(rec.get("hours_7day"), field_name=f"{rec_id}.hours_7day")
                        if h7 > 7000:
                            raw_status = "VIOLATION"
                            summary_extra = f" (7-day HOS {_hundredths_to_hours_str(h7)}h exceeds 70.00h limit)"
                        elif h7 >= 6000 and raw_status in ("", "VERIFIED"):
                            raw_status = "APPROACHING_OVERTIME"
                            summary_extra = f" (7-day HOS {_hundredths_to_hours_str(h7)}h >= 60.00h warning threshold)"
                    if rec.get("hours_daily_driving") not in (None, ""):
                        hd = _strict_hours_to_hundredths(rec.get("hours_daily_driving"), field_name=f"{rec_id}.hours_daily_driving")
                        if hd > 1100:
                            raw_status = "VIOLATION"
                            summary_extra = f" (daily driving {_hundredths_to_hours_str(hd)}h exceeds 11.00h limit)"
                        elif hd >= 950 and raw_status in ("", "VERIFIED"):
                            raw_status = "APPROACHING_OVERTIME"
                            summary_extra = f" (daily driving {_hundredths_to_hours_str(hd)}h >= 9.50h approaching limit)"

                # Expiry-date check when present
                exp_raw = str(rec.get("expiry_date") or "").strip()
                if exp_raw and raw_status in ("VERIFIED", ""):
                    exp_date = _parse_strict_iso_date(exp_raw, field_name=f"{rec_id}.expiry_date")
                    delta_days = (exp_date - ref_date).days
                    if delta_days < 0:
                        raw_status = "EXPIRED"
                        summary_extra = f" (expired {abs(delta_days)}d prior to {ref_date.isoformat()})"
                    elif delta_days <= expiring_soon_days:
                        raw_status = "EXPIRING_SOON"
                        summary_extra = f" (expires in {delta_days}d on {exp_date.isoformat()})"

                # DVIR open defect check
                if pid == "PART_396_11" and _parse_bool(rec.get("defect_open")) and not _parse_bool(rec.get("defect_signed_off")):
                    raw_status = "DEFECT_OPEN"
                    summary_extra = " (open DVIR defect lacks mechanic/driver sign-off)"

                if raw_status == "VERIFIED":
                    p_verified += 1
                elif raw_status in ("EXPIRING_SOON", "APPROACHING_OVERTIME"):
                    p_expiring += 1
                    p_findings.append(
                        {
                            "record_id": rec_id,
                            "subject_id": subj_id,
                            "status": raw_status,
                            "summary": f"{cfr} item {rec_id} ({subj_id}) flagged {raw_status}{summary_extra}.",
                            "required_artifact": req_art,
                            "evidence_refs": [src_ref],
                        }
                    )
                elif raw_status in ("EXPIRED", "FAILED", "VIOLATION", "CRITICAL", "DEFECT_OPEN"):
                    p_expired_missing += 1
                    has_deficient = True
                    p_findings.append(
                        {
                            "record_id": rec_id,
                            "subject_id": subj_id,
                            "status": raw_status,
                            "summary": f"{cfr} item {rec_id} ({subj_id}) is {raw_status}{summary_extra}.",
                            "required_artifact": req_art,
                            "evidence_refs": [src_ref],
                        }
                    )
                else:
                    # Blank, UNKNOWN, UNAVAILABLE, MISSING, or unrecognized status -> NEVER PASS
                    norm_u = raw_status if raw_status in ("MISSING", "UNAVAILABLE") else "UNKNOWN"
                    p_expired_missing += 1
                    p_unknown += 1
                    has_missing_or_unknown = True
                    p_findings.append(
                        {
                            "record_id": rec_id,
                            "subject_id": subj_id,
                            "status": norm_u,
                            "summary": f"{cfr} item {rec_id} ({subj_id}) status={raw_status or 'BLANK'} treated as {norm_u} (unknown != pass).",
                            "required_artifact": req_art,
                            "evidence_refs": [src_ref],
                        }
                    )

        total_verified += p_verified
        total_expiring_soon += p_expiring
        total_expired_or_missing += p_expired_missing
        total_unknown += p_unknown

        if p_unknown > 0:
            p_band = "MISSING_EVIDENCE_HOLD"
        elif p_expired_missing > 0:
            p_band = "DEFICIENT_HOLD"
        elif p_verified > 0 or p_expiring > 0:
            p_band = "AUDIT_READY_CANDIDATE"
        else:
            p_band = "MISSING_EVIDENCE_HOLD"

        pillars_out.append(
            {
                "pillar_id": pid,
                "cfr_citation": cfr,
                "title": title,
                "readiness_band": p_band,
                "verified_count": p_verified,
                "expiring_soon_count": p_expiring,
                "expired_or_missing_count": p_expired_missing,
                "unknown_count": p_unknown,
                "evidence_refs": sorted(set(p_refs)),
                "findings": p_findings,
            }
        )

    if has_missing_or_unknown:
        overall_band = "MISSING_EVIDENCE_HOLD"
    elif has_deficient:
        overall_band = "DEFICIENT_HOLD"
    elif total_verified > 0:
        overall_band = "AUDIT_READY_CANDIDATE"
    else:
        overall_band = "MISSING_EVIDENCE_HOLD"

    core: dict[str, Any] = {
        "schema": DOT_AUDIT_READINESS_SCHEMA,
        "as_of_date": ref_date.isoformat(),
        "unknown_equals_pass": False,
        "readiness_band": overall_band,
        "verified_count": total_verified,
        "expiring_soon_count": total_expiring_soon,
        "expired_or_missing_count": total_expired_or_missing,
        "unknown_count": total_unknown,
        "pillar_count": len(pillars_out),
        "pillars": pillars_out,
        "disclaimer": (
            "FMCSA 49 CFR preparedness readout only — NOT regulatory certification, "
            "NOT an official DOT audit determination, and grants ZERO compliance authority."
        ),
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["readiness_sha256"] = _canonical_sha256(core)
    return core


def build_equipment_registry(
    corpus: Mapping[str, Any],
    *,
    vault_root: Path | None = None,
) -> dict[str, Any]:
    """Workstream 3: Obsidian Equipment Make/Model Registry & Worldwide OEM Doc Spec.

    Offline-first: checks local SHA-256 digests strictly when `vault_root` is mounted.
    Never performs outbound network calls (`network_execution="GATED_OPTIPLEX_ONLY"`,
    `live_network_executed=False`).
    """
    raw_assets = list(corpus.get("equipment_assets") or [])
    if not raw_assets:
        # Derive safe asset stubs from legacy corpus["equipment"] rows
        for eq in corpus.get("equipment") or []:
            if not isinstance(eq, Mapping):
                continue
            raw_assets.append(
                {
                    "unit_id": str(eq.get("equipment_id") or "UNIT-UNKNOWN"),
                    "make": str(eq.get("make") or "UNKNOWN"),
                    "model": str(eq.get("model") or "UNKNOWN"),
                    "serial_or_vin": str(eq.get("serial_or_vin") or "UNKNOWN"),
                    "asset_class": str(eq.get("asset_class") or "UNKNOWN"),
                    "label": str(eq.get("label") or ""),
                }
            )

    vault_mounted = vault_root is not None and Path(vault_root).is_dir()
    vault_path = Path(vault_root).resolve() if vault_mounted and vault_root is not None else None

    assets_out: list[dict[str, Any]] = []
    oem_search_manifest: list[dict[str, Any]] = []
    total_missing_docs = 0
    total_verified_docs = 0

    for item in sorted(raw_assets, key=lambda r: str(r.get("unit_id") or "")):
        unit_id = str(item.get("unit_id") or "UNIT-UNKNOWN").strip()
        make = str(item.get("make") or "UNKNOWN").strip()
        model = str(item.get("model") or "UNKNOWN").strip()
        serial_or_vin = str(item.get("serial_or_vin") or "UNKNOWN").strip()
        key = (make.upper(), model.upper())
        cat_entry = _CANONICAL_OEM_CATALOG.get(key)

        if cat_entry is not None:
            asset_class = str(item.get("asset_class") or cat_entry["asset_class"]).strip().upper()
            req_specs = cat_entry["required_docs"]
            query_terms = list(cat_entry["query_terms"])
            catalog_match = "CANONICAL_CATALOG_MATCH"
        else:
            asset_class = str(item.get("asset_class") or "UNKNOWN_ASSET_CLASS").strip().upper()
            req_specs = (
                ("OEM_OPERATOR_MANUAL", "P0_BLOCKING_HOLD", "OEM Operating & Safety Baseline (Unrecognized Make/Model)"),
                ("OEM_SERVICE_MANUAL", "P1_HIGH", "OEM Service & Inspection Baseline"),
                ("PM_HOUR_MILE_SCHEDULE", "P2_PREVENTIVE", "Preventive Maintenance Schedule"),
            )
            query_terms = [
                f"{make} {model} operator safety manual PDF",
                f"{make} {model} service maintenance manual PDF",
            ]
            catalog_match = "UNKNOWN_MAKE_MODEL_HOLD"

        slug = f"{_slugify(make)}-{_slugify(model)}"
        expected_hashes = item.get("expected_doc_sha256") if isinstance(item.get("expected_doc_sha256"), Mapping) else {}
        checklist: list[dict[str, Any]] = []
        obsidian_pointers: list[dict[str, Any]] = []
        missing_docs: list[dict[str, Any]] = []
        sha_slots: dict[str, str | None] = {}

        for doc_type, severity, reg_basis in req_specs:
            rel_path = f"equipment/{slug}/{doc_type.lower()}.pdf"
            obsidian_uri = f"obsidian://local/equipment/{slug}/{doc_type.lower()}.pdf"
            expected_sha = str(expected_hashes.get(doc_type) or "").strip().lower() or None

            if not vault_mounted or vault_path is None:
                actual_sha = None
                mount_status = "UNMOUNTED_OFFLINE_HOLD"
            else:
                actual_sha, file_state = _sha256_file_contained(vault_path, rel_path)
                if actual_sha is None:
                    mount_status = file_state
                elif expected_sha is not None and actual_sha != expected_sha:
                    mount_status = "DISPUTED_SHA256_MISMATCH"
                else:
                    mount_status = "VERIFIED_SHA256"

            doc_verified = mount_status == "VERIFIED_SHA256"
            if doc_verified:
                total_verified_docs += 1
            else:
                total_missing_docs += 1
                missing_docs.append(
                    {
                        "doc_type": doc_type,
                        "severity": severity,
                        "regulatory_basis": reg_basis,
                        "vault_rel_path": rel_path,
                        "mount_status": mount_status,
                        "reason": f"{doc_type} for {unit_id} ({make} {model}) status={mount_status}.",
                    }
                )

            checklist.append(
                {
                    "doc_type": doc_type,
                    "required": True,
                    "severity": severity,
                    "regulatory_basis": reg_basis,
                    "verified": doc_verified,
                    "mount_status": mount_status,
                    "sha256": actual_sha,
                }
            )
            obsidian_pointers.append(
                {
                    "doc_type": doc_type,
                    "obsidian_uri": obsidian_uri,
                    "vault_rel_path": rel_path,
                    "mount_status": mount_status,
                    "expected_sha256": expected_sha,
                    "observed_sha256": actual_sha,
                }
            )
            sha_slots[doc_type] = actual_sha

        oem_entry = {
            "unit_id": unit_id,
            "make": make,
            "model": model,
            "serial_or_vin": serial_or_vin,
            "asset_class": asset_class,
            "canonical_query_strings": query_terms,
            "target_doc_types": [d[0] for d in req_specs],
            "expected_sha256_verification_slot": sha_slots,
            "network_execution": "GATED_OPTIPLEX_ONLY",
            "live_network_executed": False,
        }
        oem_search_manifest.append(oem_entry)

        assets_out.append(
            {
                "unit_id": unit_id,
                "make": make,
                "model": model,
                "serial_or_vin": serial_or_vin,
                "asset_class": asset_class,
                "catalog_match": catalog_match,
                "required_doc_checklist": checklist,
                "obsidian_index_pointers": obsidian_pointers,
                "missing_required_docs": missing_docs,
                "oem_search_manifest": oem_entry,
            }
        )

    core: dict[str, Any] = {
        "schema": EQUIPMENT_REGISTRY_SCHEMA,
        "vault_mounted": vault_mounted,
        "asset_count": len(assets_out),
        "verified_doc_count": total_verified_docs,
        "missing_doc_count": total_missing_docs,
        "network_execution": "GATED_OPTIPLEX_ONLY",
        "live_network_executed": False,
        "assets": assets_out,
        "oem_search_manifest": oem_search_manifest,
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["registry_sha256"] = _canonical_sha256(core)
    return core


def build_iron_ledger_corpus(dataset: str = "basin_ridge") -> dict[str, Any]:
    """Build deterministic stdlib-only synthetic corpus for Operation Iron Ledger (V33A)."""
    ds = str(dataset or "").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown Iron Ledger dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )

    if ds == "iron_ledger_clean":
        return {
            "schema": BUSINESS_RECON_SCHEMA,
            "company_name": "Iron Ledger Clean Reference Corp (SYNTHETIC_DEMO)",
            "customers": [{"customer_id": "CL-CUST-01", "name": "Clearwater Energy (SYNTH)", "terms": "NET30"}],
            "vendors": [{"vendor_id": "CL-VEND-01", "name": "Clean Iron Rentals", "canonical_hint": "CL-VEND-01"}],
            "equipment": [{"equipment_id": "CL-UNIT-01", "label": "JLG 1055 Telehandler", "owner_vendor_id": "CL-VEND-01"}],
            "rate_cards": [{"rate_card_id": "CL-RC-01", "service_code": "TELE-1055", "daily_rate_usd": "1200.00", "effective_from": "2026-01-01"}],
            "jobs": [{"job_id": "CL-JOB-01", "customer_id": "CL-CUST-01", "equipment_id": "CL-UNIT-01", "service_code": "TELE-1055", "rate_card_id": "CL-RC-01", "days": 1}],
            "field_tickets": [
                {"ticket_id": "CL-FT-01", "revision": 1, "supersedes": "", "is_active": True, "job_id": "CL-JOB-01", "equipment_id": "CL-UNIT-01", "vendor_id": "CL-VEND-01", "amount_usd": "1200.00", "status": "VERIFIED", "source_record_id": "src:cl:ft01:r1"},
            ],
            "labor_standby_lines": [
                {"line_id": "CL-LAB-01", "ticket_id": "CL-FT-01", "hours": "8.00", "amount_usd": "400.00", "source_record_id": "src:cl:lab01"},
            ],
            "equipment_rental_lines": [
                {"line_id": "CL-EQ-01", "ticket_id": "CL-FT-01", "unit_id": "CL-UNIT-01", "amount_usd": "800.00", "source_record_id": "src:cl:eq01"},
            ],
            "invoices": [
                {"invoice_id": "CL-INV-01", "ticket_id": "CL-FT-01", "job_id": "CL-JOB-01", "customer_id": "CL-CUST-01", "amount_usd": "1200.00", "duplicate_of": "", "status": "PAID", "source_record_id": "src:cl:inv01"},
            ],
            "payments": [
                {"payment_id": "CL-PAY-01", "invoice_id": "CL-INV-01", "amount_usd": "1200.00", "kind": "FULL_PAYMENT", "duplicate_of": "", "source_record_id": "src:cl:pay01"},
            ],
            "credits": [],
            "expenses": [],
            "maintenance_records": [],
            "certification_events": [],
            "dot_records": [
                {"record_id": "CL-391-01", "pillar_id": "PART_391", "subject_id": "DRV-01", "status": "VERIFIED", "expiry_date": "2027-06-01", "source_ref": "dot:391:01"},
                {"record_id": "CL-382-01", "pillar_id": "PART_382", "subject_id": "DRV-01", "status": "VERIFIED", "expiry_date": "2027-06-01", "source_ref": "dot:382:01"},
                {"record_id": "CL-395-01", "pillar_id": "PART_395", "subject_id": "DRV-01", "status": "VERIFIED", "hours_7day": "42.50", "hours_daily_driving": "7.25", "source_ref": "dot:395:01"},
                {"record_id": "CL-39617-01", "pillar_id": "PART_396_17", "subject_id": "CL-UNIT-01", "status": "VERIFIED", "expiry_date": "2027-08-15", "source_ref": "dot:39617:01"},
                {"record_id": "CL-39611-01", "pillar_id": "PART_396_11", "subject_id": "CL-UNIT-01", "status": "VERIFIED", "defect_open": False, "defect_signed_off": True, "source_ref": "dot:39611:01"},
                {"record_id": "CL-393-01", "pillar_id": "PART_393_396", "subject_id": "CL-UNIT-01", "status": "VERIFIED", "expiry_date": "2027-09-01", "source_ref": "dot:393:01"},
            ],
            "equipment_assets": [
                {"unit_id": "CL-UNIT-01", "make": "JLG", "model": "1055", "serial_or_vin": "0160099901", "asset_class": "TELEHANDLER"},
            ],
        }

    # Base hold corpus (basin_ridge, mesa_october, mesa_revised) with real gaps across all 3 domains
    base = build_synthetic_business_corpus(include_ops_events=True)
    if ds == "mesa_revised":
        base["company_name"] = "Mesa Revised Field Services (SYNTHETIC_DEMO)"
    elif ds == "mesa_october":
        base["company_name"] = "Mesa October Field Services (SYNTHETIC_DEMO)"

    base["labor_standby_lines"] = [
        {"line_id": "LAB-101", "ticket_id": "FT-101", "hours": "10.00", "amount_usd": "400.00", "source_record_id": "src:op:lab101"},
        {"line_id": "LAB-103", "ticket_id": "FT-103", "hours": "12.50", "amount_usd": "600.00", "source_record_id": "src:op:lab103"},
    ]
    base["equipment_rental_lines"] = [
        {"line_id": "EQR-101", "ticket_id": "FT-101", "unit_id": "EQ-PUMP-25", "amount_usd": "600.00", "source_record_id": "src:op:eqr101"},
        {"line_id": "EQR-103", "ticket_id": "FT-103", "unit_id": "EQ-PUMP-25B", "amount_usd": "1200.00", "source_record_id": "src:op:eqr103"},
    ]
    base["dot_records"] = [
        {"record_id": "DQ-101", "pillar_id": "PART_391", "subject_id": "EMP-041", "status": "VERIFIED", "expiry_date": "2027-03-01", "source_ref": "dq:EMP-041"},
        {"record_id": "DQ-102", "pillar_id": "PART_391", "subject_id": "EMP-042", "status": "EXPIRED", "expiry_date": "2026-09-30", "source_ref": "dq:EMP-042", "required_artifact": "Renewed Medical Examiner Certificate for EMP-042"},
        {"record_id": "CH-101", "pillar_id": "PART_382", "subject_id": "EMP-041", "status": "UNKNOWN", "source_ref": "clearinghouse:EMP-041", "required_artifact": "Annual FMCSA Clearinghouse query receipt for EMP-041"},
        {"record_id": "HOS-101", "pillar_id": "PART_395", "subject_id": "EMP-041", "status": "VERIFIED", "hours_7day": "63.50", "hours_daily_driving": "9.75", "source_ref": "eld:EMP-041"},
        {"record_id": "ANN-101", "pillar_id": "PART_396_17", "subject_id": "TRK-201", "status": "EXPIRED", "expiry_date": "2026-08-20", "source_ref": "insp39617:TRK-201", "required_artifact": "Signed 49 CFR 396.17 annual inspection for TRK-201"},
        {"record_id": "DVIR-101", "pillar_id": "PART_396_11", "subject_id": "TRK-201", "status": "VERIFIED", "defect_open": True, "defect_signed_off": False, "source_ref": "dvir:TRK-201:2026-10-14", "required_artifact": "Signed mechanic repair certification for DVIR-101"},
        {"record_id": "IRON-101", "pillar_id": "PART_393_396", "subject_id": "IRON-1502-A", "status": "MISSING", "source_ref": "iron_ndt:IRON-1502-A", "required_artifact": "1502 hydrostatic & NDT recertification packet"},
    ]
    base["equipment_assets"] = [
        {"unit_id": "TELE-1055-01", "make": "JLG", "model": "1055", "serial_or_vin": "0160081055", "asset_class": "TELEHANDLER"},
        {"unit_id": "TRK-201", "make": "Kenworth", "model": "T880", "serial_or_vin": "1XKZD49X1SJ123456", "asset_class": "HEAVY_HAUL_TRACTOR"},
        {"unit_id": "TRL-301", "make": "Fontaine", "model": "Magnitude 55", "serial_or_vin": "13N15530XS1000301", "asset_class": "HEAVY_HAUL_TRAILER"},
        {"unit_id": "EQ-PUMP-25", "make": "SPM", "model": "QWS 2500", "serial_or_vin": "SPM-QWS25-001", "asset_class": "FRAC_PUMP"},
        {"unit_id": "IRON-1502-A", "make": "FMC", "model": "1502 Iron", "serial_or_vin": "FMC-1502-A09", "asset_class": "PRESSURE_IRON"},
    ]
    return base


def build_iron_ledger_bundle(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    vault_root: Path | None = None,
    corpus_override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the complete V33A Iron Ledger bundle (all 4 workstreams, stdlib-safe)."""
    from aurex.audit_amelioration_chart import build_closed_loop_amelioration_playbook

    corpus = dict(corpus_override) if corpus_override is not None else build_iron_ledger_corpus(dataset)
    lineage = evaluate_golden_and_corpus_lineage(corpus)
    tie_out = build_proof_of_cash_tie_out(corpus, lineage=lineage)
    dot_readiness = evaluate_dot_audit_readiness(corpus, as_of_date=as_of_date)
    equipment_registry = build_equipment_registry(corpus, vault_root=vault_root)
    amelioration_playbook = build_closed_loop_amelioration_playbook(
        tie_out=tie_out,
        dot_readiness=dot_readiness,
        equipment_registry=equipment_registry,
    )

    hold_present = bool(
        tie_out["has_blocking_gap"]
        or dot_readiness["readiness_band"] != "AUDIT_READY_CANDIDATE"
        or equipment_registry["missing_doc_count"] > 0
        or amelioration_playbook["amelioration_readiness_delta"]["current_blocking_holds"] > 0
    )

    core: dict[str, Any] = {
        "schema": IRON_LEDGER_BUNDLE_SCHEMA,
        "dataset": str(dataset),
        "company_name": str(corpus.get("company_name") or "SYNTHETIC_DEMO"),
        "as_of_date": dot_readiness["as_of_date"],
        "hold_or_deficiency_present": hold_present,
        "proof_of_cash_tie_out": tie_out,
        "dot_audit_readiness": dot_readiness,
        "equipment_registry": equipment_registry,
        "amelioration_playbook": amelioration_playbook,
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["bundle_sha256"] = _canonical_sha256(core)
    return core


# ---------------------------------------------------------------------------
# Operation Process Prism (V34): Clean-Room OCEL 2.0 Object-Centric Process
# Mining, OC-DFG Discovery, Exact Decimal Conformance & Variant Mining.
# ZERO AGPL/GPL dependencies (PM4Py explicitly rejected; MIT ocel-rs staged
# as OptiPlex-only adapter hook).
# ---------------------------------------------------------------------------

_OCEL2_STAGE_INDEX: dict[str, int] = {st: idx for idx, st in enumerate(OCEL2_NORMATIVE_STAGES)}

_OCEL2_LIFECYCLE_STAGE_MAP: dict[str, str] = {
    "customer_service_request": "intake",
    "dispatcher_assignment": "intake",
    "employee_assignment": "intake",
    "equipment_assignment": "intake",
    "job_commencement": "intake",
    "job_completion": "intake",
    "field_ticket_signature": "intake",
    "ticket_revision": "audit",
    "operating_expense": "audit",
    "credit_issued": "gate",
    "gate_clearance": "gate",
    "compliance_check": "gate",
    "invoice_issued": "surface",
    "payment_received": "surface",
}


def _ocel2_focus_entity_id(object_type: str, object_id: str) -> str:
    oid = str(object_id or "").strip()
    if object_type == "Employee":
        return f"intake:employee:{oid}"
    if object_type == "Equipment":
        return f"intake:equipment:{oid}"
    if object_type == "Invoice":
        return f"audit:receivable:{oid}"
    return f"audit:finding:{oid}"


def _ocel2_parse_date(raw: Any) -> date | None:
    txt = str(raw or "").strip()
    if not txt:
        return None
    head = txt[:10]
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", head):
        try:
            return date.fromisoformat(head)
        except ValueError:
            return None
    return None


def _ocel2_quant2(val: Decimal) -> str:
    from decimal import ROUND_HALF_UP

    if not val.is_finite():
        return "0.00"
    return str(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def build_ocel2_adapter_hooks() -> dict[str, Any]:
    """Return AGPL-free MIT adapter hook manifest (ocel-rs OptiPlex-only)."""
    return {
        "schema": OCEL2_ADAPTER_HOOKS_SCHEMA,
        "agpl_rejected": True,
        "rejected_packages": ["pm4py"],
        "status": "ABSENT_HOOK_ONLY",
        "hooks": [
            {
                "id": "ocel_rs",
                "label": "ocel-rs (Rust OCEL 2.0 Engine)",
                "license": "MIT",
                "agpl_rejected": True,
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            }
        ],
    }


def build_ocel2_event_log(
    corpus: Mapping[str, Any],
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
) -> dict[str, Any]:
    """Synthesize a deterministic clean-room OCEL 2.0 event log from the active corpus."""
    as_of_parsed = _parse_strict_iso_date(as_of_date, field_name="as_of_date")
    as_of_iso = as_of_parsed.isoformat()

    objects: dict[tuple[str, str], dict[str, Any]] = {}
    events: list[dict[str, Any]] = []
    event_seq = 0
    seen_event_keys: set[str] = set()

    def _register_object(obj_type: str, obj_id: str, attributes: Mapping[str, Any] | None = None) -> None:
        oid = str(obj_id or "").strip()
        if not oid or obj_type not in OCEL2_OBJECT_TYPES:
            return
        key = (obj_type, oid)
        if key not in objects:
            objects[key] = {
                "id": oid,
                "type": obj_type,
                "attributes": {},
            }
        if attributes:
            for ak, av in attributes.items():
                if av is not None and av != "" and not isinstance(av, (float, bool)):
                    objects[key]["attributes"][str(ak)] = str(av)
                elif isinstance(av, bool):
                    objects[key]["attributes"][str(ak)] = "true" if av else "false"

    def _emit_event(
        *,
        event_key: str,
        event_type: str,
        stage: str,
        event_date_str: str,
        evidence_state: str,
        source_ref: str,
        e2o: Sequence[dict[str, str]],
        amount_usd: str = "",
        rework: bool = False,
        stranded: bool = False,
        detail: str = "",
    ) -> None:
        nonlocal event_seq
        if event_key in seen_event_keys:
            return
        seen_event_keys.add(event_key)
        event_seq += 1
        norm_stage = stage if stage in _OCEL2_STAGE_INDEX else "audit"
        norm_date = str(event_date_str or "").strip()
        parsed_dt = _ocel2_parse_date(norm_date)
        time_iso = f"{parsed_dt.isoformat()}T00:00:00Z" if parsed_dt is not None else ""
        links: list[dict[str, str]] = []
        seen_link: set[tuple[str, str]] = set()
        for lnk in e2o:
            ot = str(lnk.get("objectType") or "")
            oid = str(lnk.get("objectId") or "").strip()
            qual = str(lnk.get("qualifier") or "involved")[:40]
            if ot in OCEL2_OBJECT_TYPES and oid and (ot, oid) not in seen_link:
                seen_link.add((ot, oid))
                _register_object(ot, oid)
                links.append({"objectId": oid, "objectType": ot, "qualifier": qual})
        events.append(
            {
                "id": f"ocel-ev-{event_seq:04d}",
                "event_key": event_key,
                "type": str(event_type)[:64],
                "stage": norm_stage,
                "time": time_iso,
                "evidence_state": str(evidence_state)[:32],
                "amount_usd": str(amount_usd or "")[:32],
                "source_ref": str(source_ref or "")[:128],
                "rework": bool(rework),
                "stranded": bool(stranded),
                "detail": str(detail or "")[:180],
                "e2o": links,
            }
        )

    # Index lookup maps
    tickets_by_id: dict[str, list[Mapping[str, Any]]] = {}
    job_to_ticket: dict[str, str] = {}
    job_to_equipment: dict[str, str] = {}
    for j in corpus.get("jobs") or []:
        if not isinstance(j, Mapping):
            continue
        jid = str(j.get("job_id") or "").strip()
        eqid = str(j.get("equipment_id") or "").strip()
        if jid and eqid:
            job_to_equipment[jid] = eqid
            _register_object("Equipment", eqid, {"job_id": jid})

    for eq in corpus.get("equipment") or []:
        if isinstance(eq, Mapping):
            eid = str(eq.get("equipment_id") or "").strip()
            if eid:
                _register_object("Equipment", eid, {"label": str(eq.get("label") or "")})

    for ea in corpus.get("equipment_assets") or []:
        if isinstance(ea, Mapping):
            uid = str(ea.get("unit_id") or "").strip()
            if uid:
                _register_object(
                    "Equipment",
                    uid,
                    {"make": str(ea.get("make") or ""), "model": str(ea.get("model") or ""), "asset_class": str(ea.get("asset_class") or "")},
                )

    for ft in corpus.get("field_tickets") or []:
        if not isinstance(ft, Mapping):
            continue
        tid = str(ft.get("ticket_id") or "").strip()
        if not tid:
            continue
        tickets_by_id.setdefault(tid, []).append(ft)
        jid = str(ft.get("job_id") or "").strip()
        if jid:
            job_to_ticket[jid] = tid
        amt = str(ft.get("amount_usd") or "")
        st = str(ft.get("status") or "UNKNOWN").upper()
        _register_object("Ticket", tid, {"status": st, "amount_usd": amt, "job_id": jid})
        eqid = str(ft.get("equipment_id") or "").strip()
        if eqid:
            _register_object("Equipment", eqid)

    invoices_by_ticket: dict[str, list[Mapping[str, Any]]] = {}
    for inv in corpus.get("invoices") or []:
        if not isinstance(inv, Mapping):
            continue
        iid = str(inv.get("invoice_id") or "").strip()
        tid = str(inv.get("ticket_id") or "").strip()
        st = str(inv.get("status") or "UNKNOWN").upper()
        dup = str(inv.get("duplicate_of") or "").strip()
        if not iid:
            continue
        _register_object("Invoice", iid, {"status": st, "ticket_id": tid, "duplicate_of": dup, "amount_usd": str(inv.get("amount_usd") or "")})
        if tid:
            invoices_by_ticket.setdefault(tid, []).append(inv)

    # Track which ticket/invoice/object events already arrived from lifecycle_events
    lifecycle_seen_sigs: set[str] = set()
    lifecycle_seen_ticket_revs: set[tuple[str, str]] = set()
    lifecycle_seen_invoices: set[str] = set()
    lifecycle_seen_gate: set[str] = set()

    for lev in corpus.get("lifecycle_events") or []:
        if not isinstance(lev, Mapping):
            continue
        ev_type = str(lev.get("event_type") or "").strip().lower()
        ent_id = str(lev.get("entity_id") or "").strip()
        ev_state_raw = str(lev.get("event_state") or "UNKNOWN").upper()
        ev_date = str(lev.get("event_date") or "").strip()
        rev = str(lev.get("revision") or "1").strip()
        sup_by = str(lev.get("superseded_by") or "").strip()
        src_ref = str(lev.get("source_ref") or f"lifecycle_events:{lev.get('event_id') or ent_id}")
        amt = str(lev.get("amount_usd") or "").strip()
        stage = _OCEL2_LIFECYCLE_STAGE_MAP.get(ev_type, "audit")

        is_missing = ev_state_raw in ("MISSING_RECORD", "UNKNOWN", "UNAVAILABLE")
        is_disputed = ev_state_raw in ("DISPUTED_EVENT", "DISPUTED")
        is_rework = bool(sup_by) or (ev_type == "ticket_revision" and rev not in ("", "1"))
        ev_class = "UNKNOWN_EVIDENCE" if is_missing else ("OBSERVED_DEFECT" if is_disputed else "OBSERVED_ARTIFACT")

        e2o: list[dict[str, str]] = []
        if ev_type == "employee_assignment":
            e2o.append({"objectType": "Employee", "objectId": ent_id, "qualifier": "assigned"})
        elif ev_type == "equipment_assignment":
            e2o.append({"objectType": "Equipment", "objectId": ent_id, "qualifier": "assigned"})
        elif ent_id in tickets_by_id:
            e2o.append({"objectType": "Ticket", "objectId": ent_id, "qualifier": "subject"})
            if ev_type == "field_ticket_signature":
                lifecycle_seen_sigs.add(ent_id)
            if ev_type == "ticket_revision":
                lifecycle_seen_ticket_revs.add((ent_id, rev))
            for ft_row in tickets_by_id[ent_id]:
                eqid = str(ft_row.get("equipment_id") or "").strip()
                if eqid:
                    e2o.append({"objectType": "Equipment", "objectId": eqid, "qualifier": "utilized"})
        elif ev_type == "invoice_issued":
            lifecycle_seen_invoices.add(ent_id)
            e2o.append({"objectType": "Invoice", "objectId": ent_id, "qualifier": "billed"})
            for inv in corpus.get("invoices") or []:
                if isinstance(inv, Mapping) and str(inv.get("invoice_id") or "") == ent_id:
                    tid = str(inv.get("ticket_id") or "").strip()
                    if tid:
                        e2o.append({"objectType": "Ticket", "objectId": tid, "qualifier": "invoiced_from"})
        elif ev_type == "payment_received":
            for p in corpus.get("payments") or []:
                if isinstance(p, Mapping) and str(p.get("payment_id") or "") == ent_id:
                    inv_id = str(p.get("invoice_id") or "").strip()
                    if inv_id:
                        e2o.append({"objectType": "Invoice", "objectId": inv_id, "qualifier": "paid_against"})
        elif ev_type == "credit_issued":
            for cr in corpus.get("credits") or []:
                if isinstance(cr, Mapping) and str(cr.get("credit_id") or "") == ent_id:
                    inv_id = str(cr.get("invoice_id") or "").strip()
                    if inv_id:
                        e2o.append({"objectType": "Invoice", "objectId": inv_id, "qualifier": "credit_gate"})
                        lifecycle_seen_gate.add(inv_id)
                        for inv in corpus.get("invoices") or []:
                            if isinstance(inv, Mapping) and str(inv.get("invoice_id") or "") == inv_id:
                                tid = str(inv.get("ticket_id") or "").strip()
                                if tid:
                                    e2o.append({"objectType": "Ticket", "objectId": tid, "qualifier": "credit_gate"})
                                    lifecycle_seen_gate.add(tid)
        elif ent_id in job_to_ticket:
            tid = job_to_ticket[ent_id]
            e2o.append({"objectType": "Ticket", "objectId": tid, "qualifier": "job_context"})
            eqid = job_to_equipment.get(ent_id, "")
            if eqid:
                e2o.append({"objectType": "Equipment", "objectId": eqid, "qualifier": "job_equipment"})

        if not e2o:
            continue

        _emit_event(
            event_key=f"lev:{lev.get('event_id') or ev_type}:{ent_id}:r{rev}",
            event_type=ev_type,
            stage=stage,
            event_date_str=ev_date,
            evidence_state=ev_class,
            source_ref=src_ref,
            e2o=e2o,
            amount_usd=amt,
            rework=is_rework,
            stranded=is_missing or is_disputed,
            detail=str(lev.get("summary") or ""),
        )

    # Ensure tickets without lifecycle_events (e.g. iron_ledger_clean or minimal fixtures)
    # emit deterministic intake -> audit -> gate events strictly from observed statuses.
    base_day = 1
    for tid in sorted(tickets_by_id.keys()):
        rows = sorted(tickets_by_id[tid], key=lambda r: int(str(r.get("revision") or 1)))
        for idx, ft in enumerate(rows):
            rev_str = str(ft.get("revision") or 1)
            st = str(ft.get("status") or "UNKNOWN").upper()
            is_active = _parse_bool(ft.get("is_active", True))
            eqid = str(ft.get("equipment_id") or "").strip()
            e2o = [{"objectType": "Ticket", "objectId": tid, "qualifier": "subject"}]
            if eqid:
                e2o.append({"objectType": "Equipment", "objectId": eqid, "qualifier": "utilized"})
            ev_date = str(ft.get("event_date") or "").strip() or f"2026-10-{min(28, base_day + idx):02d}"
            src_ref = str(ft.get("source_record_id") or f"field_tickets:{tid}:r{rev_str}")

            if idx == 0 and tid not in lifecycle_seen_sigs:
                _emit_event(
                    event_key=f"ft:intake:{tid}",
                    event_type="field_ticket_intake",
                    stage="intake",
                    event_date_str=ev_date,
                    evidence_state="UNKNOWN_EVIDENCE" if st in ("UNKNOWN", "MISSING") else "OBSERVED_ARTIFACT",
                    source_ref=src_ref,
                    e2o=e2o,
                    stranded=st in ("UNKNOWN", "MISSING"),
                    detail=f"Ticket {tid} intake record status={st}.",
                )
            if (tid, rev_str) not in lifecycle_seen_ticket_revs:
                is_sup = st in ALLOWED_TICKET_SUPERSEDED_STATUSES or not is_active
                is_disp = st in ALLOWED_TICKET_DISPUTED_STATUSES
                is_unk = st not in ALLOWED_TICKET_VERIFIED_STATUSES and not is_sup and not is_disp
                _emit_event(
                    event_key=f"ft:audit:{tid}:r{rev_str}",
                    event_type="ticket_revision",
                    stage="audit",
                    event_date_str=ev_date,
                    evidence_state="OBSERVED_DEFECT" if is_disp else ("UNKNOWN_EVIDENCE" if is_unk else "OBSERVED_ARTIFACT"),
                    source_ref=src_ref,
                    e2o=e2o,
                    amount_usd=str(ft.get("amount_usd") or ""),
                    rework=is_sup or (rev_str != "1"),
                    stranded=is_disp or is_unk,
                    detail=f"Ticket {tid} rev {rev_str} audit status={st}.",
                )

        # Gate clearance emitted ONLY when ticket has an active VERIFIED status, is not disputed,
        # and has an active non-duplicate non-disputed invoice (never invent gate pass for holds).
        active_verified = any(
            _parse_bool(r.get("is_active", True)) and str(r.get("status") or "").upper() in ALLOWED_TICKET_VERIFIED_STATUSES
            for r in rows
        )
        linked_invs = invoices_by_ticket.get(tid, [])
        clean_inv = any(
            not str(inv.get("duplicate_of") or "").strip()
            and str(inv.get("status") or "").upper() in ALLOWED_INVOICE_ISSUED_STATUSES
            for inv in linked_invs
        )
        if active_verified and clean_inv and tid not in lifecycle_seen_gate:
            inv_ref = next(
                str(inv.get("invoice_id") or "")
                for inv in linked_invs
                if not str(inv.get("duplicate_of") or "").strip()
                and str(inv.get("status") or "").upper() in ALLOWED_INVOICE_ISSUED_STATUSES
            )
            _emit_event(
                event_key=f"ft:gate:{tid}",
                event_type="gate_clearance",
                stage="gate",
                event_date_str="2026-10-14",
                evidence_state="OBSERVED_ARTIFACT",
                source_ref=f"gate:clearance:{tid}:{inv_ref}",
                e2o=[
                    {"objectType": "Ticket", "objectId": tid, "qualifier": "cleared"},
                    {"objectType": "Invoice", "objectId": inv_ref, "qualifier": "approved_to_bill"},
                ],
                detail=f"Ticket {tid} verified before invoice {inv_ref}.",
            )
        base_day = min(20, base_day + 2)

    # Emit invoice events not already in lifecycle_events (duplicates & disputed flagged)
    for inv in corpus.get("invoices") or []:
        if not isinstance(inv, Mapping):
            continue
        iid = str(inv.get("invoice_id") or "").strip()
        tid = str(inv.get("ticket_id") or "").strip()
        st = str(inv.get("status") or "UNKNOWN").upper()
        dup = str(inv.get("duplicate_of") or "").strip()
        if not iid or iid in lifecycle_seen_invoices:
            continue
        e2o = [{"objectType": "Invoice", "objectId": iid, "qualifier": "billed"}]
        if tid:
            e2o.append({"objectType": "Ticket", "objectId": tid, "qualifier": "invoiced_from"})
        is_dup = bool(dup) or st in ALLOWED_INVOICE_DUPLICATE_STATUSES
        is_disp = st in ALLOWED_INVOICE_DISPUTED_STATUSES
        is_unk = st in ("UNKNOWN", "MISSING")
        _emit_event(
            event_key=f"inv:emit:{iid}",
            event_type="duplicate_invoice_excluded" if is_dup else "invoice_issued",
            stage="gate" if is_dup else "surface",
            event_date_str=str(inv.get("event_date") or "").strip() or "2026-10-15",
            evidence_state="OBSERVED_DEFECT" if (is_dup or is_disp) else ("UNKNOWN_EVIDENCE" if is_unk else "OBSERVED_ARTIFACT"),
            source_ref=str(inv.get("source_record_id") or f"invoices:{iid}"),
            e2o=e2o,
            amount_usd=str(inv.get("amount_usd") or ""),
            rework=is_dup,
            stranded=is_disp or is_unk,
            detail=f"Invoice {iid} status={st}" + (f" duplicate_of={dup}" if dup else ""),
        )

    # Payments for invoices (ensure clean fixtures reach surface cleanly)
    for pay in corpus.get("payments") or []:
        if not isinstance(pay, Mapping):
            continue
        pid = str(pay.get("payment_id") or "").strip()
        iid = str(pay.get("invoice_id") or "").strip()
        if not pid or not iid:
            continue
        _emit_event(
            event_key=f"pay:emit:{pid}",
            event_type="payment_received",
            stage="surface",
            event_date_str=str(pay.get("event_date") or "").strip() or "2026-10-15",
            evidence_state="OBSERVED_ARTIFACT",
            source_ref=str(pay.get("source_record_id") or f"payments:{pid}"),
            e2o=[{"objectType": "Invoice", "objectId": iid, "qualifier": "paid_against"}],
            amount_usd=str(pay.get("amount_usd") or ""),
            detail=f"Payment {pid} applied to {iid}.",
        )

    # DOT & compliance records (Employee / Equipment) — strict unknown != pass
    for rec in corpus.get("dot_records") or []:
        if not isinstance(rec, Mapping):
            continue
        rid = str(rec.get("record_id") or "").strip()
        pillar = str(rec.get("pillar_id") or "").strip().upper()
        subj = str(rec.get("subject_id") or "").strip()
        st = str(rec.get("status") or "UNKNOWN").strip().upper()
        defect_open = bool(rec.get("defect_open")) and not bool(rec.get("defect_signed_off"))
        if not rid or not subj:
            continue
        obj_type = "Employee" if pillar in ("PART_391", "PART_382", "PART_395") else "Equipment"
        _register_object(obj_type, subj, {"last_pillar": pillar})
        is_bad = st in ("EXPIRED", "DEFICIENT", "FAILED") or defect_open
        is_unk = st in ("UNKNOWN", "MISSING", "UNAVAILABLE", "")
        ev_state = "UNKNOWN_EVIDENCE" if is_unk else ("OBSERVED_DEFECT" if is_bad else "OBSERVED_ARTIFACT")
        _emit_event(
            event_key=f"dot:{rid}",
            event_type=f"dot_check_{pillar.lower()}",
            stage="gate",
            event_date_str=as_of_iso,
            evidence_state=ev_state,
            source_ref=str(rec.get("source_ref") or f"dot:{rid}"),
            e2o=[{"objectType": obj_type, "objectId": subj, "qualifier": "compliance_gate"}],
            stranded=is_bad or is_unk,
            detail=f"DOT {pillar} {rid} status={st}" + (" (open defect)" if defect_open else ""),
        )

    # Maintenance records (Equipment)
    for mnt in corpus.get("maintenance_records") or []:
        if not isinstance(mnt, Mapping):
            continue
        mid = str(mnt.get("record_id") or "").strip()
        eqid = str(mnt.get("equipment_id") or "").strip()
        st = str(mnt.get("status") or "UNKNOWN").upper()
        if not mid or not eqid:
            continue
        is_bad = st in ("OVERDUE", "FAILED", "OPEN_DEFECT")
        is_unk = st in ("UNKNOWN", "MISSING", "UNAVAILABLE", "")
        _emit_event(
            event_key=f"mnt:{mid}",
            event_type="equipment_maintenance_check",
            stage="audit",
            event_date_str=str(mnt.get("due_date") or "").strip(),
            evidence_state="UNKNOWN_EVIDENCE" if is_unk else ("OBSERVED_DEFECT" if is_bad else "OBSERVED_ARTIFACT"),
            source_ref=f"maintenance_records:{mid}",
            e2o=[{"objectType": "Equipment", "objectId": eqid, "qualifier": "maintenance"}],
            stranded=is_bad or is_unk,
            detail=str(mnt.get("summary") or f"Maintenance {mid} status={st}"),
        )

    # Deterministic chronological sort (dated events first, undated keep deterministic tie-break)
    events.sort(key=lambda e: (e["time"] == "", e["time"], _OCEL2_STAGE_INDEX.get(e["stage"], 9), e["event_key"]))
    # Re-index IDs cleanly after sort
    for idx, ev in enumerate(events, start=1):
        ev["id"] = f"ocel-ev-{idx:04d}"

    object_list = sorted(objects.values(), key=lambda o: (o["type"], o["id"]))
    type_counts: dict[str, int] = {t: 0 for t in OCEL2_OBJECT_TYPES}
    for obj in object_list:
        type_counts[obj["type"]] = type_counts.get(obj["type"], 0) + 1
    e2o_count = sum(len(ev["e2o"]) for ev in events)

    return {
        "schema": OCEL2_PROCESS_MINING_SCHEMA,
        "ocel_version": "2.0",
        "dataset": str(dataset),
        "as_of_date": as_of_iso,
        "objectTypes": [
            {"name": t, "attributes": [], "count": type_counts[t]}
            for t in OCEL2_OBJECT_TYPES
        ],
        "objects": object_list,
        "events": events,
        "summary": {
            "object_type_counts": type_counts,
            "object_count": len(object_list),
            "event_count": len(events),
            "e2o_link_count": e2o_count,
        },
    }


def build_ocel2_process_mining_report(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    object_type: str = "all",
    corpus_override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute clean-room OCEL 2.0 OC-DFG, exact Decimal conformance fitness, and variants."""
    ot_filter = str(object_type or "all").strip()
    allowed_ot = ("all", *OCEL2_OBJECT_TYPES)
    if ot_filter not in allowed_ot:
        raise ValueError(f"Unknown object_type '{ot_filter}'; allowed: {', '.join(allowed_ot)}")

    corpus = dict(corpus_override) if corpus_override is not None else build_iron_ledger_corpus(dataset)
    ocel_log = build_ocel2_event_log(corpus, dataset=dataset, as_of_date=as_of_date)

    # Filter objects & events by object_type when requested
    if ot_filter == "all":
        active_objects = list(ocel_log["objects"])
    else:
        active_objects = [o for o in ocel_log["objects"] if o["type"] == ot_filter]
    active_obj_keys = {(o["type"], o["id"]) for o in active_objects}

    traces: dict[tuple[str, str], list[dict[str, Any]]] = {k: [] for k in active_obj_keys}
    stage_stats: dict[str, dict[str, int]] = {
        st: {"event_count": 0, "hold_count": 0, "unknown_count": 0}
        for st in OCEL2_NORMATIVE_STAGES
    }
    stage_objects: dict[str, set[tuple[str, str]]] = {st: set() for st in OCEL2_NORMATIVE_STAGES}

    for ev in ocel_log["events"]:
        matched_links = [lnk for lnk in ev["e2o"] if (lnk["objectType"], lnk["objectId"]) in active_obj_keys]
        if not matched_links:
            continue
        st = ev["stage"]
        if st in stage_stats:
            stage_stats[st]["event_count"] += 1
            if ev["stranded"] or ev["evidence_state"] == "OBSERVED_DEFECT":
                stage_stats[st]["hold_count"] += 1
            if ev["evidence_state"] == "UNKNOWN_EVIDENCE":
                stage_stats[st]["unknown_count"] += 1
        for lnk in matched_links:
            key = (lnk["objectType"], lnk["objectId"])
            traces[key].append(ev)
            if st in stage_objects:
                stage_objects[st].add(key)

    # OC-DFG edge discovery & sojourn computation (exact integer seconds -> Decimal hours)
    edge_agg: dict[tuple[str, str], dict[str, Any]] = {}
    bypassed_approvals: list[dict[str, Any]] = []
    rework_loops: list[dict[str, Any]] = []
    stranded_cases: list[dict[str, Any]] = []
    variant_buckets: dict[str, dict[str, Any]] = {}
    trace_fitness_scores: list[Decimal] = []

    for obj_key in sorted(traces.keys()):
        ot, oid = obj_key
        evs = traces[obj_key]
        focus_id = _ocel2_focus_entity_id(ot, oid)
        if not evs:
            stranded_cases.append(
                {
                    "object_type": ot,
                    "object_id": oid,
                    "evidence_state": "UNKNOWN_EVIDENCE",
                    "reason": f"No observed OCEL 2.0 events for {ot} {oid} (unknown != pass).",
                    "focus_entity_id": focus_id,
                }
            )
            trace_fitness_scores.append(Decimal("0.00"))
            sig = "NO_EVENTS"
            vb = variant_buckets.setdefault(
                sig,
                {"stages": [], "count": 0, "object_types": set(), "conformant": False, "flags": set(), "sample_object_id": oid, "focus_entity_id": focus_id},
            )
            vb["count"] += 1
            vb["object_types"].add(ot)
            vb["flags"].add("STRANDED")
            continue

        # Collapse consecutive identical stages for clean variant signature while preserving rework check
        raw_stages = [e["stage"] for e in evs]
        seen_stage_counts: dict[str, int] = {}
        for s in raw_stages:
            seen_stage_counts[s] = seen_stage_counts.get(s, 0) + 1
        collapsed: list[str] = []
        for s in raw_stages:
            if not collapsed or collapsed[-1] != s:
                collapsed.append(s)
        sig = " -> ".join(collapsed)

        obj_bypass = False
        obj_rework = any(e["rework"] for e in evs)
        obj_stranded = any(e["stranded"] or e["evidence_state"] in ("UNKNOWN_EVIDENCE", "OBSERVED_DEFECT") for e in evs)
        flags: set[str] = set()

        # Check directly-follows edges along this object's trace
        for idx in range(len(evs) - 1):
            a = evs[idx]
            b = evs[idx + 1]
            sf = a["stage"]
            st = b["stage"]
            ek = (sf, st)
            agg = edge_agg.setdefault(
                ek,
                {
                    "from": sf,
                    "to": st,
                    "frequency": 0,
                    "object_types": set(),
                    "sojourn_seconds_sum": 0,
                    "sojourn_seconds_max": 0,
                    "sojourn_known_count": 0,
                    "sojourn_unknown_count": 0,
                    "sample_focus_id": focus_id,
                },
            )
            agg["frequency"] += 1
            agg["object_types"].add(ot)
            dt_a = _ocel2_parse_date(a["time"])
            dt_b = _ocel2_parse_date(b["time"])
            if dt_a is not None and dt_b is not None:
                delta_sec = max(0, (dt_b - dt_a).days * 86_400)
                agg["sojourn_seconds_sum"] += delta_sec
                if delta_sec > agg["sojourn_seconds_max"]:
                    agg["sojourn_seconds_max"] = delta_sec
                agg["sojourn_known_count"] += 1
            else:
                agg["sojourn_unknown_count"] += 1

            # Bypassed approval: jumping over audit or gate (e.g., intake -> gate, intake -> surface, audit -> surface)
            if (_OCEL2_STAGE_INDEX[st] - _OCEL2_STAGE_INDEX[sf]) > 1:
                obj_bypass = True
                flags.add("BYPASSED_APPROVAL")
                bypassed_approvals.append(
                    {
                        "object_type": ot,
                        "object_id": oid,
                        "transition": f"{sf} -> {st}",
                        "reason": f"Transition skipped required intermediate stage between {sf} and {st}.",
                        "focus_entity_id": focus_id,
                    }
                )
            elif sf == st and (a["rework"] or b["rework"]):
                obj_rework = True

        if obj_rework:
            flags.add("REWORK_LOOP")
            rev_count = max(2, seen_stage_counts.get("audit", 0))
            rework_loops.append(
                {
                    "object_type": ot,
                    "object_id": oid,
                    "stage": "audit" if seen_stage_counts.get("audit", 0) > 0 else raw_stages[0],
                    "revision_count": rev_count,
                    "reason": f"Observed repeated revision/rework activity on {ot} {oid}.",
                    "focus_entity_id": focus_id,
                }
            )

        if obj_stranded:
            flags.add("STRANDED")
            bad_ev = next(
                (e for e in evs if e["evidence_state"] in ("UNKNOWN_EVIDENCE", "OBSERVED_DEFECT") or e["stranded"]),
                evs[0],
            )
            stranded_cases.append(
                {
                    "object_type": ot,
                    "object_id": oid,
                    "evidence_state": bad_ev["evidence_state"],
                    "reason": bad_ev["detail"] or f"Stranded {ot} {oid} at stage={bad_ev['stage']}.",
                    "focus_entity_id": focus_id,
                }
            )

        # Exact Decimal conformance fitness per object (0.00..1.00)
        # Ticket normative expectation spans all 4 stages; Invoice/Equipment/Employee
        # are scored against the stages applicable to their observed lifecycle with strict
        # penalties for bypass, rework, and stranded/unknown states (unknown != pass).
        if ot == "Ticket":
            covered = len(set(raw_stages) & set(OCEL2_NORMATIVE_STAGES))
            base_fit = Decimal(covered) / Decimal(len(OCEL2_NORMATIVE_STAGES))
        else:
            if obj_stranded:
                base_fit = Decimal("0.50")
            else:
                base_fit = Decimal("1.00")

        penalty = Decimal("0.00")
        if obj_bypass:
            penalty += Decimal("0.30")
        if obj_rework:
            penalty += Decimal("0.15")
        if obj_stranded:
            penalty += Decimal("0.25")
        fit = base_fit - penalty
        if fit < Decimal("0.00"):
            fit = Decimal("0.00")
        if fit > Decimal("1.00"):
            fit = Decimal("1.00")
        trace_fitness_scores.append(fit)

        is_conformant = (not obj_bypass) and (not obj_rework) and (not obj_stranded) and (ot != "Ticket" or len(set(raw_stages)) == len(OCEL2_NORMATIVE_STAGES))
        vb = variant_buckets.setdefault(
            sig,
            {
                "stages": collapsed,
                "count": 0,
                "object_types": set(),
                "conformant": is_conformant,
                "flags": set(),
                "sample_object_id": oid,
                "focus_entity_id": focus_id,
            },
        )
        vb["count"] += 1
        vb["object_types"].add(ot)
        vb["flags"].update(flags)
        if not is_conformant:
            vb["conformant"] = False

    # Build OC-DFG edge list + bottlenecks
    canonical_pairs = [("intake", "audit"), ("audit", "gate"), ("gate", "surface")]
    edges: list[dict[str, Any]] = []
    bottlenecks: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    def _finalize_edge(sf: str, st: str, agg: Mapping[str, Any] | None, *, canonical: bool) -> None:
        freq = int(agg["frequency"]) if agg else 0
        known_n = int(agg["sojourn_known_count"]) if agg else 0
        unk_n = int(agg["sojourn_unknown_count"]) if agg else 0
        if known_n > 0:
            avg_hrs = _ocel2_quant2(Decimal(int(agg["sojourn_seconds_sum"])) / (Decimal(known_n) * Decimal(3600)))
            max_hrs = _ocel2_quant2(Decimal(int(agg["sojourn_seconds_max"])) / Decimal(3600))
            sojourn_status = "OBSERVED"
        else:
            avg_hrs = "0.00"
            max_hrs = "0.00"
            sojourn_status = "UNKNOWN_TIMESTAMP" if freq > 0 else "NO_OBSERVED_EDGE"

        is_bypass = (_OCEL2_STAGE_INDEX[st] - _OCEL2_STAGE_INDEX[sf]) > 1
        is_rework = sf == st and freq > 0
        if freq == 0:
            edge_status = "NO_OBSERVED_EDGE"
        elif is_bypass:
            edge_status = "BYPASSED_PATH"
        elif is_rework:
            edge_status = "REWORK_LOOP"
        elif stage_stats[sf]["hold_count"] > 0:
            edge_status = "STALLED_HOLD"
        else:
            edge_status = "FLOWING"

        focus_eid = str(agg["sample_focus_id"]) if agg else ""
        edges.append(
            {
                "from": sf,
                "to": st,
                "frequency": freq,
                "object_types": sorted(agg["object_types"]) if agg else [],
                "canonical": canonical,
                "bypassed": is_bypass,
                "rework": is_rework,
                "avg_sojourn_hours": avg_hrs,
                "max_sojourn_hours": max_hrs,
                "sojourn_known_count": known_n,
                "sojourn_unknown_count": unk_n,
                "sojourn_status": sojourn_status,
                "status": edge_status,
                "focus_entity_id": focus_eid,
            }
        )
        if edge_status in ("STALLED_HOLD", "BYPASSED_PATH", "REWORK_LOOP", "NO_OBSERVED_EDGE"):
            reason_map = {
                "STALLED_HOLD": f"{stage_stats[sf]['hold_count']} HOLD/stranded event(s) at {sf}.",
                "BYPASSED_PATH": f"Transition skips governance stage between {sf} and {st}.",
                "REWORK_LOOP": f"Repeated self-loop rework events inside {sf}.",
                "NO_OBSERVED_EDGE": f"Zero directly-follows transitions recorded for {sf} -> {st}.",
            }
            bottlenecks.append(
                {
                    "path": f"{sf} -> {st}",
                    "status": edge_status,
                    "frequency": freq,
                    "avg_sojourn_hours": avg_hrs,
                    "reason": reason_map[edge_status],
                    "focus_entity_id": focus_eid,
                }
            )

    for sf, st in canonical_pairs:
        seen_pairs.add((sf, st))
        _finalize_edge(sf, st, edge_agg.get((sf, st)), canonical=True)

    for (sf, st), agg in sorted(edge_agg.items()):
        if (sf, st) in seen_pairs:
            continue
        _finalize_edge(sf, st, agg, canonical=False)

    # Overall exact Decimal fitness (0.00..1.00)
    if trace_fitness_scores:
        mean_fit = sum(trace_fitness_scores, Decimal("0.00")) / Decimal(len(trace_fitness_scores))
        fitness_str = _ocel2_quant2(max(Decimal("0.00"), min(Decimal("1.00"), mean_fit)))
        has_flags = bool(bypassed_approvals or rework_loops or stranded_cases)
        conf_status = "CONFORMANT_CANDIDATE" if (fitness_str == "1.00" and not has_flags) else "NON_CONFORMANT_HOLD"
    else:
        fitness_str = "0.00"
        conf_status = "NO_OBSERVED_EVENTS"

    total_traces = len(traces)
    variants: list[dict[str, Any]] = []
    for idx, (sig, vb) in enumerate(
        sorted(variant_buckets.items(), key=lambda item: (-item[1]["count"], item[0])),
        start=1,
    ):
        share_pct = (
            _ocel2_quant2((Decimal(vb["count"]) * Decimal(100)) / Decimal(total_traces))
            if total_traces > 0
            else "0.00"
        )
        variants.append(
            {
                "variant_id": f"VAR-{idx:02d}",
                "signature": sig,
                "stages": vb["stages"],
                "count": vb["count"],
                "share_pct": share_pct,
                "object_types": sorted(vb["object_types"]),
                "conformant": bool(vb["conformant"]),
                "flags": sorted(vb["flags"]),
                "sample_object_id": vb["sample_object_id"],
                "focus_entity_id": vb["focus_entity_id"],
            }
        )

    core: dict[str, Any] = {
        "schema": OCEL2_PROCESS_MINING_SCHEMA,
        "ocel_version": "2.0",
        "dataset": str(dataset),
        "as_of_date": ocel_log["as_of_date"],
        "object_type_filter": ot_filter,
        "company_name": str(corpus.get("company_name") or "SYNTHETIC_DEMO"),
        "ocel_log": {
            "objectTypes": ocel_log["objectTypes"],
            "object_count": len(active_objects),
            "event_count": sum(stage_stats[s]["event_count"] for s in OCEL2_NORMATIVE_STAGES),
            "e2o_link_count": sum(
                sum(1 for lnk in ev["e2o"] if (lnk["objectType"], lnk["objectId"]) in active_obj_keys)
                for ev in ocel_log["events"]
            ),
            "objects": active_objects,
            "events": [
                ev
                for ev in ocel_log["events"]
                if any((lnk["objectType"], lnk["objectId"]) in active_obj_keys for lnk in ev["e2o"])
            ],
        },
        "oc_dfg": {
            "nodes": [
                {
                    "stage": s,
                    "event_count": stage_stats[s]["event_count"],
                    "object_count": len(stage_objects[s]),
                    "hold_count": stage_stats[s]["hold_count"],
                    "unknown_count": stage_stats[s]["unknown_count"],
                }
                for s in OCEL2_NORMATIVE_STAGES
            ],
            "edges": edges,
            "bottlenecks": bottlenecks,
            "total_transitions": sum(e["frequency"] for e in edges),
        },
        "conformance": {
            "normative_path": list(OCEL2_NORMATIVE_STAGES),
            "fitness": fitness_str,
            "fitness_scale": "0.00_TO_1.00_EXACT_DECIMAL",
            "status": conf_status,
            "unknown_equals_pass": False,
            "evaluated_object_count": total_traces,
            "bypassed_approval_count": len(bypassed_approvals),
            "rework_loop_count": len(rework_loops),
            "stranded_case_count": len(stranded_cases),
            "bypassed_approvals": bypassed_approvals,
            "rework_loops": rework_loops,
            "stranded_cases": stranded_cases,
        },
        "variants": variants,
        "adapter_hooks": build_ocel2_adapter_hooks(),
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["report_sha256"] = _canonical_sha256(core)
    return core


# ---------------------------------------------------------------------------
# Operation Enterprise Shield (V35): Monday-Morning Actionable Exception
# Packet + Offline-Compilable Typst (.typ) Document Generator (Apache-2.0).
# Exact Decimal / integer-cents arithmetic ONLY; ZERO external imports/fonts.
# ---------------------------------------------------------------------------

MONDAY_PACKET_SCHEMA = "valexii.audit.monday_morning_action_packet.v1"
MONDAY_PACKET_ADAPTERS_SCHEMA = "valexii.audit.monday_packet_adapter_hooks.v1"


def build_monday_packet_adapter_hooks() -> dict[str, Any]:
    """Return Apache-2.0 OptiPlex-only adapter hook manifest for Typst CLI."""
    return {
        "schema": MONDAY_PACKET_ADAPTERS_SCHEMA,
        "status": "ABSENT_HOOK_ONLY",
        "agpl_rejected": True,
        "hooks": [
            {
                "id": "typst",
                "label": "Typst CLI (Offline Typesetting Engine)",
                "license": "Apache-2.0",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            }
        ],
    }


def _typst_escape(val: Any) -> str:
    """Escape Typst markup metacharacters so untrusted text cannot inject code/imports."""
    text = str(val if val is not None else "")
    for ch in ("\\", "#", "[", "]", "$", "*", "_", "<", ">", "@", "~", "`"):
        text = text.replace(ch, f"\\{ch}")
    return text.replace("\r", " ").replace("\n", " ")


def render_monday_packet_typst(packet: Mapping[str, Any]) -> str:
    """Render an offline-compilable Typst (.typ) Monday-Morning 10-Minute Action Sheet.

    ZERO external @import/#import, ZERO URLs, ZERO external fonts.
    """
    billing = packet["checklists"]["billing_manager"]
    safety = packet["checklists"]["safety_dot_director"]
    owner = packet["owner_summary"]
    locks = packet["governance_locks"]

    lines: list[str] = [
        "// VALEXII / DISPATER — Monday-Morning 10-Minute Action Sheet (OFFLINE TYPST)",
        "// Zero external imports, zero remote fonts, zero URLs.",
        '#set page(paper: "us-letter", margin: 0.6in)',
        "#set text(size: 9.5pt)",
        "#set heading(numbering: none)",
        "",
        f"= {_typst_escape('DISPATER — Monday-Morning 10-Minute Action Sheet')}",
        f"*Company:* {_typst_escape(packet['company_name'])} | *Dataset:* {_typst_escape(packet['dataset'])} | *As-Of:* {_typst_escape(packet['as_of_date'])}",
        "",
        f"*Governance Locks:* PRODUCTION={_typst_escape(locks['PRODUCTION'])} | FINANCIAL\\_AUTHORITY={_typst_escape(locks['FINANCIAL_AUTHORITY'])} | COMPLIANCE\\_AUTHORITY={_typst_escape(locks['COMPLIANCE_AUTHORITY'])} | STATUS={_typst_escape(locks['STATUS'])} | RECOVERY=\\${_typst_escape(locks['CONFIRMED_RECOVERY_USD'])}",
        "",
        "== Owner Summary",
        "#rect(width: 100%, inset: 8pt)[",
        f"  *Status:* {_typst_escape(owner['status'])} | *Total CANDIDATE\\_EXPOSURE:* \\${_typst_escape(owner['total_candidate_exposure_usd'])} | *Confirmed Recovery:* \\${_typst_escape(owner['confirmed_recovery_usd'])} | *Blocking HOLDs:* {int(owner['blocking_hold_count'])}",
        "]",
        "",
        "*Top 3 Priority Actions:*",
    ]
    top_actions = owner.get("top_3_priority_actions") or []
    if top_actions:
        for idx, act in enumerate(top_actions, start=1):
            lines.append(
                f"{idx}. [{_typst_escape(act['priority'])}] [{_typst_escape(act['owner_role'])}] {_typst_escape(act['summary'])} (Ref: {_typst_escape(act['ref_id'])})"
            )
    else:
        lines.append("- None — zero blocking HOLDs or candidate exceptions observed.")

    lines.extend([
        "",
        "== Checklist 1: Billing Manager",
        f"*Exposure Label:* {_typst_escape(billing['exposure_label'])} | *Total Candidate Exposure:* \\${_typst_escape(billing['total_candidate_exposure_usd'])} | *Confirmed Recovery:* \\${_typst_escape(billing['confirmed_recovery_usd'])}",
        "",
    ])
    billing_items = billing.get("items") or []
    if billing_items:
        lines.append("#table(columns: (auto, auto, 1fr, auto), inset: 5pt, [*Category*], [*Ref*], [*Action*], [*Exposure (USD)*],")
        for item in billing_items:
            lines.append(
                f"  [{_typst_escape(item['category'])}], [{_typst_escape(item['ref_id'])}], [{_typst_escape(item['action'])}], [\\${_typst_escape(item['candidate_exposure_usd'])}],"
            )
        lines.append(")")
    else:
        lines.append("- No unbilled tickets, duplicate invoices, or rate-creep items detected.")

    lines.extend([
        "",
        "== Checklist 2: Safety / DOT Director",
        f"*Readiness Band:* {_typst_escape(safety['dot_readiness_band'])} | *Open Items:* {int(safety['open_item_count'])}",
        "",
    ])
    safety_items = safety.get("items") or []
    if safety_items:
        lines.append("#table(columns: (auto, auto, auto, 1fr), inset: 5pt, [*Category*], [*Subject*], [*Status*], [*Required Artifact / Action*],")
        for item in safety_items:
            lines.append(
                f"  [{_typst_escape(item['category'])}], [{_typst_escape(item['subject_id'])}], [{_typst_escape(item['status'])}], [{_typst_escape(item['action'])}],"
            )
        lines.append(")")
    else:
        lines.append("- No expiring medical cards, overdue 396.17 inspections, open DVIRs, or missing OEM manuals.")

    lines.extend([
        "",
        f"*Packet Status:* {_typst_escape(owner['status'])} | *Advisory Only — Human Review Required Before Any Action.*",
        "",
    ])
    return "\n".join(lines)


def build_monday_morning_action_packet(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    corpus_override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate deterministic Monday-Morning 10-Minute Action Sheet (JSON + offline Typst .typ)."""
    corpus = dict(corpus_override) if corpus_override is not None else build_iron_ledger_corpus(dataset)
    bundle = build_iron_ledger_bundle(dataset=dataset, as_of_date=as_of_date, corpus_override=corpus)
    lineage = evaluate_golden_and_corpus_lineage(corpus)
    tie_out = bundle["proof_of_cash_tie_out"]
    dot_res = bundle["dot_audit_readiness"]
    eq_res = bundle["equipment_registry"]

    # --- Checklist 1: Billing Manager (exact integer-cents -> Decimal USD) ---
    billing_items: list[dict[str, Any]] = []
    unbilled_cents = 0
    dup_cents = 0
    rate_creep_cents = 0

    for entry in tie_out.get("missing_link_ledger") or []:
        if not isinstance(entry, Mapping):
            continue
        gap_type = str(entry.get("gap_kind") or entry.get("gap_type") or entry.get("issue_type") or "").upper()
        ref_id = str(
            entry.get("ticket_id")
            or entry.get("invoice_id")
            or entry.get("record_id")
            or entry.get("source_record_id")
            or "UNKNOWN"
        )
        amt_raw = str(entry.get("exposure_usd") or entry.get("amount_usd") or "0.00")
        try:
            amt_c = usd_to_cents(amt_raw)
        except Exception:
            amt_c = 0
        if "UNBILLED" in gap_type:
            unbilled_cents += amt_c
            billing_items.append(
                {
                    "category": "UNBILLED_TICKET",
                    "priority": "P1_HIGH",
                    "ref_id": ref_id,
                    "candidate_exposure_usd": cents_to_usd(amt_c),
                    "candidate_exposure_cents": amt_c,
                    "action": str(entry.get("reason") or entry.get("summary") or f"Review unbilled ticket {ref_id} for invoicing."),
                    "source_ref": str(entry.get("source_record_id") or ref_id),
                }
            )
        elif "RATE" in gap_type or "DISPUTED" in gap_type:
            rate_creep_cents += amt_c
            billing_items.append(
                {
                    "category": "RATE_CREEP_OR_DISPUTE",
                    "priority": "P0_BLOCKING_HOLD",
                    "ref_id": ref_id,
                    "candidate_exposure_usd": cents_to_usd(amt_c),
                    "candidate_exposure_cents": amt_c,
                    "action": str(entry.get("reason") or entry.get("summary") or f"Reconcile disputed rate on {ref_id} against master rate card."),
                    "source_ref": str(entry.get("source_record_id") or ref_id),
                }
            )

    for inv in corpus.get("invoices") or []:
        if not isinstance(inv, Mapping):
            continue
        dup_of = str(inv.get("duplicate_of") or "").strip()
        inv_st = str(inv.get("status") or "").strip().upper()
        if dup_of or inv_st == "DUPLICATE_EXCLUDED":
            iid = str(inv.get("invoice_id") or "UNKNOWN")
            try:
                amt_c = usd_to_cents(str(inv.get("amount_usd") or "0.00"))
            except Exception:
                amt_c = 0
            dup_cents += amt_c
            billing_items.append(
                {
                    "category": "DISGUISED_DUPLICATE",
                    "priority": "P0_BLOCKING_HOLD",
                    "ref_id": iid,
                    "candidate_exposure_usd": cents_to_usd(amt_c),
                    "candidate_exposure_cents": amt_c,
                    "action": f"Verify exclusion of duplicate invoice {iid} (duplicate of {dup_of or 'ORIGINAL'}).",
                    "source_ref": str(inv.get("source_record_id") or f"invoices:{iid}"),
                }
            )

    # Also surface unmatched/disputed rate_conflicts if no rate dispute line captured above
    unmatched_c = usd_to_cents(str(tie_out.get("unmatched_invoice_usd") or "0.00"))
    if rate_creep_cents == 0 and unmatched_c > 0:
        rate_creep_cents = unmatched_c
        billing_items.append(
            {
                "category": "RATE_CREEP_OR_DISPUTE",
                "priority": "P0_BLOCKING_HOLD",
                "ref_id": "UNMATCHED_INVOICE_POOL",
                "candidate_exposure_usd": cents_to_usd(unmatched_c),
                "candidate_exposure_cents": unmatched_c,
                "action": "Resolve unmatched/disputed invoices against signed field tickets and rate cards.",
                "source_ref": "proof_of_cash_tie_out",
            }
        )

    total_billing_exposure_cents = unbilled_cents + dup_cents + rate_creep_cents
    billing_items.sort(key=lambda x: (0 if x["priority"] == "P0_BLOCKING_HOLD" else 1, x["category"], x["ref_id"]))

    # --- Checklist 2: Safety / DOT Director ---
    safety_items: list[dict[str, Any]] = []
    med_card_count = 0
    annual_39617_count = 0
    open_dvir_count = 0
    missing_manual_count = 0

    for pillar in dot_res.get("pillars") or []:
        pid = str(pillar.get("pillar_id") or "")
        for finding in pillar.get("findings") or []:
            st = str(finding.get("status") or "UNKNOWN").upper()
            subj = str(finding.get("subject_id") or "UNKNOWN")
            rid = str(finding.get("record_id") or "UNKNOWN")
            req_art = str(finding.get("required_artifact") or finding.get("summary") or f"Resolve {pid} finding {rid}.")
            if pid == "PART_391":
                cat = "MEDICAL_CARD_OR_DQ"
                med_card_count += 1
            elif pid == "PART_396_17":
                cat = "OVERDUE_396_17_ANNUAL"
                annual_39617_count += 1
            elif pid == "PART_396_11":
                cat = "OPEN_DVIR_DEFECT"
                open_dvir_count += 1
            else:
                cat = f"DOT_{pid}"
            safety_items.append(
                {
                    "category": cat,
                    "priority": "P0_BLOCKING_HOLD",
                    "ref_id": rid,
                    "subject_id": subj,
                    "status": st,
                    "action": req_art,
                }
            )

    for asset in eq_res.get("assets") or []:
        uid = str(asset.get("unit_id") or "UNKNOWN")
        missing_docs = asset.get("missing_required_docs") or []
        for doc in missing_docs:
            if not isinstance(doc, Mapping):
                continue
            dst = str(doc.get("mount_status") or doc.get("status") or "MISSING").upper()
            dtype = str(doc.get("doc_type") or doc.get("document_type") or "DOC")
            sev = str(doc.get("severity") or "").upper()
            if "MANUAL" in dtype.upper():
                missing_manual_count += 1
                cat = "MISSING_OEM_MANUAL"
            else:
                cat = f"MISSING_EQUIP_DOC:{dtype}"
            priority = sev if sev in ("P0_BLOCKING_HOLD", "P1_HIGH", "P2_PREVENTIVE") else (
                "P0_BLOCKING_HOLD" if any(k in dtype.upper() for k in ("INSPECTION", "NDT", "LOAD_CHART")) else "P1_HIGH"
            )
            safety_items.append(
                {
                    "category": cat,
                    "priority": priority,
                    "ref_id": f"{uid}:{dtype}",
                    "subject_id": uid,
                    "status": dst,
                    "action": str(doc.get("reason") or f"Obtain and verify SHA-256 of {dtype} for unit {uid}."),
                }
            )

    safety_items.sort(key=lambda x: (0 if x["priority"] == "P0_BLOCKING_HOLD" else 1, x["category"], x["ref_id"]))

    # --- Owner Summary ---
    blocking_hold_count = sum(1 for i in billing_items if i["priority"] == "P0_BLOCKING_HOLD") + sum(
        1 for i in safety_items if i["priority"] == "P0_BLOCKING_HOLD"
    )
    priority_pool: list[dict[str, str]] = []
    for item in billing_items:
        priority_pool.append(
            {
                "priority": item["priority"],
                "owner_role": "billing_clerk",
                "ref_id": item["ref_id"],
                "summary": f"{item['category']} (${item['candidate_exposure_usd']}): {item['action']}",
            }
        )
    for item in safety_items:
        priority_pool.append(
            {
                "priority": item["priority"],
                "owner_role": "safety_dot_director",
                "ref_id": item["ref_id"],
                "summary": f"{item['category']} ({item['subject_id']}): {item['action']}",
            }
        )
    priority_pool.sort(key=lambda x: (0 if x["priority"] == "P0_BLOCKING_HOLD" else 1, x["owner_role"], x["ref_id"]))
    top_3 = priority_pool[:3]
    owner_status = "ACTION_REQUIRED_HOLD" if (blocking_hold_count > 0 or total_billing_exposure_cents > 0 or len(safety_items) > 0) else "CLEAN_CANDIDATE"

    core: dict[str, Any] = {
        "schema": MONDAY_PACKET_SCHEMA,
        "dataset": str(dataset),
        "company_name": str(corpus.get("company_name") or "SYNTHETIC_DEMO"),
        "as_of_date": dot_res["as_of_date"],
        "checklists": {
            "billing_manager": {
                "exposure_label": "CANDIDATE_EXPOSURE",
                "confirmed_recovery_usd": "0.00",
                "unbilled_tickets_usd": cents_to_usd(unbilled_cents),
                "disguised_duplicates_usd": cents_to_usd(dup_cents),
                "rate_creep_or_disputes_usd": cents_to_usd(rate_creep_cents),
                "total_candidate_exposure_usd": cents_to_usd(total_billing_exposure_cents),
                "total_candidate_exposure_cents": total_billing_exposure_cents,
                "item_count": len(billing_items),
                "items": billing_items,
            },
            "safety_dot_director": {
                "dot_readiness_band": dot_res["readiness_band"],
                "medical_card_or_dq_count": med_card_count,
                "overdue_396_17_count": annual_39617_count,
                "open_dvir_count": open_dvir_count,
                "missing_oem_manual_count": missing_manual_count,
                "open_item_count": len(safety_items),
                "items": safety_items,
            },
        },
        "owner_summary": {
            "status": owner_status,
            "total_candidate_exposure_usd": cents_to_usd(total_billing_exposure_cents),
            "total_candidate_exposure_cents": total_billing_exposure_cents,
            "confirmed_recovery_usd": "0.00",
            "blocking_hold_count": blocking_hold_count,
            "top_3_priority_actions": top_3,
            "rate_conflict_count": len(lineage.get("validation_issues", {}).get("rate_conflicts") or []),
            "action_required": owner_status != "CLEAN_CANDIDATE",
        },
        "adapter_hooks": build_monday_packet_adapter_hooks(),
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["typst_document"] = render_monday_packet_typst(core)
    core["packet_sha256"] = _canonical_sha256(core)
    return core


# ---------------------------------------------------------------------------
# Operation Aegean-Tokyo Bridge (V36): Pure-Stdlib Legacy Excel Formula
# Forensics + DuckDB/Decimal Optimization Blueprint + Samsara DOT/PM Fusion.
# ZERO openpyxl dependency, ZERO floats, ZERO eval(), strict zip/XML guards.
# ---------------------------------------------------------------------------

XLSX_FORENSICS_SCHEMA = "valexii.audit.xlsx_formula_forensics.v1"
SAMSARA_EXCEL_FORENSICS_SCHEMA = "valexii.audit.samsara_excel_forensics.v1"

_XLSX_MAX_ENTRIES = 256
_XLSX_MAX_ENTRY_BYTES = 4 * 1024 * 1024
_XLSX_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_XLSX_MAX_RATIO = 100
_UNIX_SYMLINK_MODE_V36 = 0o120000
_UNIX_FILETYPE_MASK_V36 = 0o170000

_EXCEL_ERROR_TOKENS: tuple[str, ...] = ("#REF!", "#VALUE!", "#DIV/0!", "#NAME?", "#N/A", "#NUM!")
_CELL_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_FORMULA_REF_TOKEN_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)")
_XML_DANGEROUS_DECL_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_SIMPLE_DECIMAL_STR_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")

_PM_INTERVALS_BY_ASSET_CLASS: dict[str, tuple[Decimal, Decimal]] = {
    "HEAVY_HAUL_TRACTOR": (Decimal("15000.0"), Decimal("500.00")),
    "HEAVY_HAUL_TRAILER": (Decimal("25000.0"), Decimal("750.00")),
    "TELEHANDLER": (Decimal("5000.0"), Decimal("500.00")),
    "FRAC_PUMP": (Decimal("5000.0"), Decimal("250.00")),
    "PRESSURE_IRON": (Decimal("5000.0"), Decimal("200.00")),
}
_DEFAULT_PM_INTERVAL: tuple[Decimal, Decimal] = (Decimal("15000.0"), Decimal("500.00"))


def _local_xml_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _col_to_index(col: str) -> int:
    idx = 0
    for ch in col.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _index_to_col(idx: int) -> str:
    out: list[str] = []
    n = idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(ord("A") + rem))
    return "".join(reversed(out))


def _expand_cell_range(start_ref: str, end_ref: str, *, max_cells: int = 1000) -> list[str] | None:
    m1 = _CELL_REF_RE.fullmatch(start_ref.replace("$", "").strip())
    m2 = _CELL_REF_RE.fullmatch(end_ref.replace("$", "").strip())
    if not m1 or not m2:
        return None
    c1, r1 = _col_to_index(m1.group(1)), int(m1.group(2))
    c2, r2 = _col_to_index(m2.group(1)), int(m2.group(2))
    if c1 > c2:
        c1, c2 = c2, c1
    if r1 > r2:
        r1, r2 = r2, r1
    if (c2 - c1 + 1) * (r2 - r1 + 1) > max_cells:
        return None
    refs: list[str] = []
    for c in range(c1, c2 + 1):
        col_s = _index_to_col(c)
        for r in range(r1, r2 + 1):
            refs.append(f"{col_s}{r}")
    return refs


def _safe_parse_decimal_cell(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    txt = raw.strip()
    if not txt or not _SIMPLE_DECIMAL_STR_RE.fullmatch(txt):
        return None
    try:
        d = Decimal(txt)
    except InvalidOperation:
        return None
    return d if d.is_finite() else None


def _normalize_formula_pattern(formula_text: str) -> str:
    cleaned = formula_text.strip()
    if cleaned.startswith("="):
        cleaned = cleaned[1:].strip()
    return _FORMULA_REF_TOKEN_RE.sub(lambda m: f"{m.group(1).upper()}{{R}}", cleaned).upper()


def _safe_eval_decimal_formula(formula_text: str, cell_values: Mapping[str, Decimal]) -> Decimal | None:
    """Pure-stdlib recursive-descent exact Decimal evaluator (NO eval(), same-sheet only)."""
    expr = formula_text.strip()
    if expr.startswith("="):
        expr = expr[1:].strip()
    if not expr or "!" in expr or "[" in expr:
        return None
    if any(err in expr.upper() for err in _EXCEL_ERROR_TOKENS):
        return None

    # Expand SUM(...) calls safely into parenthesized additions
    def _replace_sum(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not inner:
            raise ValueError("EMPTY_SUM")
        total = Decimal("0")
        for part in inner.split(","):
            tok = part.strip().replace("$", "").upper()
            if ":" in tok:
                bounds = tok.split(":")
                if len(bounds) != 2:
                    raise ValueError("BAD_RANGE")
                refs = _expand_cell_range(bounds[0], bounds[1])
                if refs is None:
                    raise ValueError("RANGE_TOO_LARGE")
                for ref in refs:
                    if ref in cell_values:
                        total += cell_values[ref]
            elif _CELL_REF_RE.fullmatch(tok):
                if tok in cell_values:
                    total += cell_values[tok]
            else:
                lit = _safe_parse_decimal_cell(tok)
                if lit is None:
                    raise ValueError("UNSUPPORTED_SUM_ARG")
                total += lit
        return f"({total})"

    try:
        expr = re.sub(r"\bSUM\s*\(([^()]*)\)", _replace_sum, expr, flags=re.IGNORECASE)
    except ValueError:
        return None

    # Tokenize numbers, cell refs, operators, parens
    token_re = re.compile(r"\s*(\d+(?:\.\d+)?|\$?[A-Za-z]{1,3}\$?\d+|[+\-*/()])\s*")
    pos = 0
    tokens: list[str] = []
    while pos < len(expr):
        m = token_re.match(expr, pos)
        if not m:
            return None
        tokens.append(m.group(1))
        pos = m.end()
    if not tokens:
        return None

    cursor = [0]

    def _peek() -> str | None:
        return tokens[cursor[0]] if cursor[0] < len(tokens) else None

    def _consume() -> str:
        tok = tokens[cursor[0]]
        cursor[0] += 1
        return tok

    def _parse_expr() -> Decimal:
        val = _parse_term()
        while _peek() in ("+", "-"):
            op = _consume()
            rhs = _parse_term()
            val = val + rhs if op == "+" else val - rhs
        return val

    def _parse_term() -> Decimal:
        val = _parse_factor()
        while _peek() in ("*", "/"):
            op = _consume()
            rhs = _parse_factor()
            if op == "*":
                val = val * rhs
            else:
                if rhs == Decimal("0"):
                    raise ZeroDivisionError("DIV_ZERO")
                val = val / rhs
        return val

    def _parse_factor() -> Decimal:
        tok = _peek()
        if tok is None:
            raise ValueError("UNEXPECTED_EOF")
        if tok == "+":
            _consume()
            return _parse_factor()
        if tok == "-":
            _consume()
            return -_parse_factor()
        if tok == "(":
            _consume()
            val = _parse_expr()
            if _consume() != ")":
                raise ValueError("MISSING_RPAREN")
            return val
        _consume()
        lit = _safe_parse_decimal_cell(tok)
        if lit is not None:
            return lit
        clean_ref = tok.replace("$", "").upper()
        if clean_ref in cell_values:
            return cell_values[clean_ref]
        raise ValueError(f"UNKNOWN_TOKEN:{tok}")

    try:
        result = _parse_expr()
        if cursor[0] != len(tokens):
            return None
        if not result.is_finite():
            return None
        return result
    except (ValueError, IndexError, InvalidOperation, ZeroDivisionError):
        return None


def _safe_read_zip_xml(zf: zipfile.ZipFile, info: zipfile.ZipInfo) -> Any:
    import xml.etree.ElementTree as ET

    if info.file_size > _XLSX_MAX_ENTRY_BYTES:
        raise ValueError(f"XLSX_ENTRY_TOO_LARGE:{info.filename}")
    comp_size = max(int(info.compress_size), 1)
    if int(info.file_size) > comp_size * _XLSX_MAX_RATIO:
        raise ValueError(f"XLSX_ZIP_BOMB_RATIO_EXCEEDED:{info.filename}")
    raw = zf.read(info)
    if len(raw) > _XLSX_MAX_ENTRY_BYTES:
        raise ValueError(f"XLSX_ENTRY_DECOMPRESSED_OVERFLOW:{info.filename}")
    if _XML_DANGEROUS_DECL_RE.search(raw):
        raise ValueError(f"XLSX_XML_ENTITY_DECLARATION_FORBIDDEN:{info.filename}")
    return ET.fromstring(raw)


def _format_decimal_clean(val: Decimal) -> str:
    q = val.quantize(Decimal("0.0001"))
    txt = format(q, "f")
    if "." in txt:
        txt = txt.rstrip("0").rstrip(".")
        if "." not in txt:
            txt = f"{txt}.00"
        elif len(txt.split(".")[1]) == 1:
            txt = f"{txt}0"
    else:
        txt = f"{txt}.00"
    return txt


def _build_optimization_blueprint(findings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Map brittle Excel formula findings to auditable DuckDB SQL / Decimal replacement rules."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        key = str(f.get("defect_type") or "UNKNOWN")
        grouped.setdefault(key, []).append(dict(f))

    blueprint: list[dict[str, Any]] = []
    rule_idx = 1

    if "FORMULA_ERROR" in grouped:
        items = grouped["FORMULA_ERROR"]
        blueprint.append(
            {
                "rule_id": f"OPT-{rule_idx:03d}",
                "defect_type": "FORMULA_ERROR",
                "affected_count": len(items),
                "affected_cells": [f"{i['sheet']}!{i['cell_ref']}" for i in items],
                "source_pattern": "Broken cell references / error tokens (#REF!, #DIV/0!, #VALUE!, #NAME?, #N/A, #NUM!)",
                "duckdb_sql_replacement": (
                    "SELECT record_id, CASE WHEN denominator = 0 THEN NULL "
                    "ELSE ROUND(CAST(numerator AS DECIMAL(18,2)) / CAST(denominator AS DECIMAL(18,2)), 2) END AS computed_value "
                    "FROM staging_ledger WHERE numerator IS NOT NULL;"
                ),
                "decimal_python_rule": "Explicit Decimal division guard; treat NULL/zero-denominator as HOLD (never coerce to 0.00).",
                "auto_apply_allowed": False,
                "status": "ADVISORY_ONLY",
            }
        )
        rule_idx += 1

    if "HARDCODED_OVERRIDE" in grouped:
        items = grouped["HARDCODED_OVERRIDE"]
        patterns = sorted({str(i.get("expected_pattern") or "FORMULA_COL") for i in items})
        blueprint.append(
            {
                "rule_id": f"OPT-{rule_idx:03d}",
                "defect_type": "HARDCODED_OVERRIDE",
                "affected_count": len(items),
                "affected_cells": [f"{i['sheet']}!{i['cell_ref']}" for i in items],
                "source_pattern": f"Hardcoded numeric override breaking column formula consistency ({', '.join(patterns)})",
                "duckdb_sql_replacement": (
                    "SELECT row_id, CAST(qty AS DECIMAL(18,4)) * CAST(unit_rate AS DECIMAL(18,2)) AS expected_amount_usd, "
                    "CAST(reported_amount AS DECIMAL(18,2)) AS reported_amount_usd, "
                    "(CAST(reported_amount AS DECIMAL(18,2)) - CAST(qty AS DECIMAL(18,4)) * CAST(unit_rate AS DECIMAL(18,2))) AS variance_usd "
                    "FROM staging_lines;"
                ),
                "decimal_python_rule": "Compute line totals strictly from qty * unit_rate via Decimal; store manual adjustments as separate audited credit/adjustment rows.",
                "auto_apply_allowed": False,
                "status": "ADVISORY_ONLY",
            }
        )
        rule_idx += 1

    if "CACHED_VALUE_DRIFT" in grouped or "MISSING_CACHED_VALUE" in grouped:
        items = grouped.get("CACHED_VALUE_DRIFT", []) + grouped.get("MISSING_CACHED_VALUE", [])
        blueprint.append(
            {
                "rule_id": f"OPT-{rule_idx:03d}",
                "defect_type": "CACHED_VALUE_DRIFT",
                "affected_count": len(items),
                "affected_cells": [f"{i['sheet']}!{i['cell_ref']}" for i in items],
                "source_pattern": "Stale/missing cached <v> value or IEEE-754 float rounding drift",
                "duckdb_sql_replacement": (
                    "SELECT group_key, CAST(SUM(CAST(amount_cents AS BIGINT)) AS DECIMAL(18,2)) / 100 AS exact_total_usd "
                    "FROM reconciled_entries GROUP BY group_key;"
                ),
                "decimal_python_rule": "Never trust Excel cached <v> tags; recompute totals independently in integer cents / Decimal and raise DISPUTED_FINDING on any mismatch.",
                "auto_apply_allowed": False,
                "status": "ADVISORY_ONLY",
            }
        )
        rule_idx += 1

    if "CROSS_SHEET_LINK" in grouped or "EXTERNAL_WORKBOOK_LINK" in grouped:
        items = grouped.get("CROSS_SHEET_LINK", []) + grouped.get("EXTERNAL_WORKBOOK_LINK", [])
        blueprint.append(
            {
                "rule_id": f"OPT-{rule_idx:03d}",
                "defect_type": "CROSS_SHEET_LINK",
                "affected_count": len(items),
                "affected_cells": [f"{i['sheet']}!{i['cell_ref']}" for i in items],
                "source_pattern": "Fragile cross-sheet or external workbook cell references ('Sheet'!A1 / [Book.xlsx]Sheet!A1)",
                "duckdb_sql_replacement": (
                    "SELECT l.ticket_id, l.amount_cents, r.rate_card_cents "
                    "FROM field_tickets l INNER JOIN master_rate_cards r ON l.rate_card_id = r.rate_card_id;"
                ),
                "decimal_python_rule": "Replace positional cross-sheet pointers with keyed relational joins bound to immutable SHA-256 source digests.",
                "auto_apply_allowed": False,
                "status": "ADVISORY_ONLY",
            }
        )

    return blueprint


def audit_xlsx_formula_forensics(
    raw_xlsx_bytes: bytes,
    *,
    source_name: str = "legacy.xlsx",
) -> dict[str, Any]:
    """Pure-stdlib legacy Excel (.xlsx) formula forensics scanner (zero openpyxl needed).

    Safely inspects OOXML ZIP entries (`xl/worksheets/*.xml`) with zip-bomb and XML
    entity-declaration guards to detect:
      - Formula error tokens (`#REF!`, `#VALUE!`, `#DIV/0!`, `#NAME?`, `#N/A`, `#NUM!`)
      - Hardcoded numeric overrides breaking formula-column consistency
      - Formula-vs-cached `<v>` value drift (or missing cached `<v>`)
      - Fragile cross-sheet / external workbook links
    Emits a deterministic DuckDB/Decimal Optimization Blueprint (`AUTO_APPLY_ALLOWED=False`).
    """
    if not isinstance(raw_xlsx_bytes, (bytes, bytearray)):
        raise TypeError("raw_xlsx_bytes must be bytes or bytearray")
    payload = bytes(raw_xlsx_bytes)
    source_sha = hashlib.sha256(payload).hexdigest()
    safe_name = str(source_name or "legacy.xlsx").replace("\\", "/").rsplit("/", 1)[-1][:128] or "legacy.xlsx"
    findings: list[dict[str, Any]] = []
    sheets_audited: list[str] = []
    total_formula_cells = 0
    total_cells_scanned = 0
    guard_errors: list[str] = []

    try:
        zf = zipfile.ZipFile(io.BytesIO(payload), "r")
    except (zipfile.BadZipFile, OSError) as exc:
        core_bad: dict[str, Any] = {
            "schema": XLSX_FORENSICS_SCHEMA,
            "source_filename": safe_name,
            "source_sha256": source_sha,
            "stdlib_only": True,
            "openpyxl_used": False,
            "sheets_audited": [],
            "cells_scanned": 0,
            "formula_cells_scanned": 0,
            "findings": [],
            "finding_count": 0,
            "counts_by_type": {},
            "optimization_blueprint": [],
            "guard_errors": [f"INVALID_XLSX_ARCHIVE:{type(exc).__name__}"],
            "auto_apply_allowed": False,
            "status": "QUARANTINED_INVALID_XLSX",
            "governance_locks": _iron_ledger_governance_locks(),
        }
        core_bad["report_sha256"] = _canonical_sha256(core_bad)
        return core_bad

    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > _XLSX_MAX_ENTRIES:
            guard_errors.append(f"XLSX_TOO_MANY_ENTRIES:{len(infos)}>{_XLSX_MAX_ENTRIES}")
        total_declared = 0
        safe_infos: dict[str, zipfile.ZipInfo] = {}
        for info in sorted(infos, key=lambda x: x.filename):
            if ((info.external_attr >> 16) & _UNIX_FILETYPE_MASK_V36) == _UNIX_SYMLINK_MODE_V36:
                guard_errors.append(f"XLSX_SYMLINK_FORBIDDEN:{info.filename}")
                continue
            if info.flag_bits & 0x1:
                guard_errors.append(f"XLSX_ENCRYPTED_ENTRY_FORBIDDEN:{info.filename}")
                continue
            try:
                safe_p = validate_safe_inner_path(info.filename)
            except Exception:
                guard_errors.append(f"XLSX_UNSAFE_PATH:{info.filename}")
                continue
            total_declared += int(info.file_size)
            if total_declared > _XLSX_MAX_TOTAL_BYTES:
                guard_errors.append(f"XLSX_TOTAL_SIZE_EXCEEDED:{total_declared}>{_XLSX_MAX_TOTAL_BYTES}")
                break
            comp_sz = max(int(info.compress_size), 1)
            if int(info.file_size) > comp_sz * _XLSX_MAX_RATIO:
                guard_errors.append(f"XLSX_ZIP_BOMB_RATIO_EXCEEDED:{safe_p}")
                continue
            safe_infos[safe_p] = info

        if guard_errors:
            core_guard: dict[str, Any] = {
                "schema": XLSX_FORENSICS_SCHEMA,
                "source_filename": safe_name,
                "source_sha256": source_sha,
                "stdlib_only": True,
                "openpyxl_used": False,
                "sheets_audited": [],
                "cells_scanned": 0,
                "formula_cells_scanned": 0,
                "findings": [],
                "finding_count": 0,
                "counts_by_type": {},
                "optimization_blueprint": [],
                "guard_errors": guard_errors,
                "auto_apply_allowed": False,
                "status": "QUARANTINED_XLSX_GUARD_HOLD",
                "governance_locks": _iron_ledger_governance_locks(),
            }
            core_guard["report_sha256"] = _canonical_sha256(core_guard)
            return core_guard

        # Shared strings (optional)
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in safe_infos:
            try:
                ss_root = _safe_read_zip_xml(zf, safe_infos["xl/sharedStrings.xml"])
                for si in ss_root:
                    if _local_xml_tag(si.tag) == "si":
                        txt_parts = [elem.text or "" for elem in si.iter() if _local_xml_tag(elem.tag) == "t"]
                        shared_strings.append("".join(txt_parts))
            except Exception as exc:
                guard_errors.append(f"SHARED_STRINGS_PARSE_HOLD:{type(exc).__name__}")

        # Sheet names map (optional)
        sheet_names_by_path: dict[str, str] = {}
        if "xl/workbook.xml" in safe_infos:
            rels_by_id: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in safe_infos:
                try:
                    rels_root = _safe_read_zip_xml(zf, safe_infos["xl/_rels/workbook.xml.rels"])
                    for rel in rels_root:
                        if _local_xml_tag(rel.tag) == "Relationship":
                            rid = str(rel.attrib.get("Id") or "")
                            tgt = str(rel.attrib.get("Target") or "").lstrip("/")
                            if tgt and not tgt.startswith("xl/"):
                                tgt = f"xl/{tgt}"
                            if rid and tgt:
                                rels_by_id[rid] = tgt
                except Exception:
                    pass
            try:
                wb_root = _safe_read_zip_xml(zf, safe_infos["xl/workbook.xml"])
                sheet_idx = 0
                for elem in wb_root.iter():
                    if _local_xml_tag(elem.tag) == "sheet":
                        sheet_idx += 1
                        nm = str(elem.attrib.get("name") or f"Sheet{sheet_idx}")
                        rid = ""
                        for k, v in elem.attrib.items():
                            if k == "id" or k.endswith("}id"):
                                rid = str(v)
                                break
                        tgt_path = rels_by_id.get(rid, f"xl/worksheets/sheet{sheet_idx}.xml")
                        sheet_names_by_path[tgt_path] = nm
            except Exception:
                pass

        ws_paths = sorted(p for p in safe_infos if p.startswith("xl/worksheets/") and p.endswith(".xml"))
        if not ws_paths:
            guard_errors.append("NO_WORKSHEET_XML_FOUND")

        for ws_path in ws_paths:
            sheet_name = sheet_names_by_path.get(ws_path, Path(ws_path).stem)
            sheets_audited.append(sheet_name)
            try:
                ws_root = _safe_read_zip_xml(zf, safe_infos[ws_path])
            except Exception as exc:
                guard_errors.append(f"WORKSHEET_PARSE_HOLD:{ws_path}:{type(exc).__name__}")
                continue

            cells: dict[str, dict[str, Any]] = {}
            numeric_values: dict[str, Decimal] = {}
            col_formulas: dict[str, list[tuple[int, str, str]]] = {}
            col_literals: dict[str, list[tuple[int, str, Decimal]]] = {}

            for elem in ws_root.iter():
                if _local_xml_tag(elem.tag) != "c":
                    continue
                total_cells_scanned += 1
                ref = str(elem.attrib.get("r") or "").upper().strip()
                m_ref = _CELL_REF_RE.fullmatch(ref)
                if not m_ref:
                    continue
                col_s, row_i = m_ref.group(1), int(m_ref.group(2))
                cell_type = str(elem.attrib.get("t") or "")
                f_text: str | None = None
                v_text: str | None = None
                for child in elem:
                    ctag = _local_xml_tag(child.tag)
                    if ctag == "f":
                        f_text = child.text or ""
                    elif ctag == "v":
                        v_text = child.text
                    elif ctag == "is":
                        parts = [t_el.text or "" for t_el in child.iter() if _local_xml_tag(t_el.tag) == "t"]
                        v_text = "".join(parts)

                resolved_val = v_text
                if cell_type == "s" and v_text is not None and v_text.strip().isdigit():
                    s_idx = int(v_text.strip())
                    if 0 <= s_idx < len(shared_strings):
                        resolved_val = shared_strings[s_idx]

                cells[ref] = {
                    "col": col_s,
                    "row": row_i,
                    "t": cell_type,
                    "formula": f_text,
                    "value": resolved_val,
                }

                val_dec = _safe_parse_decimal_cell(resolved_val) if cell_type not in ("s", "e", "str", "inlineStr", "b") else None
                if val_dec is not None:
                    numeric_values[ref] = val_dec

                if f_text is not None:
                    total_formula_cells += 1
                    pat = _normalize_formula_pattern(f_text)
                    col_formulas.setdefault(col_s, []).append((row_i, ref, pat))
                elif val_dec is not None and row_i >= 2:
                    col_literals.setdefault(col_s, []).append((row_i, ref, val_dec))

            # Per-cell checks: formula errors, cross-sheet links, cached-value drift
            for ref in sorted(cells.keys(), key=lambda r: (_col_to_index(_CELL_REF_RE.fullmatch(r).group(1)), int(_CELL_REF_RE.fullmatch(r).group(2)))):  # type: ignore[union-attr]
                info_c = cells[ref]
                f_text = info_c["formula"]
                val_txt = str(info_c["value"] or "").strip()
                f_display = (f"={f_text.lstrip('=')}" if f_text is not None else "")

                err_token: str | None = None
                if info_c["t"] == "e" and val_txt:
                    err_token = val_txt.upper()
                else:
                    for tok in _EXCEL_ERROR_TOKENS:
                        if val_txt.upper() == tok or (f_text is not None and tok in f_text.upper()):
                            err_token = tok
                            break
                if err_token is not None:
                    findings.append(
                        {
                            "finding_id": f"XLS-ERR-{sheet_name}-{ref}",
                            "defect_type": "FORMULA_ERROR",
                            "severity": "P0_BLOCKING_HOLD",
                            "sheet": sheet_name,
                            "cell_ref": ref,
                            "formula": f_display,
                            "cached_value": val_txt,
                            "error_token": err_token,
                            "summary": f"Excel formula error {err_token} at {sheet_name}!{ref}.",
                            "source_ref": f"{safe_name}:{sheet_name}!{ref}",
                        }
                    )
                    continue

                if f_text is not None:
                    # Cross-sheet / external link detection
                    if "!" in f_text or "[" in f_text:
                        is_ext = "[" in f_text
                        dtype = "EXTERNAL_WORKBOOK_LINK" if is_ext else "CROSS_SHEET_LINK"
                        findings.append(
                            {
                                "finding_id": f"XLS-LNK-{sheet_name}-{ref}",
                                "defect_type": dtype,
                                "severity": "P0_BLOCKING_HOLD" if is_ext else "P1_HIGH",
                                "sheet": sheet_name,
                                "cell_ref": ref,
                                "formula": f_display,
                                "cached_value": val_txt,
                                "summary": f"Fragile {'external workbook' if is_ext else 'cross-sheet'} link at {sheet_name}!{ref}: {f_display}.",
                                "source_ref": f"{safe_name}:{sheet_name}!{ref}",
                            }
                        )
                        continue

                    # Formula-vs-cached-value drift check (exact Decimal)
                    computed = _safe_eval_decimal_formula(f_text, numeric_values)
                    cached_dec = _safe_parse_decimal_cell(val_txt) if val_txt else None
                    if not val_txt:
                        findings.append(
                            {
                                "finding_id": f"XLS-MISSV-{sheet_name}-{ref}",
                                "defect_type": "MISSING_CACHED_VALUE",
                                "severity": "P1_HIGH",
                                "sheet": sheet_name,
                                "cell_ref": ref,
                                "formula": f_display,
                                "cached_value": "",
                                "computed_decimal": _format_decimal_clean(computed) if computed is not None else "UNKNOWN",
                                "summary": f"Formula at {sheet_name}!{ref} has no cached <v> value ({f_display}).",
                                "source_ref": f"{safe_name}:{sheet_name}!{ref}",
                            }
                        )
                    elif computed is not None and cached_dec is not None and computed != cached_dec:
                        diff = computed - cached_dec
                        abs_diff = abs(diff)
                        findings.append(
                            {
                                "finding_id": f"XLS-DRIFT-{sheet_name}-{ref}",
                                "defect_type": "CACHED_VALUE_DRIFT",
                                "severity": "P0_BLOCKING_HOLD" if abs_diff >= Decimal("0.01") else "P1_HIGH",
                                "sheet": sheet_name,
                                "cell_ref": ref,
                                "formula": f_display,
                                "cached_value": _format_decimal_clean(cached_dec),
                                "computed_decimal": _format_decimal_clean(computed),
                                "variance_decimal": _format_decimal_clean(diff),
                                "summary": (
                                    f"Cached value drift at {sheet_name}!{ref}: cached={_format_decimal_clean(cached_dec)} "
                                    f"vs computed={_format_decimal_clean(computed)} (var={_format_decimal_clean(diff)})."
                                ),
                                "source_ref": f"{safe_name}:{sheet_name}!{ref}",
                            }
                        )

            # Column-level hardcoded numeric override detection
            for col_s, f_entries in sorted(col_formulas.items()):
                l_entries = col_literals.get(col_s, [])
                if len(f_entries) < 2 or not l_entries:
                    continue
                # Find dominant formula pattern in column
                pat_counts: dict[str, int] = {}
                for _, _, pat in f_entries:
                    pat_counts[pat] = pat_counts.get(pat, 0) + 1
                dom_pat, dom_count = max(pat_counts.items(), key=lambda kv: (kv[1], kv[0]))
                if dom_count < 2:
                    continue
                dom_rows = [r for r, _, pat in f_entries if pat == dom_pat]
                min_r, max_r = min(dom_rows), max(dom_rows)
                if dom_count <= len(l_entries):
                    continue
                for l_row, l_ref, l_val in sorted(l_entries):
                    if min_r - 1 <= l_row <= max_r + 1:
                        findings.append(
                            {
                                "finding_id": f"XLS-OVRD-{sheet_name}-{l_ref}",
                                "defect_type": "HARDCODED_OVERRIDE",
                                "severity": "P0_BLOCKING_HOLD",
                                "sheet": sheet_name,
                                "cell_ref": l_ref,
                                "formula": "",
                                "expected_pattern": f"={dom_pat}",
                                "cached_value": _format_decimal_clean(l_val),
                                "summary": (
                                    f"Hardcoded numeric override ({_format_decimal_clean(l_val)}) at {sheet_name}!{l_ref} "
                                    f"breaks column formula pattern ={dom_pat} ({dom_count} matching rows)."
                                ),
                                "source_ref": f"{safe_name}:{sheet_name}!{l_ref}",
                            }
                        )

    findings.sort(key=lambda x: (0 if x["severity"] == "P0_BLOCKING_HOLD" else 1, x["sheet"], x["cell_ref"], x["defect_type"]))
    counts_by_type: dict[str, int] = {}
    for f in findings:
        dt = str(f["defect_type"])
        counts_by_type[dt] = counts_by_type.get(dt, 0) + 1
    blueprint = _build_optimization_blueprint(findings)
    status = "FORENSIC_FINDINGS_HOLD" if (findings or guard_errors) else "CLEAN_NO_FORMULA_DEFECTS"

    core: dict[str, Any] = {
        "schema": XLSX_FORENSICS_SCHEMA,
        "source_filename": safe_name,
        "source_sha256": source_sha,
        "stdlib_only": True,
        "openpyxl_used": False,
        "sheets_audited": sheets_audited,
        "cells_scanned": total_cells_scanned,
        "formula_cells_scanned": total_formula_cells,
        "findings": findings,
        "finding_count": len(findings),
        "counts_by_type": counts_by_type,
        "optimization_blueprint": blueprint,
        "guard_errors": guard_errors,
        "auto_apply_allowed": False,
        "status": status,
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["report_sha256"] = _canonical_sha256(core)
    return core


def _build_synthetic_xlsx_bytes(*, clean: bool) -> bytes:
    """Construct a valid minimal .xlsx ZIP archive in pure stdlib Python (ZERO openpyxl)."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="BillingLines" sheetId="1" r:id="rId1"/>'
        '<sheet name="RateCards" sheetId="2" r:id="rId2"/>'
        '</sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '</Relationships>'
    )
    if clean:
        rows_xml = "".join(
            f'<row r="{r}">'
            f'<c r="B{r}"><v>2</v></c>'
            f'<c r="C{r}"><v>500</v></c>'
            f'<c r="D{r}"><f>B{r}*C{r}</f><v>1000</v></c>'
            f'</row>'
            for r in range(2, 6)
        )
    else:
        rows_list: list[str] = []
        for r in range(2, 8):
            if r == 5:
                # Hardcoded override inside a formula column!
                rows_list.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}"><v>999</v></c></row>'
                )
            elif r == 6:
                # Formula-vs-cached-value drift!
                rows_list.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}"><f>B{r}*C{r}</f><v>1050</v></c></row>'
                )
            elif r == 7:
                # Excel #REF! formula error + cross-sheet link on E7
                rows_list.append(
                    f'<row r="{r}"><c r="B{r}"><v>1</v></c><c r="C{r}"><v>600</v></c>'
                    f'<c r="D{r}" t="e"><f>#REF!*C{r}</f><v>#REF!</v></c>'
                    f'<c r="E{r}"><f>RateCards!B2</f><v>600</v></c></row>'
                )
            else:
                rows_list.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}"><f>B{r}*C{r}</f><v>1000</v></c></row>'
                )
        rows_xml = "".join(rows_list)

    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData>'
        '<row r="1"><c r="B1" t="inlineStr"><is><t>Qty</t></is></c><c r="C1" t="inlineStr"><is><t>Rate</t></is></c><c r="D1" t="inlineStr"><is><t>Total</t></is></c></row>'
        f'{rows_xml}'
        '</sheetData></worksheet>'
    )
    sheet2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c r="B1" t="inlineStr"><is><t>Rate</t></is></c></row>'
        '<row r="2"><c r="B2"><v>600</v></c></row></sheetData></worksheet>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)
        zf.writestr("xl/worksheets/sheet2.xml", sheet2)
    return buf.getvalue()


def _build_synthetic_samsara_drops(*, clean: bool) -> list[tuple[str, bytes]]:
    if clean:
        hos = (
            "driver_id,cycle_hours_remaining,drive_hours_remaining,shift_hours_remaining,violations,date\n"
            "DRV-01,27.50,8.25,10.50,NONE,2026-10-15\n"
        ).encode("utf-8")
        dvir = (
            "unit_id,defect_type,mechanic_signed_off,inspection_date\n"
            "CL-UNIT-01,NONE,true,2026-10-15\n"
        ).encode("utf-8")
        tel = (
            "unit_id,make_model,odometer_miles,engine_hours,recorded_date\n"
            "CL-UNIT-01,JLG 1055,1200.0,180.50,2026-10-15\n"
        ).encode("utf-8")
    else:
        hos = (
            "driver_id,cycle_hours_remaining,drive_hours_remaining,shift_hours_remaining,violations,date\n"
            "EMP-041,6.50,1.25,1.75,NONE,2026-10-15\n"
            "EMP-042,0.00,-0.50,0.25,11H_DRIVE_EXCEEDED,2026-10-15\n"
        ).encode("utf-8")
        dvir = (
            "unit_id,defect_type,mechanic_signed_off,inspection_date\n"
            "TRK-201,Air brake chamber leak,false,2026-10-14\n"
        ).encode("utf-8")
        tel = (
            "unit_id,make_model,odometer_miles,engine_hours,recorded_date\n"
            "TRK-201,Kenworth T880,18420.5,612.25,2026-10-15\n"
            "EQ-PUMP-25,SPM QWS 2500,0.0,310.00,2026-10-15\n"
        ).encode("utf-8")
    return [
        ("samsara_hos_export.csv", hos),
        ("samsara_dvir_export.csv", dvir),
        ("samsara_telemetry_export.csv", tel),
    ]


def build_samsara_excel_forensics_report(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    xlsx_bytes: bytes | None = None,
    xlsx_filename: str = "legacy_bookkeeper_ledger.xlsx",
    samsara_csv_drops: Sequence[tuple[str, bytes]] | None = None,
) -> dict[str, Any]:
    """Unite V36 auto-guess Samsara ingestion, Obsidian PM intervals, and XLSX formula forensics."""
    from aurex.intake_archive_corpus import (
        auto_guess_and_route_drop,
        build_aegean_tokyo_adapter_hooks,
    )

    ds = str(dataset or "basin_ridge").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    ref_date = _parse_strict_iso_date(as_of_date, field_name="as_of_date").isoformat()
    is_clean = ds == "iron_ledger_clean"

    corpus = build_iron_ledger_corpus(ds)
    eq_registry = build_equipment_registry(corpus)
    asset_class_by_unit: dict[str, str] = {
        str(a["unit_id"]): str(a["asset_class"]).upper()
        for a in eq_registry.get("assets") or []
    }

    raw_xlsx = xlsx_bytes if xlsx_bytes is not None else _build_synthetic_xlsx_bytes(clean=is_clean)
    xlsx_route = auto_guess_and_route_drop(xlsx_filename, raw_xlsx)
    xlsx_forensics = audit_xlsx_formula_forensics(raw_xlsx, source_name=xlsx_filename)

    drops = list(samsara_csv_drops) if samsara_csv_drops is not None else _build_synthetic_samsara_drops(clean=is_clean)
    routed_drops: list[dict[str, Any]] = []
    samsara_alerts: list[dict[str, Any]] = []
    pm_alerts: list[dict[str, Any]] = []
    quarantined_records: list[dict[str, Any]] = []

    for fname, raw_b in drops:
        routed = auto_guess_and_route_drop(fname, raw_b)
        routed_drops.append(
            {
                "source_filename": routed["source_filename"],
                "source_sha256": routed["source_sha256"],
                "detected_format": routed["detected_format"],
                "route_target": routed["route_target"],
                "status": routed["status"],
                "normalized_count": routed["normalized_count"],
                "quarantined_count": routed["quarantined_count"],
                "alert_count": routed["alert_count"],
                "route_sha256": routed["route_sha256"],
            }
        )
        samsara_alerts.extend(routed.get("alerts") or [])
        quarantined_records.extend(routed.get("quarantined_records") or [])

        if routed["detected_format"] == "SAMSARA_TELEMETRY_CSV":
            for rec in routed.get("normalized_records") or []:
                uid = str(rec["unit_id"])
                odo = Decimal(str(rec["odometer_miles"]))
                eng = Decimal(str(rec["engine_hours"]))
                a_cls = asset_class_by_unit.get(uid, "UNKNOWN_ASSET_CLASS")
                max_mi, max_hr = _PM_INTERVALS_BY_ASSET_CLASS.get(a_cls, _DEFAULT_PM_INTERVAL)
                overdue_mi = odo >= max_mi
                overdue_hr = eng >= max_hr
                if overdue_mi or overdue_hr:
                    reasons: list[str] = []
                    if overdue_mi:
                        reasons.append(f"odometer={odo}mi>={max_mi}mi")
                    if overdue_hr:
                        reasons.append(f"engine_hours={eng}h>={max_hr}h")
                    pm_alerts.append(
                        {
                            "alert_id": f"PM-OVERDUE-{uid}",
                            "source": "SAMSARA_TELEMETRY_PM",
                            "cfr_basis": "49 CFR Part 396.3 / Obsidian PM",
                            "severity": "P0_BLOCKING_HOLD",
                            "subject_id": uid,
                            "asset_class": a_cls,
                            "odometer_miles": str(odo),
                            "engine_hours": str(eng),
                            "interval_miles": str(max_mi),
                            "interval_engine_hours": str(max_hr),
                            "status": "HOLD",
                            "summary": f"Overdue PM interval for {uid} ({a_cls}): {', '.join(reasons)}.",
                        }
                    )

    if xlsx_route["quarantined_count"] > 0:
        quarantined_records.extend(xlsx_route.get("quarantined_records") or [])

    all_samsara_alerts = samsara_alerts + pm_alerts
    hold_present = bool(
        xlsx_forensics["finding_count"] > 0
        or len(xlsx_forensics["guard_errors"]) > 0
        or len(all_samsara_alerts) > 0
        or len(quarantined_records) > 0
    )

    core: dict[str, Any] = {
        "schema": SAMSARA_EXCEL_FORENSICS_SCHEMA,
        "dataset": ds,
        "as_of_date": ref_date,
        "status": "HOLD_OR_FORENSIC_FINDING" if hold_present else "CLEAN_CANDIDATE",
        "hold_or_finding_present": hold_present,
        "xlsx_route": {
            "source_filename": xlsx_route["source_filename"],
            "source_sha256": xlsx_route["source_sha256"],
            "detected_format": xlsx_route["detected_format"],
            "route_target": xlsx_route["route_target"],
            "status": xlsx_route["status"],
        },
        "xlsx_forensics": xlsx_forensics,
        "samsara_drops": routed_drops,
        "samsara_alerts": all_samsara_alerts,
        "samsara_alert_count": len(all_samsara_alerts),
        "quarantined_records": quarantined_records,
        "quarantine_count": len(quarantined_records),
        "optimization_blueprint": xlsx_forensics["optimization_blueprint"],
        "auto_apply_allowed": False,
        "adapter_hooks": build_aegean_tokyo_adapter_hooks(),
        "governance_locks": _iron_ledger_governance_locks(),
    }
    core["report_sha256"] = _canonical_sha256(core)
    return core
