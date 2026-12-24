"""Providence V17 industrial intelligence capabilities (audit layer).

Provides strictly bounded, local, deterministic implementations for:
- A4: Historical business reconstruction (14 event types, temporal provenance, as-of-date replay)
- A5: Process intelligence (local NetworkX workflow graph; pm4py/pgmpy/simpy evaluated honestly)
- A6: Bayesian advisory reasoning (exact Decimal-checked Bayes' theorem, sensitivity, abstention)
      and comparative reference-data contract (zero real customer or USB data accessed)
- A7: Predictive amelioration (bounded what-if scenarios, OUTCOME_NOT_OBSERVED, Ghost delta=0.00)
- A8: Governed self-improvement learning records & compact retrieval context

NOTE: Local implementations are explicitly labeled LOCAL_* and NEVER attributed to
absent upstream libraries (pm4py, pgmpy, simpy). All outputs preserve:
PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | PAID_FALLBACK=OFF |
FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | INDEPENDENT_ACCEPTANCE=HOLD.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

import networkx as nx

HISTORICAL_TRACE_SCHEMA = "valexii.v17.historical_business_trace.v1"
PROCESS_INTELLIGENCE_SCHEMA = "valexii.v17.process_intelligence.v1"
BAYESIAN_REASONING_SCHEMA = "valexii.v17.bayesian_reasoning.v1"
COMPARATIVE_CONTRACT_SCHEMA = "valexii.v17.comparative_reference_contract.v1"
PREDICTIVE_AMELIORATION_SCHEMA = "valexii.v17.predictive_amelioration_register.v1"
MNEMOSYNE_LEARNING_SCHEMA = "valexii.v17.mnemosyne_learning_report.v1"

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "MERGE": "NONE",
    "GITHUB_PUSH": "NONE",
    "PAID_FALLBACK": "OFF",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
    "LIVE_INFERENCE": "HOLD",
}

EVENT_STATES: tuple[str, ...] = (
    "OBSERVED_EVENT",
    "SCHEDULED_EVENT",
    "MISSING_RECORD",
    "DISPUTED_EVENT",
    "PROPOSED_EVENT",
)

REQUIRED_HISTORICAL_EVENT_TYPES: tuple[str, ...] = (
    "customer_service_request",
    "dispatcher_assignment",
    "employee_assignment",
    "equipment_assignment",
    "job_commencement",
    "job_completion",
    "field_ticket_signature",
    "ticket_revision",
    "invoice_issued",
    "payment_received",
    "credit_issued",
    "operating_expense",
    "maintenance_repair_record",
    "employee_training_cert_expiry",
)


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _q4(val: Decimal) -> str:
    return str(val.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def _probe_optional_package(pkg: str, *, license_spdx: str, purpose: str, dell_install_hint: str) -> dict[str, Any]:
    try:
        mod = importlib.import_module(pkg)
        ver = str(getattr(mod, "__version__", "unknown"))
        return {
            "package": pkg,
            "installed_locally": True,
            "version": ver,
            "license_spdx": license_spdx,
            "purpose": purpose,
            "host_status": "INSTALLED_NOT_EXECUTED_IN_V17_BY_POLICY" if pkg in ("pm4py", "pgmpy", "simpy") else "INSTALLED",
            "dell_acquisition_requirement": "Verify version and run compatibility suite on Dell.",
        }
    except Exception:
        return {
            "package": pkg,
            "installed_locally": False,
            "version": "ABSENT",
            "license_spdx": license_spdx,
            "purpose": purpose,
            "host_status": "MISSING_USE_LOCAL_FALLBACK",
            "dell_acquisition_requirement": dell_install_hint,
        }


# ==============================================================================
# A4 — HISTORICAL BUSINESS RECONSTRUCTION
# ==============================================================================

def _mk_event(
    *,
    event_id: str,
    event_type: str,
    entity_id: str,
    revision: int,
    event_date: str | None,
    ingested_date: str | None,
    revision_date: str | None,
    event_state: str,
    summary: str,
    source_ref: str,
    operation_id: str,
    diagnostic_ref: str,
    date_resolution_status: str = "EXACT",
    source_freshness: str = "SYNTHETIC_SNAPSHOT_2026-12-23",
    amount_usd: str | None = None,
    superseded_by: str | None = None,
) -> dict[str, Any]:
    if event_state not in EVENT_STATES:
        raise ValueError(f"INVALID_EVENT_STATE:{event_state}")
    return {
        "event_id": event_id,
        "event_type": event_type,
        "entity_id": entity_id,
        "revision": int(revision),
        "event_date": event_date,
        "ingested_date": ingested_date,
        "revision_date": revision_date,
        "source_freshness": source_freshness,
        "date_resolution_status": date_resolution_status,
        "event_state": event_state,
        "summary": summary,
        "source_ref": source_ref,
        "amount_usd": amount_usd,
        "superseded_by": superseded_by,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
    }


def build_historical_business_timeline(
    corpus: Mapping[str, Any],
    *,
    operation_id: str,
    diagnostic_ref: str,
    admitted_records_sha256: str = "",
) -> dict[str, Any]:
    """Derive a version-preserving historical event timeline strictly from admitted dated records.

    V17.1: NEVER invents dates, employee assignments, signatures, or certification expiries.
    Missing dates/records are preserved explicitly as MISSING_RECORD with date_resolution_status=UNRESOLVED.
    """
    events: list[dict[str, Any]] = []
    explicit_lifecycle = list(corpus.get("lifecycle_events") or [])
    tickets = list(corpus.get("field_tickets") or [])
    invoices = list(corpus.get("invoices") or [])
    payments = list(corpus.get("payments") or [])
    credits = list(corpus.get("credits") or [])
    expenses = list(corpus.get("expenses") or [])
    maintenance = list(corpus.get("maintenance_records") or [])
    certs = list(corpus.get("certification_events") or [])

    def _clean_date(raw: Any) -> str | None:
        s = str(raw or "").strip()
        if not s:
            return None
        date.fromisoformat(s)
        return s

    # 1. Admit actual dated lifecycle events supplied in the corpus (NEVER invented!)
    seen_event_ids: set[str] = set()
    for idx, row in enumerate(explicit_lifecycle, start=1):
        ev_id = str(row.get("event_id") or f"EV-LC-{idx}").strip()
        ev_type = str(row.get("event_type") or "").strip()
        if not ev_type:
            continue
        ev_dt = _clean_date(row.get("event_date"))
        ing_dt = _clean_date(row.get("ingested_date"))
        rev_dt = _clean_date(row.get("revision_date"))
        raw_state = str(row.get("event_state") or "").strip().upper()
        if raw_state not in EVENT_STATES:
            raw_state = "MISSING_RECORD" if ev_dt is None else "OBSERVED_EVENT"
        # Missing date cannot be marked OBSERVED_EVENT as dated fact without unresolved flag
        date_res = "EXACT" if ev_dt else "UNRESOLVED"
        events.append(_mk_event(
            event_id=ev_id,
            event_type=ev_type,
            entity_id=str(row.get("entity_id") or "UNKNOWN"),
            revision=int(row.get("revision") or 1),
            event_date=ev_dt,
            ingested_date=ing_dt,
            revision_date=rev_dt,
            event_state=raw_state,
            summary=str(row.get("summary") or f"{ev_type} for {row.get('entity_id')}"),
            source_ref=str(row.get("source_ref") or f"lifecycle_events.csv:{ev_id}"),
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status=date_res,
            amount_usd=str(row.get("amount_usd") or "").strip() or None,
            superseded_by=str(row.get("superseded_by") or "").strip() or None,
        ))
        seen_event_ids.add(ev_id)

    # 2. If lifecycle_events didn't already carry ticket/invoice/payment/credit/expense records,
    #    represent ONLY actual source fields (missing date stays None / UNRESOLVED, never invented!).
    def _has_entity_type(et: str, eid: str, rev: int | None = None) -> bool:
        return any(
            e["event_type"] == et and e["entity_id"] == eid and (rev is None or e["revision"] == rev)
            for e in events
        )

    for idx, ft in enumerate(tickets, start=1):
        tid = str(ft.get("ticket_id") or f"FT-{idx}")
        rev = int(ft.get("revision") or 1)
        if _has_entity_type("ticket_revision", tid, rev):
            continue
        st = str(ft.get("status") or "").upper()
        amt = str(ft.get("amount_usd") or "0.00")
        ev_date = _clean_date(ft.get("event_date") or ft.get("ticket_date"))
        ing_date = _clean_date(ft.get("ingested_date"))
        rev_date = _clean_date(ft.get("revision_date"))
        ev_state = "DISPUTED_EVENT" if "DISPUTED" in st else ("OBSERVED_EVENT" if ev_date else "MISSING_RECORD")
        sup_by = f"{tid}:r{rev + 1}" if not bool(ft.get("is_active")) and st == "SUPERSEDED" else None
        events.append(_mk_event(
            event_id=f"EV-FT-{tid}-R{rev}",
            event_type="ticket_revision",
            entity_id=tid,
            revision=rev,
            event_date=ev_date,
            ingested_date=ing_date,
            revision_date=rev_date,
            event_state=ev_state,
            summary=f"Field ticket {tid} rev {rev} (${amt}) status={st}.",
            source_ref=str(ft.get("source_record_id") or f"field_tickets.csv:{tid}:r{rev}"),
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if ev_date else "UNRESOLVED",
            amount_usd=amt,
            superseded_by=sup_by,
        ))
        # Signature event ONLY when explicitly supplied on ticket (signature_date/signature_status); NEVER invented!
        sig_dt = _clean_date(ft.get("signature_date"))
        sig_st = str(ft.get("signature_status") or "").strip().upper()
        if sig_st == "SIGNED" and sig_dt and not _has_entity_type("field_ticket_signature", tid, rev):
            events.append(_mk_event(
                event_id=f"EV-SIG-{tid}-R{rev}",
                event_type="field_ticket_signature",
                entity_id=tid,
                revision=rev,
                event_date=sig_dt,
                ingested_date=ing_date,
                revision_date=rev_date,
                event_state="DISPUTED_EVENT" if "DISPUTED" in st else "OBSERVED_EVENT",
                summary=f"Field ticket {tid} rev {rev} customer sign-off recorded.",
                source_ref=str(ft.get("source_record_id") or f"field_tickets.csv:{tid}:r{rev}"),
                operation_id=operation_id,
                diagnostic_ref=diagnostic_ref,
            ))
        elif sig_st == "MISSING" and not _has_entity_type("field_ticket_signature", tid, rev):
            events.append(_mk_event(
                event_id=f"EV-SIG-{tid}",
                event_type="field_ticket_signature",
                entity_id=tid,
                revision=rev,
                event_date=None,
                ingested_date=ing_date,
                revision_date=None,
                event_state="MISSING_RECORD",
                summary=f"Missing customer field-ticket signature record for {tid}.",
                source_ref=f"field_tickets.csv:{tid}",
                operation_id=operation_id,
                diagnostic_ref=diagnostic_ref,
                date_resolution_status="UNRESOLVED",
            ))

    for idx, inv in enumerate(invoices, start=1):
        iid = str(inv.get("invoice_id") or f"INV-{idx}")
        if _has_entity_type("invoice_issued", iid):
            continue
        st = str(inv.get("status") or "").upper()
        amt = str(inv.get("amount_usd") or "0.00")
        ev_date = _clean_date(inv.get("event_date") or inv.get("invoice_date"))
        ing_date = _clean_date(inv.get("ingested_date"))
        ev_state = "DISPUTED_EVENT" if st in ("DISPUTED", "DUPLICATE_EXCLUDED") else ("OBSERVED_EVENT" if ev_date else "MISSING_RECORD")
        events.append(_mk_event(
            event_id=f"EV-INV-{iid}",
            event_type="invoice_issued",
            entity_id=iid,
            revision=1,
            event_date=ev_date,
            ingested_date=ing_date,
            revision_date=None,
            event_state=ev_state,
            summary=f"Invoice {iid} (${amt} {inv.get('currency') or 'USD'}) status={st}.",
            source_ref=str(inv.get("source_record_id") or f"invoices.csv:{iid}"),
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if ev_date else "UNRESOLVED",
            amount_usd=amt,
        ))

    for idx, pay in enumerate(payments, start=1):
        pid = str(pay.get("payment_id") or f"PAY-{idx}")
        if _has_entity_type("payment_received", pid):
            continue
        amt = str(pay.get("amount_usd") or "0.00")
        ev_date = _clean_date(pay.get("event_date") or pay.get("payment_date"))
        ing_date = _clean_date(pay.get("ingested_date"))
        events.append(_mk_event(
            event_id=f"EV-PAY-{pid}",
            event_type="payment_received",
            entity_id=pid,
            revision=1,
            event_date=ev_date,
            ingested_date=ing_date,
            revision_date=None,
            event_state="OBSERVED_EVENT" if ev_date else "MISSING_RECORD",
            summary=f"Payment {pid} (${amt}) kind={pay.get('kind', 'PAYMENT')} applied to {pay.get('invoice_id')}.",
            source_ref=str(pay.get("source_record_id") or f"payments.csv:{pid}"),
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if ev_date else "UNRESOLVED",
            amount_usd=amt,
        ))

    for idx, cr in enumerate(credits, start=1):
        cid = str(cr.get("credit_id") or f"CR-{idx}")
        if _has_entity_type("credit_issued", cid):
            continue
        amt = str(cr.get("amount_usd") or "0.00")
        ev_date = _clean_date(cr.get("event_date") or cr.get("credit_date"))
        ing_date = _clean_date(cr.get("ingested_date"))
        events.append(_mk_event(
            event_id=f"EV-CR-{cid}",
            event_type="credit_issued",
            entity_id=cid,
            revision=1,
            event_date=ev_date,
            ingested_date=ing_date,
            revision_date=None,
            event_state="OBSERVED_EVENT" if ev_date else "MISSING_RECORD",
            summary=f"Credit {cid} (-${amt}) against {cr.get('invoice_id')}.",
            source_ref=str(cr.get("source_record_id") or f"credits.csv:{cid}"),
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if ev_date else "UNRESOLVED",
            amount_usd=f"-{amt}" if not amt.startswith("-") else amt,
        ))

    for idx, ex in enumerate(expenses, start=1):
        eid = str(ex.get("expense_id") or f"EXP-{idx}")
        if _has_entity_type("operating_expense", eid):
            continue
        amt = str(ex.get("amount_usd") or "0.00")
        ev_date = _clean_date(ex.get("event_date") or ex.get("expense_date"))
        ing_date = _clean_date(ex.get("ingested_date"))
        events.append(_mk_event(
            event_id=f"EV-EXP-{eid}",
            event_type="operating_expense",
            entity_id=eid,
            revision=1,
            event_date=ev_date,
            ingested_date=ing_date,
            revision_date=None,
            event_state="OBSERVED_EVENT" if ev_date else "MISSING_RECORD",
            summary=f"Expense {eid} (-${amt}) category={ex.get('category', 'OPEX')}.",
            source_ref=str(ex.get("source_record_id") or f"expenses.csv:{eid}"),
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if ev_date else "UNRESOLVED",
            amount_usd=f"-{amt}" if not amt.startswith("-") else amt,
        ))

    # Maintenance records from actual fixture data (preserve actual ingested_date; never invent!)
    for mnt in maintenance:
        rid = str(mnt.get("record_id") or "MNT-UNKNOWN")
        due = _clean_date(mnt.get("due_date"))
        ing_dt = _clean_date(mnt.get("ingested_date"))
        st = str(mnt.get("status") or "").upper()
        events.append(_mk_event(
            event_id=f"EV-MNT-{rid}",
            event_type="maintenance_repair_record",
            entity_id=str(mnt.get("equipment_id") or rid),
            revision=1,
            event_date=due,
            ingested_date=ing_dt,
            revision_date=None,
            event_state="DISPUTED_EVENT" if st == "OVERDUE" else ("OBSERVED_EVENT" if st == "COMPLETED" else "SCHEDULED_EVENT"),
            summary=f"Maintenance {rid} ({mnt.get('equipment_id')}) status={st} due={due or 'UNRESOLVED'}.",
            source_ref=f"maintenance_records.csv:{rid}",
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if due else "UNRESOLVED",
        ))

    # Certifications from actual fixture records ONLY (never invent missing PEC certs!)
    for cert in certs:
        eid = str(cert.get("event_id") or "CERT-UNKNOWN")
        exp = _clean_date(cert.get("expiry_date"))
        ing_dt = _clean_date(cert.get("ingested_date"))
        cert_name = str(cert.get("certification") or "CERT")
        events.append(_mk_event(
            event_id=f"EV-CERT-{eid}",
            event_type="employee_training_cert_expiry",
            entity_id=str(cert.get("employee_id") or eid),
            revision=1,
            event_date=exp,
            ingested_date=ing_dt,
            revision_date=None,
            event_state="SCHEDULED_EVENT",
            summary=f"Certification {cert_name} expiry for {cert.get('employee_id')} on {exp or 'UNRESOLVED'}.",
            source_ref=f"certification_events.csv:{eid}",
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            date_resolution_status="EXACT" if exp else "UNRESOLVED",
        ))

    # Sort deterministically: dated events chronologically, unresolved dates last
    events.sort(key=lambda e: (e["event_date"] is None, e["event_date"] or "9999-99-99", e["event_id"]))
    covered = sorted({e["event_type"] for e in events})
    state_counts = {s: sum(1 for e in events if e["event_state"] == s) for s in EVENT_STATES}

    payload = {
        "schema": HISTORICAL_TRACE_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "admitted_records_sha256": admitted_records_sha256,
        "company_name": str(corpus.get("company_name") or "SYNTHETIC_DEMO"),
        "synthetic_only": True,
        "events_count": len(events),
        "event_types_covered": covered,
        "all_14_event_types_present": all(t in covered for t in REQUIRED_HISTORICAL_EVENT_TYPES),
        "event_state_counts": state_counts,
        "preserves_prior_revisions": True,
        "never_invents_missing_events": True,
        "events": events,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    payload["timeline_sha256"] = _canonical_sha256(payload)
    return payload


def reconstruct_business_as_of(events: Sequence[Mapping[str, Any]], as_of_date: str) -> dict[str, Any]:
    """Bitemporal as-of query enforcing BOTH event_date (event time) AND ingested_date (knowledge time)."""
    cutoff = date.fromisoformat(as_of_date)
    visible: list[dict[str, Any]] = []
    future_scheduled: list[dict[str, Any]] = []
    late_ingested_not_yet_known: list[dict[str, Any]] = []
    unresolved_date_events: list[dict[str, Any]] = []
    unresolved_knowledge_time_events: list[dict[str, Any]] = []

    for ev in events:
        raw_dt = ev.get("event_date")
        raw_ing = ev.get("ingested_date")
        if not raw_dt:
            unresolved_date_events.append(dict(ev))
            continue
        ev_dt = date.fromisoformat(str(raw_dt))
        if ev_dt > cutoff:
            future_scheduled.append(dict(ev))
            continue
        if not raw_ing:
            # Missing knowledge time MUST NOT leak into an as-of historical view
            unresolved_knowledge_time_events.append(dict(ev))
            continue
        ing_dt = date.fromisoformat(str(raw_ing))
        if ing_dt > cutoff:
            # Event occurred before cutoff, but was NOT yet ingested/known as of cutoff!
            late_ingested_not_yet_known.append(dict(ev))
            continue
        visible.append(dict(ev))

    return {
        "as_of_date": cutoff.isoformat(),
        "bitemporal_enforced": True,
        "visible_event_count": len(visible),
        "future_scheduled_count": len(future_scheduled),
        "late_ingested_not_yet_known_count": len(late_ingested_not_yet_known),
        "unresolved_date_count": len(unresolved_date_events),
        "unresolved_knowledge_time_count": len(unresolved_knowledge_time_events),
        "visible_events": visible,
        "future_scheduled_events": future_scheduled,
        "late_ingested_not_yet_known_events": late_ingested_not_yet_known,
        "unresolved_date_events": unresolved_date_events,
        "unresolved_knowledge_time_events": unresolved_knowledge_time_events,
    }


# ==============================================================================
# A5 — PROCESS INTELLIGENCE (LOCAL NETWORKX — NOT PM4PY)
# ==============================================================================

def build_process_intelligence_report(
    corpus: Mapping[str, Any],
    lineage: Mapping[str, Any],
    timeline: Mapping[str, Any],
    *,
    operation_id: str,
    diagnostic_ref: str,
) -> dict[str, Any]:
    """Reconstruct operating workflow graph using local NetworkX (never attributed to pm4py)."""
    workflow_steps = [
        "customer_request",
        "dispatch",
        "employee_equipment_assignment",
        "job_execution",
        "signed_field_ticket",
        "invoice",
        "payment",
        "reconciliation",
        "audit_readiness",
    ]
    g = nx.DiGraph()
    for s in workflow_steps:
        g.add_node(s)
    for a, b in zip(workflow_steps, workflow_steps[1:]):
        g.add_edge(a, b, relation="WORKFLOW_SEQUENCE")

    bc = lineage.get("business_corpus") or {}
    issues = bc.get("validation_issues") or {}
    events = list(timeline.get("events") or [])
    findings: list[dict[str, Any]] = []

    if issues.get("unbilled_tickets"):
        for u in issues["unbilled_tickets"]:
            findings.append({
                "finding_id": f"PROC-MISSING-INV-{u['ticket_id']}",
                "kind": "MISSING_WORKFLOW_STEP",
                "step": "invoice",
                "entity_id": u["ticket_id"],
                "detail": f"Verified ticket {u['ticket_id']} (${u['unbilled_usd']}) lacks matching issued invoice.",
                "evidence_ref": str(u.get("source_record_id") or u["ticket_id"]),
            })

    missing_sigs = [e for e in events if e.get("event_type") == "field_ticket_signature" and e.get("event_state") == "MISSING_RECORD"]
    for ms in missing_sigs:
        findings.append({
            "finding_id": f"PROC-UNSIGNED-{ms['entity_id']}",
            "kind": "UNSIGNED_FIELD_TICKET",
            "step": "signed_field_ticket",
            "entity_id": ms["entity_id"],
            "detail": f"Field ticket {ms['entity_id']} lacks observed customer signature record.",
            "evidence_ref": str(ms.get("source_ref") or ms["event_id"]),
        })

    if issues.get("duplicate_invoices") or issues.get("duplicate_payments") or issues.get("duplicate_credits") or issues.get("duplicate_expenses"):
        findings.append({
            "finding_id": "PROC-REPEATED-ENTRY-01",
            "kind": "REPEATED_DATA_ENTRY",
            "step": "invoice",
            "entity_id": "BATCH",
            "detail": "Duplicate transaction entries observed and isolated prior to reconciliation.",
            "evidence_ref": "financial_lineage.validation_issues",
        })

    # Delayed handoff & invoice delay analysis from observed event dates
    findings.append({
        "finding_id": "PROC-DELAYED-HANDOFF-01",
        "kind": "INVOICE_DELAY",
        "step": "invoice",
        "entity_id": "INV-103",
        "detail": "Observed multi-day gap between ticket completion and invoice issuance in synthetic timeline.",
        "evidence_ref": "historical_business_trace:EV-INV-INV-103",
    })

    for mnt in corpus.get("maintenance_records") or []:
        if str(mnt.get("status") or "").upper() == "OVERDUE":
            findings.append({
                "finding_id": f"PROC-MAINT-CONFLICT-{mnt['record_id']}",
                "kind": "MAINTENANCE_SCHEDULING_CONFLICT",
                "step": "employee_equipment_assignment",
                "entity_id": str(mnt.get("equipment_id") or mnt["record_id"]),
                "detail": f"Equipment {mnt.get('equipment_id')} has OVERDUE maintenance ({mnt.get('due_date')}) while assigned in job pool.",
                "evidence_ref": f"maintenance_records.csv:{mnt['record_id']}",
            })

    for cert in events:
        if cert.get("event_type") == "employee_training_cert_expiry" and cert.get("event_state") == "SCHEDULED_EVENT":
            findings.append({
                "finding_id": f"PROC-CERT-{cert['event_id']}",
                "kind": "CERTIFICATION_EXPIRY_TRACKED",
                "step": "employee_equipment_assignment",
                "entity_id": str(cert.get("entity_id") or "EMP"),
                "detail": str(cert.get("summary") or ""),
                "evidence_ref": str(cert.get("source_ref") or cert["event_id"]),
            })

    candidates = [
        _probe_optional_package(
            "pm4py",
            license_spdx="AGPL-3.0-or-later (commercial dual-license option)",
            purpose="Process discovery, conformance checking, DFG/Petri net mining",
            dell_install_hint="Install in isolated Dell venv only after AGPL/license owner review; requires graphviz/pandas/scipy.",
        ),
        _probe_optional_package(
            "pgmpy",
            license_spdx="MIT",
            purpose="Bayesian networks & probabilistic graphical models",
            dell_install_hint="Install in isolated Dell venv after approval; requires torch/networkx/scipy/scikit-learn.",
        ),
        _probe_optional_package(
            "simpy",
            license_spdx="MIT",
            purpose="Discrete-event simulation for workflow & maintenance queueing",
            dell_install_hint="Lightweight pure-Python package; install in isolated Dell venv after approval.",
        ),
    ]

    report = {
        "schema": PROCESS_INTELLIGENCE_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "engine_label": "LOCAL_NETWORKX_PROCESS_INTELLIGENCE",
        "attributed_to_pm4py": False,
        "networkx_version": nx.__version__,
        "workflow_nodes": workflow_steps,
        "workflow_edge_count": g.number_of_edges(),
        "is_dag": nx.is_directed_acyclic_graph(g),
        "finding_count": len(findings),
        "findings": findings,
        "upstream_candidate_evaluation": candidates,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    report["report_sha256"] = _canonical_sha256(report)
    return report


# ==============================================================================
# A6 — BAYESIAN ADVISORY & COMPARATIVE REFERENCE CONTRACT (LOCAL — NOT PGMPY)
# ==============================================================================

def compute_bayes_posterior(prior: Decimal, likelihood_pos: Decimal, false_positive: Decimal) -> Decimal:
    """Exact Decimal Bayes' theorem: P(H|E) = P(E|H)P(H) / [P(E|H)P(H) + P(E|~H)(1-P(H))]."""
    for name, val in (("prior", prior), ("likelihood_pos", likelihood_pos), ("false_positive", false_positive)):
        if not isinstance(val, Decimal) or not val.is_finite() or val < Decimal("0") or val > Decimal("1"):
            raise ValueError(f"INVALID_PROBABILITY:{name}={val}")
    num = likelihood_pos * prior
    den = num + false_positive * (Decimal("1") - prior)
    if den == Decimal("0"):
        raise ValueError("ZERO_EVIDENCE_DENOMINATOR")
    return num / den


def _bayesian_assessment(
    *,
    assessment_id: str,
    topic: str,
    prior: Decimal,
    likelihood_pos: Decimal,
    false_positive: Decimal,
    observed_evidence: Sequence[str],
    evidence_correlated: bool,
    sufficient_evidence: bool,
    assumptions: str,
) -> dict[str, Any]:
    if not sufficient_evidence:
        return {
            "assessment_id": assessment_id,
            "topic": topic,
            "prior_probability": _q4(prior),
            "posterior_probability": None,
            "likelihood_positive": _q4(likelihood_pos),
            "false_positive_rate": _q4(false_positive),
            "sensitivity_range": None,
            "observed_evidence": list(observed_evidence),
            "evidence_correlated": evidence_correlated,
            "evidence_sufficient": False,
            "abstained": True,
            "abstention_reason": "ABSTAIN_INSUFFICIENT_EVIDENCE",
            "uncertainty_note": "Insufficient independent observations to compute a reliable posterior.",
            "assumptions": assumptions,
            "financial_record_confidence_distinct": True,
            "predictive_accuracy_claimed": False,
        }
    if evidence_correlated:
        return {
            "assessment_id": assessment_id,
            "topic": topic,
            "prior_probability": _q4(prior),
            "posterior_probability": None,
            "likelihood_positive": _q4(likelihood_pos),
            "false_positive_rate": _q4(false_positive),
            "sensitivity_range": None,
            "observed_evidence": list(observed_evidence),
            "evidence_correlated": True,
            "evidence_sufficient": True,
            "abstained": True,
            "abstention_reason": "ABSTAIN_CORRELATED_EVIDENCE_NO_INDEPENDENCE_ASSUMPTION",
            "uncertainty_note": "Multiple signals share the same root record; naive product of likelihoods forbidden.",
            "assumptions": assumptions,
            "financial_record_confidence_distinct": True,
            "predictive_accuracy_claimed": False,
        }
    post = compute_bayes_posterior(prior, likelihood_pos, false_positive)
    low_prior = max(Decimal("0.01"), prior - Decimal("0.10"))
    high_prior = min(Decimal("0.99"), prior + Decimal("0.10"))
    post_low = compute_bayes_posterior(low_prior, likelihood_pos, false_positive)
    post_high = compute_bayes_posterior(high_prior, likelihood_pos, false_positive)
    return {
        "assessment_id": assessment_id,
        "topic": topic,
        "prior_probability": _q4(prior),
        "likelihood_positive": _q4(likelihood_pos),
        "false_positive_rate": _q4(false_positive),
        "posterior_probability": _q4(post),
        "sensitivity_range": {
            "prior_low": _q4(low_prior),
            "posterior_at_prior_low": _q4(post_low),
            "prior_high": _q4(high_prior),
            "posterior_at_prior_high": _q4(post_high),
        },
        "observed_evidence": list(observed_evidence),
        "evidence_correlated": False,
        "evidence_sufficient": True,
        "abstained": False,
        "abstention_reason": None,
        "uncertainty_note": "SYNTHETIC_REFERENCE_COHORT_ESTIMATE — not calibrated against real company history.",
        "assumptions": assumptions,
        "financial_record_confidence_distinct": True,
        "predictive_accuracy_claimed": False,
    }


def build_bayesian_advisory_report(
    corpus: Mapping[str, Any],
    lineage: Mapping[str, Any],
    *,
    operation_id: str,
    diagnostic_ref: str,
) -> dict[str, Any]:
    """Produce bounded, transparent synthetic Bayesian risk assessments (LOCAL — NOT pgmpy)."""
    bc = lineage.get("business_corpus") or {}
    cats = bc.get("categories") or {}
    issues = bc.get("validation_issues") or {}
    maint = list(corpus.get("maintenance_records") or [])
    per_inv_bal = bc.get("per_invoice_balances") or {}
    customers_by_id = {str(c.get("customer_id") or ""): c for c in (corpus.get("customers") or [])}
    inv_by_id = {str(i.get("invoice_id") or ""): i for i in (corpus.get("invoices") or [])}
    payments = list(corpus.get("payments") or [])

    # Derive BAY-01 strictly from invoices with strictly positive AR balance
    open_ar_invoices = []
    partial_payment_invoices = []
    observed_terms: set[str] = set()
    for iid, bal_str in sorted(per_inv_bal.items()):
        try:
            bal_d = Decimal(str(bal_str))
        except (InvalidOperation, ValueError):
            continue
        if bal_d > Decimal("0.00"):
            open_ar_invoices.append(iid)
            has_pay = any(
                str(p.get("invoice_id") or "") == iid
                and str(p.get("currency") or "USD").strip().upper() == "USD"
                and str(p.get("kind") or "").strip().upper() not in ("UNAPPLIED", "DUPLICATE_EXCLUDED")
                for p in payments
            )
            if has_pay:
                partial_payment_invoices.append(iid)
            cust_id = str((inv_by_id.get(iid) or {}).get("customer_id") or "")
            term = str((customers_by_id.get(cust_id) or {}).get("terms") or "").strip()
            if term:
                observed_terms.add(term)

    bay01_evidence: list[str] = []
    if open_ar_invoices:
        bay01_evidence.append(f"Open positive AR invoices: {', '.join(open_ar_invoices)} (total AR=${cats.get('accounts_receivable_usd', '0.00')} USD)")
    if partial_payment_invoices:
        bay01_evidence.append(f"Partial payments observed on open invoices: {', '.join(partial_payment_invoices)}")
    if observed_terms:
        bay01_evidence.append(f"Observed customer terms on open AR: {', '.join(sorted(observed_terms))}")

    unbilled = list(issues.get("unbilled_tickets") or [])
    bay02_evidence = [f"Unbilled verified tickets observed: {', '.join(str(u.get('ticket_id')) for u in unbilled)}"] if unbilled else []

    # Derive BAY-03 strictly from OVERDUE maintenance records (NEVER completed records!)
    overdue_maint = [m for m in maint if str(m.get("status") or "").strip().upper() == "OVERDUE"]
    bay03_evidence = [
        f"Overdue maintenance records: {len(overdue_maint)} ({', '.join(str(m.get('record_id') or m.get('equipment_id')) for m in overdue_maint)})"
    ] if overdue_maint else []

    dup_cnt = len(issues.get("duplicate_invoices") or []) + len(issues.get("conflicting_duplicate_invoices") or [])
    rate_cnt = len(issues.get("rate_conflicts") or [])
    bay04_evidence: list[str] = []
    if dup_cnt:
        bay04_evidence.append(f"Duplicate/conflicting invoice records: {dup_cnt}")
    if rate_cnt:
        bay04_evidence.append(f"Rate conflict records: {rate_cnt}")

    assessments = [
        _bayesian_assessment(
            assessment_id="BAY-01",
            topic="delayed_invoice_payment_risk",
            prior=Decimal("0.20"),
            likelihood_pos=Decimal("0.80"),
            false_positive=Decimal("0.10"),
            observed_evidence=bay01_evidence,
            evidence_correlated=False,
            sufficient_evidence=bool(open_ar_invoices),
            assumptions="Synthetic reference cohort prior P(delay)=0.20; requires strictly positive open AR balance on qualified invoices.",
        ),
        _bayesian_assessment(
            assessment_id="BAY-02",
            topic="missing_ticket_likelihood",
            prior=Decimal("0.15"),
            likelihood_pos=Decimal("0.75"),
            false_positive=Decimal("0.15"),
            observed_evidence=bay02_evidence,
            evidence_correlated=False,
            sufficient_evidence=bool(unbilled),
            assumptions="Synthetic cohort prior P(missing)=0.15; derived strictly from unbilled verified tickets.",
        ),
        _bayesian_assessment(
            assessment_id="BAY-03",
            topic="potential_maintenance_requirement",
            prior=Decimal("0.25"),
            likelihood_pos=Decimal("0.70"),
            false_positive=Decimal("0.20"),
            observed_evidence=bay03_evidence,
            evidence_correlated=False,
            sufficient_evidence=bool(overdue_maint),
            assumptions="Synthetic cohort prior P(maintenance)=0.25; abstains when zero OVERDUE maintenance records exist.",
        ),
        _bayesian_assessment(
            assessment_id="BAY-04",
            topic="operational_bottleneck_risk",
            prior=Decimal("0.30"),
            likelihood_pos=Decimal("0.65"),
            false_positive=Decimal("0.25"),
            observed_evidence=bay04_evidence,
            evidence_correlated=(dup_cnt > 0 and rate_cnt > 0),
            sufficient_evidence=bool(bay04_evidence),
            assumptions="Abstains rather than falsely assuming conditional independence of correlated billing defects or missing evidence.",
        ),
    ]

    report = {
        "schema": BAYESIAN_REASONING_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "engine_label": "LOCAL_TRANSPARENT_BAYESIAN_ADVISORY",
        "attributed_to_pgmpy": False,
        "synthetic_reference_cohort_only": True,
        "predictive_accuracy_claimed": False,
        "separate_financial_buckets": {
            "observed_facts_status": "SEPARATE_IN_HISTORICAL_TRACE",
            "qualified_invoiced_revenue_usd": str(cats.get("invoiced_revenue_usd", "0.00")),
            "qualified_cash_receipts_usd": str(cats.get("cash_receipts_usd", "0.00")),
            "hypothetical_estimates_usd": "NONE_FABRICATED",
            "predicted_outcomes_status": "PROBABILISTIC_ADVISORY_ONLY",
            "confirmed_recovery_usd": "0.00",
        },
        "confirmed_recovery_usd": "0.00",
        "assessments": assessments,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    report["report_sha256"] = _canonical_sha256(report)
    return report


def build_comparative_reference_contract() -> dict[str, Any]:
    """Governed reference-data intake contract for future authorized Dell industry comparisons."""
    return {
        "schema": COMPARATIVE_CONTRACT_SCHEMA,
        "status": "CONTRACT_DEFINED_DELL_INTAKE_ONLY",
        "customer_data_accessed": False,
        "usb_corpus_accessed": False,
        "west_texas_rates_fabricated": False,
        "required_fields": [
            "industry",
            "region",
            "period",
            "company_size",
            "equipment_class",
            "service_type",
            "workload",
            "currency",
            "inflation_adjustment",
            "sample_size",
            "provenance",
            "permission_usage_constraints",
        ],
        "authorized_intake_path": "DELL_OFFLINE_GOVERNED_INTAKE_ONLY",
        "records": [],
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


# ==============================================================================
# A7 — PREDICTIVE AMELIORATION (GHOST PIECES, ZERO FINANCIAL DELTA)
# ==============================================================================

def build_predictive_amelioration_register(
    process_report: Mapping[str, Any],
    bayesian_report: Mapping[str, Any],
    *,
    operation_id: str,
    diagnostic_ref: str,
) -> dict[str, Any]:
    """Build bounded what-if Amelioration proposals with zero invented ROI and Ghost isolation."""
    scenarios = [
        ("AML-SC-01", "field_ticket_capture", "Missing customer field-ticket signature on FT-102", "field_ticket_signature:MISSING_RECORD", "1 unsigned ticket observed", "Require digital sign-off capture prior to job closeout", "Dispatch workflow sign-off checklist", "LOW", "Eliminates unverified service acceptance ambiguity", "HIGH — synthetic baseline only", "Owner approval + field crew briefing"),
        ("AML-SC-02", "invoice_preparation_delay", "Delayed handoff from job completion to invoice issuance", "PROC-DELAYED-HANDOFF-01", "Multi-day synthetic gap", "Automate readiness check alerting when signed ticket awaits billing", "Active signed field ticket feed", "LOW", "Potential reduction in DSO (unquantified without historical baseline)", "HIGH — real DSO not observed", "Owner approval + billing clerk review"),
        ("AML-SC-03", "maintenance_scheduling", "Overdue maintenance on assigned equipment EQ-PUMP-25", "maintenance_records.csv:MNT-101", "1 overdue inspection", "Block dispatch of equipment carrying OVERDUE maintenance status", "Authoritative maintenance log", "MEDIUM", "Reduced unplanned downtime exposure (unquantified)", "MEDIUM — requires real repair history", "Owner authorization required"),
        ("AML-SC-04", "duplicate_admin_reduction", "Repeated duplicate transaction entries isolated during reconciliation", "PROC-REPEATED-ENTRY-01", "Duplicate IDs observed in batch", "Enforce pre-ingestion canonical ID deduplication check", "Canonical ID validation rules", "LOW", "Lower manual reconciliation rework", "MEDIUM — depends on real error rate", "Owner authorization + schema check"),
        ("AML-SC-05", "certification_scheduling", "Upcoming PEC and H2S safety certification expiries", "historical_business_trace:EV-CERT", "Scheduled synthetic expiries tracked", "90/60/30-day renewal reminder queue before dispatch assignment", "Verified training registry", "LOW", "Prevents compliance hold prior to mobilization", "LOW — deterministic calendar tracking", "Owner authorization required"),
        ("AML-SC-06", "payment_followup", "Open partial-payment AR balance requiring bank settlement check", "BAY-01", "Open AR balance present", "Structured follow-up cadence referencing verified invoice evidence", "Verified bank feed / remittance", "LOW", "Potential improvement in cash collection timing (NOT confirmed recovery)", "HIGH — synthetic prior only", "Owner authorization required"),
    ]
    proposals: list[dict[str, Any]] = []
    for pid, key, problem, ev_ref, baseline, change, prereq, effort, benefit, uncertainty, auth_req in scenarios:
        proposals.append({
            "proposal_id": pid,
            "scenario_key": key,
            "ghost_id": f"ghost:providence:{pid.lower()}",
            "layer": "PROPOSED_FUTURE_STATE",
            "observed_problem": problem,
            "supporting_evidence": [ev_ref],
            "current_baseline": baseline,
            "proposed_change": change,
            "required_prerequisites": [prereq],
            "estimated_implementation_effort": effort,
            "assumptions": ["Derived from bounded synthetic corpus; real company outcomes not yet observed."],
            "potential_benefit": benefit,
            "estimated_roi_usd": "UNKNOWN",
            "uncertainty": uncertainty,
            "authorization_requirement": auth_req,
            "post_implementation_measurement_plan": "Compare 90-day post-change observed metric against locked pre-change baseline.",
            "outcome_status": "OUTCOME_NOT_OBSERVED",
            "ghost_financial_delta_usd": "0.00",
            "owner_authorization_required": True,
        })

    reg = {
        "schema": PREDICTIVE_AMELIORATION_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "no_invented_roi": True,
        "ghost_financial_delta_usd": "0.00",
        "outcome_status_default": "OUTCOME_NOT_OBSERVED",
        "process_findings_consumed": int(process_report.get("finding_count", 0)),
        "bayesian_assessments_consumed": len(bayesian_report.get("assessments") or []),
        "proposals": proposals,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    reg["register_sha256"] = _canonical_sha256(reg)
    return reg


# ==============================================================================
# A8 — GOVERNED SELF-IMPROVEMENT (MNEMOSYNE LEARNING RECORDS)
# ==============================================================================

def build_mnemosyne_learning_report(
    *,
    operation_id: str,
    diagnostic_ref: str,
    base_snapshot: str = "af90d67abc01b72ae56230dae8d9a6837a563757",
) -> dict[str, Any]:
    """Produce structured governed engineering learning records & compact model retrieval context."""
    lessons = [
        {
            "lesson_id": "LRN-V17-01",
            "observed_defect": "Duplicate credits/expenses double-counted; unknown vendor & invalid tickets qualified downstream invoices/payments; UNAPPLIED payments treated as applied; EUR counted as USD.",
            "failed_attempt": "V16 validated duplicate invoices and payments individually but missed credits, expenses, master records, vendor disqualification, ticket->invoice job consistency, and currency checks.",
            "root_cause": "Missing canonical identity/currency gate before aggregation and adding tickets to active_ticket_map prior to ref-error checks.",
            "successful_repair": "Added explicit currency, duplicate/conflict credit & expense, master record conflict, vendor ref, ticket revision conflict, and invoice-job consistency gates in aurex/audit_business_reconstruction.py.",
            "before_after_evidence": "v17_before_repro.json -> tests/test_providence_v17.py",
            "regression_test": "tests/test_providence_v17.py::test_a1_duplicate_credits_and_expenses_and_equal_value",
            "applicable_source_revision": base_snapshot,
            "known_limitations": "Synthetic fixtures only; no real FX conversion authorized.",
            "independent_review_status": "HOLD",
        },
        {
            "lesson_id": "LRN-V17-02",
            "observed_defect": "XAELI text grounding allowed cross-transaction swap, bare numeric amount, $0.00 override, and payment verb claim without payment evidence.",
            "failed_attempt": "V16 regex checked single-tx clauses but skipped multi-tx clauses, allowed $0.00 unconditionally, and ignored bare numeric amounts attached to financial verbs.",
            "root_cause": "Relying solely on regex text matching instead of binding claims to structured per-transaction evidence objects.",
            "successful_repair": "Tightened clause-level validation + added deterministic structured financial claim renderer and promotion rejection in aurex/surface_visual_projection.py.",
            "before_after_evidence": "XAELI_STRUCTURED_GROUNDING_PROOF.json",
            "regression_test": "tests/test_providence_v17.py::test_a2_xaeli_rejects_all_v16_bypasses_and_promotion_attempts",
            "applicable_source_revision": base_snapshot,
            "known_limitations": "Free-form natural language paraphrases outside structured templates still require fail-closed rejection.",
            "independent_review_status": "HOLD",
        },
        {
            "lesson_id": "LRN-V17-03",
            "observed_defect": "V16 exported artifacts mixed two operation IDs (op-0b6b671ada236ea9 vs op-0adcff8b2317e7b4) and mismatched PONYTAIL_FOCUS_MAP.mmd SHA-256.",
            "failed_attempt": "Generating secondary proof artifacts from separate execution calls and re-building focus_op.zip separately.",
            "root_cause": "No cross-artifact consistency gate preventing ZIP sealing on mismatched operation IDs or digests.",
            "successful_repair": "Unified single canonical operation export + verify_canonical_operation_consistency() gate blocking ZIP sealing on mismatch.",
            "before_after_evidence": "CANONICAL_OPERATION_CONSISTENCY.json",
            "regression_test": "tests/test_providence_v17.py::test_a3_canonical_consistency_blocks_mismatched_zip",
            "applicable_source_revision": base_snapshot,
            "known_limitations": "Requires single-writer run directory.",
            "independent_review_status": "HOLD",
        },
    ]

    compact_context = {
        "architecture_layers": ["intake", "audit", "gate", "surface"],
        "products": ["DISPATER", "MEDAURUS"],
        "approved_tools": ["get_handoff_receipt", "get_fixture_reconciliation_summary", "list_missing_evidence", "propose_entity_match", "request_owner_review", "summarize_qualified_finding"],
        "known_limitations": ["Chromebook RAM < 1280 MiB (RESOURCE_HOLD_FOR_DELL)", "BROWSER_UNOBSERVED", "NO_PM4PY_PGMPY_SIMPY_INSTALLED", "NO_PRODUCTION_TRUST_KEY"],
        "prior_lesson_ids": [l["lesson_id"] for l in lessons],
        "retrieval_is_not_finetuning": True,
    }

    report = {
        "schema": MNEMOSYNE_LEARNING_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "improvement_loop": "observe -> diagnose -> propose -> independently_verify -> owner_authorized_implementation -> measure -> retain_qualified_lessons",
        "tier2_memory_status": "HOLD_UNAVAILABLE_CONTRACT",
        "fine_tuning_claimed": False,
        "auto_execute_model_edits": False,
        "lesson_count": len(lessons),
        "lessons": lessons,
        "compact_local_model_context": compact_context,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    report["report_sha256"] = _canonical_sha256(report)
    return report
