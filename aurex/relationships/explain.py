"""Restate one stored DISPATER finding without adding authority.

Observed record hashes, the calculated or suspected amount, and confirmed
recovery stay in separate fields. Confirmed recovery from this path is 0.00.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from aurex.emet import imperium_event_id
from aurex.evidence_classes import evidence_class_for_claim
from aurex.evidence_kernel import digest
from aurex.relationships.contracts import CLAIM_BY_QUALIFICATION, EXPLANATION_VERSION


def explain_finding(finding: dict[str, Any]) -> dict[str, Any]:
    qualification = finding.get("qualification")
    claim = CLAIM_BY_QUALIFICATION.get(str(qualification))
    if claim is None:
        raise ValueError(f"finding qualification is outside the frozen map: {qualification!r}")
    evidence = finding.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("a material finding requires retrievable evidence")
    observed = []
    for item in evidence:
        if not isinstance(item, dict) or "kind" not in item or "record_sha256" not in item:
            raise ValueError("evidence item is missing its source reference")
        observed.append({"kind": item["kind"], "record_sha256": item["record_sha256"]})
    exposure = finding.get("exposure_usd")
    if not isinstance(exposure, str):
        raise ValueError("exposure must be the stored decimal string")
    workflow = finding.get("xaeli_explanation")
    if not isinstance(workflow, dict):
        raise ValueError("finding is missing the NOW CHANGED NEXT WHY PROOF text")
    return {
        "schema": EXPLANATION_VERSION,
        "finding_id": finding.get("finding_id"),
        "finding_sha256": finding.get("finding_sha256"),
        "authority": "NONE",
        "effect": "NONE",
        "independent_verification": "NOT_VERIFIED",
        "observed_facts": observed,
        "calculated_discrepancy_usd": exposure if claim == "CALCULATED_DISCREPANCY" else None,
        "suspected_exposure_usd": exposure if claim == "SUSPECTED_EXPOSURE" else None,
        "confirmed_recovery_usd": "0.00",
        "unverified_interpretation": claim == "UNVERIFIED_INTERPRETATION",
        "claim_class": claim,
        "evidence_class": evidence_class_for_claim(
            claim,
            withheld=str(finding.get("exposure_class") or "") == "WITHHELD_UNRESOLVED",
        ),
        "workflow": {
            "now": workflow.get("now"),
            "changed": workflow.get("changed"),
            "next": workflow.get("next"),
            "why": workflow.get("why"),
            "proof": workflow.get("proof"),
        },
        "limits": (
            "This explanation restates a stored DISPATER finding. "
            "It does not confirm recovery, authorize payment, or call a model."
        ),
    }


def _checked_event_identity(event: Mapping[str, Any]) -> None:
    """Recover an event identity from frozen fields; never trust a supplied id."""
    try:
        expected = imperium_event_id(
            event["qualification_id"],
            contract=event["contract"],
            event_type=event["event_type"],
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("event identity is not recoverable") from error
    if event.get("event_id") != expected:
        raise ValueError("event id is not bound to its qualification identity")
    tenant_id = event.get("tenant_id")
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("event tenant identity is missing")


def explain_qualification_event(event: Mapping[str, Any]) -> dict[str, Any]:
    """Project one persisted IMPERIUM qualification event for XAELI/OMNIVISION consumers."""
    if not isinstance(event, Mapping):
        raise ValueError("event must be a mapping")
    if event.get("authority_state") != "NONE" or event.get("permitted_effect") != "NONE":
        raise ValueError("persisted event violates NONE authority/effect invariant")
    _checked_event_identity(event)

    sources = event.get("sources")
    source_rows = [dict(item) for item in sources if isinstance(item, Mapping)] if isinstance(sources, list) else []
    workbook_refs = [
        {
            "sheet": item.get("sheet"),
            "cell": item.get("cell"),
            "record_id": item.get("record_id"),
            "formula_text": item.get("formula_text") or None,
            "verified_calculation": item.get("verified_calculation") or None,
            "calculation_status": item.get("calculation_status"),
            "source_sha256": item.get("source_sha256"),
        }
        for item in source_rows
        if item.get("sheet") or item.get("cell")
    ]
    distinct_digests = sorted(
        {str(item["source_sha256"]) for item in source_rows if item.get("source_sha256")}
    )
    xaeli = event.get("xaeli_explanation")
    workflow = dict(xaeli) if isinstance(xaeli, Mapping) else {
        "now": f"Qualification {event.get('qualification_id')} recorded as {event.get('qualification_state')}.",
        "changed": f"Candidate {event.get('candidate_sha')} evaluated against assignment {event.get('assignment_id')}.",
        "next": "Human review required before any downstream action.",
        "why": "Persisted EMET/IMPERIUM qualification event.",
        "proof": f"Event {event.get('event_id')} evidence {event.get('evidence_digest')}",
    }
    source_identity = event.get("source_identity")
    if not isinstance(source_identity, Mapping):
        source_identity = {
            "files": sorted({str(item.get("source_filename", "")) for item in source_rows if item.get("source_filename")}),
            "source_digests": distinct_digests,
            "record_ids": [str(item.get("record_id", "")) for item in source_rows if item.get("record_id")],
            "reviewer_id": event.get("reviewer_id"),
            "authorization_id": event.get("authorization_id"),
        }

    return {
        "schema": EXPLANATION_VERSION,
        "event_id": event.get("event_id"),
        "source_event_sha256": digest(dict(event)),
        "event_type": event.get("event_type"),
        "contract": event.get("contract"),
        "tenant_id": event.get("tenant_id"),
        "qualification_id": event.get("qualification_id"),
        "occurred_at": event.get("occurred_at"),
        "authority": "NONE",
        "effect": "NONE",
        "independent_verification": "NOT_VERIFIED",
        "source_identity": dict(source_identity),
        "workbook_references": workbook_refs,
        "financial_discrepancy": {
            "finding_id": event.get("finding_id"),
            "exposure_usd": event.get("exposure"),
            "confirmed_recovery_usd": event.get("confirmed_recovery", "0.00"),
            "currency": event.get("currency"),
            "rule_version": event.get("rule_version"),
            "rule_sha256": event.get("rule_sha256"),
        }
        if event.get("finding_id") is not None
        else None,
        "review_status": {
            "qualification_state": event.get("qualification_state"),
            "authority_state": event.get("authority_state"),
            "permitted_effect": event.get("permitted_effect"),
            "human_review_required": event.get("human_review_required", True),
        },
        "evidence_coverage": {
            "source_count": len(source_rows),
            "distinct_source_digests": len(distinct_digests),
            "workbook_cell_refs": len(workbook_refs),
            "verified_formula_cells": sum(
                1 for ref in workbook_refs if str(ref.get("calculation_status", "")).startswith("VERIFIED")
            ),
            "evidence_digest": event.get("evidence_digest"),
        },
        "workflow": {
            "now": workflow.get("now"),
            "changed": workflow.get("changed"),
            "next": workflow.get("next"),
            "why": workflow.get("why"),
            "proof": workflow.get("proof"),
        },
        "limits": (
            "Projected from persisted IMPERIUM events only. "
            "No fabricated operational activity; confirmed recovery remains 0.00 without human verification."
        ),
    }


def project_imperium_events(db_path: str, tenant_id: str, *, limit: int = 50) -> dict[str, Any]:
    """Read persisted IMPERIUM events for ``tenant_id`` without creating or mutating state."""
    from aurex.emet_store import EmetStore, validate_event_read_scope

    validate_event_read_scope(tenant_id, limit)
    database_state = "PRESENT" if Path(db_path).is_file() else "ABSENT"
    projection: dict[str, Any] = {
        "schema": "aurex.imperium.consumer_projection.v1",
        "tenant_id": tenant_id,
        "database_state": database_state,
        "count": 0,
        "events": [],
        "authority": "NONE",
        "financial_authority": "NONE",
        "production": "HOLD",
        "remaining_wiring": "OMNIVISION frontend consumer component is not mounted in this repo; API/JSON projection is active.",
    }
    if database_state == "ABSENT":
        return projection
    events = EmetStore.read_events(db_path, tenant_id, limit=limit)
    projected = [explain_qualification_event(event) for event in events]
    projection["count"] = len(projected)
    projection["events"] = projected
    return projection
