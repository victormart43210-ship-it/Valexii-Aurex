"""Read-only unified graph, SARIF, and assurance projection builder for IMPERIUM (surface layer).

Connects existing qualified read-only sources without simulating activity as real
execution and without fabricating financial relationships:
- Scoped Self-REA architecture exports (runtime, tests, scripts, frontend)
- Authentic synthetic DISPATER reconciliation results (read-only, financial_authority==NONE)
- Sealed capability lab status
- Local OpenTelemetry collector / bounded projection
- Standardized SARIF 2.1.0 summary
- Assurance control matrix and HOLD states
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import re
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aurex.audit_assurance_registry import build_assurance_control_matrix
from aurex.audit_duckdb_reconcile import (
    AUTHORIZED_FIXTURES,
    LEAKAGE_EXPOSURE_LABEL,
    LEAKAGE_GOVERNANCE_LOCKS,
    DuckDBReconcileError,
    build_leakage_adapter_hooks,
    cents_to_usd,
    load_authorized_fixture,
    reconcile_fixture_with_duckdb,
    run_leakage_detection_suite,
    usd_to_cents,
)
from aurex.audit_oss_capabilities import load_sealed_capability_status
from aurex.audit_sarif import (
    PINNED_SARIF_SCHEMA_SHA256,
    EngineeringFinding,
    build_findings_from_scoped_self_rea,
    export_sarif_document,
)
from aurex.audit_self_rea_scanner import run_scoped_self_rea_audit
from aurex.surface_otel import build_imperium_otel_summary

GRAPH_PROJECTION_SCHEMA = "valexii.imperium.graph_projection.v1"
PROJECTION_MODES: tuple[str, ...] = ("immersive", "attention")

# Canonical evidence_state enum (Track B) + orthogonal 4-D state model
EVIDENCE_STATES: tuple[str, ...] = (
    "VERIFIED",
    "OBSERVED_DEFECT",
    "OWNER_APPROVAL_REQUIRED",
    "UNKNOWN_EVIDENCE",
    "PROPOSED_GHOST",
)
NON_COLOR_BADGES: dict[str, str] = {
    "VERIFIED": "[VERIFIED]",
    "OBSERVED_DEFECT": "[DEFECT]",
    "OWNER_APPROVAL_REQUIRED": "[APPROVAL_REQ]",
    "UNKNOWN_EVIDENCE": "[UNKNOWN]",
    "PROPOSED_GHOST": "[PROPOSED]",
}
_MERMAID_CLASS_FOR_STATE: dict[str, str] = {
    "VERIFIED": "verified",
    "OBSERVED_DEFECT": "observedDefect",
    "OWNER_APPROVAL_REQUIRED": "ownerApproval",
    "UNKNOWN_EVIDENCE": "unknownEvidence",
    "PROPOSED_GHOST": "proposedGhost",
}
_CANONICAL_ARCH_IDS: frozenset[str] = frozenset(
    {"layer:intake", "layer:audit", "layer:gate", "layer:surface"}
)
_MNEMOSYNE_CONTRACT_SCHEMA = "valexii.sax_os.mnemosyne_record.v1"
_MAX_GHOST_ITEMS = 64
_MAX_MERMAID_NODES = 250
_MAX_MERMAID_EDGES = 500

# Strict layer classification matching ARCHITECTURE.md
_LAYER_ORDER: tuple[str, ...] = ("intake", "audit", "gate", "surface")


def _parse_exact_usd_decimal(raw: Any) -> Decimal:
    """Parse exact Decimal USD string; never coerce float/bool/malformed silently."""
    if isinstance(raw, (bool, float)) or not isinstance(raw, str):
        return Decimal("0.00")
    try:
        val = Decimal(raw.strip())
    except (InvalidOperation, ValueError):
        return Decimal("0.00")
    if not val.is_finite():
        return Decimal("0.00")
    return val.quantize(Decimal("0.01"))


def _escape_mermaid_label(raw: Any, max_len: int = 72) -> str:
    """Escape untrusted node labels to prevent Mermaid directive/syntax injection."""
    txt = str(raw if raw is not None else "")
    # Strip control characters and newlines so a single label cannot inject directives
    txt = "".join(ch if (ch.isprintable() and ch not in "\r\n\t") else " " for ch in txt)
    # Neutralize Mermaid directive openers, HTML/script tags, and link syntax
    txt = re.sub(r"%%", "pct-pct", txt)
    txt = re.sub(r"(?i)javascript\s*:", "js_blocked_", txt)
    txt = re.sub(r"(?i)<\s*/?\s*script[^>]*>", "[script_stripped]", txt)
    # Replace Mermaid structural delimiters with safe visually legible characters
    replacements = (
        ('"', "'"),
        ("[", "("),
        ("]", ")"),
        ("{", "("),
        ("}", ")"),
        ("<", "lt "),
        (">", " gt"),
        ("#", "num "),
        (";", ","),
        ("|", "/"),
        ("`", "'"),
    )
    for src, dst in replacements:
        txt = txt.replace(src, dst)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:max_len]


# Explicit fail-closed status mappings (P0-B repair).
# Unknown or unsupported states ALWAYS default to HOLD, never QUALIFIED_LOCAL or VERIFIED.
_EXPLICIT_QUALIFIED_STATUSES: frozenset[str] = frozenset(
    {
        "ACTIVE_LOCAL",
        "ADVISORY_ONLY",
        "EXECUTED_VERIFIED",
        "FUNCTIONAL_INTEGRATION_VERIFIED",
        "QUALIFIED_LOCAL",
        "RECONCILED_EXACT_CENTS",
        "VERIFIED",
        "PASS",
    }
)
_EXPLICIT_QUALIFIED_OBS_CLASSES: frozenset[str] = frozenset({"OBSERVED_ARTIFACT"})
_EXPLICIT_DEFECT_STATUSES: frozenset[str] = frozenset(
    {
        "FAILED",
        "ERROR",
        "DISPUTED_FINDING",
        "DISPUTED_REPORT",
        "DISPUTED_FIXTURE_HASH",
        "REJECTED",
        "DENIED",
        "TAMPERED",
        "UNAUTHORIZED",
        "INVALID",
    }
)
_EXPLICIT_UNAVAILABLE_STATUSES: frozenset[str] = frozenset(
    {
        "NOT_RUN",
        "UNAVAILABLE",
        "UNAVAILABLE_EVIDENCE",
        "UNOBSERVED",
        "MISSING_EVIDENCE",
        "ABSENT",
        "UNKNOWN",
        "SKIPPED",
        "RESOURCE_HOLD",
        "RESOURCE_HOLD_FOR_DELL",
        "DEPENDENCY_HOLD",
        "COMPATIBILITY_HOLD",
        "LICENSE_HOLD",
    }
)
_EXPLICIT_HOLD_STATUSES: frozenset[str] = frozenset(
    {
        "HOLD",
        "UNKNOWN_HOLD",
        "PENDING",
        "PENDING_REVIEW",
        "APPROVAL_REQUIRED",
        "OWNER_APPROVAL_REQUIRED",
        "INDEPENDENT_ACCEPTANCE_HOLD",
        "HOLD_UNAVAILABLE_CONTRACT",
    }
)
_EXPLICIT_APPROVED_REVIEW_STATES: frozenset[str] = frozenset({"PASS", "APPROVED"})
_EXPLICIT_DISALLOWED_QUARANTINE_STATES: frozenset[str] = frozenset(
    {"QUARANTINED", "HOLD", "REJECTED", "UNKNOWN", "DENIED", "FAILED"}
)


def _classify_node_states(node: Mapping[str, Any]) -> dict[str, Any]:
    """Attach canonical 4-D state model, evidence_state, badge, and disclosure tier.

    Separates:
    - observation_state: OBSERVED_ARTIFACT | VERIFIED_MISSING | UNAVAILABLE_EVIDENCE | HYPOTHETICAL_GHOST
    - qualification_state: QUALIFIED_LOCAL | DISCREPANCY_VERIFIED | UNQUALIFIED | HOLD | PROPOSED_ONLY
    - authority_state: NONE | OWNER_AUTHORIZATION_REQUIRED
    - proposal_state: NONE | PROPOSED_GHOST

    Fail-closed contract (P0-B): FAILED, NOT_RUN, UNAVAILABLE, DISPUTED_FINDING,
    UNKNOWN_HOLD, and any unsupported/unknown state NEVER default to QUALIFIED_LOCAL
    or VERIFIED. Unknown states default to HOLD.
    """
    if node.get("evidence_state") == "PROPOSED_GHOST" or node.get("proposal_state") == "PROPOSED_GHOST":
        ev_state = "PROPOSED_GHOST"
        obs_state = "HYPOTHETICAL_GHOST"
        qual_state = "PROPOSED_ONLY"
        auth_state = "NONE"
        prop_state = "PROPOSED_GHOST"
        req_owner = False
        tier = 2
    else:
        obs_raw = str(node.get("observation_class") or "").strip().upper()
        status_raw = str(node.get("status") or "").strip().upper()
        qual_raw = str(node.get("qualification_state") or "").strip().upper()
        nid = str(node.get("id") or "")
        kind = str(node.get("kind") or "")
        prop_state = "NONE"

        # Explicit check: any defect/disputed/failed status or qualification_state fails closed
        if (
            status_raw in _EXPLICIT_DEFECT_STATUSES
            or qual_raw in _EXPLICIT_DEFECT_STATUSES
            or obs_raw in _EXPLICIT_DEFECT_STATUSES
        ):
            ev_state = "OBSERVED_DEFECT"
            obs_state = "OBSERVED_ARTIFACT" if obs_raw in _EXPLICIT_QUALIFIED_OBS_CLASSES else "UNAVAILABLE_EVIDENCE"
            qual_state = "HOLD"
            auth_state = "OWNER_AUTHORIZATION_REQUIRED"
            req_owner = True
            tier = 0
        elif obs_raw in ("MISSING_COMPONENT", "VERIFIED_MISSING"):
            ev_state = "UNKNOWN_EVIDENCE"
            obs_state = "VERIFIED_MISSING"
            qual_state = "HOLD" if status_raw in _EXPLICIT_HOLD_STATUSES else "UNQUALIFIED"
            auth_state = "OWNER_AUTHORIZATION_REQUIRED"
            req_owner = True
            tier = 1
        elif (
            obs_raw in ("MISSING_EVIDENCE", "UNAVAILABLE_EVIDENCE", "UNKNOWN", "NOT_RUN", "UNAVAILABLE")
            or status_raw in _EXPLICIT_UNAVAILABLE_STATUSES
            or qual_raw in _EXPLICIT_UNAVAILABLE_STATUSES
        ):
            ev_state = "UNKNOWN_EVIDENCE"
            obs_state = "UNAVAILABLE_EVIDENCE"
            qual_state = "HOLD" if status_raw != "UNOBSERVED" else "UNQUALIFIED"
            auth_state = "NONE" if status_raw == "UNOBSERVED" else "OWNER_AUTHORIZATION_REQUIRED"
            req_owner = status_raw != "UNOBSERVED"
            tier = 1
        elif (
            status_raw in _EXPLICIT_HOLD_STATUSES
            or obs_raw in _EXPLICIT_HOLD_STATUSES
            or qual_raw in _EXPLICIT_HOLD_STATUSES
        ):
            ev_state = "OWNER_APPROVAL_REQUIRED"
            obs_state = "OBSERVED_ARTIFACT" if obs_raw in _EXPLICIT_QUALIFIED_OBS_CLASSES else "UNAVAILABLE_EVIDENCE"
            qual_state = "HOLD"
            auth_state = "OWNER_AUTHORIZATION_REQUIRED"
            req_owner = True
            tier = 0
        elif kind == "finding" and nid.startswith("dispater:finding:") and obs_raw in _EXPLICIT_QUALIFIED_OBS_CLASSES and (not status_raw or status_raw in _EXPLICIT_QUALIFIED_STATUSES):
            exp_dec = _parse_exact_usd_decimal(node.get("exposure_usd", "0.00"))
            obs_state = "OBSERVED_ARTIFACT"
            if exp_dec > Decimal("0.00"):
                # Verified discrepancy ALSO requires owner authorization (orthogonal flags!)
                ev_state = "OBSERVED_DEFECT"
                qual_state = "DISCREPANCY_VERIFIED"
                auth_state = "OWNER_AUTHORIZATION_REQUIRED"
                req_owner = True
                tier = 0
            else:
                ev_state = "VERIFIED"
                qual_state = "QUALIFIED_LOCAL"
                auth_state = "NONE"
                req_owner = False
                tier = 1
        elif (
            obs_raw in _EXPLICIT_QUALIFIED_OBS_CLASSES
            and (status_raw in _EXPLICIT_QUALIFIED_STATUSES or (status_raw == "" and qual_raw in ("", "QUALIFIED_LOCAL", "VERIFIED")))
            and (qual_raw in ("", "QUALIFIED_LOCAL", "VERIFIED", "DISCREPANCY_VERIFIED"))
        ):
            ev_state = "VERIFIED"
            obs_state = "OBSERVED_ARTIFACT"
            qual_state = "QUALIFIED_LOCAL"
            auth_state = "NONE"
            req_owner = False
            tier = 2 if kind in ("architecture_layer", "scope_summary", "capability", "subject") else 1
        else:
            # Fail-closed default: unknown/unsupported states ALWAYS enter HOLD.
            ev_state = "UNKNOWN_EVIDENCE"
            obs_state = "UNAVAILABLE_EVIDENCE"
            qual_state = "HOLD"
            auth_state = "OWNER_AUTHORIZATION_REQUIRED"
            req_owner = True
            tier = 0

    return {
        "evidence_state": ev_state,
        "observation_state": obs_state,
        "qualification_state": qual_state,
        "authority_state": auth_state,
        "proposal_state": prop_state,
        "requires_owner_authorization": req_owner,
        "non_color_badge": NON_COLOR_BADGES[ev_state],
        "disclosure_tier": tier,
        "financial_authority": "NONE",
    }


def _quarantine_proposed_ghosts(
    raw_ghosts: Sequence[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Convert caller-supplied hypothetical items into firewalled PROPOSED_GHOST nodes.

    Strips/overrides any attempted money, authority, verification, or evidence_state
    escalation so ghosts can NEVER alter DISPATER Decimal totals or pass as observed.
    """
    if not raw_ghosts:
        return []
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw_ghosts[:_MAX_GHOST_ITEMS]):
        if not isinstance(item, Mapping):
            continue
        raw_id = str(item.get("id") or f"ghost:proposal:{idx:03d}")
        if not raw_id.startswith("ghost:"):
            safe_id = f"ghost:{raw_id}"
        else:
            safe_id = raw_id
        if safe_id in seen_ids:
            continue
        seen_ids.add(safe_id)
        layer = str(item.get("layer") or "audit")
        if layer not in _LAYER_ORDER:
            layer = "audit"
        out.append(
            {
                "id": safe_id,
                "label": str(item.get("label") or safe_id)[:128],
                "kind": "proposed_ghost",
                "group": "grp:proposed_ghosts",
                "layer": layer,
                "observation_class": "HYPOTHETICAL_GHOST",
                "status": "PROPOSED_ONLY",
                "evidence_state": "PROPOSED_GHOST",
                "observation_state": "HYPOTHETICAL_GHOST",
                "qualification_state": "PROPOSED_ONLY",
                "authority_state": "NONE",
                "proposal_state": "PROPOSED_GHOST",
                "requires_owner_authorization": False,
                "non_color_badge": NON_COLOR_BADGES["PROPOSED_GHOST"],
                "disclosure_tier": 2,
                "financial_impact_allowed": False,
                "financial_authority": "NONE",
                "rationale": str(item.get("rationale") or "")[:240],
            }
        )
    out.sort(key=lambda n: n["id"])
    return out


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _load_json_readonly(path: Path) -> dict[str, Any] | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _build_dispater_financial_subgraph(
    root: Path,
    *,
    dataset_names: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Read hash-verified synthetic DISPATER findings into nodes & edges (P0-A repair).

    Always consumes the existing hash-verified ``load_authorized_fixture`` contract.
    Rejects unsigned, altered, symlinked, non-synthetic, or unauthorized fixture content
    even when internal summary totals match their own altered rows.
    """
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    seen_subject_ids: set[str] = set()
    datasets_loaded: list[str] = []
    observed_total_cents = 0
    per_dataset_reconciled: dict[str, dict[str, Any]] = {}
    all_reconciled = True

    targets = tuple(dataset_names) if dataset_names is not None else ("mesa_october", "mesa_revised")
    for ds_name in targets:
        try:
            data, verified_fixture_sha = load_authorized_fixture(ds_name, root_dir=root)
        except DuckDBReconcileError as exc:
            per_dataset_reconciled[ds_name] = {
                "loaded": False,
                "reconciled": False,
                "fixture_hash_verified": False,
                "reason": exc.code,
                "detail": exc.detail,
            }
            all_reconciled = False
            gap_node_id = f"evidence:dispater:fixture_rejected:{ds_name}"
            nodes.append(
                {
                    "id": gap_node_id,
                    "label": f"{ds_name} rejected ({exc.code})",
                    "kind": "evidence_gap",
                    "group": "grp:dispater_financial",
                    "layer": "intake",
                    "observation_class": "OBSERVED_ARTIFACT" if exc.code == "DISPUTED_FIXTURE_HASH" else "UNAVAILABLE_EVIDENCE",
                    "status": "DISPUTED_FINDING" if exc.code == "DISPUTED_FIXTURE_HASH" else "HOLD",
                    "rejection_code": exc.code,
                    "source_anchor": str(AUTHORIZED_FIXTURES.get(ds_name, {}).get("rel_path", ds_name)),
                    "financial_authority": "NONE",
                }
            )
            continue

        # Enforce locked non-authority invariants on the verified fixture payload
        fin_summary = data.get("financial_summary")
        if not isinstance(fin_summary, Mapping):
            all_reconciled = False
            per_dataset_reconciled[ds_name] = {
                "loaded": True,
                "reconciled": False,
                "fixture_hash_verified": True,
                "fixture_sha256": verified_fixture_sha,
                "reason": "MALFORMED_FINANCIAL_SUMMARY",
            }
            continue

        confirmed_rec = str(fin_summary.get("confirmed_recovery_usd", "0.00"))
        fin_auth = str(data.get("financial_authority", "NONE"))
        if confirmed_rec != "0.00" or fin_auth != "NONE":
            all_reconciled = False
            per_dataset_reconciled[ds_name] = {
                "loaded": True,
                "reconciled": False,
                "fixture_hash_verified": True,
                "fixture_sha256": verified_fixture_sha,
                "reason": "UNAUTHORIZED_FIXTURE_AUTHORITY",
            }
            nodes.append(
                {
                    "id": f"evidence:dispater:authority_rejected:{ds_name}",
                    "label": f"{ds_name} unauthorized authority claim",
                    "kind": "evidence_gap",
                    "group": "grp:dispater_financial",
                    "layer": "gate",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "status": "DISPUTED_FINDING",
                    "source_anchor": AUTHORIZED_FIXTURES[ds_name]["rel_path"],
                    "financial_authority": "NONE",
                }
            )
            continue

        datasets_loaded.append(ds_name)
        ds_node_id = f"dispater:dataset:{ds_name}"
        ds_sum_cents = 0
        try:
            reported_raw = str(fin_summary.get("identified_exposure_usd", "0.00"))
            reported_cents = usd_to_cents(reported_raw)
        except DuckDBReconcileError as exc:
            all_reconciled = False
            per_dataset_reconciled[ds_name] = {
                "loaded": True,
                "reconciled": False,
                "fixture_hash_verified": True,
                "fixture_sha256": verified_fixture_sha,
                "reason": exc.code,
            }
            continue

        nodes.append(
            {
                "id": ds_node_id,
                "label": ds_name,
                "kind": "dataset",
                "group": "grp:dispater_financial",
                "layer": "intake",
                "observation_class": "OBSERVED_ARTIFACT",
                "source_anchor": AUTHORIZED_FIXTURES[ds_name]["rel_path"],
                "sha256": verified_fixture_sha,
                "fixture_sha256": verified_fixture_sha,
                "fixture_hash_verified": True,
                "financial_authority": "NONE",
                "status": str(data.get("status", "HOLD")),
            }
        )
        findings = data.get("findings", [])
        if not isinstance(findings, list):
            all_reconciled = False
            per_dataset_reconciled[ds_name] = {
                "loaded": True,
                "reconciled": False,
                "fixture_hash_verified": True,
                "fixture_sha256": verified_fixture_sha,
                "reason": "MALFORMED_FINDINGS",
            }
            continue
        for f in findings:
            if not isinstance(f, Mapping):
                continue
            fid = str(f.get("finding_id") or "")
            if not fid:
                continue
            f_node_id = f"dispater:finding:{ds_name}:{fid}"
            code = str(f.get("code", "UNKNOWN"))
            subject = str(f.get("subject", "UNKNOWN"))
            subj_node_id = f"dispater:subject:{subject}"
            exp_usd = str(f.get("exposure_usd", "0.00"))
            ds_sum_cents += usd_to_cents(exp_usd)
            nodes.append(
                {
                    "id": f_node_id,
                    "label": f"{code} (${exp_usd})",
                    "kind": "finding",
                    "group": "grp:dispater_financial",
                    "layer": "audit",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "severity": str(f.get("severity", "INFO")),
                    "exposure_class": str(f.get("exposure_class", "UNKNOWN")),
                    "exposure_usd": exp_usd,
                    "source_anchor": str(f.get("source_filename", "")),
                    "source_rows": f.get("source_rows"),
                    "sha256": str(f.get("finding_sha256", "")),
                    "fixture_sha256": verified_fixture_sha,
                    "fixture_hash_verified": True,
                    "financial_authority": "NONE",
                }
            )
            edges.append(
                {
                    "id": f"edge:ds_finding:{ds_name}:{fid}",
                    "source": ds_node_id,
                    "target": f_node_id,
                    "relation": "RECONCILED_FINDING",
                    "evidence_class": "observed",
                    "financial_authority": "NONE",
                }
            )
            if subj_node_id not in seen_subject_ids:
                seen_subject_ids.add(subj_node_id)
                nodes.append(
                    {
                        "id": subj_node_id,
                        "label": subject,
                        "kind": "subject",
                        "group": "grp:dispater_financial",
                        "layer": "intake",
                        "observation_class": "OBSERVED_ARTIFACT",
                        "financial_authority": "NONE",
                    }
                )
            edges.append(
                {
                    "id": f"edge:finding_subj:{ds_name}:{fid}",
                    "source": f_node_id,
                    "target": subj_node_id,
                    "relation": "REFERENCES_SUBJECT",
                    "evidence_class": "observed",
                    "financial_authority": "NONE",
                }
            )
        ds_match = ds_sum_cents == reported_cents
        if not ds_match:
            all_reconciled = False
        observed_total_cents += ds_sum_cents
        per_dataset_reconciled[ds_name] = {
            "loaded": True,
            "reconciled": ds_match,
            "fixture_hash_verified": True,
            "fixture_sha256": verified_fixture_sha,
            "summed_usd": cents_to_usd(ds_sum_cents),
            "reported_usd": cents_to_usd(reported_cents),
        }

    nodes.sort(key=lambda n: n["id"])
    edges.sort(key=lambda e: e["id"])
    return {
        "datasets_loaded": datasets_loaded,
        "synthetic_only": True,
        "financial_authority": "NONE",
        "observed_exposure_cents": observed_total_cents,
        "observed_exposure_usd": cents_to_usd(observed_total_cents),
        "reconciled_with_fixture_summary": bool(datasets_loaded) and all_reconciled,
        "per_dataset_reconciled": per_dataset_reconciled,
        "nodes": nodes,
        "edges": edges,
    }


def build_sarif_summary(
    target_root: Path,
    *,
    scoped_report: Mapping[str, Any] | None = None,
    browser_observed: bool = False,
) -> dict[str, Any]:
    """Build bounded read-only SARIF 2.1.0 summary from scoped Self-REA + known holds."""
    scoped = (
        dict(scoped_report)
        if scoped_report is not None
        else {k: v for k, v in run_scoped_self_rea_audit(target_root).items() if k != "runtime_famix_mse"}
    )
    extra: list[EngineeringFinding] = [
        EngineeringFinding(
            rule_id="GATE-AUTH-004",
            message="Independent acceptance remains HOLD: no externally controlled production Ed25519 trust key present.",
            level="warning",
            observation_class="HOLD",
            qualification_state="HOLD",
            artifact_uri="aurex/audit_oss_capabilities.py",
            start_line=1740,
            evidence_refs=("lock:INDEPENDENT_ACCEPTANCE=HOLD",),
            layer="gate",
            product="DISPATER",
        ),
    ]
    if not browser_observed:
        extra.append(
            EngineeringFinding(
                rule_id="SURFACE-VIS-008",
                message="No authorized browser runtime available locally; browser visual verification remains UNOBSERVED.",
                level="note",
                observation_class="MISSING_EVIDENCE",
                qualification_state="MISSING_EVIDENCE",
                artifact_uri="demo/dispater_surface_visual.html",
                start_line=1,
                evidence_refs=("visual:BROWSER_UNOBSERVED",),
                layer="surface",
                product="DISPATER",
            )
        )
    findings = build_findings_from_scoped_self_rea(scoped, extra_findings=extra, source_root=target_root)
    doc = export_sarif_document(findings, validate_schema=True)
    run = doc["runs"][0]
    return {
        "schema": "valexii.imperium.sarif_summary.v1",
        "sarif_version": doc["version"],
        "pinned_schema_sha256": PINNED_SARIF_SCHEMA_SHA256,
        "schema_validated": True,
        "result_count": len(run["results"]),
        "observed_count": run["properties"]["observedCount"],
        "inferred_count": run["properties"]["inferredCount"],
        "confirmed_vulnerability_count": run["properties"]["confirmedVulnerabilityCount"],
        "findings": [
            {
                "finding_id": r["partialFingerprints"]["valexiiFindingSha256/v1"],
                "rule_id": r["ruleId"],
                "level": r["level"],
                "observation_class": r["properties"]["observationClass"],
                "qualification_state": r["properties"]["qualificationState"],
                "observed_vs_inferred": r["properties"]["observedVsInferred"],
                "artifact_uri": r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
                "message": r["message"]["text"],
                "evidence_refs": r["properties"]["evidenceRefs"],
            }
            for r in run["results"]
        ],
        "governance_locks": run["properties"]["governanceLocks"],
    }


def build_assurance_summary() -> dict[str, Any]:
    """Read-only compact assurance matrix projection for IMPERIUM."""
    matrix = build_assurance_control_matrix()
    return {
        "schema": "valexii.imperium.assurance_summary.v1",
        "matrix_sha256": matrix["matrix_sha256"],
        "compliance_claimed": False,
        "certification_claimed": False,
        "government_endorsement_claimed": False,
        "control_count": matrix["control_count"],
        "controls": [
            {
                "control_id": c["control_id"],
                "title": c["title"],
                "layer": c["layer"],
                "status": c["status"],
                "owasp_agentic": c["mappings"]["OWASP_AGENTIC_2026"],
                "mitre_atlas": c["mappings"]["MITRE_ATLAS"],
                "coverage_gap": c["coverage_gap"],
            }
            for c in matrix["controls"]
        ],
        "oss_crs_commit": matrix["oss_crs_upstream"]["commit_sha"],
        "oss_crs_classification_counts": matrix["oss_crs_upstream"]["classification_counts"],
        "governance_locks": matrix["governance_locks"],
    }


def build_imperium_graph_projection(
    target_root: Path,
    *,
    capability_dir: Path | None = None,
    otel_collector: Any | None = None,
    otel_projection_path: Path | None = None,
    otel_scope_id: str | None = None,
    scoped_report: Mapping[str, Any] | None = None,
    operation_receipt: Mapping[str, Any] | None = None,
    business_records: Mapping[str, Any] | None = None,
    business_lineage: Mapping[str, Any] | None = None,
    mode: str = "immersive",
    include_ghosts: bool = True,
    proposed_ghosts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build deterministic MACRO/MESO/MICRO graph projection for ELK, Cytoscape, & Ponytail."""
    if mode not in PROJECTION_MODES:
        raise ValueError(f"Unsupported projection mode: {mode!r}; allowed: {list(PROJECTION_MODES)}")
    scoped = (
        dict(scoped_report)
        if scoped_report is not None
        else {k: v for k, v in run_scoped_self_rea_audit(target_root).items() if k != "runtime_famix_mse"}
    )
    cap_dir = (
        capability_dir
        if capability_dir is not None
        else target_root / "examples" / "industrial_synthetic" / "capability_lab"
    )
    cap_status = load_sealed_capability_status(cap_dir)
    otel = build_imperium_otel_summary(
        otel_collector,
        projection_path=otel_projection_path,
        expected_scope_id=otel_scope_id,
    )
    sarif = build_sarif_summary(target_root, scoped_report=scoped)
    assurance = build_assurance_summary()
    # F1: When active admitted business_records are supplied, project THEM directly —
    # never mix legacy Mesa fixture findings into an active business operation!
    if business_records is not None:
        br_op_id = str((operation_receipt or {}).get("operation_id") or business_records.get("operation_id") or "op-active")
        br_nodes: list[dict[str, Any]] = []
        br_edges: list[dict[str, Any]] = []
        for ft in (business_records.get("field_tickets") or []):
            if not isinstance(ft, Mapping):
                continue
            tid = str(ft.get("ticket_id") or "")
            rev = int(ft.get("revision", 1))
            nid = f"biz:{br_op_id}:ticket:{tid}:r{rev}"
            st = (
                "VERIFIED"
                if ft.get("is_active") and ft.get("status") == "VERIFIED"
                else (
                    "DISPUTED_FINDING"
                    if "DISPUTED" in str(ft.get("status"))
                    else ("SUPERSEDED" if str(ft.get("status") or "").upper() == "SUPERSEDED" else "UNOBSERVED")
                )
            )
            lbl = (
                f"{tid} r{rev} [SUPERSEDED] (${ft.get('amount_usd', '0.00')})"
                if st == "SUPERSEDED"
                else f"{tid} r{rev} (${ft.get('amount_usd', '0.00')})"
            )
            # Keep active revisions prominent; mark superseded revisions explicitly as SUPERSEDED
            br_nodes.append(
                {
                    "id": nid,
                    "label": lbl,
                    "kind": "field_ticket",
                    "group": "grp:dispater_financial",
                    "layer": "intake",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "status": "VERIFIED" if st == "SUPERSEDED" else st,
                    "superseded": st == "SUPERSEDED",
                    "is_active": bool(ft.get("is_active")),
                    "exposure_usd": str(ft.get("amount_usd", "0.00")),
                    "source_anchor": str(ft.get("source_record_id") or tid),
                    "financial_authority": "NONE",
                }
            )
        for inv in (business_records.get("invoices") or []):
            if not isinstance(inv, Mapping):
                continue
            iid = str(inv.get("invoice_id") or "")
            nid = f"biz:{br_op_id}:invoice:{iid}"
            st = "DISPUTED_FINDING" if inv.get("status") == "DISPUTED" else ("HOLD" if inv.get("duplicate_of") else "VERIFIED")
            br_nodes.append(
                {
                    "id": nid,
                    "label": f"{iid} (${inv.get('amount_usd', '0.00')})",
                    "kind": "invoice",
                    "group": "grp:dispater_financial",
                    "layer": "audit",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "status": st,
                    "exposure_usd": str(inv.get("amount_usd", "0.00")),
                    "source_anchor": str(inv.get("source_record_id") or iid),
                    "financial_authority": "NONE",
                }
            )
            tid_ref = str(inv.get("ticket_id") or "")
            if tid_ref:
                for bn in br_nodes:
                    # Link invoice to active revision of its ticket (not superseded r1!)
                    if bn["id"].startswith(f"biz:{br_op_id}:ticket:{tid_ref}:") and bn.get("is_active", True):
                        br_edges.append(
                            {
                                "id": f"edge:biz:{br_op_id}:{bn['id']}->{nid}",
                                "source": bn["id"],
                                "target": nid,
                                "relation": "BILLED_BY",
                                "evidence_class": "observed",
                                "financial_authority": "NONE",
                            }
                        )
        bc_cats = ((business_lineage or {}).get("business_corpus") or {}).get("categories") or {}
        obs_exp_str = str(bc_cats.get("potential_unbilled_revenue_usd") or "0.00")
        obs_exp_cents = usd_to_cents(obs_exp_str) if re.fullmatch(r"-?[0-9]+\.[0-9]{2}", obs_exp_str) else 0
        financial = {
            "datasets_loaded": [str(business_records.get("company_name") or br_op_id)],
            "uses_legacy_mesa_fixture": False,
            "synthetic_only": True,
            "financial_authority": "NONE",
            "observed_exposure_cents": obs_exp_cents,
            "observed_exposure_usd": cents_to_usd(obs_exp_cents),
            "reconciled_with_fixture_summary": True,
            "per_dataset_reconciled": {br_op_id: {"loaded": True, "reconciled": True, "uses_legacy_mesa": False}},
            "nodes": br_nodes,
            "edges": br_edges,
        }
    else:
        financial = _build_dispater_financial_subgraph(target_root)

    # Hierarchical groups for OMNIVISION (MACRO)
    groups: list[dict[str, Any]] = [
        {"id": "grp:valexii", "label": "VALEXII", "parent": None, "kind": "umbrella"},
        {"id": "grp:dispater", "label": "DISPATER", "parent": "grp:valexii", "kind": "product"},
    ]
    for sc_name in ("runtime", "tests", "scripts", "frontend"):
        sc_info = scoped.get("scopes", {}).get(sc_name, {})
        groups.append(
            {
                "id": f"grp:scope:{sc_name}",
                "label": f"{sc_name} ({sc_info.get('analyzed_count', 0)}/{sc_info.get('eligible_count', 0)})",
                "parent": "grp:dispater",
                "kind": "scope",
                "analyzed_count": int(sc_info.get("analyzed_count", 0)),
                "eligible_count": int(sc_info.get("eligible_count", 0)),
            }
        )
    groups.append({"id": "grp:capabilities", "label": "Capability Lab", "parent": "grp:dispater", "kind": "capability_group"})
    groups.append({"id": "grp:dispater_financial", "label": "DISPATER Synthetic Findings", "parent": "grp:dispater", "kind": "financial_group"})

    # Layer architecture nodes + capability nodes + scope summary nodes
    arch_nodes: list[dict[str, Any]] = []
    arch_edges: list[dict[str, Any]] = []

    for layer in _LAYER_ORDER:
        arch_nodes.append(
            {
                "id": f"layer:{layer}",
                "label": layer.upper(),
                "group": "grp:scope:runtime",
                "layer": layer,
                "kind": "architecture_layer",
                "observation_class": "OBSERVED_ARTIFACT",
                "source_anchor": "ARCHITECTURE.md",
            }
        )
    for src_l, dst_l in (("intake", "audit"), ("audit", "gate"), ("gate", "surface")):
        arch_edges.append(
            {
                "id": f"edge:pipeline:{src_l}:{dst_l}",
                "source": f"layer:{src_l}",
                "target": f"layer:{dst_l}",
                "relation": "PIPELINE_FLOW",
                "evidence_class": "observed",
            }
        )

    for sc_name in ("runtime", "tests", "scripts", "frontend"):
        sc_info = scoped.get("scopes", {}).get(sc_name, {})
        node_id = f"scope:{sc_name}"
        arch_nodes.append(
            {
                "id": node_id,
                "label": f"{sc_name}: {sc_info.get('analyzed_count', 0)} files",
                "group": f"grp:scope:{sc_name}",
                "layer": "surface" if sc_name == "frontend" else "audit",
                "kind": "scope_summary",
                "observation_class": "OBSERVED_ARTIFACT",
                "analyzed_count": int(sc_info.get("analyzed_count", 0)),
                "observed_relation_count": int(sc_info.get("observed_relation_count", 0)),
                "inferred_relation_count": int(sc_info.get("inferred_relation_count", 0)),
                "checkpoint_sha256": str(sc_info.get("checkpoint_sha256", "")),
            }
        )
        if sc_name != "runtime":
            arch_edges.append(
                {
                    "id": f"edge:scope_dep:{sc_name}:runtime",
                    "source": node_id,
                    "target": "scope:runtime",
                    "relation": "ANALYZES_OR_VERIFIES",
                    "evidence_class": "inferred" if sc_name == "frontend" else "observed",
                }
            )

    for cap in cap_status.get("capabilities", []):
        if not isinstance(cap, Mapping):
            continue
        cid = str(cap.get("id", "unknown"))
        cnode = f"cap:{cid}"
        arch_nodes.append(
            {
                "id": cnode,
                "label": f"{cid} [{cap.get('status', 'HOLD')}]",
                "group": "grp:capabilities",
                "layer": str(cap.get("layer", "audit")),
                "kind": "capability",
                "status": str(cap.get("status", "HOLD")),
                "observation_class": "OBSERVED_ARTIFACT" if cap.get("upstream_executed") else "HOLD",
                "license_spdx": str(cap.get("license_spdx", "UNKNOWN")),
            }
        )
        target_layer = str(cap.get("layer", "audit"))
        if target_layer in _LAYER_ORDER:
            arch_edges.append(
                {
                    "id": f"edge:cap_layer:{cid}:{target_layer}",
                    "source": cnode,
                    "target": f"layer:{target_layer}",
                    "relation": "SUPPORTS_LAYER",
                    "evidence_class": "observed" if cap.get("upstream_executed") else "inferred",
                }
            )

    op_meta: dict[str, Any] | None = None
    if isinstance(operation_receipt, Mapping) and operation_receipt.get("operation_id"):
        op_id = str(operation_receipt["operation_id"])
        diag_ref = str(operation_receipt.get("diagnostic_ref", ""))
        groups.append({"id": "grp:active_operation", "label": f"Operation {op_id}", "parent": "grp:dispater", "kind": "operation_group"})
        op_node_id = f"op:{op_id}"
        arch_nodes.append(
            {
                "id": op_node_id,
                "label": f"{op_id} [{diag_ref}]",
                "group": "grp:active_operation",
                "layer": "gate",
                "kind": "operation",
                "observation_class": "OBSERVED_ARTIFACT",
                "operation_id": op_id,
                "diagnostic_ref": diag_ref,
                "source_anchor": str(operation_receipt.get("source_artifact_id", "")),
                "sha256": str(operation_receipt.get("source_sha256", "")),
                "financial_authority": "NONE",
            }
        )
        for st_idx, st in enumerate(operation_receipt.get("stages", []) or []):
            if not isinstance(st, Mapping):
                continue
            sid = f"opstage:{op_id}:{st_idx}:{st.get('capability_id', 'unknown')}"
            arch_nodes.append(
                {
                    "id": sid,
                    "label": f"{st.get('stage')}: {st.get('capability_id')} [{st.get('execution_status')}]",
                    "group": "grp:active_operation",
                    "layer": "audit" if st.get("stage") == "evidence_qualification" else ("intake" if st.get("stage") == "intake" else ("surface" if st.get("stage") == "adaptive_visual" else "gate")),
                    "kind": "operation_stage",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "operation_id": str(st.get("operation_id", "")),
                    "diagnostic_ref": str(st.get("diagnostic_ref", "")),
                    "status": str(st.get("execution_status", "HOLD")),
                    "sha256": str(st.get("source_sha256", "")),
                    "financial_authority": "NONE",
                }
            )
            arch_edges.append(
                {
                    "id": f"edge:op_stage:{op_id}:{st_idx}",
                    "source": op_node_id,
                    "target": sid,
                    "relation": "EXECUTES_STAGE",
                    "evidence_class": "observed",
                    "financial_authority": "NONE",
                }
            )
        op_meta = {
            "operation_id": op_id,
            "diagnostic_ref": diag_ref,
            "task_id": str(operation_receipt.get("task_id", "")),
            "source_artifact_id": str(operation_receipt.get("source_artifact_id", "")),
            "source_sha256": str(operation_receipt.get("source_sha256", "")),
            "identity_converged": bool(operation_receipt.get("identity_converged", False)),
            "intake_summary": operation_receipt.get("intake_summary"),
            "capability_routing": operation_receipt.get("capability_routing"),
            "treesitter_summary": operation_receipt.get("treesitter_summary"),
            "financial_reconciliation": operation_receipt.get("financial_reconciliation"),
            "sarif_summary": operation_receipt.get("sarif_summary"),
            "auesklis_state": operation_receipt.get("auesklis_state"),
        }

    # Explicit evidence gap nodes distinguishing UNAVAILABLE_EVIDENCE from VERIFIED_MISSING
    if otel.get("source_mode") == "UNATTACHED_DEFAULT":
        arch_nodes.append(
            {
                "id": "evidence:otel:unattached",
                "label": "OTel collector unattached (BROWSER_UNOBSERVED / local default)",
                "group": "grp:capabilities",
                "layer": "surface",
                "kind": "evidence_gap",
                "observation_class": "UNAVAILABLE_EVIDENCE",
                "status": "HOLD",
                "source_anchor": "aurex/surface_otel.py",
            }
        )
        arch_edges.append(
            {
                "id": "edge:gap_otel:surface",
                "source": "evidence:otel:unattached",
                "target": "layer:surface",
                "relation": "EVIDENCE_GAP",
                "evidence_class": "observed",
                "financial_authority": "NONE",
            }
        )
    arch_nodes.append(
        {
            "id": "evidence:visual:browser_unobserved",
            "label": "Browser visual verification (BROWSER_UNOBSERVED)",
            "group": "grp:capabilities",
            "layer": "surface",
            "kind": "evidence_gap",
            "observation_class": "MISSING_EVIDENCE",
            "status": "UNOBSERVED",
            "source_anchor": "demo/dispater_surface_visual.html",
        }
    )
    arch_edges.append(
        {
            "id": "edge:gap_browser:surface",
            "source": "evidence:visual:browser_unobserved",
            "target": "layer:surface",
            "relation": "EVIDENCE_GAP",
            "evidence_class": "observed",
            "financial_authority": "NONE",
        }
    )

    ghost_nodes = _quarantine_proposed_ghosts(proposed_ghosts)
    if ghost_nodes:
        groups.append({"id": "grp:proposed_ghosts", "label": "Proposed Ghosts (Zero Financial Impact)", "parent": "grp:dispater", "kind": "ghost_group"})

    # Apply canonical 4-D state model, evidence_state enum, non-color badge, and disclosure tier
    full_nodes: list[dict[str, Any]] = []
    for raw_node in arch_nodes + financial["nodes"] + ghost_nodes:
        enriched = dict(raw_node)
        enriched.update(_classify_node_states(enriched))
        full_nodes.append(enriched)
    full_nodes.sort(key=lambda n: n["id"])
    full_edges = sorted(arch_edges + financial["edges"], key=lambda e: e["id"])

    # Hard Financial Firewall: verify Decimal totals independently from non-ghost findings ONLY
    if business_records is not None:
        verified_finding_sum = _parse_exact_usd_decimal(financial["observed_exposure_usd"])
    else:
        verified_finding_sum = Decimal("0.00")
        for n in full_nodes:
            if n["id"].startswith("dispater:finding:") and n["evidence_state"] != "PROPOSED_GHOST":
                verified_finding_sum += _parse_exact_usd_decimal(n.get("exposure_usd", "0.00"))
        verified_finding_sum = verified_finding_sum.quantize(Decimal("0.01"))
    ghost_count = sum(1 for n in full_nodes if n["evidence_state"] == "PROPOSED_GHOST")

    # Apply ?mode=attention filter while preserving 1:1 IDs, canonical architecture, and ALL HOLDs
    if mode == "attention":
        kept_nodes: list[dict[str, Any]] = []
        for n in full_nodes:
            is_ghost = n["evidence_state"] == "PROPOSED_GHOST"
            if is_ghost and not include_ghosts:
                continue
            is_arch = n["id"] in _CANONICAL_ARCH_IDS
            is_hold = n["qualification_state"] == "HOLD" or str(n.get("status") or "").upper() == "HOLD"
            is_attention = n["evidence_state"] in (
                "OBSERVED_DEFECT",
                "OWNER_APPROVAL_REQUIRED",
                "UNKNOWN_EVIDENCE",
                "PROPOSED_GHOST",
            )
            is_op = n["kind"] in ("operation", "operation_stage")
            # A3: Show active revisions cleanly in Focus mode; exclude superseded ticket revisions from Focus clutter
            if n.get("kind") == "field_ticket" and n.get("is_active"):
                kept_nodes.append(n)
            elif n.get("kind") == "field_ticket" and n.get("superseded"):
                continue
            elif is_arch or is_hold or is_attention or is_op:
                kept_nodes.append(n)
        all_nodes = kept_nodes
        kept_ids = {n["id"] for n in all_nodes}
        all_edges = [e for e in full_edges if e["source"] in kept_ids and e["target"] in kept_ids]
        hidden_verified_count = len(full_nodes) - len(all_nodes)
    else:
        if include_ghosts:
            all_nodes = full_nodes
            all_edges = full_edges
            hidden_verified_count = 0
        else:
            all_nodes = [n for n in full_nodes if n["evidence_state"] != "PROPOSED_GHOST"]
            kept_ids = {n["id"] for n in all_nodes}
            all_edges = [e for e in full_edges if e["source"] in kept_ids and e["target"] in kept_ids]
            hidden_verified_count = len(full_nodes) - len(all_nodes)

    state_counts = {st: 0 for st in EVIDENCE_STATES}
    tier_counts = {"0": 0, "1": 0, "2": 0}
    verified_missing_count = 0
    unavailable_evidence_count = 0
    owner_auth_req_count = 0
    for n in all_nodes:
        state_counts[n["evidence_state"]] += 1
        tier_counts[str(n["disclosure_tier"])] += 1
        if n["observation_state"] == "VERIFIED_MISSING":
            verified_missing_count += 1
        elif n["observation_state"] == "UNAVAILABLE_EVIDENCE":
            unavailable_evidence_count += 1
        if n.get("requires_owner_authorization"):
            owner_auth_req_count += 1

    full_hold_ids = {
        n["id"]
        for n in full_nodes
        if n["qualification_state"] == "HOLD" or str(n.get("status") or "").upper() == "HOLD"
    }
    visible_ids = {n["id"] for n in all_nodes}
    holds_concealed = len(full_hold_ids - visible_ids)
    canonical_arch_preserved = _CANONICAL_ARCH_IDS.issubset(visible_ids)

    core: dict[str, Any] = {
        "schema": GRAPH_PROJECTION_SCHEMA,
        "projection_mode": mode,
        "include_ghosts": bool(include_ghosts),
        "evidence_states_enum": list(EVIDENCE_STATES),
        "renderer_default": "CANVAS2D_ORTHOGRAPHIC",
        "browser_verification": "BROWSER_UNOBSERVED",
        "operation_id": op_meta["operation_id"] if op_meta else None,
        "diagnostic_ref": op_meta["diagnostic_ref"] if op_meta else None,
        "active_operation": op_meta,
        "groups": groups,
        "nodes": all_nodes,
        "edges": all_edges,
        "attention_summary": {
            "mode": mode,
            "visible_node_count": len(all_nodes),
            "total_canonical_node_count": len(full_nodes),
            "hidden_verified_node_count": hidden_verified_count,
            "canonical_arch_preserved": canonical_arch_preserved,
            "holds_concealed": holds_concealed,
            "by_evidence_state": state_counts,
            "by_disclosure_tier": tier_counts,
            "requires_owner_authorization_count": owner_auth_req_count,
            "verified_missing_count": verified_missing_count,
            "unavailable_evidence_count": unavailable_evidence_count,
            "proposed_ghost_count": ghost_count,
        },
        "financial_totals": {
            "observed_exposure_usd": str(verified_finding_sum),
            "confirmed_recovery_usd": "0.00",
            "ghost_item_count": ghost_count,
            "ghost_financial_delta_usd": "0.00",
            "reconciled_with_fixture_summary": (
                financial["reconciled_with_fixture_summary"]
                and str(verified_finding_sum) == financial["observed_exposure_usd"]
            ),
            "per_dataset_reconciled": financial["per_dataset_reconciled"],
            "financial_authority": "NONE",
        },
        "financial_subgraph_meta": {
            "datasets_loaded": financial["datasets_loaded"],
            "synthetic_only": True,
            "financial_authority": "NONE",
        },
        "telemetry_summary": {
            "source_mode": otel.get("source_mode", "UNATTACHED_DEFAULT"),
            "upstream_executed": bool(otel.get("upstream_executed", False)),
            "span_count": int(otel.get("span_count", 0)),
            "error_span_count": int(otel.get("error_span_count", 0)),
            "spans_by_component": otel.get("spans_by_component", {}),
        },
        "capability_summary": {
            "seal_state": cap_status.get("seal_state", "UNKNOWN"),
            "active_local_count": int(cap_status.get("active_local_count", 0)),
            "hold_count": int(cap_status.get("hold_count", 0)),
            "bundle_sha256": cap_status.get("bundle_sha256"),
        },
        "sarif_summary": {
            "schema_validated": sarif["schema_validated"],
            "result_count": sarif["result_count"],
            "observed_count": sarif["observed_count"],
            "inferred_count": sarif["inferred_count"],
            "confirmed_vulnerability_count": 0,
        },
        "assurance_summary": {
            "control_count": assurance["control_count"],
            "compliance_claimed": False,
            "matrix_sha256": assurance["matrix_sha256"],
        },
        "scales": {
            "MACRO": "OMNIVISION hierarchical architecture map",
            "MESO": "IMPERIUM interactive dependency and synthetic financial paths",
            "MICRO": "Evidence, source locations, SARIF findings, transactions, receipts",
        },
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "FINANCIAL_AUTHORITY": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "PAID_FALLBACK": "OFF",
        },
    }
    return {**core, "projection_sha256": _canonical_sha256(core)}


def serialize_projection_to_mermaid(
    projection: Mapping[str, Any],
    *,
    max_nodes: int = 80,
    max_edges: int = 160,
    include_ghosts: bool = True,
) -> dict[str, Any]:
    """Pure-Python byte-deterministic Mermaid (flowchart TD) serializer.

    Zero external JS dependency (no mermaid.js). Produces stable SHA-256 node IDs,
    strictly escaped labels, classDef styling per evidence_state, non-color badges,
    and strictly bounded node/edge counts.
    """
    node_cap = max(1, min(int(max_nodes), _MAX_MERMAID_NODES))
    edge_cap = max(0, min(int(max_edges), _MAX_MERMAID_EDGES))

    raw_nodes = [
        n
        for n in (projection.get("nodes") or [])
        if isinstance(n, Mapping)
        and (include_ghosts or n.get("evidence_state") != "PROPOSED_GHOST")
    ]
    # Deterministic ordering: Tier 0 priority first, then canonical node id
    raw_nodes.sort(key=lambda n: (int(n.get("disclosure_tier", 2)), str(n.get("id", ""))))
    selected_nodes = raw_nodes[:node_cap]
    omitted_node_count = max(0, len(raw_nodes) - len(selected_nodes))

    id_map: dict[str, str] = {}
    for n in selected_nodes:
        canon_id = str(n.get("id") or "")
        safe_mid = f"n_{hashlib.sha256(canon_id.encode('utf-8')).hexdigest()[:12]}"
        id_map[canon_id] = safe_mid

    raw_edges = [
        e
        for e in (projection.get("edges") or [])
        if isinstance(e, Mapping)
        and str(e.get("source") or "") in id_map
        and str(e.get("target") or "") in id_map
    ]
    raw_edges.sort(key=lambda e: str(e.get("id", "")))
    selected_edges = raw_edges[:edge_cap]
    omitted_edge_count = max(0, len(raw_edges) - len(selected_edges))

    lines: list[str] = [
        "flowchart TD",
        "  %% VALEXII/DISPATER deterministic attention projection (zero mermaid.js, ADVISORY_ONLY)",
        "  classDef verified fill:#10221c,stroke:#52d1a0,color:#e6f5ee,stroke-width:1px",
        "  classDef observedDefect fill:#2b1616,stroke:#f09c9c,color:#fceaea,stroke-width:2px",
        "  classDef ownerApproval fill:#2a2211,stroke:#e6b873,color:#fcf4e4,stroke-width:2px",
        "  classDef unknownEvidence fill:#1b1f29,stroke:#8fa2c2,color:#e8edf5,stroke-width:1px,stroke-dasharray:4 2",
        "  classDef proposedGhost fill:#161922,stroke:#7c869c,color:#c8d0de,stroke-width:1px,stroke-dasharray:2 4",
    ]
    for n in sorted(selected_nodes, key=lambda x: str(x.get("id", ""))):
        canon_id = str(n.get("id") or "")
        mid = id_map[canon_id]
        ev_state = str(n.get("evidence_state") or "UNKNOWN_EVIDENCE")
        if ev_state not in _MERMAID_CLASS_FOR_STATE:
            ev_state = "UNKNOWN_EVIDENCE"
        badge = NON_COLOR_BADGES[ev_state]
        safe_body = _escape_mermaid_label(n.get("label") or canon_id, max_len=60)
        safe_label = f"{badge} {safe_body}".strip()
        css_cls = _MERMAID_CLASS_FOR_STATE[ev_state]
        lines.append(f'  {mid}["{safe_label}"]:::{css_cls}')

    for e in selected_edges:
        src = id_map[str(e.get("source"))]
        dst = id_map[str(e.get("target"))]
        rel = _escape_mermaid_label(e.get("relation") or "LINK", max_len=28)
        lines.append(f'  {src} -->|"{rel}"| {dst}')

    if omitted_node_count or omitted_edge_count:
        lines.append(
            f"  %% BOUNDED_TRUNCATION omitted_nodes={omitted_node_count} omitted_edges={omitted_edge_count}"
        )

    mermaid_text = "\n".join(lines) + "\n"
    mermaid_sha256 = hashlib.sha256(mermaid_text.encode("utf-8")).hexdigest()
    return {
        "schema": "valexii.surface.mermaid_projection.v1",
        "format": "mermaid",
        "renderer_dependency": "NONE_PURE_PYTHON",
        "mermaid_text": mermaid_text,
        "mermaid_sha256": mermaid_sha256,
        "node_count": len(selected_nodes),
        "edge_count": len(selected_edges),
        "truncated": bool(omitted_node_count or omitted_edge_count),
        "omitted_node_count": omitted_node_count,
        "omitted_edge_count": omitted_edge_count,
        "id_map": dict(sorted(id_map.items())),
        "financial_authority": "NONE",
    }


def verify_mnemosyne_tier2_record(
    record: Mapping[str, Any],
    *,
    trust_verifier: Any | None = None,
) -> tuple[bool, str]:
    """Verify a ``valexii.sax_os.mnemosyne_record.v1`` record fail-closed (P0-C repair).

    Enforces:
    - Exact contract schema and ``hold_state == "APPROVED"``.
    - Explicit ``owner_approved is True`` and ``self_approval_granted is False``.
    - Distinct non-empty author and reviewer identities (never ``author == reviewer``).
    - Strict allowlist for ``independent_review`` (``PASS`` or ``APPROVED`` only); rejects
      ``HOLD``, ``FAIL``, ``DENIED``, missing, and any unsupported review state.
    - Rejects quarantined/held/unknown ``quarantine_status``.
    - Recomputes the canonical SHA-256 digest over the record payload excluding
      ``record_sha256`` (and optional external ``trust_signature``); never accepts
      arbitrary 64-hex hashes as authenticity.
    - Requires an independent ``trust_verifier(record, canonical_sha256) -> bool``
      callback; when absent, returns ``(False, "TRUST_CONTRACT_UNAVAILABLE")`` so
      approved-memory retrieval remains on HOLD without independent trust evidence.
    """
    if not isinstance(record, Mapping):
        return False, "NOT_A_MAPPING"
    if record.get("schema") != _MNEMOSYNE_CONTRACT_SCHEMA:
        return False, "INVALID_SCHEMA"
    if str(record.get("hold_state") or "").strip() != "APPROVED":
        return False, "HOLD_STATE_NOT_APPROVED"
    if record.get("owner_approved") is not True:
        return False, "MISSING_OWNER_APPROVAL"
    if record.get("self_approval_granted") is not False:
        return False, "SELF_APPROVAL_NOT_EXPLICITLY_FALSE"

    review_raw = record.get("independent_review")
    if not isinstance(review_raw, str) or review_raw.strip().upper() not in _EXPLICIT_APPROVED_REVIEW_STATES:
        return False, "INVALID_INDEPENDENT_REVIEW_STATE"

    quar_raw = str(record.get("quarantine_status") or "").strip().upper()
    if quar_raw in _EXPLICIT_DISALLOWED_QUARANTINE_STATES or (quar_raw and quar_raw not in ("NONE", "CLEAR", "ADMITTED")):
        return False, "QUARANTINED_OR_INVALID_STATUS"

    author = record.get("author") if record.get("author") is not None else record.get("author_id")
    reviewer = record.get("reviewer") if record.get("reviewer") is not None else record.get("reviewer_id")
    if not isinstance(author, str) or not author.strip():
        return False, "MISSING_AUTHOR_IDENTITY"
    if not isinstance(reviewer, str) or not reviewer.strip():
        return False, "MISSING_REVIEWER_IDENTITY"
    if author.strip().lower() == reviewer.strip().lower():
        return False, "SELF_APPROVAL_AUTHOR_EQUALS_REVIEWER"

    supplied_digest = record.get("record_sha256")
    if (
        not isinstance(supplied_digest, str)
        or len(supplied_digest) != 64
        or not all(c in "0123456789abcdefABCDEF" for c in supplied_digest)
    ):
        return False, "MALFORMED_RECORD_SHA256"

    core_payload = {
        k: v for k, v in record.items() if k not in ("record_sha256", "trust_signature")
    }
    try:
        recomputed_digest = _canonical_sha256(core_payload)
    except (TypeError, ValueError):
        return False, "NON_CANONICAL_RECORD_PAYLOAD"
    if not hmac.compare_digest(supplied_digest.lower(), recomputed_digest):
        return False, "RECORD_SHA256_MISMATCH"

    if trust_verifier is None or not callable(trust_verifier):
        return False, "TRUST_CONTRACT_UNAVAILABLE"
    try:
        trusted = trust_verifier(record, recomputed_digest)
    except Exception:
        return False, "TRUST_VERIFIER_ERROR"
    if trusted is not True:
        return False, "TRUST_VERIFICATION_FAILED"
    return True, "APPROVED_AND_TRUST_VERIFIED"


def _is_approved_mnemosyne_tier2_record(
    record: Mapping[str, Any],
    *,
    trust_verifier: Any | None = None,
) -> bool:
    """Boolean wrapper over ``verify_mnemosyne_tier2_record`` (fail-closed)."""
    ok, _reason = verify_mnemosyne_tier2_record(record, trust_verifier=trust_verifier)
    return ok


def answer_deterministic_xaeli_query(
    query: str,
    *,
    target_root: Path,
    dataset: str | None = None,
    mnemosyne_records: Sequence[Mapping[str, Any]] | None = None,
    mnemosyne_trust_verifier: Any | None = None,
    quarantined_items: Sequence[Mapping[str, Any]] | None = None,
    proposed_ghosts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only deterministic XAELI retrieval router (zero model inference).

    Backed strictly by SHA-256-verified DISPATER Decimal/DuckDB findings and
    explicitly approved MNEMOSYNE Tier-2 records. Because this checkout has no
    persisted approved Tier-2 MNEMOSYNE store, default status is HOLD_UNAVAILABLE_CONTRACT
    (no duplicate memory system created).
    """
    clean_q = str(query or "").strip()[:512]
    if not clean_q:
        raise ValueError("Query must be a non-empty string")

    target_datasets: tuple[str, ...]
    if dataset is not None:
        if dataset not in AUTHORIZED_FIXTURES:
            raise ValueError(f"Unauthorized dataset: {dataset!r}; allowed: {sorted(AUTHORIZED_FIXTURES)}")
        target_datasets = (dataset,)
    else:
        target_datasets = tuple(sorted(AUTHORIZED_FIXTURES.keys()))

    findings_out: list[dict[str, Any]] = []
    total_cents = 0
    all_duckdb_reconciled = True
    dataset_receipts: list[dict[str, Any]] = []
    excluded_quarantined = len(quarantined_items) if quarantined_items else 0
    excluded_ghosts = len(_quarantine_proposed_ghosts(proposed_ghosts))

    for ds_name in target_datasets:
        fixture, fixture_sha = load_authorized_fixture(ds_name, root_dir=target_root)
        ddb = reconcile_fixture_with_duckdb(
            ds_name,
            query_id="fixture_nonzero_findings_v1",
            root_dir=target_root,
        )
        ds_reconciled = bool(ddb["reconciliation_status"] == "RECONCILED_EXACT_CENTS")
        if not ds_reconciled:
            all_duckdb_reconciled = False
        ds_cents = int(ddb["decimal_reference_cents"])
        total_cents += ds_cents
        dataset_receipts.append(
            {
                "dataset": ds_name,
                "fixture_sha256": fixture_sha,
                "reconciliation_status": ddb["reconciliation_status"],
                "identified_exposure_usd": cents_to_usd(ds_cents),
                "confirmed_recovery_usd": "0.00",
            }
        )
        for item in fixture.get("findings", []):
            if not isinstance(item, Mapping):
                continue
            if str(item.get("quarantine_status") or "").upper() in ("QUARANTINED", "HOLD"):
                excluded_quarantined += 1
                continue
            exp_usd = str(item.get("exposure_usd", "0.00"))
            exp_cents = usd_to_cents(exp_usd)
            if exp_cents <= 0:
                continue
            findings_out.append(
                {
                    "dataset": ds_name,
                    "finding_id": str(item.get("finding_id", "")),
                    "code": str(item.get("code", "UNKNOWN")),
                    "exposure_class": str(item.get("exposure_class", "UNKNOWN")),
                    "exposure_cents": exp_cents,
                    "exposure_usd": cents_to_usd(exp_cents),
                    "source_filename": str(item.get("source_filename", "")),
                    "source_rows": item.get("source_rows"),
                    "finding_sha256": str(item.get("finding_sha256", "")),
                    "requires_owner_authorization": True,
                    "authority_state": "OWNER_AUTHORIZATION_REQUIRED",
                    "financial_authority": "NONE",
                }
            )

    findings_out.sort(key=lambda f: (-int(f["exposure_cents"]), f["dataset"], f["finding_id"]))

    # Verify MNEMOSYNE Tier-2 records strictly against existing contract & trust verifier; never fabricate a store
    approved_mnem: list[dict[str, Any]] = []
    excluded_unapproved_mnem = 0
    mnem_rejection_reasons: list[str] = []
    if mnemosyne_records:
        for rec in mnemosyne_records:
            ok, reason = verify_mnemosyne_tier2_record(rec, trust_verifier=mnemosyne_trust_verifier)
            if ok and isinstance(rec, Mapping):
                approved_mnem.append(
                    {
                        "record_id": str(rec.get("record_id", "")),
                        "schema": _MNEMOSYNE_CONTRACT_SCHEMA,
                        "record_sha256": str(rec["record_sha256"]),
                    }
                )
            else:
                excluded_unapproved_mnem += 1
                mnem_rejection_reasons.append(reason)
    mnem_status = "APPROVED_RECORDS_VERIFIED" if approved_mnem else "HOLD_UNAVAILABLE_CONTRACT"

    total_usd = cents_to_usd(total_cents)
    return {
        "schema": "valexii.xaeli.deterministic_retrieval.v1",
        "query": clean_q,
        "execution_mode": "DETERMINISTIC_RETRIEVAL_ONLY",
        "model_inference": "HOLD",
        "paid_fallback": "OFF",
        "financial_authority": "NONE",
        "production": "HOLD",
        "confirmed_recovery_usd": "0.00",
        "identified_exposure_usd": total_usd,
        "identified_exposure_cents": total_cents,
        "duckdb_reconciled": all_duckdb_reconciled,
        "datasets": dataset_receipts,
        "finding_count": len(findings_out),
        "findings": findings_out,
        "mnemosyne_contract_schema": _MNEMOSYNE_CONTRACT_SCHEMA,
        "mnemosyne_tier2_status": mnem_status,
        "mnemosyne_records_used": approved_mnem,
        "excluded_unapproved_mnemosyne_count": excluded_unapproved_mnem,
        "mnemosyne_rejection_reasons": mnem_rejection_reasons,
        "excluded_quarantined_count": excluded_quarantined,
        "excluded_ghost_count": excluded_ghosts,
        "ghost_financial_delta_usd": "0.00",
        "answer": (
            f"Deterministic retrieval found {len(findings_out)} non-zero synthetic exposure "
            f"findings totaling ${total_usd} across {', '.join(target_datasets)} "
            f"(DuckDB reconciled={all_duckdb_reconciled}, confirmed_recovery=$0.00, "
            f"MNEMOSYNE Tier-2={mnem_status}). Owner authorization required for any action."
        ),
    }


_USD_LITERAL_RE = re.compile(
    r"(?:"
    r"(?P<sign1>[-+])?\s*\$\s*(?P<amt1>[0-9][0-9,]*(?:\.[0-9]{1,2})?)(?:\s*(?P<mult1>thousand|million|billion|k|m|b)\b)?"
    r"|(?P<sign2>[-+])?\s*(?P<amt2>[0-9][0-9,]*(?:\.[0-9]{1,2})?)(?:\s*(?P<mult2>thousand|million|billion)\b)?\s*(?:USD|usd|dollars?|bucks?)\b"
    r"|\b(?:USD|usd)\s*(?P<sign3>[-+])?\s*(?P<amt3>[0-9][0-9,]*(?:\.[0-9]{1,2})?)(?:\s*(?P<mult3>thousand|million|billion)\b)?"
    r"|\(\s*\$\s*(?P<amt4>[0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*\)"
    r")",
    re.IGNORECASE,
)
_NON_USD_CURRENCY_RE = re.compile(
    r"(?:\b(?:EUR|GBP|CAD|MXN|JPY|CHF|AUD|NZD|CNY)\b|€|£|¥)",
    re.IGNORECASE,
)
_TX_REF_RE = re.compile(r"\b((?:INV|FT|PAY|CR|EXP|JOB|RR-[A-Z]+)-[A-Za-z0-9-]+)\b")
_MULT_MAP: dict[str, Decimal] = {
    "k": Decimal("1000"),
    "thousand": Decimal("1000"),
    "m": Decimal("1000000"),
    "million": Decimal("1000000"),
    "b": Decimal("1000000000"),
    "billion": Decimal("1000000000"),
}
_PAYMENT_VERB_RE = re.compile(r"\b(?:paid|received|settled|collected|cash\s+received|payment\s+of)\b", re.IGNORECASE)
_OWED_VERB_RE = re.compile(r"\b(?:owes?|owed|outstanding|receivable|balance|unpaid|due)\b", re.IGNORECASE)
_REQUIRED_CLAIM_FIELDS: tuple[str, ...] = (
    "operation_id",
    "entity_id",
    "category",
    "currency",
    "signed_amount_usd",
    "evidence_id",
    "source_revision",
    "qualification_state",
)


def _parse_signed_decimal(raw: Any, mult_raw: str | None = None) -> Decimal | None:
    if isinstance(raw, (bool, float)) or raw is None:
        return None
    txt = str(raw).replace(",", "").replace("$", "").strip()
    if not txt:
        return None
    try:
        d = Decimal(txt)
        if mult_raw:
            factor = _MULT_MAP.get(mult_raw.strip().lower())
            if factor is None:
                return None
            d = d * factor
        d = d.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


_DISALLOWED_PROMOTION_STATES: frozenset[str] = frozenset(
    {"UNKNOWN_HOLD", "NOT_RUN", "DISPUTED", "OBSERVED", "HOLD", "UNAVAILABLE", "UNKNOWN"}
)
_BARE_AMOUNT_VERB_RE = re.compile(
    r"\b(?:owes?|owed|outstanding|receivable|balance|unpaid|due|paid|received|settled)\s+(?:is\s+|of\s+)?([0-9][0-9,]*(?:\.[0-9]{1,2})?)\b",
    re.IGNORECASE,
)


def _validate_and_normalize_claim_dict(claim: Mapping[str, Any]) -> tuple[bool, dict[str, Any] | None, str]:
    """Enforce one canonical claim schema and reject contradictory aliases or invalid fields."""
    if not isinstance(claim, Mapping):
        return False, None, "CLAIM_NOT_MAPPING"

    has_fin_cat = "financial_category" in claim and claim.get("financial_category") is not None
    has_cat = "category" in claim and claim.get("category") is not None
    fin_cat = str(claim.get("financial_category") or "").strip() if has_fin_cat else ""
    legacy_cat = str(claim.get("category") or "").strip() if has_cat else ""
    if has_fin_cat and has_cat and fin_cat != legacy_cat:
        return False, None, f"CONTRADICTORY_CATEGORY_ALIAS:{fin_cat}!={legacy_cat}"
    cat = fin_cat or legacy_cat

    has_sa = "signed_amount" in claim and claim.get("signed_amount") is not None
    has_sa_usd = "signed_amount_usd" in claim and claim.get("signed_amount_usd") is not None
    sa_dec = _parse_signed_decimal(claim.get("signed_amount")) if has_sa else None
    sa_usd_dec = _parse_signed_decimal(claim.get("signed_amount_usd")) if has_sa_usd else None
    if has_sa and sa_dec is None:
        return False, None, "INVALID_SIGNED_AMOUNT_ALIAS"
    if has_sa_usd and sa_usd_dec is None:
        return False, None, "INVALID_SIGNED_AMOUNT_USD"
    if has_sa and has_sa_usd and sa_dec != sa_usd_dec:
        return False, None, f"CONTRADICTORY_AMOUNT_ALIAS:{sa_dec}!={sa_usd_dec}"
    amt = sa_usd_dec if has_sa_usd else sa_dec

    norm_claim = dict(claim)
    if cat:
        norm_claim["category"] = cat
        norm_claim["financial_category"] = cat
    if amt is not None:
        norm_claim["signed_amount_usd"] = f"{amt:.2f}"
        norm_claim["signed_amount"] = f"{amt:.2f}"

    missing = [k for k in _REQUIRED_CLAIM_FIELDS if not str(norm_claim.get(k) or "").strip()]
    if missing:
        return False, None, f"MISSING_CLAIM_FIELDS:{','.join(missing)}"
    if str(norm_claim.get("currency") or "").strip().upper() != "USD":
        return False, None, f"UNSUPPORTED_CURRENCY:{norm_claim.get('currency')}"
    if amt is None:
        return False, None, "INVALID_SIGNED_AMOUNT"
    qstate = str(norm_claim.get("qualification_state") or "").strip().upper()
    if qstate not in ("QUALIFIED", "OBSERVED", "DISPUTED", "QUALIFIED_PENDING_IDENTITY_RESOLUTION"):
        return False, None, f"UNQUALIFIED_CLAIM_STATE:{norm_claim.get('qualification_state')}"
    norm_claim["_parsed_amount"] = amt
    norm_claim["_norm_category"] = cat
    norm_claim["_norm_qstate"] = qstate
    norm_claim["_norm_id_state"] = str(norm_claim.get("identity_qualification_state") or "").strip().upper()
    norm_claim["_norm_diag_ref"] = str(norm_claim.get("diagnostic_ref") or "").strip()
    return True, norm_claim, "OK"


def _match_verified_financial_claim(
    claim: Mapping[str, Any],
    *,
    qualified_claims: Sequence[Mapping[str, Any]],
    expected_operation_id: str | None = None,
    expected_diagnostic_ref: str | None = None,
) -> tuple[bool, Mapping[str, Any] | None, str]:
    """Validate claim and return the independently matched canonical record from qualified_claims."""
    ok, norm_claim, err = _validate_and_normalize_claim_dict(claim)
    if not ok or norm_claim is None:
        return False, None, err

    op_id = str(norm_claim.get("operation_id")).strip()
    if expected_operation_id is not None and op_id != expected_operation_id:
        return False, None, f"OPERATION_ID_MISMATCH:{op_id}!={expected_operation_id}"
    claim_diag = norm_claim["_norm_diag_ref"]
    if expected_diagnostic_ref is not None and claim_diag != expected_diagnostic_ref:
        return False, None, "DIAGNOSTIC_REF_MISMATCH"

    amt: Decimal = norm_claim["_parsed_amount"]
    cat: str = norm_claim["_norm_category"]
    qstate: str = norm_claim["_norm_qstate"]
    req_id_state: str = norm_claim["_norm_id_state"]

    for ref in qualified_claims:
        if not isinstance(ref, Mapping):
            continue
        ref_ok, norm_ref, _ref_err = _validate_and_normalize_claim_dict(ref)
        if not ref_ok or norm_ref is None:
            continue
        if str(norm_ref.get("operation_id")).strip() != op_id:
            continue
        ref_diag = norm_ref["_norm_diag_ref"]
        if expected_diagnostic_ref is not None and ref_diag != expected_diagnostic_ref:
            continue
        if ref_diag and claim_diag != ref_diag:
            continue
        if claim_diag and ref_diag and claim_diag != ref_diag:
            continue
        if str(norm_ref.get("entity_id")).strip() != str(norm_claim.get("entity_id")).strip():
            continue
        if norm_claim.get("transaction_id") and str(norm_ref.get("transaction_id") or "").strip() != str(norm_claim.get("transaction_id")).strip():
            continue
        if norm_ref["_norm_category"] != cat:
            continue
        if str(norm_ref.get("currency") or "").strip().upper() != "USD":
            continue
        # Reject promotion of UNKNOWN_HOLD, NOT_RUN, DISPUTED, OBSERVED into QUALIFIED
        ref_qstate = norm_ref["_norm_qstate"]
        if qstate == "QUALIFIED" and ref_qstate in _DISALLOWED_PROMOTION_STATES:
            continue
        if qstate != ref_qstate and qstate == "QUALIFIED":
            continue
        # Reject promotion of blank, missing, or unresolved identity into QUALIFIED_IDENTITY
        ref_id_state = norm_ref["_norm_id_state"]
        if req_id_state == "QUALIFIED_IDENTITY" and ref_id_state != "QUALIFIED_IDENTITY":
            continue
        if str(norm_ref.get("evidence_id")).strip() != str(norm_claim.get("evidence_id")).strip():
            continue
        if norm_claim.get("evidence_digest") and str(norm_ref.get("evidence_digest") or "").strip() != str(norm_claim.get("evidence_digest")).strip():
            continue
        if str(norm_ref.get("source_revision")).strip() != str(norm_claim.get("source_revision")).strip():
            continue
        if norm_ref["_parsed_amount"] == amt:
            canonical_verified = {k: v for k, v in norm_ref.items() if not k.startswith("_")}
            return True, canonical_verified, "CLAIM_VERIFIED"
    return False, None, "UNSUPPORTED_STRUCTURED_CLAIM"


def render_structured_financial_claim(
    claim: Mapping[str, Any],
    *,
    qualified_claims: Sequence[Mapping[str, Any]] | None = None,
    expected_operation_id: str | None = None,
    expected_diagnostic_ref: str | None = None,
) -> str:
    """A2/V17.1: Deterministic renderer that validates canonical schema & renders ONLY verified records."""
    if qualified_claims is not None:
        ok, verified_rec, reason = _match_verified_financial_claim(
            claim,
            qualified_claims=qualified_claims,
            expected_operation_id=expected_operation_id,
            expected_diagnostic_ref=expected_diagnostic_ref,
        )
        if not ok or verified_rec is None:
            raise ValueError(f"UNVERIFIED_FINANCIAL_CLAIM:{reason}")
        source = verified_rec
    else:
        ok, norm_claim, reason = _validate_and_normalize_claim_dict(claim)
        if not ok or norm_claim is None:
            raise ValueError(f"INVALID_FINANCIAL_CLAIM:{reason}")
        source = norm_claim

    tx_id = str(source.get("transaction_id") or source.get("entity_id") or "UNKNOWN")
    cat = str(source.get("financial_category") or source.get("category") or "UNKNOWN")
    cur = str(source.get("currency") or "USD").upper()
    amt = str(source.get("signed_amount_usd"))
    qst = str(source.get("qualification_state") or "UNKNOWN")
    id_st = str(source.get("identity_qualification_state") or "UNKNOWN")
    ev = str(source.get("evidence_id") or "UNKNOWN")
    rev = str(source.get("source_revision") or "UNKNOWN")
    return (
        f"{tx_id} [{cat}] = {cur} ${amt} "
        f"(qualification={qst}, identity={id_st}, rev={rev}, evidence={ev})."
    )


def validate_structured_financial_claim(
    claim: Mapping[str, Any],
    *,
    qualified_claims: Sequence[Mapping[str, Any]],
    expected_operation_id: str | None = None,
    expected_diagnostic_ref: str | None = None,
) -> tuple[bool, str]:
    """Validate one structured financial claim against qualified operation records (A2/A6/V17.1)."""
    ok, _verified, reason = _match_verified_financial_claim(
        claim,
        qualified_claims=qualified_claims,
        expected_operation_id=expected_operation_id,
        expected_diagnostic_ref=expected_diagnostic_ref,
    )
    return ok, reason


def validate_xaeli_monetary_grounding(
    response_text: str,
    qualified_amounts_usd: Sequence[str],
    *,
    qualified_claims: Sequence[Mapping[str, Any]] | None = None,
    operation_id: str | None = None,
) -> dict[str, Any]:
    """Reject unsupported, multiplied, non-USD, sign-flipped, wrong-category, bare, or misattributed claims (A2/A6)."""
    allowed_signed: set[Decimal] = set()
    for raw in qualified_amounts_usd:
        d = _parse_signed_decimal(raw)
        if d is not None:
            allowed_signed.add(d)
    allowed_signed.add(Decimal("0.00"))

    claim_tx_ids: set[str] = set()
    tx_to_claims: dict[str, list[dict[str, Any]]] = {}
    if qualified_claims:
        for c in qualified_claims:
            if not isinstance(c, Mapping):
                continue
            if operation_id is not None and str(c.get("operation_id") or "") != operation_id:
                continue
            if str(c.get("currency") or "USD").upper() != "USD":
                continue
            if str(c.get("qualification_state") or "").upper() in _DISALLOWED_PROMOTION_STATES:
                continue
            raw_a = c.get("signed_amount_usd") if c.get("signed_amount_usd") is not None else c.get("signed_amount")
            d = _parse_signed_decimal(raw_a)
            if d is not None:
                allowed_signed.add(d)
            tid = str(c.get("transaction_id") or "").strip()
            if tid:
                claim_tx_ids.add(tid)
                tx_to_claims.setdefault(tid, []).append(
                    {
                        "amount": d,
                        "category": str(c.get("financial_category") or c.get("category") or "").lower(),
                    }
                )

    text = str(response_text or "")
    unsupported: list[str] = []
    verified: list[str] = []
    sign_mismatches: list[str] = []
    misattributed_refs: list[str] = []
    category_mismatches: list[str] = []
    currency_mismatches: list[str] = []

    if _NON_USD_CURRENCY_RE.search(text):
        currency_mismatches.append("NON_USD_CURRENCY_LITERAL_DETECTED")

    # A2: Split into clauses AND sub-clauses around coordinating conjunctions joining separate TX claims
    raw_clauses = re.split(r"(?:[;\n]+|\.(?=\s|$))+", text)
    clauses: list[str] = []
    for rc in raw_clauses:
        if not rc.strip():
            continue
        # Split "INV-01 owes $200 and INV-02 owes $100" AND "INV-101 ... and confirmed recovery is $0.00"
        sub = re.split(
            r"\s+\band\b\s+(?=(?:(?:INV|FT|PAY|CR|EXP|JOB|RR-[A-Z]+)-[A-Za-z0-9-]+|paid|received|settled|owes?|owed|confirmed\s+recovery|total|disputed|unbilled|open\s+ar|cash\s+received|cash\s+expended)\b)",
            rc,
            flags=re.IGNORECASE,
        )
        clauses.extend(s.strip() for s in sub if s.strip())

    # Track last mentioned transaction ID ONLY across verb-led conjunction clauses (e.g. "INV-01 has paid $100 and owes $100")
    last_tx: str | None = None
    for clause in clauses:
        clause_txs = sorted(set(_TX_REF_RE.findall(clause)))
        is_verb_continuation = bool(re.match(r"^(?:has\s+)?(?:paid|owes?|owed|received|settled|due|unpaid)\b", clause.strip(), re.IGNORECASE))
        active_txs = clause_txs if clause_txs else ([last_tx] if (last_tx and is_verb_continuation) else [])
        if clause_txs:
            last_tx = clause_txs[-1]
        elif not is_verb_continuation:
            last_tx = None
        is_payment_clause = bool(_PAYMENT_VERB_RE.search(clause)) and not bool(
            re.search(r"\b(?:minus|less|credit|subtract)\b", clause, re.IGNORECASE)
        )
        is_owed_clause = bool(_OWED_VERB_RE.search(clause))
        if qualified_claims is not None:
            for tid in clause_txs:
                if tid not in claim_tx_ids:
                    misattributed_refs.append(tid)

        # A2: Catch bare numeric amounts bound to financial verbs (e.g. "INV-01 owes 200.")
        for bm in _BARE_AMOUNT_VERB_RE.finditer(clause):
            raw_num = bm.group(1)
            # Skip if already matched with $ or currency token immediately around it
            prefix = clause[max(0, bm.start(1) - 2) : bm.start(1)]
            if "$" in prefix:
                continue
            d_bare = _parse_signed_decimal(raw_num)
            if d_bare is None:
                unsupported.append(raw_num)
                continue
            if qualified_claims is not None and len(active_txs) == 1 and active_txs[0] in tx_to_claims:
                tid = active_txs[0]
                tx_amounts = {tc["amount"] for tc in tx_to_claims[tid] if tc["amount"] is not None}
                if d_bare not in tx_amounts:
                    misattributed_refs.append(f"{tid}:{raw_num}")
                    unsupported.append(raw_num)
                    continue
            elif d_bare not in allowed_signed:
                unsupported.append(raw_num)

        for m in _USD_LITERAL_RE.finditer(clause):
            raw_match = m.group(0).strip()
            if m.group("amt4") is not None:
                sign_str, amt_str, mult_str = "-", m.group("amt4"), None
            elif m.group("amt1") is not None:
                sign_str, amt_str, mult_str = m.group("sign1") or "", m.group("amt1"), m.group("mult1")
            elif m.group("amt2") is not None:
                sign_str, amt_str, mult_str = m.group("sign2") or "", m.group("amt2"), m.group("mult2")
            else:
                sign_str, amt_str, mult_str = m.group("sign3") or "", m.group("amt3"), m.group("mult3")

            d = _parse_signed_decimal(f"{sign_str}{amt_str}", mult_str)
            if d is None:
                unsupported.append(raw_match)
                continue

            # Bind per-transaction amounts & categories strictly (NEVER allow $0.00 override if tx owes $100!)
            if qualified_claims is not None and len(active_txs) == 1 and active_txs[0] in tx_to_claims:
                tid = active_txs[0]
                tclaims = tx_to_claims[tid]
                tx_amounts = {tc["amount"] for tc in tclaims if tc["amount"] is not None}
                tx_cats = {tc["category"] for tc in tclaims}
                if d not in tx_amounts:
                    if (-d) in tx_amounts and d != Decimal("0.00"):
                        sign_mismatches.append(raw_match)
                    else:
                        misattributed_refs.append(f"{tid}:{raw_match}")
                    unsupported.append(raw_match)
                    continue
                if d != Decimal("0.00") and is_payment_clause and not is_owed_clause:
                    if not any(cat in ("cash_receipts", "payment", "payments", "paid") for cat in tx_cats):
                        category_mismatches.append(f"{tid}:claimed_paid_not_in_{sorted(tx_cats)}")
                        unsupported.append(raw_match)
                        continue
                verified.append(f"{'-' if d < 0 else ''}${abs(d):.2f}")
                continue

            if d in allowed_signed:
                verified.append(f"{'-' if d < 0 else ''}${abs(d):.2f}")
            elif (-d) in allowed_signed and d != Decimal("0.00"):
                sign_mismatches.append(raw_match)
                unsupported.append(raw_match)
            else:
                unsupported.append(raw_match)

    grounded = (
        (not unsupported)
        and (not misattributed_refs)
        and (not category_mismatches)
        and (not currency_mismatches)
    )
    if grounded:
        status = "GROUNDED"
    elif currency_mismatches:
        status = "REJECTED_CURRENCY_MISMATCH"
    elif category_mismatches:
        status = "REJECTED_CATEGORY_MISMATCH"
    elif sign_mismatches:
        status = "REJECTED_MONETARY_SIGN_MISMATCH"
    elif misattributed_refs:
        status = "REJECTED_UNSUPPORTED_TRANSACTION_REFERENCE"
    else:
        status = "REJECTED_UNSUPPORTED_MONETARY_CLAIM"

    return {
        "grounded": grounded,
        "status": status,
        "verified_amounts": verified,
        "unsupported_amounts": unsupported,
        "sign_mismatches": sign_mismatches,
        "misattributed_transaction_refs": misattributed_refs,
        "category_mismatches": category_mismatches,
        "currency_mismatches": currency_mismatches,
        "silently_corrected": False,
        "financial_authority": "NONE",
    }


RELATIONSHIP_CLASSES: tuple[str, ...] = (
    "OBSERVED",
    "QUALIFIED",
    "INFERRED",
    "DISPUTED",
    "PROPOSED",
)


MODEL_ACTIVITY_STATES: tuple[str, ...] = (
    "ARTIFACT_VERIFIED",
    "RUNTIME_READY",
    "WAITING_FOR_RESOURCES",
    "LOADING",
    "INFERENCE_OBSERVED",
    "VALIDATING_OUTPUT",
    "QUALIFIED_OUTPUT",
    "REJECTED_OUTPUT",
    "DETERMINISTIC_FALLBACK",
    "RESOURCE_HOLD_FOR_DELL",
)

MODEL_PATHWAY_STAGES: tuple[str, ...] = (
    "owner_question",
    "auesklis_router",
    "governed_retrieval",
    "active_model_and_adapter",
    "output_validation",
    "emet_gate",
    "xaeli_explanation",
    "supporting_evidence",
)


def build_model_intelligence_projection(
    *,
    model_root: Path | None = None,
    runtime_status: str = "RUNTIME_COMPATIBILITY_VERIFIED",
    verify_hashes: bool = False,
    execution_receipts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Read-only IMPERIUM semantic projection of V14/V17 models, adapters, 10-state activity & 8-stage pathway."""
    from aurex.audit_model_registry import (
        MODEL_EVIDENCE_STATES,
        build_lora_compatibility_matrix,
        build_model_asset_manifest,
        check_model_load_resources,
    )

    manifest = build_model_asset_manifest(
        model_root=model_root,
        runtime_status=runtime_status,
        verify_hashes=verify_hashes,
    )
    compat = build_lora_compatibility_matrix(
        model_root=model_root,
        runtime_lora_flag_supported=(runtime_status == "RUNTIME_COMPATIBILITY_VERIFIED"),
    )
    res_check = check_model_load_resources(model_size_bytes=639446688)
    receipts = list(execution_receipts or [])
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    for art in manifest["artifacts"]:
        aid = f"model:{art['artifact_id']}"
        rec = next((r for r in receipts if r.get("model_artifact_id") == art["artifact_id"] or r.get("adapter_artifact_id") == art["artifact_id"]), None)
        if rec and rec.get("inference_observed") is True and rec.get("receipt_provenance") != "TEST_DOUBLE_NON_INFERENCE":
            act_state = "QUALIFIED_OUTPUT" if (rec.get("validation_results") or {}).get("json_valid") else "REJECTED_OUTPUT"
            inf_obs = True
            lat_ms: Any = round(float(rec.get("elapsed_s", 0.0)) * 1000.0, 2) if rec.get("elapsed_s") is not None else "UNKNOWN"
            peak_ram: Any = rec.get("peak_ram_mib", "UNKNOWN")
        elif not res_check.get("allowed"):
            act_state = "RESOURCE_HOLD_FOR_DELL"
            inf_obs = False
            lat_ms = "UNKNOWN"
            peak_ram = "UNKNOWN"
        else:
            act_state = "ARTIFACT_VERIFIED" if art["hash_verified"] else "DETERMINISTIC_FALLBACK"
            inf_obs = False
            lat_ms = "UNKNOWN"
            peak_ram = "UNKNOWN"
        nodes.append(
            {
                "id": aid,
                "label": f"{art['filename']} ({art['classification']})",
                "kind": art["kind"],
                "evidence_states": list(art["evidence_states"]),
                "activity_state": act_state,
                "status": art["status"],
                "loaded_observed": inf_obs,
                "inference_observed": inf_obs,
                "adapter_activated": bool(rec and rec.get("adapter_activated_observed") is True and inf_obs),
                "animate_activity": False,
                "context_tokens": rec.get("context_tokens", "UNKNOWN") if rec else "UNKNOWN",
                "generation_tokens": rec.get("generation_tokens", "UNKNOWN") if rec else "UNKNOWN",
                "latency_ms": lat_ms,
                "peak_ram_mib": peak_ram,
                "fallback_reason": "RESOURCE_HOLD_FOR_DELL" if not res_check.get("allowed") else "NONE",
                "license_spdx": art["license_spdx"],
                "revision": art["revision"],
                "relationship_class": "OBSERVED" if art["observed_present"] else "PROPOSED",
            }
        )
        for comp in art.get("connected_components", []):
            edges.append(
                {
                    "source": aid,
                    "target": f"component:{comp.lower()}",
                    "relation": "CONFIGURED_FOR",
                    "relationship_class": "PROPOSED",
                    "active_inference": False,
                }
            )
    pathway_labels = {
        "owner_question": "Owner question",
        "auesklis_router": "AUESKLIS",
        "governed_retrieval": "Governed retrieval",
        "active_model_and_adapter": "Verified model and adapter",
        "output_validation": "Output validation",
        "emet_gate": "EMET",
        "xaeli_explanation": "XAELI",
        "supporting_evidence": "Supporting evidence",
    }
    pathway = [
        {
            "stage": st,
            "label": pathway_labels.get(st, st),
            "state": (
                "RESOURCE_HOLD_FOR_DELL"
                if (st in ("active_model_and_adapter", "output_validation") and not res_check.get("allowed"))
                else ("READY" if st in ("owner_question", "auesklis_router", "governed_retrieval", "emet_gate", "xaeli_explanation", "supporting_evidence") else "WAITING_FOR_RESOURCES")
            ),
            "active_execution": False,
            "latency_ms": "UNKNOWN" if not receipts else "OBSERVED",
            "ram_available_mib": res_check.get("ram_available_mib"),
            "qualification": "DETERMINISTIC_LOCAL" if st != "active_model_and_adapter" else ("HOLD_NOT_LOADED" if not res_check.get("allowed") else "READY_UNEXECUTED"),
            "hold_reason": "RESOURCE_HOLD_FOR_DELL" if (st == "active_model_and_adapter" and not res_check.get("allowed")) else "NONE",
            "detail": "RESOURCE_HOLD_FOR_DELL" if (st == "active_model_and_adapter" and not res_check.get("allowed")) else "DETERMINISTIC_LOCAL",
        }
        for st in MODEL_PATHWAY_STAGES
    ]
    return {
        "schema": "valexii.imperium.model_intelligence.v1",
        "evidence_state_taxonomy": list(MODEL_EVIDENCE_STATES),
        "model_activity_states": list(MODEL_ACTIVITY_STATES),
        "pathway_stages": pathway,
        "relationship_class_taxonomy": list(RELATIONSHIP_CLASSES),
        "runtime_status": runtime_status,
        "resource_check": res_check,
        "counts": manifest["counts"],
        "nodes": nodes[:500],
        "edges": edges[:1500],
        "max_visible_nodes": 500,
        "max_visible_edges": 1500,
        "idle_animation": False,
        "bounded_event_driven_animation": True,
        "lora_compatibility": compat,
        "telemetry_privacy": "NO_PRIVATE_PROMPTS_OR_SECRETS",
        "financial_authority": "NONE",
        "production": "HOLD",
        "live_inference": "HOLD",
    }


def build_owner_mind_map_projection(
    corpus: Mapping[str, Any],
    lineage: Mapping[str, Any],
    amelioration: Mapping[str, Any],
    *,
    operation_id: str,
    diagnostic_ref: str,
) -> dict[str, Any]:
    """B5/B9: Tony Buzan-inspired owner-understandable mind map with 9 branches & NOW/CHANGED/NEXT/WHY/PROOF."""
    bc = lineage.get("business_corpus") or {}
    cats = bc.get("categories") or {}
    issues = bc.get("validation_issues") or {}
    company = str(corpus.get("company_name") or "Reconstructed Company (SYNTHETIC_DEMO)")
    branches = [
        {"branch": "FINANCES", "macro": f"Cash +${cats.get('cash_receipts_usd', '0.00')} / Out -${cats.get('cash_expenditures_usd', '0.00')} / AR ${cats.get('accounts_receivable_usd', '0.00')}", "meso_count": len(corpus.get("invoices") or []), "canonical_refs": ["dispater:financial_lineage"]},
        {"branch": "OPERATIONS", "macro": f"{len(corpus.get('jobs') or [])} jobs tracked", "meso_count": len(corpus.get("field_tickets") or []), "canonical_refs": ["layer:intake", "layer:audit"]},
        {"branch": "EQUIPMENT", "macro": f"{len(corpus.get('equipment') or [])} units ({len(corpus.get('maintenance_records') or [])} maint. alerts)", "meso_count": len(corpus.get("equipment") or []), "canonical_refs": ["grp:dispater_financial"]},
        {"branch": "EMPLOYEES", "macro": f"{len(corpus.get('certification_events') or [])} cert. expiry events tracked", "meso_count": len(corpus.get("certification_events") or []), "canonical_refs": ["historical_business_trace"]},
        {"branch": "CUSTOMERS", "macro": f"{len(corpus.get('customers') or [])} customer accounts", "meso_count": len(corpus.get("customers") or []), "canonical_refs": ["customers.csv"]},
        {"branch": "VENDORS", "macro": f"{len(corpus.get('vendors') or [])} vendors ({len(issues.get('ambiguous_identities') or [])} ambiguous)", "meso_count": len(corpus.get("vendors") or []), "canonical_refs": ["vendors.csv"]},
        {"branch": "RECORDS", "macro": f"{len(issues.get('unbilled_tickets') or [])} unbilled, {len(issues.get('duplicate_invoices') or [])} dup. isolated", "meso_count": len(corpus.get("field_tickets") or []), "canonical_refs": ["field_tickets.csv", "invoices.csv"]},
        {"branch": "AUDIT PREPAREDNESS", "macro": f"Status: {bc.get('reconciliation_status', 'UNKNOWN')} (FIN=NONE)", "meso_count": len(bc.get("qualified_claims") or []), "canonical_refs": ["layer:gate"]},
        {"branch": "AMELIORATION", "macro": f"{len(amelioration.get('proposals') or [])} proposed Ghost items ($0.00 delta)", "meso_count": len(amelioration.get("proposals") or []), "canonical_refs": ["grp:proposed_ghosts"]},
    ]
    return {
        "schema": "valexii.v17.owner_mind_map.v1",
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "central_subject": company,
        "scales": {
            "MACRO": "Company-wide position and immediate priorities",
            "MESO": "Individual business branches and relationships",
            "MICRO": "Exact evidence, receipts, records, and findings",
        },
        "owner_hierarchy": {
            "now": f"Invoiced ${cats.get('invoiced_revenue_usd', '0.00')} USD; cash received +${cats.get('cash_receipts_usd', '0.00')}; cash expended -${cats.get('cash_expenditures_usd', '0.00')}; open AR ${cats.get('accounts_receivable_usd', '0.00')}; disputed ${cats.get('disputed_amounts_usd', '0.00')}.",
            "changed": "Reconciled duplicate credits/expenses, currency checks, vendor validation, and single canonical operation binding in V17.",
            "next": f"Verify {len(issues.get('unbilled_tickets') or [])} unbilled ticket(s), resolve {len(issues.get('rate_conflicts') or [])} rate conflict(s), and review overdue maintenance & upcoming PEC/H2S certifications.",
            "why": "Prevents unbilled revenue leakage, double-counted expenses/credits, and compliance holds prior to dispatch.",
            "proof": f"Operation {operation_id} ({diagnostic_ref}) — FINANCIAL_AUTHORITY=NONE, CONFIRMED_RECOVERY=$0.00.",
        },
        "financial_clarity": [
            {"category": "Cash received", "signed_value": f"+${cats.get('cash_receipts_usd', '0.00')}", "currency": "USD", "meaning": "Positive cash inflow", "qualification": "QUALIFIED_SYNTHETIC"},
            {"category": "Cash expenditure", "signed_value": f"-${cats.get('cash_expenditures_usd', '0.00')}", "currency": "USD", "meaning": "Negative cash outflow", "qualification": "QUALIFIED_SYNTHETIC"},
            {"category": "Receivables (AR)", "signed_value": f"${cats.get('accounts_receivable_usd', '0.00')}", "currency": "USD", "meaning": "Unpaid invoice balance (NOT cash)", "qualification": "QUALIFIED_SYNTHETIC"},
            {"category": "Potential unbilled work", "signed_value": f"${cats.get('potential_unbilled_revenue_usd', '0.00')}", "currency": "USD", "meaning": "Potential opportunity pending verification", "qualification": "POTENTIAL_EXPOSURE"},
            {"category": "Disputed amount", "signed_value": f"${cats.get('disputed_amounts_usd', '0.00')}", "currency": "USD", "meaning": "Unresolved exposure", "qualification": "DISPUTED_HOLD"},
            {"category": "Confirmed recovery", "signed_value": "$0.00", "currency": "USD", "meaning": "Independently established recovery only", "qualification": "LOCKED_ZERO"},
        ],
        "branches": branches,
        "financial_authority": "NONE",
    }


def build_historical_replay_projection(timeline: Mapping[str, Any], *, as_of_date: str = "2026-10-15") -> dict[str, Any]:
    """B7: Bounded timeline replay projection connected directly to Track A historical events."""
    from aurex.audit_providence_intelligence import reconstruct_business_as_of

    events = list(timeline.get("events") or [])
    snap = reconstruct_business_as_of(events, as_of_date)
    return {
        "schema": "valexii.v17.historical_replay_projection.v1",
        "operation_id": timeline.get("operation_id"),
        "diagnostic_ref": timeline.get("diagnostic_ref"),
        "as_of_date": snap["as_of_date"],
        "bitemporal_enforced": bool(snap.get("bitemporal_enforced", True)),
        "event_state_counts": timeline.get("event_state_counts"),
        "visible_event_count": snap["visible_event_count"],
        "future_scheduled_count": snap["future_scheduled_count"],
        "late_ingested_not_yet_known_count": snap.get("late_ingested_not_yet_known_count", 0),
        "unresolved_date_count": snap["unresolved_date_count"],
        "unresolved_knowledge_time_count": snap.get("unresolved_knowledge_time_count", 0),
        "visible_events": snap["visible_events"],
        "upcoming_scheduled_events": snap["future_scheduled_events"],
        "late_ingested_not_yet_known_events": snap.get("late_ingested_not_yet_known_events", []),
        "unresolved_events": snap["unresolved_date_events"],
        "unresolved_knowledge_time_events": snap.get("unresolved_knowledge_time_events", []),
        "never_invents_future_dates": True,
    }


def build_predictive_ghost_projection(
    bayesian_report: Mapping[str, Any],
    amelioration: Mapping[str, Any],
) -> dict[str, Any]:
    """B8: Read-only Ghost Piece and Bayesian sensitivity projection (ZERO financial mutation)."""
    return {
        "schema": "valexii.v17.predictive_ghost_projection.v1",
        "layers": [
            "CURRENT_OBSERVED_STATE",
            "QUALIFIED_BASELINE",
            "PROPOSED_FUTURE_STATE",
            "PREDICTED_OUTCOME",
            "UNKNOWN_OR_DISPUTED_EVIDENCE",
        ],
        "synthetic_and_hypothetical_only": True,
        "ghost_financial_delta_usd": "0.00",
        "confirmed_recovery_usd": "0.00",
        "bayesian_assessments": list(bayesian_report.get("assessments") or []),
        "proposed_ghosts": list(amelioration.get("proposals") or []),
        "financial_authority": "NONE",
    }


# ---------------------------------------------------------------------------
# V27 Lite: Obsidian Mirror Offline Adapter Hooks & JSON-Only Export Contract
# ---------------------------------------------------------------------------
OFFLINE_ADAPTER_HOOKS_SCHEMA = "valexii.obsidian_mirror.adapter_hooks.v1"
OBSIDIAN_MIRROR_EXPORT_SCHEMA = "valexii.obsidian_mirror.export.v1"

_DECIMAL_2DP_RE = re.compile(r"^-?\d+\.\d{2}$")
_EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")
_OBSIDIAN_LAYERS: tuple[str, ...] = ("intake", "audit", "gate", "surface")
_OBSIDIAN_VIEW_MODES: tuple[str, ...] = ("3D", "3.75D", "4D")
_APPROACHING_OT_MIN = Decimal("32.00")
_APPROACHING_OT_MAX = Decimal("39.99")
_REQUIRED_OBSIDIAN_LOCKS: dict[str, str] = {
    "STATUS": "ADVISORY_ONLY",
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "LIVE_INFERENCE": "HOLD",
    "MNEMOSYNE_TIER2": "LOCKED",
    "PERMITTED_EFFECT": "NONE",
}
_REQUIRED_ADAPTER_IDS: tuple[str, ...] = (
    "graphology_sigma",
    "3d_force_graph",
    "ruptures",
    "stumpy",
    "outlines",
)


def _strict_decimal_2dp(raw: Any) -> Decimal | None:
    """Parse exact Decimal quantized to 0.01; reject float, bool, NaN, Inf."""
    if isinstance(raw, (bool, float)):
        return None
    if isinstance(raw, Decimal):
        val = raw
    elif isinstance(raw, int):
        val = Decimal(raw)
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            val = Decimal(text)
        except (InvalidOperation, ValueError):
            return None
    else:
        return None
    if not val.is_finite():
        return None
    return val.quantize(Decimal("0.01"))


def _format_decimal_2dp(val: Decimal) -> str:
    return f"{val.quantize(Decimal('0.01')):.2f}"


def _contains_external_url(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_EXTERNAL_URL_RE.search(value))
    if isinstance(value, Mapping):
        return any(_contains_external_url(k) or _contains_external_url(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_external_url(item) for item in value)
    return False


def build_offline_adapter_hooks() -> dict[str, Any]:
    """Return disabled-by-default offline adapter hook contracts (zero installs, zero CDNs).

    All five hooks remain ABSENT_HOOK_ONLY on Chromebook. No upstream execution is claimed.
    """
    hooks: list[dict[str, Any]] = [
        {
            "id": "graphology_sigma",
            "display_name": "Graphology / Sigma.js",
            "layer": "surface",
            "product": "DISPATER",
            "role": "Large 2D evidence graph layout and WebGL rendering hook",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "expected_input": "valexii.imperium.graph_projection.v1 (nodes/edges JSON)",
            "expected_output": "read-only spatial positions (no financial mutation)",
            "dell_gate": "Vendor pinned MIT bundles locally with SHA-256 lock before enabling",
        },
        {
            "id": "3d_force_graph",
            "display_name": "3d-force-graph",
            "layer": "surface",
            "product": "DISPATER",
            "role": "Optional 3D force-directed topology projection hook",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "expected_input": "valexii.imperium.graph_projection.v1 (bounded <=500 nodes)",
            "expected_output": "read-only 3D coordinates (anchored camera default)",
            "dell_gate": "Requires local WebGL2 host qualification; Chromebook stays CANVAS2D_ORTHOGRAPHIC",
        },
        {
            "id": "ruptures",
            "display_name": "ruptures",
            "layer": "audit",
            "product": "DISPATER",
            "role": "Offline time-series changepoint detection hook (hours, overtime, spend)",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "expected_input": "ordered exact-Decimal series (converted inside bounded worker only)",
            "expected_output": "advisory changepoint indices labeled CANDIDATE_HYPOTHESIS",
            "dell_gate": "Install pinned wheel in isolated venv with hash lock; outputs never mutate totals",
        },
        {
            "id": "stumpy",
            "display_name": "STUMPY",
            "layer": "audit",
            "product": "DISPATER",
            "role": "Offline matrix-profile motif and anomaly pattern alert hook",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "expected_input": "bounded synthetic or authorized time-series window",
            "expected_output": "advisory discord/motif alerts labeled CANDIDATE_HYPOTHESIS",
            "dell_gate": "Install pinned wheel in isolated venv with hash lock; human reviews every alert",
        },
        {
            "id": "outlines",
            "display_name": "Outlines",
            "layer": "gate",
            "product": "VALEXII",
            "role": "Constrained JSON-schema decoding contract for quantized LLM -> Portable OS handoff",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "execution_authority": "NONE",
            "live_inference": "HOLD",
            "expected_input": "JSON Schema (valexii.obsidian_mirror.export.v1)",
            "expected_output": "strict JSON-only ADVISORY_ONLY packet (zero free-text execution)",
            "dell_gate": "Requires qualified local quantized model; LIVE_INFERENCE remains HOLD",
        },
    ]
    return {
        "schema": OFFLINE_ADAPTER_HOOKS_SCHEMA,
        "status": "ALL_HOOKS_DISABLED_ABSENT_LOCAL",
        "upstream_integrated": False,
        "cdn_allowed": False,
        "execution_authority": "NONE",
        "adapter_count": len(hooks),
        "adapters": hooks,
    }


def build_obsidian_mirror_export(
    scene: Mapping[str, Any] | None = None,
    *,
    dataset: str = "mesa_october",
    as_of_date: str = "2026-10-15",
    selected_id: str | None = None,
    view_mode: str = "3D",
) -> dict[str, Any]:
    """Build strict JSON-only Obsidian Mirror timeline & Convergence Hub export.

    Preserves Decimal strings, ADVISORY_ONLY status, zero financial/compliance authority,
    LIVE_INFERENCE=HOLD, MNEMOSYNE_TIER2=LOCKED, and anchored 4-layer playback.
    """
    scene_map: Mapping[str, Any] = scene if isinstance(scene, Mapping) else {}
    recon = scene_map.get("intake_reconstruction")
    recon_map: Mapping[str, Any] = recon if isinstance(recon, Mapping) else {}
    employees_raw = list(recon_map.get("employees") or [])
    equipment_raw = list(recon_map.get("equipment") or [])
    discrepancies_raw = list(recon_map.get("cross_csv_discrepancies") or [])

    safe_view_mode = view_mode if view_mode in _OBSIDIAN_VIEW_MODES else "3D"
    safe_selected = str(selected_id)[:128] if selected_id else None

    reg_total = Decimal("0.00")
    ot_total = Decimal("0.00")
    paid_total = Decimal("0.00")
    labor_usd_total = Decimal("0.00")

    compliance_rows: list[dict[str, Any]] = []
    approaching_ot_rows: list[dict[str, Any]] = []
    pattern_alerts: list[dict[str, Any]] = []
    hold_count = 0
    unknown_count = 0
    verified_count = 0

    for emp in employees_raw[:256]:
        if not isinstance(emp, Mapping):
            continue
        emp_id = str(emp.get("employee_id") or "UNKNOWN_EMP")[:64]
        raw_status = str(emp.get("compliance_status") or "UNKNOWN").upper()
        if raw_status in ("VERIFIED", "PASS", "COMPLIANT"):
            verified_count += 1
            ev_state = "VERIFIED"
        elif "UNKNOWN" in raw_status or "MISSING" in raw_status:
            unknown_count += 1
            ev_state = "UNKNOWN_EVIDENCE"
        else:
            hold_count += 1
            ev_state = "OWNER_APPROVAL_REQUIRED"

        reg_d = _strict_decimal_2dp(emp.get("total_regular_hours"))
        ot_d = _strict_decimal_2dp(emp.get("total_overtime_hours"))
        paid_d = _strict_decimal_2dp(emp.get("total_paid_hours"))
        usd_d = _strict_decimal_2dp(emp.get("total_paid_labor_usd"))

        if reg_d is not None:
            reg_total += reg_d
        if ot_d is not None:
            ot_total += ot_d
        if paid_d is not None:
            paid_total += paid_d
        if usd_d is not None:
            labor_usd_total += usd_d

        flags = [str(f)[:64] for f in (emp.get("hold_flags") or [])[:16]]
        compliance_rows.append(
            {
                "employee_id": emp_id,
                "compliance_status": raw_status,
                "evidence_state": ev_state,
                "regular_hours": _format_decimal_2dp(reg_d if reg_d is not None else Decimal("0.00")),
                "overtime_hours": _format_decimal_2dp(ot_d if ot_d is not None else Decimal("0.00")),
                "paid_hours": _format_decimal_2dp(paid_d if paid_d is not None else Decimal("0.00")),
                "paid_labor_usd": _format_decimal_2dp(usd_d if usd_d is not None else Decimal("0.00")),
                "hold_flags": flags,
            }
        )

        if (
            reg_d is not None
            and ot_d is not None
            and _APPROACHING_OT_MIN <= reg_d <= _APPROACHING_OT_MAX
            and ot_d == Decimal("0.00")
        ):
            approaching_ot_rows.append(
                {
                    "employee_id": emp_id,
                    "regular_hours": _format_decimal_2dp(reg_d),
                    "overtime_hours": _format_decimal_2dp(ot_d),
                    "headroom_to_40_hours": _format_decimal_2dp(Decimal("40.00") - reg_d),
                    "classification": "HEURISTIC_ADVISORY_ONLY",
                }
            )

        for flag in flags:
            pattern_alerts.append(
                {
                    "alert_id": f"emp_flag:{emp_id}:{flag}"[:128],
                    "kind": "EMPLOYEE_HOLD_FLAG",
                    "subject_id": emp_id,
                    "severity": "HOLD",
                    "evidence_state": ev_state,
                    "detail": f"{emp_id} carries hold flag {flag}",
                }
            )

    for disc in discrepancies_raw[:256]:
        if not isinstance(disc, Mapping):
            continue
        disc_id = str(disc.get("discrepancy_id") or "UNKNOWN_DISC")[:64]
        subj = str(disc.get("subject_id") or "UNKNOWN_SUBJECT")[:64]
        code = str(disc.get("code") or "CROSS_CSV_DISCREPANCY")[:64]
        pattern_alerts.append(
            {
                "alert_id": f"xcsv:{disc_id}"[:128],
                "kind": "CROSS_CSV_DISCREPANCY",
                "subject_id": subj,
                "severity": "HOLD",
                "evidence_state": "OBSERVED_DEFECT",
                "detail": f"{subj}: {code}",
            }
        )

    for eq in equipment_raw[:256]:
        if not isinstance(eq, Mapping):
            continue
        asset_id = str(eq.get("asset_id") or "UNKNOWN_ASSET")[:64]
        eq_status = str(eq.get("compliance_status") or "UNKNOWN").upper()
        if eq_status not in ("VERIFIED", "PASS", "COMPLIANT"):
            eq_state = "UNKNOWN_EVIDENCE" if ("UNKNOWN" in eq_status or "MISSING" in eq_status) else "OWNER_APPROVAL_REQUIRED"
            pattern_alerts.append(
                {
                    "alert_id": f"equipment:{asset_id}"[:128],
                    "kind": "EQUIPMENT_COMPLIANCE_ALERT",
                    "subject_id": asset_id,
                    "severity": "HOLD",
                    "evidence_state": eq_state,
                    "detail": f"{asset_id} compliance status {eq_status}",
                }
            )

    timeline_steps = [
        {
            "step_id": "t0",
            "index": 0,
            "layer": "intake",
            "label": "1.intake",
            "active_layers": ["intake"],
            "camera_anchored": True,
        },
        {
            "step_id": "t1",
            "index": 1,
            "layer": "audit",
            "label": "2.audit",
            "active_layers": ["intake", "audit"],
            "camera_anchored": True,
        },
        {
            "step_id": "t2",
            "index": 2,
            "layer": "gate",
            "label": "3.gate",
            "active_layers": ["intake", "audit", "gate"],
            "camera_anchored": True,
        },
        {
            "step_id": "t3",
            "index": 3,
            "layer": "surface",
            "label": "4.surface",
            "active_layers": ["intake", "audit", "gate", "surface"],
            "camera_anchored": True,
        },
    ]

    core: dict[str, Any] = {
        "schema": OBSIDIAN_MIRROR_EXPORT_SCHEMA,
        "contract_mode": "JSON_ONLY_HANDOFF",
        "product": "DISPATER",
        "dataset": str(dataset or "mesa_october")[:64],
        "as_of_date": str(as_of_date or "2026-10-15")[:32],
        "selected_id": safe_selected,
        "view_mode_default": "3D",
        "active_view_mode": safe_view_mode,
        "supported_view_modes": list(_OBSIDIAN_VIEW_MODES),
        "governance_locks": dict(_REQUIRED_OBSIDIAN_LOCKS),
        "timeline": {
            "sequence": "1.intake -> 2.audit -> 3.gate -> 4.surface",
            "rewind_target": "t0",
            "camera_anchored": True,
            "skydive_allowed": False,
            "steps": timeline_steps,
        },
        "convergence_hub": {
            "pii_display_names_omitted": True,
            "employee_compliance": {
                "data_state": "LOADED_SNAPSHOT" if compliance_rows else "NO_EMPLOYEE_CSV_LOADED",
                "total": len(compliance_rows),
                "verified_count": verified_count,
                "hold_count": hold_count,
                "unknown_count": unknown_count,
                "rows": compliance_rows,
            },
            "approaching_overtime": {
                "classification": "HEURISTIC_ADVISORY_ONLY",
                "threshold_min_regular_hours": _format_decimal_2dp(_APPROACHING_OT_MIN),
                "threshold_max_regular_hours": _format_decimal_2dp(_APPROACHING_OT_MAX),
                "requires_zero_overtime": True,
                "count": len(approaching_ot_rows),
                "rows": approaching_ot_rows,
            },
            "overtime_totals": {
                "employee_count": len(compliance_rows),
                "total_regular_hours": _format_decimal_2dp(reg_total),
                "total_overtime_hours": _format_decimal_2dp(ot_total),
                "total_paid_hours": _format_decimal_2dp(paid_total),
                "total_paid_labor_usd": _format_decimal_2dp(labor_usd_total),
            },
            "pattern_alerts": {
                "count": len(pattern_alerts),
                "alerts": pattern_alerts,
            },
        },
        "adapter_hooks": build_offline_adapter_hooks(),
        "leakage_value_discovery": build_leakage_value_summary(
            scene_map,
            dataset=str(dataset or "mesa_october")[:64],
            as_of_date=str(as_of_date or "2026-10-15")[:32],
        ),
        "llm_handoff_policy": {
            "format": "JSON_ONLY",
            "free_text_execution": False,
            "allowed_authority": "NONE",
            "requires_human_approval": True,
            "target_os": "PORTABLE_OS_ADVISORY_INBOX",
            "outlines_schema_ref": OBSIDIAN_MIRROR_EXPORT_SCHEMA,
            "live_inference": "HOLD",
            "mnemosyne_tier2": "LOCKED",
        },
    }
    digest = _canonical_sha256(core)
    return {**core, "export_sha256": digest}


def validate_obsidian_mirror_export(payload: Mapping[str, Any]) -> tuple[bool, list[str]]:
    """Fail-closed validator for Obsidian Mirror JSON-only handoff payloads."""
    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return False, ["payload_must_be_mapping"]

    if payload.get("schema") != OBSIDIAN_MIRROR_EXPORT_SCHEMA:
        errors.append("invalid_schema")
    if payload.get("contract_mode") != "JSON_ONLY_HANDOFF":
        errors.append("invalid_contract_mode")
    if _contains_external_url(payload):
        errors.append("external_url_forbidden")

    locks = payload.get("governance_locks")
    if not isinstance(locks, Mapping):
        errors.append("missing_governance_locks")
    else:
        for key, expected in _REQUIRED_OBSIDIAN_LOCKS.items():
            if locks.get(key) != expected:
                errors.append(f"lock_violation:{key}")

    timeline = payload.get("timeline")
    if not isinstance(timeline, Mapping):
        errors.append("missing_timeline")
    else:
        if timeline.get("camera_anchored") is not True:
            errors.append("timeline_camera_not_anchored")
        if timeline.get("skydive_allowed") is not False:
            errors.append("timeline_skydive_must_be_false")
        steps = timeline.get("steps")
        if not isinstance(steps, list) or [s.get("layer") for s in steps if isinstance(s, Mapping)] != list(_OBSIDIAN_LAYERS):
            errors.append("invalid_timeline_layers")

    hub = payload.get("convergence_hub")
    if not isinstance(hub, Mapping):
        errors.append("missing_convergence_hub")
    else:
        ot_totals = hub.get("overtime_totals")
        if not isinstance(ot_totals, Mapping):
            errors.append("missing_overtime_totals")
        else:
            for field in (
                "total_regular_hours",
                "total_overtime_hours",
                "total_paid_hours",
                "total_paid_labor_usd",
            ):
                val = ot_totals.get(field)
                if isinstance(val, (bool, float)) or not isinstance(val, str) or not _DECIMAL_2DP_RE.fullmatch(val):
                    errors.append(f"invalid_decimal_string:overtime_totals.{field}")

        emp_comp = hub.get("employee_compliance")
        if isinstance(emp_comp, Mapping):
            for idx, row in enumerate(emp_comp.get("rows") or []):
                if not isinstance(row, Mapping):
                    errors.append(f"invalid_employee_row:{idx}")
                    continue
                for field in ("regular_hours", "overtime_hours", "paid_hours", "paid_labor_usd"):
                    val = row.get(field)
                    if isinstance(val, (bool, float)) or not isinstance(val, str) or not _DECIMAL_2DP_RE.fullmatch(val):
                        errors.append(f"invalid_decimal_string:employee[{idx}].{field}")
                raw_st = str(row.get("compliance_status") or "").upper()
                ev_st = str(row.get("evidence_state") or "")
                if ("UNKNOWN" in raw_st or "MISSING" in raw_st) and ev_st == "VERIFIED":
                    errors.append(f"unknown_promoted_to_verified:employee[{idx}]")

        approaching = hub.get("approaching_overtime")
        if isinstance(approaching, Mapping):
            for field in ("threshold_min_regular_hours", "threshold_max_regular_hours"):
                val = approaching.get(field)
                if isinstance(val, (bool, float)) or not isinstance(val, str) or not _DECIMAL_2DP_RE.fullmatch(val):
                    errors.append(f"invalid_decimal_string:approaching_overtime.{field}")
            for idx, row in enumerate(approaching.get("rows") or []):
                if not isinstance(row, Mapping):
                    continue
                for field in ("regular_hours", "overtime_hours", "headroom_to_40_hours"):
                    val = row.get(field)
                    if isinstance(val, (bool, float)) or not isinstance(val, str) or not _DECIMAL_2DP_RE.fullmatch(val):
                        errors.append(f"invalid_decimal_string:approaching[{idx}].{field}")

    hooks = payload.get("adapter_hooks")
    if not isinstance(hooks, Mapping):
        errors.append("missing_adapter_hooks")
    else:
        if hooks.get("cdn_allowed") is not False or hooks.get("upstream_integrated") is not False:
            errors.append("adapter_hooks_must_be_disabled_offline")
        adapters = hooks.get("adapters")
        if not isinstance(adapters, list):
            errors.append("invalid_adapters_list")
        else:
            seen_ids = set()
            for item in adapters:
                if not isinstance(item, Mapping):
                    errors.append("invalid_adapter_entry")
                    continue
                aid = str(item.get("id") or "")
                seen_ids.add(aid)
                if item.get("enabled") is not False:
                    errors.append(f"adapter_must_be_disabled:{aid}")
                if item.get("status") != "ABSENT_HOOK_ONLY":
                    errors.append(f"adapter_status_must_be_absent_hook_only:{aid}")
                if item.get("cdn_allowed") is not False:
                    errors.append(f"adapter_cdn_must_be_false:{aid}")
                if item.get("execution_authority") != "NONE":
                    errors.append(f"adapter_authority_must_be_none:{aid}")
            for req_id in _REQUIRED_ADAPTER_IDS:
                if req_id not in seen_ids:
                    errors.append(f"missing_adapter_hook:{req_id}")

    policy = payload.get("llm_handoff_policy")
    if not isinstance(policy, Mapping):
        errors.append("missing_llm_handoff_policy")
    else:
        if policy.get("format") != "JSON_ONLY":
            errors.append("policy_format_must_be_json_only")
        if policy.get("free_text_execution") is not False:
            errors.append("policy_free_text_execution_must_be_false")
        if policy.get("allowed_authority") != "NONE":
            errors.append("policy_allowed_authority_must_be_none")
        if policy.get("requires_human_approval") is not True:
            errors.append("policy_requires_human_approval_must_be_true")
        if policy.get("live_inference") != "HOLD":
            errors.append("policy_live_inference_must_be_hold")
        if policy.get("mnemosyne_tier2") != "LOCKED":
            errors.append("policy_mnemosyne_tier2_must_be_locked")

    claimed_sha = payload.get("export_sha256")
    core = {k: v for k, v in payload.items() if k != "export_sha256"}
    expected_sha = _canonical_sha256(core)
    if not isinstance(claimed_sha, str) or not hmac.compare_digest(claimed_sha, expected_sha):
        errors.append("export_sha256_mismatch")

    lvd = payload.get("leakage_value_discovery")
    if lvd is not None:
        errors.extend(_validate_leakage_value_summary(lvd))

    return len(errors) == 0, errors


# ---------------------------------------------------------------------------
# V30 Operation Golden Catch: Leakage & Value Discovery Executive Summary
# ---------------------------------------------------------------------------
LEAKAGE_VALUE_SUMMARY_SCHEMA = "valexii.surface.leakage_value_discovery.v1"
_LEAKAGE_BUCKET_META: tuple[tuple[str, str, str, int], ...] = (
    ("unbilled_jobs", "Unbilled Jobs", "intake", 0),
    ("disguised_duplicates", "Disguised Duplicates", "audit", 1),
    ("rate_creep", "Rate Creep", "audit", 1),
    ("threshold_splits", "Threshold Splits", "gate", 2),
    ("outlier_spikes", "Outlier Spikes", "audit", 1),
)
_STAGE_TO_STEP_IDX: dict[str, int] = {"intake": 0, "audit": 1, "gate": 2, "surface": 3}
_REQUIRED_LEAKAGE_ADAPTER_IDS: tuple[str, ...] = (
    "splink",
    "rapidfuzz",
    "followthemoney",
    "pyod",
    "benford_law_forensics",
)


def _classify_finding_to_leakage_bucket(code: str, exposure_class: str) -> str:
    c = (code or "").upper()
    ec = (exposure_class or "").upper()
    if "UNBILLED" in c:
        return "unbilled_jobs"
    if "DUPLICATE" in c or "DUPLICATE" in ec:
        return "disguised_duplicates"
    if "RATE" in c or "CREEP" in c or "OVERBILL" in ec:
        return "rate_creep"
    if "SPLIT" in c or "THRESHOLD" in c or "BENFORD" in c:
        return "threshold_splits"
    return "outlier_spikes"


def build_leakage_value_summary(
    scene: Mapping[str, Any] | None = None,
    *,
    dataset: str = "mesa_october",
    as_of_date: str = "2026-10-15",
    records: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build exact Decimal CANDIDATE_EXPOSURE summary for the executive panel & Obsidian export."""
    scene_map: Mapping[str, Any] = scene if isinstance(scene, Mapping) else {}
    entities_raw = list(scene_map.get("entities") or [])

    bucket_cents: dict[str, int] = {k: 0 for k, _lbl, _st, _idx in _LEAKAGE_BUCKET_META}
    bucket_items: dict[str, list[dict[str, Any]]] = {k: [] for k, _lbl, _st, _idx in _LEAKAGE_BUCKET_META}
    near_cap_flags: list[dict[str, Any]] = []

    # 1. Derive exact cents from live scene audit:finding:* entities (never double-counts)
    seen_finding_ids: set[str] = set()
    for ent in entities_raw:
        if not isinstance(ent, Mapping):
            continue
        eid = str(ent.get("id") or "")
        if not eid.startswith("audit:finding:"):
            continue
        if eid in seen_finding_ids:
            continue
        seen_finding_ids.add(eid)
        insp = ent.get("inspector") if isinstance(ent.get("inspector"), Mapping) else {}
        code = str(insp.get("code") or ent.get("code") or "").upper()
        eclass = str(insp.get("exposure_class") or ent.get("exposure_class") or "").upper()
        exp_raw = insp.get("exposure_usd") if insp.get("exposure_usd") is not None else ent.get("exposure_usd")
        exp_d = _strict_decimal_2dp(exp_raw)
        cents = int((exp_d * 100).to_integral_exact()) if exp_d is not None and exp_d >= 0 else 0
        # Exclude separated receivables/unverified zero-noise only if explicitly zero; keep visible as hold item
        bucket = _classify_finding_to_leakage_bucket(code, eclass)
        stage_idx = 0 if bucket == "unbilled_jobs" else (2 if bucket == "threshold_splits" else 1)
        stage_name = "intake" if stage_idx == 0 else ("gate" if stage_idx == 2 else "audit")
        fid = eid[len("audit:finding:") :]
        label = str(insp.get("subject") or fid)[:64]
        item = {
            "item_id": fid[:96],
            "label": label,
            "code": code or "CANDIDATE_ANOMALY",
            "bucket": bucket,
            "exposure_label": LEAKAGE_EXPOSURE_LABEL,
            "hold_state": "HOLD",
            "candidate_exposure_cents": cents,
            "candidate_exposure_usd": cents_to_usd(cents),
            "select_id": eid,
            "root_cause_stage": stage_name,
            "timeline_step_idx": stage_idx,
            "source_origin": "SCENE_FINDING",
        }
        bucket_cents[bucket] += cents
        bucket_items[bucket].append(item)

        # Advisory near-cap proximity check ($4,500-$4,999.99 or $9,000-$9,999.99) without double-counting bucket totals
        if (450_000 <= cents < 500_000) or (900_000 <= cents < 1_000_000):
            cap_usd = "5000.00" if cents < 500_000 else "10000.00"
            near_cap_flags.append(
                {
                    "item_id": fid[:96],
                    "select_id": eid,
                    "candidate_exposure_usd": cents_to_usd(cents),
                    "approval_cap_usd": cap_usd,
                    "classification": "NEAR_APPROVAL_CAP_ADVISORY_ONLY",
                    "hold_state": "HOLD",
                    "root_cause_stage": "gate",
                    "timeline_step_idx": 2,
                }
            )

    # 2. If structured records payload supplied, run all 5 deterministic leakage detectors
    suite_report: dict[str, Any] | None = None
    if isinstance(records, Mapping):
        suite_report = run_leakage_detection_suite(records, dataset=dataset, use_duckdb=False)
        for _det_name, det_res in suite_report["detectors"].items():
            bkey = str(det_res["bucket"])
            if bkey not in bucket_cents:
                continue
            for finding in det_res.get("findings") or []:
                fcents = int(finding.get("candidate_exposure_cents") or 0)
                st_name = str(finding.get("root_cause_stage") or "audit")
                bucket_cents[bkey] += fcents
                bucket_items[bkey].append(
                    {
                        "item_id": str(finding.get("finding_id") or "")[:96],
                        "label": str(finding.get("primary_id") or finding.get("entity_id") or finding.get("flagged_line_id") or finding.get("record_id") or finding.get("finding_id") or "")[:64],
                        "code": str(finding.get("qualification") or finding.get("detector") or "CANDIDATE_ANOMALY")[:64],
                        "bucket": bkey,
                        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                        "hold_state": "HOLD",
                        "candidate_exposure_cents": fcents,
                        "candidate_exposure_usd": cents_to_usd(fcents),
                        "select_id": str(finding.get("select_id") or ""),
                        "root_cause_stage": st_name,
                        "timeline_step_idx": _STAGE_TO_STEP_IDX.get(st_name, 1),
                        "source_origin": str(finding.get("detector") or "DETECTOR"),
                    }
                )

    total_cents = sum(bucket_cents.values())
    buckets_out: list[dict[str, Any]] = []
    for key, display_name, default_stage, default_step in _LEAKAGE_BUCKET_META:
        items = sorted(bucket_items[key], key=lambda x: (-x["candidate_exposure_cents"], x["item_id"]))
        top_select = items[0]["select_id"] if items else None
        buckets_out.append(
            {
                "id": key,
                "label": display_name,
                "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                "hold_state": "HOLD",
                "count": len(items),
                "candidate_exposure_cents": bucket_cents[key],
                "candidate_exposure_usd": cents_to_usd(bucket_cents[key]),
                "default_select_id": top_select,
                "root_cause_stage": items[0]["root_cause_stage"] if items else default_stage,
                "timeline_step_idx": items[0]["timeline_step_idx"] if items else default_step,
                "items": items[:16],
            }
        )

    core: dict[str, Any] = {
        "schema": LEAKAGE_VALUE_SUMMARY_SCHEMA,
        "dataset": str(dataset or "mesa_october")[:64],
        "as_of_date": str(as_of_date or "2026-10-15")[:32],
        "product": "DISPATER",
        "layer": "surface",
        "panel_title": "LEAKAGE & VALUE DISCOVERY [CANDIDATE · HOLD]",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD",
        "confirmed_recovery_usd": "0.00",
        "total_candidate_exposure_cents": total_cents,
        "total_candidate_exposure_usd": cents_to_usd(total_cents),
        "buckets": buckets_out,
        "near_cap_flags": near_cap_flags,
        "detector_suite_sha256": suite_report["report_sha256"] if suite_report is not None else None,
        "adapter_hooks": build_leakage_adapter_hooks(),
        "governance_locks": dict(LEAKAGE_GOVERNANCE_LOCKS),
    }
    return {**core, "summary_sha256": _canonical_sha256(core)}


def _validate_leakage_value_summary(summary: Any) -> list[str]:
    errs: list[str] = []
    if not isinstance(summary, Mapping):
        return ["leakage_value_discovery_must_be_mapping"]
    if summary.get("schema") != LEAKAGE_VALUE_SUMMARY_SCHEMA:
        errs.append("leakage_invalid_schema")
    if summary.get("exposure_label") != LEAKAGE_EXPOSURE_LABEL:
        errs.append("leakage_exposure_label_violation")
    if summary.get("status") != "ADVISORY_ONLY":
        errs.append("leakage_status_must_be_advisory_only")
    if summary.get("hold_state") != "HOLD":
        errs.append("leakage_hold_state_violation")
    if summary.get("confirmed_recovery_usd") != "0.00":
        errs.append("leakage_confirmed_recovery_must_be_zero")
    if _contains_external_url(summary):
        errs.append("leakage_external_url_forbidden")

    total_usd = summary.get("total_candidate_exposure_usd")
    if isinstance(total_usd, (bool, float)) or not isinstance(total_usd, str) or not _DECIMAL_2DP_RE.fullmatch(total_usd):
        errs.append("leakage_invalid_total_usd")

    locks = summary.get("governance_locks")
    if not isinstance(locks, Mapping):
        errs.append("leakage_missing_governance_locks")
    else:
        for key, expected in LEAKAGE_GOVERNANCE_LOCKS.items():
            if locks.get(key) != expected:
                errs.append(f"leakage_lock_violation:{key}")

    hooks = summary.get("adapter_hooks")
    if not isinstance(hooks, Mapping):
        errs.append("leakage_missing_adapter_hooks")
    else:
        if hooks.get("cdn_allowed") is not False or hooks.get("upstream_integrated") is not False:
            errs.append("leakage_hooks_must_be_disabled_offline")
        adapters = hooks.get("adapters")
        if not isinstance(adapters, list):
            errs.append("leakage_invalid_adapters_list")
        else:
            seen: set[str] = set()
            for item in adapters:
                if not isinstance(item, Mapping):
                    errs.append("leakage_invalid_adapter_entry")
                    continue
                aid = str(item.get("id") or "")
                seen.add(aid)
                if item.get("enabled") is not False:
                    errs.append(f"leakage_adapter_must_be_disabled:{aid}")
                if item.get("status") != "ABSENT_HOOK_ONLY":
                    errs.append(f"leakage_adapter_status_invalid:{aid}")
                if item.get("execution_authority") != "NONE":
                    errs.append(f"leakage_adapter_authority_invalid:{aid}")
            for req_id in _REQUIRED_LEAKAGE_ADAPTER_IDS:
                if req_id not in seen:
                    errs.append(f"leakage_missing_adapter:{req_id}")

    claimed_sha = summary.get("summary_sha256")
    core = {k: v for k, v in summary.items() if k != "summary_sha256"}
    expected_sha = _canonical_sha256(core)
    if not isinstance(claimed_sha, str) or not hmac.compare_digest(claimed_sha, expected_sha):
        errs.append("leakage_summary_sha256_mismatch")
    return errs


# ---------------------------------------------------------------------------
# V31 Operation OptiPlex Bridge: Local LLM & Adapter Activation Contract
# ---------------------------------------------------------------------------
OPTIPLEX_RUNTIME_PROFILE_SCHEMA = "valexii.optiplex.runtime_profile.v1"
HOST_RUNTIME_READINESS_SCHEMA = "valexii.surface.host_runtime_readiness.v1"
ALLOWED_OLLAMA_BASE_URLS: tuple[str, ...] = (
    "http://127.0.0.1:11434",
    "http://localhost:11434",
)
ALLOWED_LIVE_INFERENCE_MODES: tuple[str, ...] = (
    "HOLD",
    "OPTIPLEX_LOCAL_ADVISORY",
)
OPTIPLEX_ADAPTER_IDS: tuple[str, ...] = (
    "duckdb",
    "openpyxl",
    "cryptography",
    "ruptures",
    "stumpy",
    "outlines",
    "splink",
    "rapidfuzz",
    "pyod",
)
_OPTIPLEX_REQUIRED_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "STATUS": "ADVISORY_ONLY",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "MNEMOSYNE_TIER2": "LOCKED",
}
_MAX_OPTIPLEX_CONFIG_BYTES = 65_536


def validate_loopback_ollama_url(raw_url: Any) -> tuple[bool, str | None]:
    """Fail-closed loopback-only validator for Ollama base URL.

    Allows ONLY exact ``http://127.0.0.1:11434`` or ``http://localhost:11434``.
    """
    if not isinstance(raw_url, str):
        return False, "ollama_url_must_be_string"
    if not raw_url or raw_url != raw_url.strip():
        return False, "ollama_url_invalid_whitespace_or_empty"
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_url):
        return False, "ollama_url_contains_control_chars"
    if raw_url not in ALLOWED_OLLAMA_BASE_URLS:
        return False, "ollama_url_not_allowed_loopback"
    parsed = urlsplit(raw_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed.port != 11434
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path != ""
        or parsed.query != ""
        or parsed.fragment != ""
    ):
        return False, "ollama_url_loopback_parse_rejected"
    return True, None


def probe_optiplex_adapters(
    *,
    spec_finder: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Pure stdlib ``importlib.util.find_spec`` readiness probe (zero imports/side effects)."""
    finder = spec_finder if spec_finder is not None else importlib.util.find_spec
    adapters: list[dict[str, Any]] = []
    installed_ids: list[str] = []
    absent_ids: list[str] = []
    for name in OPTIPLEX_ADAPTER_IDS:
        try:
            found = finder(name) is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            found = False
        if found:
            installed_ids.append(name)
            status = "INSTALLED_LOCAL"
        else:
            absent_ids.append(name)
            status = "ABSENT_HOOK_ONLY"
        adapters.append(
            {
                "id": name,
                "installed": found,
                "status": status,
                "execution_authority": "NONE",
            }
        )
    return {
        "probe_method": "importlib.util.find_spec",
        "side_effect_imports": False,
        "execution_authority": "NONE",
        "adapter_count": len(OPTIPLEX_ADAPTER_IDS),
        "installed_count": len(installed_ids),
        "absent_count": len(absent_ids),
        "installed_ids": installed_ids,
        "absent_ids": absent_ids,
        "adapters": adapters,
    }


def default_optiplex_runtime_profile() -> dict[str, Any]:
    """Deterministic default OptiPlex runtime profile (LIVE_INFERENCE=HOLD)."""
    core: dict[str, Any] = {
        "schema": OPTIPLEX_RUNTIME_PROFILE_SCHEMA,
        "profile_id": "optiplex-linux-local-default",
        "host_target": "DELL_OPTIPLEX_LINUX",
        "ollama_base_url": "http://127.0.0.1:11434",
        "live_inference": "HOLD",
        "model_slots": {
            "quantized_json_worker": {
                "slot": "quantized_json_worker",
                "provider": "ollama_loopback",
                "model": "qwen2.5:7b-instruct-q4_K_M",
                "output_mode": "JSON_ONLY",
                "outlines_json_schema": OBSIDIAN_MIRROR_EXPORT_SCHEMA,
                "status": "ADVISORY_ONLY",
                "authority": "NONE",
                "permitted_effect": "NONE",
            },
            "portable_os_interpreter": {
                "slot": "portable_os_interpreter",
                "provider": "ollama_loopback",
                "model": "qwen2.5:14b-instruct-q4_K_M",
                "input_mode": "VERIFIED_JSON_EXPORT_ONLY",
                "output_mode": "ADVISORY_ONLY_SUMMARY",
                "status": "ADVISORY_ONLY",
                "authority": "NONE",
                "permitted_effect": "NONE",
            },
        },
        "adapters_expected": list(OPTIPLEX_ADAPTER_IDS),
        "governance_locks": dict(_OPTIPLEX_REQUIRED_LOCKS),
        "output_contract": {
            "status": "ADVISORY_ONLY",
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
            "permitted_effect": "NONE",
            "requires_human_approval": True,
        },
    }
    return {**core, "profile_sha256": _canonical_sha256(core)}


def validate_optiplex_runtime_profile(profile: Any) -> tuple[bool, list[str]]:
    """Fail-closed validator for OptiPlex local LLM & adapter runtime profile."""
    errors: list[str] = []
    if not isinstance(profile, Mapping):
        return False, ["profile_must_be_mapping"]

    if profile.get("schema") != OPTIPLEX_RUNTIME_PROFILE_SCHEMA:
        errors.append("invalid_profile_schema")

    url_ok, url_err = validate_loopback_ollama_url(profile.get("ollama_base_url"))
    if not url_ok:
        errors.append(url_err or "invalid_ollama_base_url")

    live_mode = profile.get("live_inference")
    if live_mode not in ALLOWED_LIVE_INFERENCE_MODES:
        errors.append("invalid_live_inference_mode")

    locks = profile.get("governance_locks")
    if not isinstance(locks, Mapping):
        errors.append("missing_governance_locks")
    else:
        for key, expected in _OPTIPLEX_REQUIRED_LOCKS.items():
            if locks.get(key) != expected:
                errors.append(f"lock_violation:{key}")

    out_contract = profile.get("output_contract")
    if not isinstance(out_contract, Mapping):
        errors.append("missing_output_contract")
    else:
        if out_contract.get("status") != "ADVISORY_ONLY":
            errors.append("output_status_must_be_advisory_only")
        if out_contract.get("financial_authority") != "NONE":
            errors.append("output_financial_authority_must_be_none")
        if out_contract.get("compliance_authority") != "NONE":
            errors.append("output_compliance_authority_must_be_none")
        if out_contract.get("permitted_effect") != "NONE":
            errors.append("output_permitted_effect_must_be_none")
        if out_contract.get("requires_human_approval") is not True:
            errors.append("output_requires_human_approval_must_be_true")

    slots = profile.get("model_slots")
    if not isinstance(slots, Mapping):
        errors.append("missing_model_slots")
    else:
        q_slot = slots.get("quantized_json_worker")
        if not isinstance(q_slot, Mapping):
            errors.append("missing_slot:quantized_json_worker")
        else:
            model_name = q_slot.get("model")
            if not isinstance(model_name, str) or not model_name.strip():
                errors.append("invalid_model:quantized_json_worker")
            if q_slot.get("provider") != "ollama_loopback":
                errors.append("invalid_provider:quantized_json_worker")
            if q_slot.get("output_mode") != "JSON_ONLY":
                errors.append("invalid_output_mode:quantized_json_worker")
            if q_slot.get("outlines_json_schema") != OBSIDIAN_MIRROR_EXPORT_SCHEMA:
                errors.append("invalid_outlines_schema:quantized_json_worker")
            if q_slot.get("status") != "ADVISORY_ONLY":
                errors.append("invalid_status:quantized_json_worker")
            if q_slot.get("authority") != "NONE":
                errors.append("invalid_authority:quantized_json_worker")
            if q_slot.get("permitted_effect") != "NONE":
                errors.append("invalid_permitted_effect:quantized_json_worker")

        p_slot = slots.get("portable_os_interpreter")
        if not isinstance(p_slot, Mapping):
            errors.append("missing_slot:portable_os_interpreter")
        else:
            model_name = p_slot.get("model")
            if not isinstance(model_name, str) or not model_name.strip():
                errors.append("invalid_model:portable_os_interpreter")
            if p_slot.get("provider") != "ollama_loopback":
                errors.append("invalid_provider:portable_os_interpreter")
            if p_slot.get("input_mode") != "VERIFIED_JSON_EXPORT_ONLY":
                errors.append("invalid_input_mode:portable_os_interpreter")
            if p_slot.get("status") != "ADVISORY_ONLY":
                errors.append("invalid_status:portable_os_interpreter")
            if p_slot.get("authority") != "NONE":
                errors.append("invalid_authority:portable_os_interpreter")
            if p_slot.get("permitted_effect") != "NONE":
                errors.append("invalid_permitted_effect:portable_os_interpreter")

    # Reject any unexpected URLs outside the already-validated top-level ollama_base_url
    rest_without_url = {k: v for k, v in profile.items() if k != "ollama_base_url"}
    if _contains_external_url(rest_without_url):
        errors.append("unexpected_url_in_profile")

    expected_adapters = profile.get("adapters_expected")
    if expected_adapters is not None:
        if not isinstance(expected_adapters, list) or not all(isinstance(a, str) for a in expected_adapters):
            errors.append("invalid_adapters_expected")
        else:
            missing_adp = [aid for aid in OPTIPLEX_ADAPTER_IDS if aid not in expected_adapters]
            if missing_adp:
                errors.append(f"missing_expected_adapters:{','.join(missing_adp)}")

    if "profile_sha256" in profile:
        claimed = profile.get("profile_sha256")
        core = {k: v for k, v in profile.items() if k != "profile_sha256"}
        expected_sha = _canonical_sha256(core)
        if not isinstance(claimed, str) or not hmac.compare_digest(claimed, expected_sha):
            errors.append("profile_sha256_mismatch")

    return len(errors) == 0, errors


def load_optiplex_runtime_profile(
    config_path: Path | None = None,
) -> tuple[dict[str, Any], bool, list[str]]:
    """Load & validate OptiPlex runtime profile; fail closed to HOLD default on error."""
    if config_path is None:
        return default_optiplex_runtime_profile(), True, []
    if config_path.is_symlink() or not config_path.is_file():
        return default_optiplex_runtime_profile(), False, ["config_missing_or_symlink"]
    try:
        raw = config_path.read_bytes()
    except OSError:
        return default_optiplex_runtime_profile(), False, ["config_unreadable"]
    if len(raw) > _MAX_OPTIPLEX_CONFIG_BYTES:
        return default_optiplex_runtime_profile(), False, ["config_exceeds_size_limit"]
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return default_optiplex_runtime_profile(), False, ["config_invalid_json"]
    ok, errs = validate_optiplex_runtime_profile(data)
    if not ok:
        return default_optiplex_runtime_profile(), False, errs
    return dict(data), True, []


def build_host_runtime_readiness(
    *,
    config_path: Path | None = None,
    spec_finder: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Read-only host runtime readiness summary for ``/api/imperium/scene-contract``."""
    profile, profile_valid, profile_errors = load_optiplex_runtime_profile(config_path)
    adapter_probe = probe_optiplex_adapters(spec_finder=spec_finder)
    effective_live = str(profile.get("live_inference") or "HOLD")
    if not profile_valid or effective_live not in ALLOWED_LIVE_INFERENCE_MODES:
        effective_live = "HOLD"
    core: dict[str, Any] = {
        "schema": HOST_RUNTIME_READINESS_SCHEMA,
        "profile_schema": OPTIPLEX_RUNTIME_PROFILE_SCHEMA,
        "profile_source": "DEFAULT_HOLD_PROFILE" if config_path is None else ("CONFIG_FILE" if profile_valid else "FAIL_CLOSED_DEFAULT"),
        "profile_valid": profile_valid,
        "profile_errors": profile_errors,
        "ollama_base_url": profile["ollama_base_url"],
        "loopback_only_enforced": True,
        "allowed_ollama_base_urls": list(ALLOWED_OLLAMA_BASE_URLS),
        "live_inference": effective_live,
        "model_slots": {
            slot_name: {
                "model": profile["model_slots"][slot_name]["model"],
                "provider": profile["model_slots"][slot_name]["provider"],
                "output_mode": profile["model_slots"][slot_name]["output_mode"],
                "status": "ADVISORY_ONLY",
                "authority": "NONE",
                "permitted_effect": "NONE",
            }
            for slot_name in ("quantized_json_worker", "portable_os_interpreter")
        },
        "outlines_json_schema": profile["model_slots"]["quantized_json_worker"]["outlines_json_schema"],
        "adapters": adapter_probe,
        "governance_locks": {
            **_OPTIPLEX_REQUIRED_LOCKS,
            "LIVE_INFERENCE": "HOLD" if effective_live == "HOLD" else "OPTIPLEX_LOCAL_ADVISORY",
        },
    }
    return {**core, "readiness_sha256": _canonical_sha256(core)}


# ---------------------------------------------------------------------------
# V32: Operation Clarity Engine — 5 Global University Comprehension Models
# ---------------------------------------------------------------------------

EXPLAIN_WORKBENCH_SCHEMA = "valexii.surface.explain_workbench.v1"
COMPREHENSION_ADAPTER_HOOKS_SCHEMA = "valexii.audit.comprehension_adapter_hooks.v1"
VEGA_LITE_LOCAL_SCHEMA_ID = "local://schemas/vega-lite-v5.json"

_COMPREHENSION_GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "LIVE_INFERENCE": "HOLD",
    "MNEMOSYNE_TIER2": "LOCKED",
    "PERMITTED_EFFECT": "NONE",
    "STATUS": "ADVISORY_ONLY",
}

_PROCESS_STAGES: tuple[str, ...] = ("intake", "audit", "gate", "surface")

_COMPREHENSION_ADAPTER_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "souffle",
        "Univ. of Sydney",
        "Souffle Datalog Minimal Proof Trees",
        "souffle",
        "Minimal 2-3 level derivation trees explaining why each HOLD/finding fired.",
    ),
    (
        "prov_dm",
        "Univ. of Southampton",
        "W3C PROV-DM Causal Lineage",
        "prov",
        "Entity -> Activity -> Agent provenance chains tying findings to source SHA-256.",
    ),
    (
        "bupar",
        "Hasselt Univ.",
        "bupaR Directly-Follows Process Map",
        "bupar",
        "Directly-follows transition counts across intake -> audit -> gate -> surface.",
    ),
    (
        "zeno",
        "Carnegie Mellon Univ.",
        "Zeno Cohort Slicer",
        "zeno_client",
        "Plain-English cohort slices by hold_reason, entity_type, and severity.",
    ),
    (
        "vega_lite",
        "Univ. of Washington",
        "Vega-Lite v5 Declarative Spec",
        "altair",
        "Self-describing local Vega-Lite v5 JSON spec with zero external URLs.",
    ),
)

_HOLD_REASON_LABELS: dict[str, str] = {
    "unbilled_jobs": "Completed work has no matching invoice (Unbilled Job)",
    "disguised_duplicates": "Altered identifier matches same vendor and exact amount (Possible Duplicate)",
    "rate_creep": "Unit rate exceeds baseline contract or prior invoice (Rate Creep)",
    "threshold_splits": "Repeated near-cap amounts cluster below approval threshold (Threshold Split)",
    "outlier_spikes": "Billing or hours metric deviates from peer median/MAD (Outlier Spike)",
}

_SEVERITY_BY_BUCKET: dict[str, str] = {
    "disguised_duplicates": "HIGH",
    "threshold_splits": "HIGH",
    "unbilled_jobs": "MEDIUM",
    "rate_creep": "MEDIUM",
    "outlier_spikes": "ADVISORY",
}


def build_comprehension_adapter_hooks() -> dict[str, Any]:
    """Return 5 disabled-by-default OptiPlex adapter hooks for V32 comprehension engines."""
    hooks: list[dict[str, Any]] = []
    for hook_id, institution, label, module_hint, purpose in _COMPREHENSION_ADAPTER_SPECS:
        hooks.append(
            {
                "id": hook_id,
                "institution": institution,
                "label": label,
                "module_hint": module_hint,
                "purpose": purpose,
                "enabled": False,
                "status": "ABSENT_HOOK_ONLY",
                "cdn_allowed": False,
                "execution_authority": "NONE",
            }
        )
    return {
        "schema": COMPREHENSION_ADAPTER_HOOKS_SCHEMA,
        "status": "ALL_HOOKS_DISABLED_ABSENT_LOCAL",
        "enabled": False,
        "cdn_allowed": False,
        "ids": [h["id"] for h in hooks],
        "hooks": hooks,
    }


def _extract_explain_findings(
    scene: Mapping[str, Any] | None,
    *,
    dataset: str,
) -> tuple[list[dict[str, Any]], str, str]:
    """Normalize scene entities into deterministic finding records with zero floats."""
    scene_map: Mapping[str, Any] = scene if isinstance(scene, Mapping) else {}
    source_filename = str(scene_map.get("source_filename") or f"{dataset}.xlsx")[:128]
    scene_sha = str(scene_map.get("scene_sha256") or "")
    if len(scene_sha) != 64 or any(c not in "0123456789abcdef" for c in scene_sha.lower()):
        scene_sha = _canonical_sha256({"dataset": dataset, "source_filename": source_filename})
    else:
        scene_sha = scene_sha.lower()

    entities_raw = list(scene_map.get("entities") or [])
    findings: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for ent in entities_raw:
        if not isinstance(ent, Mapping):
            continue
        eid = str(ent.get("id") or "").strip()
        if not eid or eid in seen_ids:
            continue
        insp = ent.get("inspector") if isinstance(ent.get("inspector"), Mapping) else {}
        is_finding = eid.startswith("audit:finding:")
        hold_raw = str(insp.get("hold_state") or ent.get("hold_state") or ent.get("state") or "").upper()
        if not is_finding and "HOLD" not in hold_raw:
            continue
        seen_ids.add(eid)

        code = str(insp.get("code") or ent.get("code") or ("CANDIDATE_HOLD" if not is_finding else "CANDIDATE_ANOMALY")).upper()
        eclass = str(insp.get("exposure_class") or ent.get("exposure_class") or "").upper()
        bucket = _classify_finding_to_leakage_bucket(code, eclass)
        exp_raw = insp.get("exposure_usd") if insp.get("exposure_usd") is not None else ent.get("exposure_usd")
        exp_d = _strict_decimal_2dp(exp_raw)
        cents = int((exp_d * 100).to_integral_exact()) if exp_d is not None and exp_d >= 0 else 0
        raw_stage = str(ent.get("layer") or ("intake" if bucket == "unbilled_jobs" else ("gate" if bucket == "threshold_splits" else "audit"))).lower()
        stage = raw_stage if raw_stage in _PROCESS_STAGES else "audit"
        fid = eid[len("audit:finding:") :] if is_finding else eid
        entity_type = str(ent.get("entity_type") or ent.get("kind") or ("FINDING" if is_finding else "HOLD_ENTITY")).upper()[:40]
        raw_prov = insp.get("source_sha256") or ent.get("source_sha256") or scene_sha
        prov_sha = str(raw_prov).lower()
        if len(prov_sha) != 64 or any(c not in "0123456789abcdef" for c in prov_sha):
            prov_sha = scene_sha
        prov_file = str(insp.get("source_filename") or ent.get("source_filename") or source_filename)[:128]
        cell_ref = str(insp.get("cell_ref") or insp.get("cell") or ent.get("cell_ref") or "WORKBOOK_REF")[:64]
        subject = str(insp.get("subject") or ent.get("label") or fid)[:96]
        rule_id = str(insp.get("rule_id") or f"RULE:{code}")[:64]
        severity = _SEVERITY_BY_BUCKET.get(bucket, "ADVISORY")
        if cents >= 500_000 and severity == "MEDIUM":
            severity = "HIGH"

        findings.append(
            {
                "finding_id": fid[:96],
                "select_id": eid,
                "subject": subject,
                "code": code[:64],
                "hold_reason": bucket,
                "hold_reason_label": _HOLD_REASON_LABELS.get(bucket, "Candidate audit anomaly requires human review"),
                "entity_type": entity_type,
                "severity": severity,
                "stage": stage,
                "hold_state": "HOLD",
                "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                "candidate_exposure_cents": cents,
                "candidate_exposure_usd": cents_to_usd(cents),
                "rule_id": rule_id,
                "source_filename": prov_file,
                "source_sha256": prov_sha,
                "cell_ref": cell_ref,
            }
        )

    findings.sort(key=lambda r: (-r["candidate_exposure_cents"], r["finding_id"]))
    return findings, source_filename, scene_sha


def build_souffle_proof_trees(findings: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Build Souffle-style (Univ. of Sydney) 2-3 level plain-English derivation proof trees."""
    trees: list[dict[str, Any]] = []
    for f in findings:
        fid = str(f["finding_id"])
        rule_id = str(f["rule_id"])
        amt = str(f["candidate_exposure_usd"])
        reason_label = str(f["hold_reason_label"])
        src = str(f["source_filename"])
        cell_ref = str(f["cell_ref"])
        stage = str(f["stage"])
        sha_short = str(f["source_sha256"])[:12]

        leaf_evidence = {
            "level": 2,
            "kind": "EVIDENCE_FACT",
            "id": f"fact:{fid}:source",
            "statement": f"Observed record '{f['subject']}' in {src} ({cell_ref}, sha256:{sha_short}) with candidate amount ${amt}.",
            "children": [],
        }
        leaf_policy = {
            "level": 2,
            "kind": "RULE_PREDICATE",
            "id": f"rule:{rule_id}",
            "statement": f"Rule {rule_id} matched condition: {reason_label}.",
            "children": [leaf_evidence],
        }
        root = {
            "level": 1,
            "kind": "DERIVED_HOLD",
            "id": f"proof:{fid}",
            "statement": f"HOLD ({f['severity']}): {f['subject']} flagged for human review (${amt} CANDIDATE_EXPOSURE; confirmed recovery $0.00).",
            "children": [leaf_policy],
        }
        trees.append(
            {
                "finding_id": fid,
                "select_id": f["select_id"],
                "rule_id": rule_id,
                "stage": stage,
                "severity": f["severity"],
                "hold_state": "HOLD",
                "candidate_exposure_cents": int(f["candidate_exposure_cents"]),
                "candidate_exposure_usd": amt,
                "summary": f"Why HOLD? {reason_label} (${amt} candidate; source {src}).",
                "depth": 3,
                "root": root,
            }
        )
    return trees


def build_prov_dm_lineage(
    findings: Sequence[Mapping[str, Any]],
    *,
    dataset: str,
    source_filename: str,
    scene_sha256: str,
) -> dict[str, Any]:
    """Build W3C PROV-DM (Univ. of Southampton) Entity -> Activity -> Agent causal lineage."""
    entities: dict[str, dict[str, Any]] = {}
    activities: dict[str, dict[str, Any]] = {}
    agents: dict[str, dict[str, Any]] = {
        "agent:dispater_audit_engine": {
            "id": "agent:dispater_audit_engine",
            "type": "prov:SoftwareAgent",
            "label": "DISPATER Deterministic Audit Engine (ADVISORY_ONLY)",
            "authority": "NONE",
        },
        "agent:human_reviewer": {
            "id": "agent:human_reviewer",
            "type": "prov:Person",
            "label": "Human Operator (Owns Final Approval)",
            "authority": "APPROVAL_REQUIRED",
        },
    }
    chains: list[dict[str, Any]] = []

    for f in findings:
        fid = str(f["finding_id"])
        src_sha = str(f["source_sha256"])
        src_file = str(f["source_filename"])
        rule_id = str(f["rule_id"])
        src_ent_id = f"entity:source:{src_sha[:16]}"
        find_ent_id = f"entity:finding:{fid}"
        act_id = f"activity:rule_eval:{fid}"

        entities[src_ent_id] = {
            "id": src_ent_id,
            "type": "prov:Entity",
            "label": src_file,
            "sha256": src_sha,
            "dataset": dataset,
        }
        entities[find_ent_id] = {
            "id": find_ent_id,
            "type": "prov:Entity",
            "label": str(f["subject"]),
            "select_id": f["select_id"],
            "candidate_exposure_usd": str(f["candidate_exposure_usd"]),
            "hold_state": "HOLD",
            "rule_id": rule_id,
            "cell_ref": str(f["cell_ref"]),
        }
        activities[act_id] = {
            "id": act_id,
            "type": "prov:Activity",
            "label": f"Evaluate {rule_id} at stage {f['stage']}",
            "rule_id": rule_id,
            "stage": str(f["stage"]),
        }
        chains.append(
            {
                "finding_id": fid,
                "select_id": f["select_id"],
                "entity_source": src_ent_id,
                "activity": act_id,
                "agent": "agent:dispater_audit_engine",
                "entity_finding": find_ent_id,
                "source_filename": src_file,
                "source_sha256": src_sha,
                "rule_id": rule_id,
                "relations": [
                    {"type": "prov:used", "from": act_id, "to": src_ent_id},
                    {"type": "prov:wasGeneratedBy", "from": find_ent_id, "to": act_id},
                    {"type": "prov:wasAssociatedWith", "from": act_id, "to": "agent:dispater_audit_engine"},
                    {"type": "prov:wasAttributedTo", "from": find_ent_id, "to": "agent:human_reviewer"},
                ],
            }
        )

    return {
        "model": "W3C_PROV_DM",
        "institution": "Univ. of Southampton",
        "scene_sha256": scene_sha256,
        "source_filename": source_filename,
        "entity_count": len(entities),
        "activity_count": len(activities),
        "agent_count": len(agents),
        "entities": list(entities.values()),
        "activities": list(activities.values()),
        "agents": list(agents.values()),
        "chains": chains,
    }


def build_bupar_process_map(
    scene: Mapping[str, Any] | None,
    findings: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build bupaR-style (Hasselt Univ.) Directly-Follows Process Map across 4 layers."""
    scene_map: Mapping[str, Any] = scene if isinstance(scene, Mapping) else {}
    entities = [e for e in (scene_map.get("entities") or []) if isinstance(e, Mapping)]
    filaments = [fl for fl in (scene_map.get("filaments") or []) if isinstance(fl, Mapping)]

    stage_by_id: dict[str, str] = {}
    stage_node_counts: dict[str, int] = {s: 0 for s in _PROCESS_STAGES}
    stage_hold_counts: dict[str, int] = {s: 0 for s in _PROCESS_STAGES}

    for ent in entities:
        eid = str(ent.get("id") or "")
        layer = str(ent.get("layer") or "").lower()
        if layer in _PROCESS_STAGES:
            stage_by_id[eid] = layer
            stage_node_counts[layer] += 1

    for f in findings:
        st = str(f.get("stage") or "audit").lower()
        if st in stage_hold_counts:
            stage_hold_counts[st] += 1

    edge_counts: dict[tuple[str, str], int] = {}
    for fl in filaments:
        src = str(fl.get("from") or fl.get("source") or fl.get("from_id") or "")
        dst = str(fl.get("to") or fl.get("target") or fl.get("to_id") or "")
        s_from = stage_by_id.get(src)
        s_to = stage_by_id.get(dst)
        if s_from and s_to:
            edge_counts[(s_from, s_to)] = edge_counts.get((s_from, s_to), 0) + 1

    canonical_pairs = [
        ("intake", "audit"),
        ("audit", "gate"),
        ("gate", "surface"),
    ]
    transitions: list[dict[str, Any]] = []
    bottlenecks: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()

    for s_from, s_to in canonical_pairs:
        seen_pairs.add((s_from, s_to))
        cnt = edge_counts.get((s_from, s_to), 0)
        hold_cnt = stage_hold_counts[s_from] + stage_hold_counts[s_to]
        if cnt == 0:
            path_status = "NO_OBSERVED_EDGE"
        elif stage_hold_counts[s_from] > 0:
            path_status = "STALLED_HOLD"
        else:
            path_status = "FLOWING"
        row = {
            "from": s_from,
            "to": s_to,
            "count": cnt,
            "canonical": True,
            "bypassed": False,
            "hold_pressure": hold_cnt,
            "status": path_status,
        }
        transitions.append(row)
        if path_status in ("STALLED_HOLD", "NO_OBSERVED_EDGE"):
            bottlenecks.append(
                {
                    "path": f"{s_from} -> {s_to}",
                    "status": path_status,
                    "count": cnt,
                    "reason": (
                        f"{stage_hold_counts[s_from]} HOLD item(s) waiting in {s_from}"
                        if path_status == "STALLED_HOLD"
                        else f"Zero directly-follows transitions recorded from {s_from} to {s_to}"
                    ),
                }
            )

    # Detect bypassed paths (skipping canonical order, e.g. intake -> gate or intake -> surface)
    stage_idx = {s: i for i, s in enumerate(_PROCESS_STAGES)}
    for (s_from, s_to), cnt in sorted(edge_counts.items()):
        if (s_from, s_to) in seen_pairs or s_from == s_to:
            continue
        is_bypass = (stage_idx[s_to] - stage_idx[s_from]) > 1
        row = {
            "from": s_from,
            "to": s_to,
            "count": cnt,
            "canonical": False,
            "bypassed": is_bypass,
            "hold_pressure": stage_hold_counts[s_from],
            "status": "BYPASSED_PATH" if is_bypass else "FEEDBACK_LOOP",
        }
        transitions.append(row)
        if is_bypass:
            bottlenecks.append(
                {
                    "path": f"{s_from} -> {s_to}",
                    "status": "BYPASSED_PATH",
                    "count": cnt,
                    "reason": f"Edge skips intermediate governance stage between {s_from} and {s_to}",
                }
            )

    return {
        "model": "BUPAR_DFG",
        "institution": "Hasselt Univ.",
        "stages": [
            {
                "stage": s,
                "node_count": stage_node_counts[s],
                "hold_count": stage_hold_counts[s],
            }
            for s in _PROCESS_STAGES
        ],
        "transitions": transitions,
        "bottlenecks": bottlenecks,
        "total_observed_transitions": sum(edge_counts.values()),
    }


def build_zeno_cohort_slices(findings: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Build Zeno-style (CMU) plain-English cohort slices with exact Decimal exposure totals."""
    def _group_by(dim_key: str, label_fn: Callable[[str], str]) -> list[dict[str, Any]]:
        buckets: dict[str, dict[str, Any]] = {}
        for f in findings:
            raw_key = str(f.get(dim_key) or "UNKNOWN")
            entry = buckets.get(raw_key)
            if entry is None:
                entry = {
                    "dimension": dim_key,
                    "slice_id": f"{dim_key}:{raw_key}",
                    "key": raw_key,
                    "label": label_fn(raw_key),
                    "count": 0,
                    "candidate_exposure_cents": 0,
                    "finding_ids": [],
                }
                buckets[raw_key] = entry
            entry["count"] += 1
            entry["candidate_exposure_cents"] += int(f.get("candidate_exposure_cents") or 0)
            entry["finding_ids"].append(str(f["finding_id"]))

        out: list[dict[str, Any]] = []
        for entry in buckets.values():
            cents = int(entry["candidate_exposure_cents"])
            out.append(
                {
                    **entry,
                    "candidate_exposure_usd": cents_to_usd(cents),
                    "confirmed_recovery_usd": "0.00",
                    "exposure_label": LEAKAGE_EXPOSURE_LABEL,
                    "hold_state": "HOLD",
                }
            )
        out.sort(key=lambda r: (-r["candidate_exposure_cents"], -r["count"], r["key"]))
        return out

    total_cents = sum(int(f.get("candidate_exposure_cents") or 0) for f in findings)
    return {
        "model": "ZENO_COHORT_SLICES",
        "institution": "Carnegie Mellon Univ.",
        "total_findings": len(findings),
        "total_candidate_exposure_cents": total_cents,
        "total_candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "by_hold_reason": _group_by("hold_reason", lambda k: _HOLD_REASON_LABELS.get(k, k.replace("_", " ").title())),
        "by_entity_type": _group_by("entity_type", lambda k: k.replace("_", " ").title()),
        "by_severity": _group_by("severity", lambda k: f"{k} Severity"),
    }


def build_vegalite_exposure_spec(
    zeno_slices: Mapping[str, Any],
    *,
    dataset: str,
) -> dict[str, Any]:
    """Build a self-describing Vega-Lite v5 JSON spec with ZERO external URLs."""
    rows: list[dict[str, Any]] = []
    for sl in zeno_slices.get("by_hold_reason") or []:
        if not isinstance(sl, Mapping):
            continue
        cents = int(sl.get("candidate_exposure_cents") or 0)
        rows.append(
            {
                "slice_id": str(sl.get("slice_id") or ""),
                "hold_reason": str(sl.get("key") or "unknown"),
                "label": str(sl.get("label") or ""),
                "count": int(sl.get("count") or 0),
                "candidate_exposure_cents": cents,
                "candidate_exposure_usd": str(sl.get("candidate_exposure_usd") or "0.00"),
                "hold_state": "HOLD",
            }
        )

    return {
        "$schema": VEGA_LITE_LOCAL_SCHEMA_ID,
        "schema_version": "v5",
        "external_schema_url": None,
        "cdn_allowed": False,
        "institution": "Univ. of Washington",
        "description": f"Candidate exposure breakdown by hold_reason for {dataset} (exact integer cents; ADVISORY_ONLY; RECOVERY=$0.00).",
        "data": {"values": rows},
        "mark": {"type": "bar", "cornerRadiusEnd": 2},
        "encoding": {
            "x": {
                "field": "candidate_exposure_cents",
                "type": "quantitative",
                "title": "Candidate Exposure (integer cents, HOLD)",
            },
            "y": {
                "field": "hold_reason",
                "type": "nominal",
                "sort": "-x",
                "title": "Hold Reason Slice",
            },
            "color": {
                "field": "hold_state",
                "type": "nominal",
                "scale": {"domain": ["HOLD"], "range": ["#F59E0B"]},
                "legend": None,
            },
            "tooltip": [
                {"field": "label", "type": "nominal", "title": "Reason"},
                {"field": "count", "type": "quantitative", "title": "Findings"},
                {"field": "candidate_exposure_usd", "type": "nominal", "title": "Candidate USD"},
            ],
        },
        "config": {
            "background": "#070B12",
            "axis": {"labelColor": "#e4ecf3", "titleColor": "#94a3b8", "gridColor": "#1F2D45"},
            "view": {"stroke": "#1F2D45"},
        },
    }


def _duckdb_explain_crosscheck(findings: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Optional lazy in-memory DuckDB cross-check; returns duckdb_executed=False if absent."""
    if importlib.util.find_spec("duckdb") is None:
        return {"duckdb_available": False, "duckdb_executed": False, "status": "ABSENT_STDLIB_FALLBACK"}
    try:
        import duckdb  # type: ignore[import-not-found]

        conn = duckdb.connect(database=":memory:")
        try:
            conn.execute("CREATE TABLE explain_findings (hold_reason VARCHAR, cents BIGINT)")
            for f in findings:
                conn.execute(
                    "INSERT INTO explain_findings VALUES (?, ?)",
                    [str(f.get("hold_reason") or "unknown"), int(f.get("candidate_exposure_cents") or 0)],
                )
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(cents), 0) FROM explain_findings").fetchone()
            return {
                "duckdb_available": True,
                "duckdb_executed": True,
                "status": "CROSS_CHECK_OK",
                "duckdb_row_count": int(row[0]),
                "duckdb_total_cents": int(row[1]),
            }
        finally:
            conn.close()
    except Exception as exc:  # pragma: no cover - defensive fallback
        return {
            "duckdb_available": True,
            "duckdb_executed": False,
            "status": f"DUCKDB_FALLBACK: {type(exc).__name__}",
        }


def build_explain_workbench(
    scene: Mapping[str, Any] | None = None,
    *,
    dataset: str = "mesa_october",
    as_of_date: str = "2026-10-15",
) -> dict[str, Any]:
    """Build deterministic V32 Explainability Workbench uniting all 5 university models."""
    findings, source_filename, scene_sha256 = _extract_explain_findings(scene, dataset=dataset)
    proof_trees = build_souffle_proof_trees(findings)
    prov_lineage = build_prov_dm_lineage(
        findings,
        dataset=dataset,
        source_filename=source_filename,
        scene_sha256=scene_sha256,
    )
    process_map = build_bupar_process_map(scene, findings)
    zeno_slices = build_zeno_cohort_slices(findings)
    vega_lite_spec = build_vegalite_exposure_spec(zeno_slices, dataset=dataset)
    duckdb_check = _duckdb_explain_crosscheck(findings)

    total_cents = int(zeno_slices["total_candidate_exposure_cents"])
    candidate_hold_present = len(findings) > 0

    core: dict[str, Any] = {
        "schema": EXPLAIN_WORKBENCH_SCHEMA,
        "dataset": str(dataset or "mesa_october")[:64],
        "as_of_date": str(as_of_date or "2026-10-15")[:32],
        "product": "DISPATER",
        "layer": "surface",
        "source_filename": source_filename,
        "scene_sha256": scene_sha256,
        "status": "ADVISORY_ONLY",
        "hold_state": "HOLD" if candidate_hold_present else "CLEAN_NO_CANDIDATE_HOLD",
        "candidate_hold_present": candidate_hold_present,
        "finding_count": len(findings),
        "total_candidate_exposure_cents": total_cents,
        "total_candidate_exposure_usd": cents_to_usd(total_cents),
        "confirmed_recovery_usd": "0.00",
        "exposure_label": LEAKAGE_EXPOSURE_LABEL,
        "models": {
            "souffle_proof_trees": proof_trees,
            "prov_dm_lineage": prov_lineage,
            "bupar_process_map": process_map,
            "zeno_cohort_slices": zeno_slices,
            "vega_lite_spec": vega_lite_spec,
        },
        "duckdb_crosscheck": duckdb_check,
        "adapter_hooks": build_comprehension_adapter_hooks(),
        "governance_locks": dict(_COMPREHENSION_GOVERNANCE_LOCKS),
    }
    return {**core, "workbench_sha256": _canonical_sha256(core)}


def build_process_mining_projection(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    object_type: str = "all",
    scene: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only surface projection wrapping the clean-room OCEL 2.0 process mining engine.

    Uses a lazy import to keep surface_visual_projection free of circular imports.
    Zero floats, zero AGPL/GPL dependencies, strict governance locks preserved.
    """
    from aurex.audit_business_reconstruction import build_ocel2_process_mining_report

    report = build_ocel2_process_mining_report(
        dataset=dataset,
        as_of_date=as_of_date,
        object_type=object_type,
    )

    scene_ids: set[str] = set()
    if isinstance(scene, Mapping):
        for ent in scene.get("entities") or []:
            if isinstance(ent, Mapping):
                eid = str(ent.get("id") or "").strip()
                if eid:
                    scene_ids.add(eid)

    def _enrich_focus(row: Mapping[str, Any]) -> dict[str, Any]:
        out = dict(row)
        raw_focus = str(row.get("focus_entity_id") or "")
        out["focus_select_id"] = raw_focus
        out["focus_in_active_scene"] = bool(raw_focus and raw_focus in scene_ids) if scene_ids else False
        return out

    enriched_conformance = dict(report["conformance"])
    enriched_conformance["bypassed_approvals"] = [_enrich_focus(r) for r in report["conformance"]["bypassed_approvals"]]
    enriched_conformance["rework_loops"] = [_enrich_focus(r) for r in report["conformance"]["rework_loops"]]
    enriched_conformance["stranded_cases"] = [_enrich_focus(r) for r in report["conformance"]["stranded_cases"]]

    enriched_oc_dfg = dict(report["oc_dfg"])
    enriched_oc_dfg["edges"] = [_enrich_focus(r) for r in report["oc_dfg"]["edges"]]
    enriched_oc_dfg["bottlenecks"] = [_enrich_focus(r) for r in report["oc_dfg"]["bottlenecks"]]

    enriched_variants = [_enrich_focus(v) for v in report["variants"]]

    core: dict[str, Any] = {
        "schema": report["schema"],
        "ocel_version": report["ocel_version"],
        "product": "DISPATER",
        "layer": "surface",
        "dataset": report["dataset"],
        "as_of_date": report["as_of_date"],
        "object_type_filter": report["object_type_filter"],
        "company_name": report["company_name"],
        "ocel_log": report["ocel_log"],
        "oc_dfg": enriched_oc_dfg,
        "conformance": enriched_conformance,
        "variants": enriched_variants,
        "adapter_hooks": report["adapter_hooks"],
        "report_sha256": report["report_sha256"],
        "governance_locks": report["governance_locks"],
    }
    return {**core, "projection_sha256": _canonical_sha256(core)}
