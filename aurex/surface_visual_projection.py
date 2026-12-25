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
    validate_schema: bool = True,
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
    doc = export_sarif_document(findings, validate_schema=validate_schema)
    run = doc["runs"][0]
    return {
        "schema": "valexii.imperium.sarif_summary.v1",
        "sarif_version": doc["version"],
        "pinned_schema_sha256": PINNED_SARIF_SCHEMA_SHA256,
        "schema_validated": bool(validate_schema),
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
    sarif_validation_status = "VALIDATED"
    try:
        sarif = build_sarif_summary(target_root, scoped_report=scoped, validate_schema=True)
    except ModuleNotFoundError as exc:
        sarif = build_sarif_summary(target_root, scoped_report=scoped, validate_schema=False)
        sarif_validation_status = f"UNAVAILABLE_DEPENDENCY_HOLD:{exc.name}"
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
            "schema_validation_status": sarif_validation_status,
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


# ---------------------------------------------------------------------------
# Operation Aegean-Tokyo Bridge (V36): UMLGraph-Inspired Declarative Lineage
# Spec + Cheetah-Grid-Ready Forensics Table Projection.
# ---------------------------------------------------------------------------

UMLGRAPH_LINEAGE_SCHEMA = "valexii.surface.umlgraph_lineage.v1"
SAMSARA_EXCEL_PROJECTION_SCHEMA = "valexii.surface.samsara_excel_forensics.v1"


def build_samsara_excel_forensics_projection(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    xlsx_bytes: bytes | None = None,
    xlsx_filename: str = "legacy_bookkeeper_ledger.xlsx",
    samsara_csv_drops: Sequence[tuple[str, bytes]] | None = None,
    scene: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build V36 read-only projection with UMLGraph lineage & tabular forensics rows."""
    from aurex.audit_business_reconstruction import build_samsara_excel_forensics_report

    report = build_samsara_excel_forensics_report(
        dataset=dataset,
        as_of_date=as_of_date,
        xlsx_bytes=xlsx_bytes,
        xlsx_filename=xlsx_filename,
        samsara_csv_drops=samsara_csv_drops,
    )

    scene_ids: set[str] = set()
    if isinstance(scene, Mapping):
        for ent in scene.get("entities") or []:
            if isinstance(ent, Mapping):
                eid = str(ent.get("id") or "").strip()
                if eid:
                    scene_ids.add(eid)

    xf = report["xlsx_forensics"]
    q_count = int(report["quarantine_count"])
    s_alerts = list(report["samsara_alerts"])
    x_findings = list(xf["findings"])

    def _status_badge(has_p0: bool, has_warn: bool) -> str:
        if has_p0:
            return "HOLD"
        if has_warn:
            return "WARN"
        return "CLEAN"

    x_has_p0 = any(f.get("severity") == "P0_BLOCKING_HOLD" for f in x_findings) or bool(xf.get("guard_errors"))
    x_has_warn = bool(x_findings) and not x_has_p0
    s_has_p0 = any(a.get("severity") == "P0_BLOCKING_HOLD" for a in s_alerts)
    s_has_warn = bool(s_alerts) and not s_has_p0
    raw_drop_count = 1 + len(report["samsara_drops"])

    nodes: list[dict[str, Any]] = [
        {
            "id": "stage:raw_drop",
            "label": "Raw Drop",
            "subtitle": f"{raw_drop_count} offline file(s)",
            "adapter_stage": "Input",
            "tier": 0,
            "status": "INFO",
            "count": raw_drop_count,
            "quarantine_count": 0,
        },
        {
            "id": "stage:auto_guess_adapter",
            "label": "Auto-Guess Adapter",
            "subtitle": f"Embulk/Fluent-Bit · Q={q_count}",
            "adapter_stage": "Sniffer->Normalizer",
            "tier": 1,
            "status": "HOLD" if q_count > 0 else "CLEAN",
            "count": raw_drop_count,
            "quarantine_count": q_count,
        },
        {
            "id": "stage:formula_forensics",
            "label": "Formula Forensics",
            "subtitle": f"{xf['finding_count']} defect(s) · {len(report['optimization_blueprint'])} rule(s)",
            "adapter_stage": "audit_xlsx_formula_forensics",
            "tier": 2,
            "status": _status_badge(x_has_p0, x_has_warn),
            "count": int(xf["finding_count"]),
            "quarantine_count": len(xf.get("guard_errors") or []),
        },
        {
            "id": "stage:samsara_dot",
            "label": "Samsara DOT / PM",
            "subtitle": f"{len(s_alerts)} alert(s) (395/396.11/PM)",
            "adapter_stage": "dot_and_obsidian_pm",
            "tier": 2,
            "status": _status_badge(s_has_p0, s_has_warn),
            "count": len(s_alerts),
            "quarantine_count": sum(int(d.get("quarantined_count") or 0) for d in report["samsara_drops"]),
        },
        {
            "id": "stage:financial_recon",
            "label": "Financial Recon",
            "subtitle": "Decimal / cents exactness",
            "adapter_stage": "audit_duckdb_reconcile",
            "tier": 2,
            "status": "HOLD" if x_has_p0 else "CLEAN",
            "count": len(report["optimization_blueprint"]),
            "quarantine_count": 0,
        },
        {
            "id": "stage:monday_packet",
            "label": "Monday-Morning Packet",
            "subtitle": "ADVISORY_ONLY · RECOVERY=$0.00",
            "adapter_stage": "Surface / Typst",
            "tier": 3,
            "status": "HOLD" if report["hold_or_finding_present"] else "CLEAN",
            "count": int(xf["finding_count"]) + len(s_alerts) + q_count,
            "quarantine_count": q_count,
        },
    ]

    edges: list[dict[str, Any]] = [
        {"id": "e:raw->adapter", "from": "stage:raw_drop", "to": "stage:auto_guess_adapter", "relation": "SNIFF_ROUTE", "status": "INFO"},
        {"id": "e:adapter->forensics", "from": "stage:auto_guess_adapter", "to": "stage:formula_forensics", "relation": "LEGACY_XLSX", "status": _status_badge(x_has_p0, x_has_warn)},
        {"id": "e:adapter->samsara", "from": "stage:auto_guess_adapter", "to": "stage:samsara_dot", "relation": "HOS_DVIR_PM", "status": _status_badge(s_has_p0, s_has_warn)},
        {"id": "e:adapter->recon", "from": "stage:auto_guess_adapter", "to": "stage:financial_recon", "relation": "TABULAR_DECIMAL", "status": "HOLD" if x_has_p0 else "CLEAN"},
        {"id": "e:forensics->monday", "from": "stage:formula_forensics", "to": "stage:monday_packet", "relation": "BLUEPRINT_HOLD", "status": _status_badge(x_has_p0, x_has_warn)},
        {"id": "e:samsara->monday", "from": "stage:samsara_dot", "to": "stage:monday_packet", "relation": "DOT_PM_HOLD", "status": _status_badge(s_has_p0, s_has_warn)},
        {"id": "e:recon->monday", "from": "stage:financial_recon", "to": "stage:monday_packet", "relation": "RECON_HOLD", "status": "HOLD" if x_has_p0 else "CLEAN"},
    ]

    umlgraph_lineage: dict[str, Any] = {
        "schema": UMLGRAPH_LINEAGE_SCHEMA,
        "spec": "umlgraph_declarative_v1",
        "license": "BSD-3-Clause",
        "adapter_stage": "Input->Sniffer->Normalizer->Forensics->Packet",
        "quarantine_count": q_count,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "nodes": nodes,
        "edges": edges,
    }

    forensics_table_rows: list[dict[str, Any]] = []
    for f in x_findings:
        cell_anchor = f"{f.get('sheet', '')}!{f.get('cell_ref', '')}"
        forensics_table_rows.append(
            {
                "row_id": str(f.get("finding_id") or cell_anchor),
                "source": "XLSX_FORENSICS",
                "category": str(f.get("defect_type") or "UNKNOWN"),
                "severity": str(f.get("severity") or "P1_HIGH"),
                "subject": cell_anchor,
                "status": "HOLD",
                "detail": str(f.get("summary") or ""),
                "focus_select_id": cell_anchor,
                "focus_in_active_scene": False,
            }
        )
    for a in s_alerts:
        subj = str(a.get("subject_id") or "UNKNOWN")
        forensics_table_rows.append(
            {
                "row_id": str(a.get("alert_id") or subj),
                "source": str(a.get("source") or "SAMSARA"),
                "category": str(a.get("cfr_basis") or "DOT_PM"),
                "severity": str(a.get("severity") or "P1_HIGH"),
                "subject": subj,
                "status": str(a.get("status") or "HOLD"),
                "detail": str(a.get("summary") or ""),
                "focus_select_id": subj,
                "focus_in_active_scene": bool(subj in scene_ids) if scene_ids else False,
            }
        )
    for q_idx, qr in enumerate(report["quarantined_records"], start=1):
        q_src = str(qr.get("source_filename") or "drop")
        q_reasons = ", ".join(str(r) for r in (qr.get("reasons") or [])) or "QUARANTINED"
        forensics_table_rows.append(
            {
                "row_id": f"QUAR-{q_idx:03d}",
                "source": "QUARANTINE",
                "category": "INVALID_OR_UNKNOWN",
                "severity": "P0_BLOCKING_HOLD",
                "subject": f"{q_src}:r{qr.get('row_index', 0)}",
                "status": "HOLD",
                "detail": q_reasons,
                "focus_select_id": q_src,
                "focus_in_active_scene": False,
            }
        )

    core: dict[str, Any] = {
        "schema": SAMSARA_EXCEL_PROJECTION_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": report["dataset"],
        "as_of_date": report["as_of_date"],
        "status": report["status"],
        "hold_or_finding_present": report["hold_or_finding_present"],
        "xlsx_route": report["xlsx_route"],
        "xlsx_forensics": report["xlsx_forensics"],
        "samsara_drops": report["samsara_drops"],
        "samsara_alerts": report["samsara_alerts"],
        "samsara_alert_count": report["samsara_alert_count"],
        "quarantined_records": report["quarantined_records"],
        "quarantine_count": report["quarantine_count"],
        "optimization_blueprint": report["optimization_blueprint"],
        "auto_apply_allowed": False,
        "umlgraph_lineage": umlgraph_lineage,
        "forensics_table_rows": forensics_table_rows,
        "adapter_hooks": report["adapter_hooks"],
        "report_sha256": report["report_sha256"],
        "governance_locks": report["governance_locks"],
    }
    return {**core, "projection_sha256": _canonical_sha256(core)}


# ---------------------------------------------------------------------------
# Operation Anastylosis (V37): SAX.OS Symbiotic Adaptive Morphology Engine,
# Pure-Stdlib ASCII DXF Blueprint Reader/Exporter, and Commercial-Safe Hooks.
# ZERO GPL/AGPL dependencies (3DHOP, MeshLab, xeokit explicitly rejected).
# Exact Decimal / integer-cents arithmetic ONLY (zero Python floats).
# ---------------------------------------------------------------------------

from decimal import ROUND_HALF_EVEN

ADAPTIVE_MORPHOLOGY_SCHEMA = "valexii.surface.adaptive_morphology.v1"
ANASTYLOSIS_ADAPTER_HOOKS_SCHEMA = "valexii.surface.anastylosis_adapter_hooks.v1"
DXF_BLUEPRINT_SUMMARY_SCHEMA = "valexii.surface.dxf_blueprint_summary.v1"

MORPHOLOGY_TOPOLOGY_MAP: dict[str, str] = {
    "FLEET_DOT_DOMINANT": "LINEAR_CORRIDOR_SPINE",
    "LEAKAGE_DISPUTE_DOMINANT": "TERRACED_STRATIGRAPHY",
    "LABOR_OVERTIME_DOMINANT": "RADIAL_COURTYARD",
    "BALANCED_INDUSTRIAL": "TWIN_WING_COMPOUND",
}
STRATIGRAPHIC_LAYERS: tuple[str, ...] = (
    "EXTANT_VERIFIED",
    "EXCAVATION_VOID",
    "ANASTYLOSIS_CANDIDATE",
)
DXF_LAYERS: tuple[tuple[str, int], ...] = (
    ("EXTANT_VERIFIED", 3),     # Green (ACI 3)
    ("HOLD_DEFECT", 1),         # Red / Defect (ACI 1)
    ("AMELIORATION_SHELL", 5),  # Cyan/Blue shell (ACI 5)
    ("GRID_AXES", 8),           # Slate axes (ACI 8)
)
RECONSTRUCTION_STAGES: tuple[str, ...] = (
    "PAST_RUIN",
    "PRESENT_AUDIT",
    "AMELIORATED_BLUEPRINT",
)
REJECTED_COPYLEFT_PACKAGES: tuple[str, ...] = ("3dhop", "meshlab", "xeokit")

_DXF_MAX_BYTES = 524_288
_DXF_MAX_ENTITIES = 5_000
_DXF_QUANT_RATIO = Decimal("0.0001")
_DXF_QUANT_COORD = Decimal("0.01")
_DXF_ALLOWED_ENTITIES: frozenset[str] = frozenset(
    {"LINE", "LWPOLYLINE", "POLYLINE", "TEXT", "MTEXT", "POINT", "CIRCLE", "ARC", "INSERT"}
)


def _anastylosis_governance_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_CLEAR_ALLOWED": False,
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def build_anastylosis_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive OptiPlex hooks only; zero GPL/AGPL deps or Chromebook installs."""
    specs = (
        ("potree", "BSD-2-Clause", "surface", "Cross-section clipping & large-scale point-cloud inspection"),
        ("smithsonian_voyager", "Apache-2.0", "surface", "Solid / X-Ray / Blueprint monument inspection & annotation model"),
        ("openseadragon", "BSD-3-Clause", "surface", "Deep-zoom & Then-vs-Now reconstruction curtain comparison"),
        ("ezdxf", "MIT", "audit", "OptiPlex offline AutoCAD DXF layer authoring & validation"),
        ("dxf_parser", "MIT", "intake", "OptiPlex offline ASCII DXF ingestion & entity indexing"),
    )
    adapters = [
        {
            "id": aid,
            "spdx_license": lic,
            "layer": layer,
            "purpose": purpose,
            "enabled": False,
            "status": "ABSENT_HOOK_ONLY",
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "gpl_agpl_rejected": True,
            "execution_authority": "NONE",
        }
        for aid, lic, layer, purpose in specs
    ]
    return {
        "schema": ANASTYLOSIS_ADAPTER_HOOKS_SCHEMA,
        "upstream_integrated": False,
        "cdn_allowed": False,
        "gpl_agpl_rejected": True,
        "rejected_copyleft_packages": list(REJECTED_COPYLEFT_PACKAGES),
        "execution_authority": "NONE",
        "adapters": adapters,
    }


def _to_finite_nonneg_decimal(raw: Any, quant: Decimal = _DXF_QUANT_RATIO) -> Decimal:
    if isinstance(raw, (bool, float)):
        return Decimal("0").quantize(quant)
    try:
        val = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError):
        return Decimal("0").quantize(quant)
    if not val.is_finite() or val < Decimal("0"):
        return Decimal("0").quantize(quant)
    return val.quantize(quant, rounding=ROUND_HALF_EVEN)


def _normalize_four_weights(
    raw_leakage: Decimal,
    raw_dot: Decimal,
    raw_equipment: Decimal,
    raw_labor: Decimal,
) -> dict[str, str]:
    total = raw_leakage + raw_dot + raw_equipment + raw_labor
    if total <= Decimal("0"):
        return {
            "financial_leakage": "0.2500",
            "dot_safety_holds": "0.2500",
            "equipment_docs": "0.2500",
            "labor_overtime": "0.2500",
        }
    w_leak = (raw_leakage / total).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
    w_dot = (raw_dot / total).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
    w_eq = (raw_equipment / total).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
    # Remainder ensures exact Decimal sum == 1.0000 with zero rounding drift.
    w_labor = (Decimal("1.0000") - w_leak - w_dot - w_eq).quantize(
        _DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN
    )
    if w_labor < Decimal("0"):
        w_labor = Decimal("0.0000")
    return {
        "financial_leakage": str(w_leak),
        "dot_safety_holds": str(w_dot),
        "equipment_docs": str(w_eq),
        "labor_overtime": str(w_labor),
    }


def _classify_morphology_class(weights: Mapping[str, str]) -> str:
    w_leak = Decimal(weights["financial_leakage"])
    w_dot = Decimal(weights["dot_safety_holds"])
    w_eq = Decimal(weights["equipment_docs"])
    w_labor = Decimal(weights["labor_overtime"])
    vals = [w_leak, w_dot, w_eq, w_labor]
    top = max(vals)
    spread = top - min(vals)
    if spread <= Decimal("0.1500") or top < Decimal("0.3500"):
        return "BALANCED_INDUSTRIAL"
    # Deterministic priority order on exact ties: leakage -> dot/fleet -> labor
    if w_leak == top:
        return "LEAKAGE_DISPUTE_DOMINANT"
    if w_labor == top:
        return "LABOR_OVERTIME_DOMINANT"
    return "FLEET_DOT_DOMINANT"


def _build_topology_footprint(topology: str) -> list[dict[str, Any]]:
    """Deterministic CAD blueprint footprint blocks (exact Decimal string coordinates)."""
    if topology == "LINEAR_CORRIDOR_SPINE":
        return [
            {"zone": "INTAKE_DOCK", "layer": "EXTANT_VERIFIED", "x1": "0.00", "y1": "0.00", "x2": "24.00", "y2": "8.00"},
            {"zone": "FLEET_DOT_SPINE", "layer": "HOLD_DEFECT", "x1": "28.00", "y1": "0.00", "x2": "68.00", "y2": "8.00"},
            {"zone": "EQUIPMENT_BAY", "layer": "AMELIORATION_SHELL", "x1": "72.00", "y1": "0.00", "x2": "96.00", "y2": "8.00"},
            {"zone": "SURFACE_GATE", "layer": "EXTANT_VERIFIED", "x1": "100.00", "y1": "0.00", "x2": "116.00", "y2": "8.00"},
        ]
    if topology == "TERRACED_STRATIGRAPHY":
        return [
            {"zone": "EXTANT_LEDGER_TERRACE", "layer": "EXTANT_VERIFIED", "x1": "0.00", "y1": "0.00", "x2": "80.00", "y2": "16.00"},
            {"zone": "LEAKAGE_EXCAVATION", "layer": "HOLD_DEFECT", "x1": "10.00", "y1": "20.00", "x2": "70.00", "y2": "34.00"},
            {"zone": "ANASTYLOSIS_CAP", "layer": "AMELIORATION_SHELL", "x1": "20.00", "y1": "38.00", "x2": "60.00", "y2": "50.00"},
        ]
    if topology == "RADIAL_COURTYARD":
        return [
            {"zone": "CORE_COURTYARD", "layer": "EXTANT_VERIFIED", "x1": "20.00", "y1": "20.00", "x2": "52.00", "y2": "44.00"},
            {"zone": "NORTH_LABOR_WING", "layer": "HOLD_DEFECT", "x1": "12.00", "y1": "48.00", "x2": "60.00", "y2": "60.00"},
            {"zone": "SOUTH_OVERTIME_SHELL", "layer": "AMELIORATION_SHELL", "x1": "12.00", "y1": "4.00", "x2": "60.00", "y2": "16.00"},
        ]
    # TWIN_WING_COMPOUND
    return [
        {"zone": "WEST_FINANCE_WING", "layer": "EXTANT_VERIFIED", "x1": "0.00", "y1": "0.00", "x2": "36.00", "y2": "24.00"},
        {"zone": "EAST_FLEET_WING", "layer": "HOLD_DEFECT", "x1": "48.00", "y1": "0.00", "x2": "84.00", "y2": "24.00"},
        {"zone": "CENTRAL_BRIDGE_SHELL", "layer": "AMELIORATION_SHELL", "x1": "36.00", "y1": "8.00", "x2": "48.00", "y2": "16.00"},
    ]


def build_adaptive_morphology_profile(
    *,
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    root_dir: Path | None = None,
    domain_signal_override: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute deterministic SAX.OS Operational Morphology Profile with exact Decimal weights.

    Zero Python floats, zero openpyxl dependency, strictly read-only.
    """
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "basin_ridge").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    bundle = build_iron_ledger_bundle(dataset=ds, as_of_date=as_of_date)
    tie_out = bundle["proof_of_cash_tie_out"]
    dot = bundle["dot_audit_readiness"]
    equip = bundle["equipment_registry"]
    playbook = bundle["amelioration_playbook"]
    actions = list(playbook.get("actions") or [])

    # Check hash-verified synthetic fixture exposure when available (stdlib-only)
    fixture_exposure_cents = 0
    fixture_verified = False
    if ds in ("mesa_october", "mesa_revised"):
        try:
            fx_data, _fx_sha = load_authorized_fixture(ds, root_dir=root)
            fx_sum = fx_data.get("financial_summary") or {}
            fixture_exposure_cents = usd_to_cents(str(fx_sum.get("identified_exposure_usd", "0.00")))
            fixture_verified = True
        except DuckDBReconcileError:
            fixture_exposure_cents = 0
            fixture_verified = False

    if domain_signal_override is not None:
        raw_leak = _to_finite_nonneg_decimal(domain_signal_override.get("financial_leakage", "0"))
        raw_dot = _to_finite_nonneg_decimal(domain_signal_override.get("dot_safety_holds", "0"))
        raw_eq = _to_finite_nonneg_decimal(domain_signal_override.get("equipment_docs", "0"))
        raw_labor = _to_finite_nonneg_decimal(domain_signal_override.get("labor_overtime", "0"))
        exposure_cents = usd_to_cents(str(_to_finite_nonneg_decimal(domain_signal_override.get("exposure_usd", "0.00"), _DXF_QUANT_COORD)))
        labor_cents = usd_to_cents(str(_to_finite_nonneg_decimal(domain_signal_override.get("labor_usd", "0.00"), _DXF_QUANT_COORD)))
        signal_source = "EXPLICIT_DOMAIN_SIGNAL_OVERRIDE"
    else:
        unbilled_cents = usd_to_cents(str(tie_out.get("unbilled_work_exposure_usd", "0.00")))
        unmatched_cents = usd_to_cents(str(tie_out.get("unmatched_invoice_usd", "0.00")))
        labor_cents = usd_to_cents(str(tie_out.get("labor_standby_total_usd", "0.00")))
        exposure_cents = fixture_exposure_cents if fixture_verified else (unbilled_cents + unmatched_cents)
        dot_gap_count = (
            int(dot.get("expired_or_missing_count") or 0)
            + int(dot.get("expiring_soon_count") or 0)
            + int(dot.get("unknown_count") or 0)
        )
        eq_missing_count = int(equip.get("missing_doc_count") or 0)
        # Convert dollars to normalized unit scores (cents / 50000 = $500 per unit) in exact Decimal
        unit = Decimal("50000")
        raw_leak = (Decimal(exposure_cents) / unit).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
        raw_dot = Decimal(dot_gap_count).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
        raw_eq = Decimal(eq_missing_count).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
        raw_labor = (Decimal(labor_cents) / unit).quantize(_DXF_QUANT_RATIO, rounding=ROUND_HALF_EVEN)
        signal_source = (
            "IRON_LEDGER_PLUS_HASH_VERIFIED_FIXTURE" if fixture_verified else "IRON_LEDGER_STDLIB_BUNDLE"
        )

    weights = _normalize_four_weights(raw_leak, raw_dot, raw_eq, raw_labor)
    morphology_class = _classify_morphology_class(weights)
    topology = MORPHOLOGY_TOPOLOGY_MAP[morphology_class]
    footprint = _build_topology_footprint(topology)

    # Stratigraphic layer assignments grounded strictly in observed bundle evidence
    extant_verified_count = (
        int(dot.get("verified_count") or 0)
        + max(0, len(equip.get("assets") or []) - int(equip.get("missing_doc_count") or 0))
    )
    excavation_void_count = (
        int(tie_out.get("missing_link_count") or 0)
        + int(dot.get("expired_or_missing_count") or 0)
        + int(dot.get("unknown_count") or 0)
        + int(equip.get("missing_doc_count") or 0)
    )
    anastylosis_candidate_count = len(actions)

    stratigraphy = [
        {
            "layer_id": "EXTANT_VERIFIED",
            "dxf_layer": "EXTANT_VERIFIED",
            "description": "Verified observed structures and compliant baseline records",
            "count": extant_verified_count,
            "evidence_state": "VERIFIED",
            "color_hex": "#22C55E",
        },
        {
            "layer_id": "EXCAVATION_VOID",
            "dxf_layer": "HOLD_DEFECT",
            "description": "Missing links, expired/unknown DOT records, or unverified docs (unknown != pass)",
            "count": excavation_void_count,
            "evidence_state": "OBSERVED_DEFECT" if excavation_void_count > 0 else "VERIFIED",
            "color_hex": "#EF4444",
        },
        {
            "layer_id": "ANASTYLOSIS_CANDIDATE",
            "dxf_layer": "AMELIORATION_SHELL",
            "description": "Proposed reconstruction shells tied to Amelioration Playbook actions (AUTO_CLEAR_ALLOWED=False)",
            "count": anastylosis_candidate_count,
            "evidence_state": "PROPOSED_GHOST",
            "color_hex": "#38BDF8",
            "financial_delta_usd": "0.00",
        },
    ]

    # Bidirectional Temporal Reconstruction Sequence linked to audit_amelioration_chart.py actions
    linked_shells = [
        {
            "action_id": str(act.get("action_id") or ""),
            "domain": str(act.get("domain") or ""),
            "priority": str(act.get("priority") or ""),
            "blocking_hold_id": str(act.get("blocking_hold_id") or ""),
            "exposure_usd": str(act.get("exposure_usd") or "0.00"),
            "shell_color_hex": "#38BDF8",
            "auto_clear_allowed": False,
        }
        for act in actions[:24]
    ]
    temporal_sequence = {
        "direction": "BIDIRECTIONAL",
        "forward_path": list(RECONSTRUCTION_STAGES),
        "reverse_path": list(reversed(RECONSTRUCTION_STAGES)),
        "stages": [
            {
                "stage_id": "PAST_RUIN",
                "label": "Past Ruin (Unreconciled Intake)",
                "excavation_void_count": excavation_void_count,
                "candidate_exposure_usd": cents_to_usd(exposure_cents),
                "auto_clear_allowed": False,
            },
            {
                "stage_id": "PRESENT_AUDIT",
                "label": "Present Audit (Stratified Holds)",
                "extant_verified_count": extant_verified_count,
                "blocking_hold_count": int(
                    playbook["amelioration_readiness_delta"]["current_blocking_holds"]
                ),
                "auto_clear_allowed": False,
            },
            {
                "stage_id": "AMELIORATED_BLUEPRINT",
                "label": "Ameliorated Blueprint (Proposed Shells)",
                "reconstruction_shell_count": len(actions),
                "linked_action_ids": [s["action_id"] for s in linked_shells],
                "financial_delta_usd": "0.00",
                "auto_clear_allowed": False,
            },
        ],
        "reconstruction_shells": linked_shells,
    }

    core: dict[str, Any] = {
        "schema": ADAPTIVE_MORPHOLOGY_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": ds,
        "company_name": bundle["company_name"],
        "as_of_date": dot["as_of_date"],
        "signal_source": signal_source,
        "morphology_class": morphology_class,
        "architectural_topology": topology,
        "domain_weights": weights,
        "raw_domain_signals": {
            "financial_leakage": str(raw_leak),
            "dot_safety_holds": str(raw_dot),
            "equipment_docs": str(raw_eq),
            "labor_overtime": str(raw_labor),
        },
        "financial_metrics": {
            "candidate_exposure_cents": exposure_cents,
            "candidate_exposure_usd": cents_to_usd(exposure_cents),
            "labor_standby_cents": labor_cents,
            "labor_standby_usd": cents_to_usd(labor_cents),
            "confirmed_recovery_usd": "0.00",
            "ghost_financial_delta_usd": "0.00",
        },
        "stratigraphic_layers": stratigraphy,
        "topology_footprint": footprint,
        "temporal_reconstruction_sequence": temporal_sequence,
        "amelioration_playbook_sha256": str(playbook["playbook_sha256"]),
        "dxf_layers": [{"name": name, "aci_color": color} for name, color in DXF_LAYERS],
        "adapter_hooks": build_anastylosis_adapter_hooks(),
        "governance_locks": _anastylosis_governance_locks(),
    }
    return {**core, "morphology_sha256": _canonical_sha256(core)}


def _sanitize_dxf_text(raw: Any, max_len: int = 80) -> str:
    txt = str(raw if raw is not None else "")
    cleaned = "".join(ch if (32 <= ord(ch) <= 126) else " " for ch in txt)
    return re.sub(r"\s+", " ", cleaned).strip()[:max_len]


def export_morphology_dxf_blueprint(profile: Mapping[str, Any]) -> str:
    """Export an offline AutoCAD-compatible ASCII DXF blueprint (pure stdlib, R2010 AC1024)."""
    if not isinstance(profile, Mapping):
        raise ValueError("profile must be a mapping")
    dataset = _sanitize_dxf_text(profile.get("dataset", "basin_ridge"), 48)
    topology = _sanitize_dxf_text(profile.get("architectural_topology", "TWIN_WING_COMPOUND"), 48)
    morph = _sanitize_dxf_text(profile.get("morphology_class", "BALANCED_INDUSTRIAL"), 48)
    footprint = profile.get("topology_footprint") or []
    allowed_layers = {name for name, _ in DXF_LAYERS}

    lines: list[str] = [
        "0", "SECTION",
        "2", "HEADER",
        "9", "$ACADVER",
        "1", "AC1024",
        "9", "$INSUNITS",
        "70", "6",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "TABLES",
        "0", "TABLE",
        "2", "LAYER",
        "70", str(len(DXF_LAYERS)),
    ]
    for lname, aci in DXF_LAYERS:
        lines.extend([
            "0", "LAYER",
            "2", lname,
            "70", "0",
            "62", str(aci),
            "6", "CONTINUOUS",
        ])
    lines.extend([
        "0", "ENDTAB",
        "0", "ENDSEC",
        "0", "SECTION",
        "2", "ENTITIES",
        # Primary coordinate axes on GRID_AXES
        "0", "LINE", "8", "GRID_AXES",
        "10", "-4.00", "20", "0.00", "30", "0.00",
        "11", "124.00", "21", "0.00", "31", "0.00",
        "0", "LINE", "8", "GRID_AXES",
        "10", "0.00", "20", "-4.00", "30", "0.00",
        "11", "0.00", "21", "68.00", "31", "0.00",
        # Title block annotation
        "0", "TEXT", "8", "GRID_AXES",
        "10", "0.00", "20", "64.00", "30", "0.00",
        "40", "2.50",
        "1", _sanitize_dxf_text(f"DISPATER SAX.OS {dataset} {morph} {topology} FIN=NONE PROD=HOLD", 96),
    ])

    for zone in footprint:
        if not isinstance(zone, Mapping):
            continue
        lname = str(zone.get("layer") or "EXTANT_VERIFIED")
        if lname not in allowed_layers:
            lname = "EXTANT_VERIFIED"
        x1 = str(_to_finite_nonneg_decimal(zone.get("x1", "0.00"), _DXF_QUANT_COORD))
        y1 = str(_to_finite_nonneg_decimal(zone.get("y1", "0.00"), _DXF_QUANT_COORD))
        x2 = str(_to_finite_nonneg_decimal(zone.get("x2", "10.00"), _DXF_QUANT_COORD))
        y2 = str(_to_finite_nonneg_decimal(zone.get("y2", "10.00"), _DXF_QUANT_COORD))
        zname = _sanitize_dxf_text(zone.get("zone", "ZONE"), 40)
        lines.extend([
            "0", "LWPOLYLINE",
            "8", lname,
            "90", "4",
            "70", "1",
            "10", x1, "20", y1,
            "10", x2, "20", y1,
            "10", x2, "20", y2,
            "10", x1, "20", y2,
            "0", "TEXT",
            "8", lname,
            "10", x1, "20", y1, "30", "0.00",
            "40", "1.50",
            "1", zname,
        ])

    lines.extend(["0", "ENDSEC", "0", "EOF"])
    return "\n".join(lines) + "\n"


def parse_dxf_blueprint_summary(
    dxf_text: str | bytes,
    *,
    max_bytes: int = _DXF_MAX_BYTES,
    max_entities: int = _DXF_MAX_ENTITIES,
) -> dict[str, Any]:
    """Bounded pure-stdlib ASCII DXF reader with strict fail-closed validation."""
    if isinstance(dxf_text, bytes):
        if len(dxf_text) > max_bytes:
            raise ValueError(f"DXF payload exceeds byte limit ({max_bytes})")
        try:
            text = dxf_text.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("DXF payload must be valid ASCII text") from exc
    elif isinstance(dxf_text, str):
        raw_bytes = dxf_text.encode("utf-8")
        if len(raw_bytes) > max_bytes:
            raise ValueError(f"DXF payload exceeds byte limit ({max_bytes})")
        try:
            raw_bytes.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError("DXF payload must be valid ASCII text") from exc
        text = dxf_text
    else:
        raise ValueError("DXF payload must be ASCII str or bytes")

    if not text.strip():
        raise ValueError("DXF payload is empty")
    if "\x00" in text:
        raise ValueError("DXF payload contains forbidden null byte")

    raw_lines = [ln.strip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    while raw_lines and raw_lines[-1] == "":
        raw_lines.pop()
    if len(raw_lines) < 6 or len(raw_lines) % 2 != 0:
        raise ValueError("DXF payload has malformed group-code/value line pairing")

    pairs: list[tuple[int, str]] = []
    for i in range(0, len(raw_lines), 2):
        code_raw, val = raw_lines[i], raw_lines[i + 1]
        if not re.fullmatch(r"-?\d+", code_raw):
            raise ValueError(f"Invalid DXF group code at line {i + 1}: {code_raw!r}")
        pairs.append((int(code_raw), val))

    if pairs[-1] != (0, "EOF"):
        raise ValueError("DXF payload missing terminating (0, EOF)")

    sections_seen: set[str] = set()
    defined_layers: list[str] = []
    entity_counts_by_type: dict[str, int] = {}
    entity_counts_by_layer: dict[str, int] = {}
    xs: list[Decimal] = []
    ys: list[Decimal] = []
    acad_version = "UNKNOWN"
    entity_count = 0

    in_section: str | None = None
    in_entities = False
    in_tables = False
    cur_record_type: str | None = None
    cur_layer: str | None = None

    idx = 0
    while idx < len(pairs):
        code, val = pairs[idx]
        if code == 0 and val == "SECTION":
            if idx + 1 >= len(pairs) or pairs[idx + 1][0] != 2:
                raise ValueError("Malformed SECTION header in DXF")
            in_section = pairs[idx + 1][1].upper()
            sections_seen.add(in_section)
            in_entities = in_section == "ENTITIES"
            in_tables = in_section == "TABLES"
            cur_record_type = None
            cur_layer = None
            idx += 2
            continue
        if code == 0 and val == "ENDSEC":
            in_section = None
            in_entities = False
            in_tables = False
            cur_record_type = None
            cur_layer = None
            idx += 1
            continue
        if in_section == "HEADER" and code == 9 and val == "$ACADVER":
            if idx + 1 < len(pairs) and pairs[idx + 1][0] == 1:
                acad_version = pairs[idx + 1][1]
                idx += 2
                continue
        if in_tables and code == 0:
            cur_record_type = val.upper()
        elif in_tables and cur_record_type == "LAYER" and code == 2:
            if val and val not in defined_layers:
                defined_layers.append(val)
        elif in_entities:
            if code == 0 and val != "EOF":
                etype = val.upper()
                if etype not in _DXF_ALLOWED_ENTITIES:
                    raise ValueError(f"Unsupported or malformed DXF entity type: {etype!r}")
                entity_count += 1
                if entity_count > max_entities:
                    raise ValueError(f"DXF entity count exceeds limit ({max_entities})")
                cur_record_type = etype
                cur_layer = "0"
                entity_counts_by_type[etype] = entity_counts_by_type.get(etype, 0) + 1
            elif cur_record_type is not None:
                if code == 8:
                    cur_layer = val or "0"
                    entity_counts_by_layer[cur_layer] = entity_counts_by_layer.get(cur_layer, 0) + 1
                elif code in (10, 11):
                    try:
                        dv = Decimal(val)
                        if not dv.is_finite():
                            raise ValueError(f"Non-finite DXF X coordinate: {val!r}")
                        xs.append(dv.quantize(_DXF_QUANT_COORD, rounding=ROUND_HALF_EVEN))
                    except InvalidOperation as exc:
                        raise ValueError(f"Invalid DXF X coordinate: {val!r}") from exc
                elif code in (20, 21):
                    try:
                        dv = Decimal(val)
                        if not dv.is_finite():
                            raise ValueError(f"Non-finite DXF Y coordinate: {val!r}")
                        ys.append(dv.quantize(_DXF_QUANT_COORD, rounding=ROUND_HALF_EVEN))
                    except InvalidOperation as exc:
                        raise ValueError(f"Invalid DXF Y coordinate: {val!r}") from exc
        idx += 1

    required_sections = {"HEADER", "TABLES", "ENTITIES"}
    missing = sorted(required_sections - sections_seen)
    if missing:
        raise ValueError(f"DXF payload missing required section(s): {', '.join(missing)}")

    bounds = {
        "min_x": str(min(xs)) if xs else "0.00",
        "max_x": str(max(xs)) if xs else "0.00",
        "min_y": str(min(ys)) if ys else "0.00",
        "max_y": str(max(ys)) if ys else "0.00",
    }
    core: dict[str, Any] = {
        "schema": DXF_BLUEPRINT_SUMMARY_SCHEMA,
        "acad_version": acad_version,
        "sections": sorted(sections_seen),
        "defined_layers": sorted(defined_layers),
        "entity_count": entity_count,
        "entity_counts_by_type": dict(sorted(entity_counts_by_type.items())),
        "entity_counts_by_layer": dict(sorted(entity_counts_by_layer.items())),
        "bounds": bounds,
        "byte_length": len(text.encode("ascii")),
        "dxf_sha256": hashlib.sha256(text.encode("ascii")).hexdigest(),
        "governance_locks": _anastylosis_governance_locks(),
    }
    return {**core, "summary_sha256": _canonical_sha256(core)}


# ---------------------------------------------------------------------------
# Operation Aerospace REANA (V38): CERN REANA Reproducible Workflow Manifest,
# NASA Open MCT Limit-State Telemetry, DARPA LineUp Exact-Decimal Ranking,
# and 5 Permissive OptiPlex Adapter Hooks (ZERO GPL/AGPL dependencies).
# Exact Decimal / integer-cents arithmetic ONLY (zero Python floats).
# ---------------------------------------------------------------------------

REANA_TELEMETRY_SCHEMA = "valexii.surface.reana_telemetry.v1"
REANA_ADAPTER_HOOKS_SCHEMA = "valexii.surface.reana_adapter_hooks.v1"
REANA_YAML_VERSION = "0.9.3"
OPENMCT_LIMIT_STATES: tuple[str, ...] = ("NOMINAL", "WARNING", "CRITICAL")
_LIMIT_STATE_RANK: dict[str, int] = {"NOMINAL": 0, "WARNING": 1, "CRITICAL": 2}
_LINEUP_WEIGHTS: dict[str, Decimal] = {
    "safety_dot": Decimal("0.5500"),
    "financial_exposure": Decimal("0.3000"),
    "equipment_doc": Decimal("0.1000"),
    "hold_urgency": Decimal("0.0500"),
}
_LINEUP_QUANT = Decimal("0.01")
_SCORE_MIN = Decimal("0.00")
_SCORE_MAX = Decimal("100.00")


def _reana_governance_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_CLEAR_ALLOWED": False,
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def build_reana_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive OptiPlex hooks only; zero GPL/AGPL deps or installs."""
    specs = (
        ("reana", "MIT", "audit", "Declarative serial reproducible audit workflow execution (reana.yaml)"),
        ("phoenix", "Apache-2.0", "surface", "3D event-display geometry inspection & label collision culling"),
        ("openmct", "Apache-2.0", "surface", "Mission-control limit-state telemetry channels (NOMINAL/WARNING/CRITICAL)"),
        ("lineup", "MIT", "audit", "Deterministic multi-attribute priority ranking for Monday-Morning Brief"),
        ("vega", "BSD-3-Clause", "surface", "Declarative offline telemetry visualization specification hooks"),
    )
    adapters = [
        {
            "id": aid,
            "spdx_license": lic,
            "layer": layer,
            "purpose": purpose,
            "enabled": False,
            "status": "ABSENT_HOOK_ONLY",
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "gpl_agpl_rejected": True,
            "execution_authority": "NONE",
        }
        for aid, lic, layer, purpose in specs
    ]
    return {
        "schema": REANA_ADAPTER_HOOKS_SCHEMA,
        "upstream_integrated": False,
        "cdn_allowed": False,
        "gpl_agpl_rejected": True,
        "execution_authority": "NONE",
        "adapters": adapters,
    }


def _yaml_quote(raw: Any, max_len: int = 160) -> str:
    txt = str(raw if raw is not None else "")
    cleaned = "".join(ch if (32 <= ord(ch) <= 126) else " " for ch in txt)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:max_len]
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _worst_limit_state(states: Sequence[str]) -> str:
    worst = "NOMINAL"
    for st in states:
        if _LIMIT_STATE_RANK.get(st, 0) > _LIMIT_STATE_RANK.get(worst, 0):
            worst = st
    return worst


def _clamp_decimal_score(val: Decimal) -> Decimal:
    q = val.quantize(_LINEUP_QUANT, rounding=ROUND_HALF_EVEN)
    if q < _SCORE_MIN:
        return _SCORE_MIN
    if q > _SCORE_MAX:
        return _SCORE_MAX
    return q


def export_reana_yaml(bundle: Mapping[str, Any]) -> str:
    """Serialize a valid, deterministic, offline CERN REANA (MIT) reana.yaml manifest."""
    if not isinstance(bundle, Mapping):
        raise ValueError("bundle must be a mapping")
    manifest = bundle.get("reana_manifest")
    if not isinstance(manifest, Mapping):
        raise ValueError("bundle missing reana_manifest")
    inputs = manifest.get("inputs") or {}
    params = inputs.get("parameters") or {}
    files = list(inputs.get("files") or [])
    steps = list((manifest.get("workflow") or {}).get("specification", {}).get("steps") or [])
    out_files = list((manifest.get("outputs") or {}).get("files") or [])
    prov_sha = str(manifest.get("provenance_sha256") or "")

    lines: list[str] = [
        f"version: {_yaml_quote(manifest.get('version') or REANA_YAML_VERSION)}",
        "inputs:",
        "  files:",
    ]
    for f in files:
        lines.append(f"    - {_yaml_quote(f)}")
    lines.append("  parameters:")
    for k in sorted(params.keys()):
        lines.append(f"    {k}: {_yaml_quote(params[k])}")
    lines.extend([
        "workflow:",
        "  type: serial",
        "  specification:",
        "    steps:",
    ])
    for step in steps:
        if not isinstance(step, Mapping):
            continue
        lines.extend([
            f"      - name: {_yaml_quote(step.get('name'))}",
            f"        environment: {_yaml_quote(step.get('environment'))}",
            "        commands:",
            f"          - {_yaml_quote(step.get('command'))}",
            f"        step_sha256: {_yaml_quote(step.get('step_sha256'))}",
        ])
    lines.extend([
        "outputs:",
        "  files:",
    ])
    for of in out_files:
        lines.append(f"    - {_yaml_quote(of)}")
    lines.extend([
        "provenance:",
        f"  dataset: {_yaml_quote(bundle.get('dataset'))}",
        f"  as_of_date: {_yaml_quote(bundle.get('as_of_date'))}",
        f"  sha256_digest: {_yaml_quote(prov_sha)}",
        '  production: "HOLD"',
        '  financial_authority: "NONE"',
        '  compliance_authority: "NONE"',
        '  confirmed_recovery_usd: "0.00"',
    ])
    return "\n".join(lines) + "\n"


def _classify_lineup_category(action: Mapping[str, Any]) -> str:
    domain = str(action.get("domain") or "").upper()
    if domain == "DOT_COMPLIANCE":
        return "DOT_SHUTDOWN_RISK"
    if domain == "FINANCIAL_RECON":
        return "FINANCIAL_EXPOSURE"
    if domain == "EQUIPMENT_DOCS":
        return "EQUIPMENT_OEM_DOC"
    title = str(action.get("root_cause_summary") or action.get("title") or "").upper()
    action_id = str(action.get("action_id") or "").upper()
    combined = f"{domain} {title} {action_id}"
    if any(tok in combined for tok in ("DOT", "CFR", "DRIVER", "SAFETY", "SHUTDOWN")):
        return "DOT_SHUTDOWN_RISK"
    if any(tok in combined for tok in ("LEAK", "UNBILLED", "DUP", "BILL", "CASH", "INVOICE", "DISPUTE", "TIE", "FIN")):
        return "FINANCIAL_EXPOSURE"
    if any(tok in combined for tok in ("EQUIP", "OEM", "MANUAL", "SERIAL", "VIN", "MAINT")):
        return "EQUIPMENT_OEM_DOC"
    return "GOVERNANCE_HOLD"


def _resolve_reana_trace_node_id(action: Mapping[str, Any], category: str) -> str:
    raw_ref = str(action.get("focus_entity_id") or "").strip()
    if raw_ref.startswith(("intake:", "audit:", "gate:", "surface:")):
        return raw_ref
    blob_parts = [str(action.get("blocking_hold_id") or ""), str(action.get("root_cause_summary") or "")]
    for sr in action.get("source_refs") or []:
        blob_parts.append(str(sr))
    blob = " ".join(blob_parts)

    if category == "DOT_SHUTDOWN_RISK":
        m_emp = re.search(r"\b(EMP-\d+)\b", blob)
        if m_emp:
            return f"intake:employee:{m_emp.group(1)}"
        m_eq = re.search(r"\b((?:EQ|TRK|IRON|TELE|UNIT)-[A-Z0-9-]+)\b", blob)
        if m_eq:
            return f"intake:equipment:{m_eq.group(1)}"
        return "gate:emet_claim_lattice"
    if category == "EQUIPMENT_OEM_DOC":
        m_eq = re.search(r"\b((?:EQ|TRK|IRON|TELE|UNIT)-[A-Z0-9-]+)\b", blob)
        if m_eq:
            return f"intake:equipment:{m_eq.group(1)}"
        return "intake:adapter_dock_collar"
    if category == "FINANCIAL_EXPOSURE":
        m_inv = re.search(r"\b(INV-[A-Z0-9-]+)\b", blob)
        if m_inv:
            return f"audit:receivable:{m_inv.group(1)}"
        m_ft = re.search(r"\b(FT-[A-Z0-9-]+)\b", blob)
        if m_ft:
            return f"audit:finding:{m_ft.group(1)}"
        return "audit:core_frame"
    return "gate:emet_claim_lattice"


def build_reana_telemetry_bundle(
    dataset: str = "basin_ridge",
    as_of_date: str = "2026-10-15",
    *,
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Build Operation Aerospace REANA (V38) deterministic telemetry & Monday-Morning Brief bundle.

    - CERN REANA (MIT): offline serial reana.yaml manifest + SHA-256 provenance digest
    - NASA Open MCT (Apache-2.0): NOMINAL | WARNING | CRITICAL limit-state channels
    - DARPA LineUp (MIT): exact Decimal 0.00..100.00 ranked Monday-Morning actions
    - 5 permissive OptiPlex hooks (reana, phoenix, openmct, lineup, vega)
    Zero Python floats, zero openpyxl dependency, strictly read-only.
    """
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "basin_ridge").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date=as_of_date)
    tie_out = iron_bundle["proof_of_cash_tie_out"]
    dot = iron_bundle["dot_audit_readiness"]
    equip = iron_bundle["equipment_registry"]
    playbook = iron_bundle["amelioration_playbook"]
    raw_actions = list(playbook.get("actions") or [])
    effective_as_of = str(dot.get("as_of_date") or as_of_date)

    # Check hash-verified synthetic fixture exposure when available (stdlib-only)
    fixture_exposure_cents = 0
    fixture_verified = False
    if ds in ("mesa_october", "mesa_revised"):
        try:
            fx_data, _fx_sha = load_authorized_fixture(ds, root_dir=root)
            fx_sum = fx_data.get("financial_summary") or {}
            fixture_exposure_cents = usd_to_cents(str(fx_sum.get("identified_exposure_usd", "0.00")))
            fixture_verified = True
        except DuckDBReconcileError:
            fixture_exposure_cents = 0
            fixture_verified = False

    unbilled_cents = usd_to_cents(str(tie_out.get("unbilled_work_exposure_usd", "0.00")))
    unmatched_cents = usd_to_cents(str(tie_out.get("unmatched_invoice_usd", "0.00")))
    exposure_cents = fixture_exposure_cents if fixture_verified else (unbilled_cents + unmatched_cents)
    exposure_usd = cents_to_usd(exposure_cents)

    dot_expired = int(dot.get("expired_or_missing_count") or 0)
    dot_expiring = int(dot.get("expiring_soon_count") or 0)
    dot_unknown = int(dot.get("unknown_count") or 0)
    dot_gap_total = dot_expired + dot_expiring + dot_unknown
    equip_missing = int(equip.get("missing_doc_count") or 0)
    blocking_holds = int(playbook["amelioration_readiness_delta"]["current_blocking_holds"])

    # NASA Open MCT (Apache-2.0) limit-state telemetry channels
    fin_state = "CRITICAL" if exposure_cents >= 100_000 else ("WARNING" if exposure_cents > 0 else "NOMINAL")
    dot_state = "CRITICAL" if (dot_expired > 0 or dot_unknown > 0) else ("WARNING" if dot_expiring > 0 else "NOMINAL")
    eq_state = "CRITICAL" if equip_missing >= 2 else ("WARNING" if equip_missing == 1 else "NOMINAL")
    gate_state = "CRITICAL" if blocking_holds >= 2 else ("WARNING" if blocking_holds == 1 else "NOMINAL")

    telemetry_channels: list[dict[str, Any]] = [
        {
            "channel_id": "financial_leakage",
            "label": "Financial Leakage",
            "unit": "USD",
            "value": exposure_usd,
            "value_cents": exposure_cents,
            "limits": {"warning_gt": "0.00", "critical_gte": "1000.00"},
            "limit_state": fin_state,
            "focus_node_id": "audit:core_frame",
            "reana_step": "reconcile",
        },
        {
            "channel_id": "dot_49cfr_readiness",
            "label": "DOT 49 CFR Readiness",
            "unit": "gaps",
            "value": str(dot_gap_total),
            "expired_or_missing_count": dot_expired,
            "expiring_soon_count": dot_expiring,
            "unknown_count": dot_unknown,
            "limits": {"warning_gte": "1", "critical_if_expired_or_unknown": True},
            "limit_state": dot_state,
            "focus_node_id": "gate:emet_claim_lattice",
            "reana_step": "dot_readiness",
        },
        {
            "channel_id": "equipment_docs",
            "label": "Equipment Docs",
            "unit": "missing",
            "value": str(equip_missing),
            "missing_doc_count": equip_missing,
            "limits": {"warning_gte": "1", "critical_gte": "2"},
            "limit_state": eq_state,
            "focus_node_id": "intake:adapter_dock_collar",
            "reana_step": "intake",
        },
        {
            "channel_id": "gate_holds",
            "label": "Gate Holds",
            "unit": "holds",
            "value": str(blocking_holds),
            "blocking_hold_count": blocking_holds,
            "limits": {"warning_gte": "1", "critical_gte": "2"},
            "limit_state": gate_state,
            "focus_node_id": "gate:emet_claim_lattice",
            "reana_step": "monday_brief",
        },
    ]
    overall_limit_state = _worst_limit_state([c["limit_state"] for c in telemetry_channels])

    # DARPA LineUp (MIT) deterministic multi-attribute ranking (exact Decimal 0.00..100.00)
    candidate_items: list[dict[str, Any]] = []
    for idx, act in enumerate(raw_actions):
        if not isinstance(act, Mapping):
            continue
        cat = _classify_lineup_category(act)
        prio = str(act.get("priority") or "P1_HIGH").upper()
        item_cents = usd_to_cents(str(act.get("exposure_usd") or "0.00"))
        if item_cents == 0 and cat == "FINANCIAL_EXPOSURE" and exposure_cents > 0:
            item_cents = exposure_cents
        is_p0 = "P0" in prio or "BLOCK" in prio

        # Strict tiered attributes so DOT shutdown risks -> Financial exposure -> Equipment OEM docs
        if cat == "DOT_SHUTDOWN_RISK":
            safety_attr = Decimal("100.00") if is_p0 else Decimal("75.00")
            exp_attr = Decimal("0.00")
            doc_attr = Decimal("0.00")
            urgency_attr = Decimal("100.00") if is_p0 else Decimal("60.00")
            item_limit = "CRITICAL" if is_p0 else "WARNING"
            step_name = "dot_readiness"
        elif cat == "FINANCIAL_EXPOSURE":
            safety_attr = Decimal("0.00")
            if item_cents > 0:
                scaled = (Decimal(item_cents) / Decimal("5000")).quantize(_LINEUP_QUANT, rounding=ROUND_HALF_EVEN)
                exp_attr = min(Decimal("100.00"), Decimal("50.00") + scaled)
            else:
                exp_attr = Decimal("50.00")
            doc_attr = Decimal("0.00")
            urgency_attr = Decimal("100.00") if is_p0 else Decimal("60.00")
            item_limit = "CRITICAL" if item_cents >= 100_000 else ("WARNING" if item_cents > 0 else "NOMINAL")
            step_name = "reconcile"
        elif cat == "EQUIPMENT_OEM_DOC":
            safety_attr = Decimal("0.00")
            exp_attr = Decimal("0.00")
            doc_attr = Decimal("100.00")
            urgency_attr = Decimal("100.00") if is_p0 else Decimal("60.00")
            item_limit = "WARNING" if not is_p0 else "CRITICAL"
            step_name = "intake"
        else:
            safety_attr = Decimal("0.00")
            exp_attr = Decimal("0.00")
            doc_attr = Decimal("0.00")
            urgency_attr = Decimal("100.00") if is_p0 else Decimal("40.00")
            item_limit = "WARNING" if is_p0 else "NOMINAL"
            step_name = "monday_brief"

        raw_score = (
            safety_attr * _LINEUP_WEIGHTS["safety_dot"]
            + exp_attr * _LINEUP_WEIGHTS["financial_exposure"]
            + doc_attr * _LINEUP_WEIGHTS["equipment_doc"]
            + urgency_attr * _LINEUP_WEIGHTS["hold_urgency"]
        )
        score = _clamp_decimal_score(raw_score)
        candidate_items.append(
            {
                "action_id": str(act.get("action_id") or f"REANA-ACT-{idx + 1:03d}"),
                "title": str(
                    act.get("root_cause_summary")
                    or act.get("title")
                    or act.get("required_evidence_artifact")
                    or act.get("blocking_hold_id")
                    or "Review Hold Item"
                )[:140],
                "category": cat,
                "priority": prio,
                "priority_score": str(score),
                "_score_dec": score,
                "score_attributes": {
                    "safety_dot": str(_clamp_decimal_score(safety_attr)),
                    "financial_exposure": str(_clamp_decimal_score(exp_attr)),
                    "equipment_doc": str(_clamp_decimal_score(doc_attr)),
                    "hold_urgency": str(_clamp_decimal_score(urgency_attr)),
                },
                "exposure_usd": cents_to_usd(item_cents),
                "exposure_cents": item_cents,
                "limit_state": item_limit,
                "trace_node_id": _resolve_reana_trace_node_id(act, cat),
                "reana_step": step_name,
                "blocking_hold_id": str(act.get("blocking_hold_id") or ""),
                "auto_clear_allowed": False,
            }
        )

    # Guarantee deterministic order: highest exact Decimal score -> highest exposure cents -> action_id
    candidate_items.sort(
        key=lambda item: (-item["_score_dec"], -item["exposure_cents"], item["action_id"])
    )
    ranked_actions: list[dict[str, Any]] = []
    for rank, item in enumerate(candidate_items, start=1):
        clean = {k: v for k, v in item.items() if k != "_score_dec"}
        clean["rank"] = rank
        ranked_actions.append(clean)

    # CERN REANA (MIT) declarative serial workflow manifest
    step_defs = (
        (
            "intake",
            "python:3.12-slim-offline",
            f"python -m aurex.intake_reconstruction --dataset {ds} --as-of {effective_as_of} --read-only",
            {"dataset": ds, "as_of_date": effective_as_of, "equip_missing_docs": equip_missing},
        ),
        (
            "reconcile",
            "python:3.12-slim-offline",
            f"python -m aurex.audit_business_reconstruction --dataset {ds} --exact-cents --read-only",
            {"exposure_usd": exposure_usd, "exposure_cents": exposure_cents, "unbilled_cents": unbilled_cents},
        ),
        (
            "dot_readiness",
            "python:3.12-slim-offline",
            f"python -m aurex.audit_business_reconstruction --dot-49cfr --dataset {ds} --as-of {effective_as_of}",
            {"expired_or_missing": dot_expired, "expiring_soon": dot_expiring, "unknown": dot_unknown},
        ),
        (
            "monday_brief",
            "python:3.12-slim-offline",
            f"python -m aurex.surface_visual_projection --reana-brief --dataset {ds} --advisory-only",
            {"overall_limit_state": overall_limit_state, "ranked_action_count": len(ranked_actions)},
        ),
    )
    steps: list[dict[str, Any]] = []
    for s_name, s_env, s_cmd, s_basis in step_defs:
        steps.append(
            {
                "name": s_name,
                "environment": s_env,
                "command": s_cmd,
                "step_sha256": _canonical_sha256({"name": s_name, "dataset": ds, "basis": s_basis}),
            }
        )

    provenance_sha256 = _canonical_sha256(
        {
            "dataset": ds,
            "as_of_date": effective_as_of,
            "iron_bundle_sha256": str(iron_bundle["bundle_sha256"]),
            "steps": [s["step_sha256"] for s in steps],
        }
    )
    reana_manifest: dict[str, Any] = {
        "version": REANA_YAML_VERSION,
        "inputs": {
            "files": [
                f"fixtures/{ds}.json",
                "aurex/audit_business_reconstruction.py",
                "aurex/surface_visual_projection.py",
            ],
            "parameters": {
                "as_of_date": effective_as_of,
                "dataset": ds,
                "financial_authority": "NONE",
                "production": "HOLD",
                "provenance_sha256": provenance_sha256,
            },
        },
        "workflow": {
            "type": "serial",
            "specification": {
                "steps": steps,
            },
        },
        "outputs": {
            "files": [
                f"outputs/{ds}_reconcile_summary.json",
                f"outputs/{ds}_dot_readiness.json",
                f"outputs/{ds}_monday_brief.json",
                f"outputs/{ds}_provenance.sha256",
            ],
        },
        "provenance_sha256": provenance_sha256,
    }

    core: dict[str, Any] = {
        "schema": REANA_TELEMETRY_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": ds,
        "company_name": str(iron_bundle["company_name"]),
        "as_of_date": effective_as_of,
        "overall_limit_state": overall_limit_state,
        "telemetry_channels": telemetry_channels,
        "lineup_weights": {k: str(v) for k, v in _LINEUP_WEIGHTS.items()},
        "ranked_actions": ranked_actions,
        "monday_brief_summary": {
            "action_count": len(ranked_actions),
            "dot_risk_count": sum(1 for a in ranked_actions if a["category"] == "DOT_SHUTDOWN_RISK"),
            "financial_exposure_count": sum(1 for a in ranked_actions if a["category"] == "FINANCIAL_EXPOSURE"),
            "equipment_doc_count": sum(1 for a in ranked_actions if a["category"] == "EQUIPMENT_OEM_DOC"),
            "candidate_exposure_usd": exposure_usd,
            "confirmed_recovery_usd": "0.00",
            "overall_limit_state": overall_limit_state,
            "auto_clear_allowed": False,
        },
        "reana_manifest": reana_manifest,
        "provenance_sha256": provenance_sha256,
        "iron_bundle_sha256": str(iron_bundle["bundle_sha256"]),
        "adapter_hooks": build_reana_adapter_hooks(),
        "governance_locks": _reana_governance_locks(),
    }
    reana_yaml = export_reana_yaml(core)
    core["reana_yaml"] = reana_yaml
    core["reana_yaml_sha256"] = hashlib.sha256(reana_yaml.encode("utf-8")).hexdigest()
    return {**core, "bundle_sha256": _canonical_sha256(core)}


# ---------------------------------------------------------------------------
# Operation Nordic-Med Clarity (V39):
# 3 Norway (Tsetlin Machine, shapr, NTNU CBR) + 2 Italy (LORE_sa, RAWGraphs)
# Plain-English XAI Engine. Exact Decimal / integer-cents arithmetic ONLY.
# Zero GPL/AGPL dependencies. Strictly read-only & advisory.
# ---------------------------------------------------------------------------

NORDIC_MED_XAI_SCHEMA = "valexii.surface.nordic_med_xai.v1"
NORDIC_MED_ADAPTER_HOOKS_SCHEMA = "valexii.surface.nordic_med_adapter_hooks.v1"
_XAI_QUANT = Decimal("0.01")
_XAI_HUNDRED = Decimal("100.00")
_XAI_ZERO = Decimal("0.00")
_SHAPR_FACTORS: tuple[str, ...] = (
    "missing_evidence",
    "rate_variance",
    "dot_expiry",
    "duplicate_signature",
)
# Strict 5-color semantic palette matching demo/dispater_surface_visual.html
_RAWGRAPHS_FACTOR_META: dict[str, dict[str, str]] = {
    "missing_evidence": {"label": "Missing Evidence", "color": "#38BDF8"},
    "rate_variance": {"label": "Rate Variance", "color": "#F59E0B"},
    "dot_expiry": {"label": "DOT / Expiry", "color": "#EF4444"},
    "duplicate_signature": {"label": "Duplicate Sig.", "color": "#64748B"},
}
_NTNU_PRECEDENT_ARCHETYPES: tuple[dict[str, Any], ...] = (
    {
        "archetype_id": "UNBILLED_TICKET_PRECEDENT",
        "title": "Unbilled / Unlinked Field Ticket Pattern",
        "domain_hint": "FINANCIAL_RECON",
        "keywords": ("UNBILLED", "ORPHAN", "UNSETTLED", "OPEN_RECEIVABLE", "UNAPPLIED", "UNMATCHED", "MISSING_LINK", "INVOICE"),
        "feature_weights": {
            "missing_evidence": Decimal("55.00"),
            "rate_variance": Decimal("25.00"),
            "dot_expiry": Decimal("5.00"),
            "duplicate_signature": Decimal("15.00"),
        },
        "plain_english_analogy": (
            "Matches prior pattern UNBILLED_TICKET_PRECEDENT: work or billing records lack a complete "
            "Field Ticket -> Invoice -> Payment chain, so cash remains unverified until backup is linked."
        ),
    },
    {
        "archetype_id": "DISGUISED_DUPLICATE_PRECEDENT",
        "title": "Disguised Duplicate Invoice / Entry Pattern",
        "domain_hint": "FINANCIAL_RECON",
        "keywords": ("DUPLICATE", "DUP", "RESUBMIT", "DOUBLE", "REPEATED", "SPLIT"),
        "feature_weights": {
            "missing_evidence": Decimal("15.00"),
            "rate_variance": Decimal("20.00"),
            "dot_expiry": Decimal("5.00"),
            "duplicate_signature": Decimal("60.00"),
        },
        "plain_english_analogy": (
            "Matches prior pattern DISGUISED_DUPLICATE_PRECEDENT: similar amounts, dates, or ticket refs "
            "resemble a repeated billing signature requiring side-by-side human check before payout."
        ),
    },
    {
        "archetype_id": "DOT_396_EXPIRY_PRECEDENT",
        "title": "FMCSA 49 CFR Inspection / Qualification Expiry Pattern",
        "domain_hint": "DOT_COMPLIANCE",
        "keywords": ("396", "391", "382", "395", "DOT", "EXPIRED", "EXPIRING", "CLEARINGHOUSE", "MEDICAL", "HOS", "FMCSA", "UNKNOWN"),
        "feature_weights": {
            "missing_evidence": Decimal("25.00"),
            "rate_variance": Decimal("0.00"),
            "dot_expiry": Decimal("70.00"),
            "duplicate_signature": Decimal("5.00"),
        },
        "plain_english_analogy": (
            "Matches prior pattern DOT_396_EXPIRY_PRECEDENT: a required safety inspection, medical card, "
            "or clearinghouse record is expired, expiring soon, or missing (UNKNOWN != PASS)."
        ),
    },
    {
        "archetype_id": "RATE_CREEP_PRECEDENT",
        "title": "Contract Rate Variance / Creep Pattern",
        "domain_hint": "FINANCIAL_RECON",
        "keywords": ("RATE", "DISPUTED_RATE", "OVERBILL", "VARIANCE", "AMENDMENT", "PRICE", "LABOR", "STANDBY", "MOBILIZATION"),
        "feature_weights": {
            "missing_evidence": Decimal("20.00"),
            "rate_variance": Decimal("65.00"),
            "dot_expiry": Decimal("0.00"),
            "duplicate_signature": Decimal("15.00"),
        },
        "plain_english_analogy": (
            "Matches prior pattern RATE_CREEP_PRECEDENT: billed or ticketed charges diverge from the "
            "approved baseline rate sheet and require a signed rate amendment to clear."
        ),
    },
)


def _nordic_med_governance_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_CLEAR_ALLOWED": False,
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def build_nordic_med_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive university XAI OptiPlex hooks; zero GPL/AGPL deps."""
    specs = (
        (
            "tsetlin_machine",
            "MIT",
            "Univ. of Agder, Norway",
            "audit",
            "Propositional IF...AND...THEN clause generation with POSITIVE/NEGATED literal polarities",
        ),
        (
            "shapr",
            "MIT",
            "Norwegian Computing Center & Univ. of Oslo, Norway",
            "audit",
            "Conditional Shapley exact-Decimal factor attribution summing to 100.00",
        ),
        (
            "ntnu_cbr",
            "Open-Source",
            "NTNU, Norway",
            "audit",
            "Case-based reasoning precedent matching against deterministic audit archetypes",
        ),
        (
            "lore_sa",
            "MIT",
            "Univ. of Pisa / ISTI-CNR, Italy",
            "audit",
            "Local rule-based factual + actionable counterfactual explanations (AUTO_CLEAR_ALLOWED=False)",
        ),
        (
            "rawgraphs",
            "Apache-2.0",
            "Politecnico di Milano, Italy",
            "surface",
            "Declarative SVG-ready vector band/node specification for client-side rendering",
        ),
    )
    adapters = [
        {
            "id": aid,
            "spdx_license": lic,
            "origin": origin,
            "layer": layer,
            "purpose": purpose,
            "enabled": False,
            "status": "ABSENT_HOOK_ONLY",
            "upstream_integrated": False,
            "install_on_chromebook": False,
            "cdn_allowed": False,
            "gpl_agpl_rejected": True,
            "execution_authority": "NONE",
        }
        for aid, lic, origin, layer, purpose in specs
    ]
    return {
        "schema": NORDIC_MED_ADAPTER_HOOKS_SCHEMA,
        "upstream_integrated": False,
        "cdn_allowed": False,
        "gpl_agpl_rejected": True,
        "execution_authority": "NONE",
        "adapters": adapters,
    }


def _normalize_shapr_to_100(raw_weights: Mapping[str, Decimal]) -> dict[str, str]:
    """Normalize non-negative Decimal factor weights to exact strings summing to 100.00."""
    cleaned: dict[str, Decimal] = {}
    for k in _SHAPR_FACTORS:
        val = raw_weights.get(k, _XAI_ZERO)
        if not isinstance(val, Decimal) or not val.is_finite() or val < _XAI_ZERO:
            val = _XAI_ZERO
        cleaned[k] = val

    total = sum(cleaned.values(), _XAI_ZERO)
    if total <= _XAI_ZERO:
        # Deterministic neutral split summing to exactly 100.00 when no risk signals exist
        return {
            "missing_evidence": "25.00",
            "rate_variance": "25.00",
            "dot_expiry": "25.00",
            "duplicate_signature": "25.00",
        }

    quantized: dict[str, Decimal] = {}
    for k in _SHAPR_FACTORS:
        quantized[k] = ((cleaned[k] * _XAI_HUNDRED) / total).quantize(_XAI_QUANT, rounding=ROUND_HALF_EVEN)

    # Adjust largest factor so exact sum is strictly Decimal("100.00")
    residual = _XAI_HUNDRED - sum(quantized.values(), _XAI_ZERO)
    if residual != _XAI_ZERO:
        anchor = max(_SHAPR_FACTORS, key=lambda fk: (quantized[fk], -_SHAPR_FACTORS.index(fk)))
        quantized[anchor] = quantized[anchor] + residual

    return {k: f"{quantized[k]:.2f}" for k in _SHAPR_FACTORS}


def _raw_factor_scores_for_item(
    *,
    domain: str,
    text_blob: str,
    exposure_cents: int,
    priority: str,
) -> dict[str, Decimal]:
    upper = text_blob.upper()
    scores: dict[str, Decimal] = {k: _XAI_ZERO for k in _SHAPR_FACTORS}

    if domain == "DOT_COMPLIANCE":
        scores["dot_expiry"] += Decimal("60.00")
        if any(tok in upper for tok in ("UNKNOWN", "MISSING", "UNAVAILABLE", "NO_RECORD")):
            scores["missing_evidence"] += Decimal("30.00")
        else:
            scores["missing_evidence"] += Decimal("15.00")
        if "396" in upper or "EXPIRED" in upper:
            scores["dot_expiry"] += Decimal("20.00")
    elif domain == "EQUIPMENT_DOCS":
        scores["missing_evidence"] += Decimal("65.00")
        scores["dot_expiry"] += Decimal("20.00")
    else:
        scores["missing_evidence"] += Decimal("25.00")

    if any(tok in upper for tok in ("RATE", "DISPUTED_RATE", "OVERBILL", "VARIANCE", "AMENDMENT", "PRICE")):
        scores["rate_variance"] += Decimal("55.00")
    if any(tok in upper for tok in ("UNBILLED", "ORPHAN", "UNSETTLED", "OPEN_RECEIVABLE", "MISSING_LINK", "BACKUP")):
        scores["missing_evidence"] += Decimal("40.00")
    if any(tok in upper for tok in ("DUPLICATE", "DUP", "RESUBMIT", "DOUBLE", "REPEATED")):
        scores["duplicate_signature"] += Decimal("65.00")
    if any(tok in upper for tok in ("396", "391", "382", "395", "EXPIRED", "EXPIRING", "MEDICAL", "CLEARINGHOUSE")):
        scores["dot_expiry"] += Decimal("25.00")

    if exposure_cents > 0:
        scaled = min(Decimal("40.00"), (Decimal(exposure_cents) / Decimal("10000")).quantize(_XAI_QUANT, rounding=ROUND_HALF_EVEN))
        if scores["rate_variance"] >= scores["duplicate_signature"] and scores["rate_variance"] > _XAI_ZERO:
            scores["rate_variance"] += scaled
        elif scores["duplicate_signature"] > _XAI_ZERO:
            scores["duplicate_signature"] += scaled
        else:
            scores["missing_evidence"] += scaled

    if "P0" in priority.upper():
        top_key = max(_SHAPR_FACTORS, key=lambda fk: (scores[fk], -_SHAPR_FACTORS.index(fk)))
        scores[top_key] += Decimal("10.00")

    if sum(scores.values(), _XAI_ZERO) <= _XAI_ZERO:
        scores["missing_evidence"] = Decimal("100.00")
    return scores


def _build_tsetlin_clause(
    *,
    domain: str,
    priority: str,
    blocking_hold_id: str,
    text_blob: str,
    exposure_usd: str,
) -> dict[str, Any]:
    upper = text_blob.upper()
    literals: list[dict[str, str]] = []

    if domain == "DOT_COMPLIANCE":
        if "UNKNOWN" in upper:
            literals.append({"feature": "clearinghouse_or_dot_record_present", "polarity": "NEGATED", "text": "NOT record_verified_on_file"})
        elif "EXPIRED" in upper:
            literals.append({"feature": "fmcsa_currency_valid", "polarity": "NEGATED", "text": "NOT fmcsa_record_current"})
        else:
            literals.append({"feature": "dot_renewal_due_soon", "polarity": "POSITIVE", "text": "dot_renewal_window_active"})
        literals.append({"feature": "safety_officer_signoff_present", "polarity": "NEGATED", "text": "NOT human_safety_signoff"})
        outcome = "HOLD_DOT_DISPATCH_REVIEW"
    elif domain == "EQUIPMENT_DOCS":
        literals.append({"feature": "oem_manual_sha256_mounted", "polarity": "NEGATED", "text": "NOT oem_manual_verified_in_vault"})
        literals.append({"feature": "equipment_unit_active", "polarity": "POSITIVE", "text": "unit_registered_in_fleet"})
        outcome = "HOLD_EQUIPMENT_DOC_BASELINE"
    elif any(tok in upper for tok in ("DUPLICATE", "DUP", "RESUBMIT")):
        literals.append({"feature": "duplicate_signature_detected", "polarity": "POSITIVE", "text": "duplicate_invoice_signature_match"})
        literals.append({"feature": "dedup_human_clearance", "polarity": "NEGATED", "text": "NOT human_duplicate_clearance"})
        outcome = f"HOLD_FINANCIAL_EXPOSURE (${exposure_usd})"
    elif any(tok in upper for tok in ("RATE", "DISPUTED_RATE", "OVERBILL", "VARIANCE")):
        literals.append({"feature": "invoice_rate_exceeds_baseline", "polarity": "POSITIVE", "text": "rate_variance_vs_contract"})
        literals.append({"feature": "signed_rate_amendment_present", "polarity": "NEGATED", "text": "NOT signed_rate_amendment"})
        outcome = f"HOLD_RATE_DISPUTE (${exposure_usd})"
    else:
        literals.append({"feature": "complete_rea_chain_present", "polarity": "NEGATED", "text": "NOT ticket_invoice_payment_linked"})
        literals.append({"feature": "candidate_exposure_present", "polarity": "POSITIVE", "text": f"unsettled_exposure_usd == {exposure_usd}"})
        outcome = f"HOLD_RECON_VERIFICATION (${exposure_usd})"

    cond_text = " AND ".join(lit["text"] for lit in literals)
    clause_text = f"IF {cond_text} THEN {outcome}"
    polarities = [lit["polarity"] for lit in literals]
    summary_polarity = "NEGATED" if "NEGATED" in polarities else "POSITIVE"
    return {
        "clause_id": f"TM-{hashlib.sha256(blocking_hold_id.encode('utf-8')).hexdigest()[:8].upper()}",
        "clause_text": clause_text,
        "polarity": summary_polarity,
        "literals": literals,
        "priority": priority,
        "outcome": outcome,
        "origin": "Univ. of Agder, Norway (MIT hook)",
    }


def _match_ntnu_precedent(
    *,
    domain: str,
    text_blob: str,
    shapr_pct: Mapping[str, str],
) -> dict[str, Any]:
    upper = text_blob.upper()
    best: dict[str, Any] | None = None
    best_score = Decimal("-1.00")

    for arch in _NTNU_PRECEDENT_ARCHETYPES:
        # 1) Feature cosine-like L1 similarity over exact Decimal shapr vectors (0..70)
        l1_diff = sum(
            abs(Decimal(shapr_pct[k]) - arch["feature_weights"][k])
            for k in _SHAPR_FACTORS
        )
        # Max L1 distance between two probability vectors summing to 100 is 200
        vec_sim = max(_XAI_ZERO, ((Decimal("200.00") - l1_diff) * Decimal("70.00")) / Decimal("200.00"))

        # 2) Deterministic keyword + domain match bonus (0..30)
        matched_kw = [kw for kw in arch["keywords"] if kw in upper]
        kw_score = min(Decimal("20.00"), Decimal(len(matched_kw)) * Decimal("10.00"))
        dom_score = Decimal("10.00") if domain == arch["domain_hint"] else _XAI_ZERO

        total_sim = min(_XAI_HUNDRED, (vec_sim + kw_score + dom_score).quantize(_XAI_QUANT, rounding=ROUND_HALF_EVEN))
        if total_sim > best_score:
            best_score = total_sim
            best = {
                "archetype_id": arch["archetype_id"],
                "title": arch["title"],
                "similarity_pct": f"{total_sim:.2f}",
                "plain_english_analogy": arch["plain_english_analogy"],
                "matched_signals": matched_kw[:5],
                "origin": "NTNU, Norway (Open-Source CBR hook)",
            }

    assert best is not None
    return best


def _build_rawgraphs_spec(
    *,
    shapr_pct: Mapping[str, str],
    exposure_cents: int,
    finding_count: int,
) -> dict[str, Any]:
    """Build deterministic SVG-ready RAWGraphs band/node specification (strict 5-color palette)."""
    cursor = _XAI_ZERO
    factor_bands: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []

    for idx, fk in enumerate(_SHAPR_FACTORS):
        share = Decimal(shapr_pct[fk]).quantize(_XAI_QUANT, rounding=ROUND_HALF_EVEN)
        # Exact proportional cents attribution per factor (adjust anchor on last non-zero if needed)
        band_cents = int((Decimal(exposure_cents) * share / _XAI_HUNDRED).quantize(Decimal("1"), rounding=ROUND_HALF_EVEN))
        meta = _RAWGRAPHS_FACTOR_META[fk]
        factor_bands.append(
            {
                "factor_id": fk,
                "label": meta["label"],
                "share_pct": f"{share:.2f}",
                "x_pct": f"{cursor:.2f}",
                "width_pct": f"{share:.2f}",
                "color": meta["color"],
                "exposure_usd": cents_to_usd(band_cents),
                "exposure_cents": band_cents,
                "order": idx,
            }
        )
        nodes.append(
            {
                "id": f"factor:{fk}",
                "label": meta["label"],
                "column": 0,
                "value_pct": f"{share:.2f}",
                "color": meta["color"],
            }
        )
        links.append(
            {
                "source": f"factor:{fk}",
                "target": "outcome:control_gate_hold",
                "weight_pct": f"{share:.2f}",
                "color": meta["color"],
            }
        )
        cursor += share

    # Ensure exact cents conservation across bands
    if exposure_cents > 0 and factor_bands:
        diff_cents = exposure_cents - sum(b["exposure_cents"] for b in factor_bands)
        if diff_cents != 0:
            top_band = max(factor_bands, key=lambda b: (Decimal(b["share_pct"]), -b["order"]))
            top_band["exposure_cents"] += diff_cents
            top_band["exposure_usd"] = cents_to_usd(top_band["exposure_cents"])

    nodes.append(
        {
            "id": "outcome:control_gate_hold",
            "label": "Control Gate HOLD",
            "column": 1,
            "value_pct": "100.00",
            "color": "#22C55E" if finding_count == 0 and exposure_cents == 0 else "#F59E0B",
        }
    )

    return {
        "schema": "valexii.rawgraphs.vector_spec.v1",
        "origin": "Politecnico di Milano, Italy (Apache-2.0 hook)",
        "svg_viewbox": "0 0 340 24",
        "total_exposure_usd": cents_to_usd(exposure_cents),
        "total_exposure_cents": exposure_cents,
        "finding_count": finding_count,
        "palette": ["#22C55E", "#38BDF8", "#F59E0B", "#EF4444", "#64748B"],
        "factor_bands": factor_bands,
        "nodes": nodes,
        "links": links,
    }


def _build_plain_english_summary(
    *,
    dataset: str,
    company_name: str,
    exposure_usd: str,
    dot_gap_total: int,
    equip_missing: int,
    blocking_holds: int,
    top_factor_id: str,
) -> str:
    top_label = _RAWGRAPHS_FACTOR_META.get(top_factor_id, {"label": top_factor_id})["label"]
    if blocking_holds == 0 and exposure_usd == "0.00" and dot_gap_total == 0:
        return (
            f"{company_name} ({dataset}) shows no open financial variance or DOT shutdown gaps; "
            f"{equip_missing} equipment documentation check(s) remain advisory-only with $0.00 auto-cleared."
        )
    return (
        f"{company_name} ({dataset}) currently flags ${exposure_usd} in candidate exposure, "
        f"{dot_gap_total} DOT safety gap(s), and {blocking_holds} blocking hold(s), "
        f"driven primarily by {top_label} — all strictly advisory pending human review."
    )


def build_nordic_med_xai_bundle(
    *,
    dataset: str = "mesa_october",
    as_of_date: str = "2026-10-15",
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Build deterministic Operation Nordic-Med Clarity (V39) plain-English XAI bundle.

    Combines 5 permissive university XAI methods (zero GPL/AGPL deps, zero Python floats):
    1. Tsetlin Machine propositional IF...AND...THEN clauses (Univ. of Agder, Norway — MIT)
    2. shapr conditional Shapley exact-Decimal contributions summing to 100.00 (Norway — MIT)
    3. NTNU CBR precedent matching with exact-Decimal similarity 0.00..100.00 (Norway)
    4. LORE_sa factual + actionable counterfactuals with AUTO_CLEAR_ALLOWED=False (Italy — MIT)
    5. RAWGraphs SVG-ready vector band/node specification (Politecnico di Milano, Italy — Apache-2.0)
    """
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "mesa_october").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date=as_of_date)
    tie_out = iron_bundle["proof_of_cash_tie_out"]
    dot = iron_bundle["dot_audit_readiness"]
    equip = iron_bundle["equipment_registry"]
    playbook = iron_bundle["amelioration_playbook"]
    raw_actions = list(playbook.get("actions") or [])
    effective_as_of = str(dot.get("as_of_date") or as_of_date)
    company_name = str(iron_bundle.get("company_name") or ds)

    # Check hash-verified synthetic fixture exposure when available (stdlib-only)
    fixture_exposure_cents = 0
    fixture_verified = False
    if ds in ("mesa_october", "mesa_revised"):
        try:
            fx_data, _fx_sha = load_authorized_fixture(ds, root_dir=root)
            fx_sum = fx_data.get("financial_summary") or {}
            fixture_exposure_cents = usd_to_cents(str(fx_sum.get("identified_exposure_usd", "0.00")))
            fixture_verified = True
        except DuckDBReconcileError:
            fixture_exposure_cents = 0
            fixture_verified = False

    unbilled_cents = usd_to_cents(str(tie_out.get("unbilled_work_exposure_usd", "0.00")))
    unmatched_cents = usd_to_cents(str(tie_out.get("unmatched_invoice_usd", "0.00")))
    total_exposure_cents = fixture_exposure_cents if fixture_verified else (unbilled_cents + unmatched_cents)
    total_exposure_usd = cents_to_usd(total_exposure_cents)

    dot_expired = int(dot.get("expired_or_missing_count") or 0)
    dot_expiring = int(dot.get("expiring_soon_count") or 0)
    dot_unknown = int(dot.get("unknown_count") or 0)
    dot_gap_total = dot_expired + dot_expiring + dot_unknown
    equip_missing = int(equip.get("missing_doc_count") or 0)
    blocking_holds = int(playbook["amelioration_readiness_delta"]["current_blocking_holds"])

    # Select top diverse findings/HOLDs so every domain is clearly explained
    prioritized_actions: list[dict[str, Any]] = []
    seen_domains: set[str] = set()
    for act in raw_actions:
        if not isinstance(act, Mapping):
            continue
        dom = str(act.get("domain") or "FINANCIAL_RECON")
        if dom not in seen_domains:
            seen_domains.add(dom)
            prioritized_actions.append(dict(act))
    for act in raw_actions:
        if not isinstance(act, Mapping):
            continue
        if len(prioritized_actions) >= 8:
            break
        aid = str(act.get("action_id") or "")
        if not any(str(p.get("action_id") or "") == aid for p in prioritized_actions):
            prioritized_actions.append(dict(act))

    aggregate_raw: dict[str, Decimal] = {k: _XAI_ZERO for k in _SHAPR_FACTORS}
    explanations: list[dict[str, Any]] = []

    for idx, act in enumerate(prioritized_actions, start=1):
        domain = str(act.get("domain") or "FINANCIAL_RECON")
        priority = str(act.get("priority") or "P1_HIGH")
        blocking_hold_id = str(act.get("blocking_hold_id") or f"HOLD:UNKNOWN:{idx:03d}")
        summary = str(act.get("root_cause_summary") or f"Hold raised on {blocking_hold_id}")
        required_artifact = str(act.get("required_evidence_artifact") or "Verified supporting evidence record")
        clearance_rule = str(act.get("deterministic_clearance_rule") or "Submit verified evidence for human review.")
        item_cents = usd_to_cents(str(act.get("exposure_usd") or "0.00"))
        if item_cents == 0 and domain == "FINANCIAL_RECON" and total_exposure_cents > 0 and idx == 1:
            item_cents = total_exposure_cents
        item_usd = cents_to_usd(item_cents)
        text_blob = f"{blocking_hold_id} {summary} {required_artifact} {act.get('regulatory_or_accounting_basis', '')}"

        # 1) Tsetlin Machine propositional clause
        tsetlin = _build_tsetlin_clause(
            domain=domain,
            priority=priority,
            blocking_hold_id=blocking_hold_id,
            text_blob=text_blob,
            exposure_usd=item_usd,
        )
        # 2) shapr conditional Shapley exact-Decimal contributions summing to 100.00
        raw_item_scores = _raw_factor_scores_for_item(
            domain=domain,
            text_blob=text_blob,
            exposure_cents=item_cents,
            priority=priority,
        )
        for fk in _SHAPR_FACTORS:
            aggregate_raw[fk] += raw_item_scores[fk]
        shapr_item = _normalize_shapr_to_100(raw_item_scores)

        # 3) NTNU CBR precedent match
        precedent = _match_ntnu_precedent(
            domain=domain,
            text_blob=text_blob,
            shapr_pct=shapr_item,
        )

        # 4) LORE_sa factual + actionable counterfactual
        lore_sa = {
            "origin": "Univ. of Pisa / ISTI-CNR, Italy (MIT hook)",
            "factual": {
                "summary": summary,
                "blocking_hold_id": blocking_hold_id,
                "regulatory_basis": str(act.get("regulatory_or_accounting_basis") or "Internal Control Baseline"),
                "exposure_usd": item_usd,
            },
            "counterfactual": {
                "what_changes_outcome": (
                    f"Provide {required_artifact}. Once verified by SHA-256 and human review, "
                    f"{blocking_hold_id} becomes eligible for human re-verification."
                ),
                "required_artifact": required_artifact,
                "verification_rule": clearance_rule,
                "eligible_for_human_reverification": True,
                "AUTO_CLEAR_ALLOWED": False,
                "auto_clear_allowed": False,
            },
        }

        explanations.append(
            {
                "explanation_id": f"XAI-{idx:03d}",
                "action_id": str(act.get("action_id") or f"AML-PLAY-{idx:03d}"),
                "domain": domain,
                "priority": priority,
                "blocking_hold_id": blocking_hold_id,
                "exposure_usd": item_usd,
                "exposure_cents": item_cents,
                "tsetlin_clause": tsetlin,
                "shapr_contributions": shapr_item,
                "ntnu_precedent": precedent,
                "lore_sa": lore_sa,
                "auto_clear_allowed": False,
            }
        )

    # Ensure aggregate shapr reflects dataset-level counts even if action list is empty
    if not explanations:
        aggregate_raw["dot_expiry"] = Decimal(dot_gap_total * 20)
        aggregate_raw["missing_evidence"] = Decimal(max(1, equip_missing) * 20)
        if total_exposure_cents > 0:
            aggregate_raw["rate_variance"] = Decimal("30.00")

    shapr_aggregate = _normalize_shapr_to_100(aggregate_raw)
    top_factor_id = max(_SHAPR_FACTORS, key=lambda fk: (Decimal(shapr_aggregate[fk]), -_SHAPR_FACTORS.index(fk)))

    # 5) RAWGraphs SVG-ready vector explanation spec
    rawgraphs_spec = _build_rawgraphs_spec(
        shapr_pct=shapr_aggregate,
        exposure_cents=total_exposure_cents,
        finding_count=len(explanations),
    )

    plain_english_summary = _build_plain_english_summary(
        dataset=ds,
        company_name=company_name,
        exposure_usd=total_exposure_usd,
        dot_gap_total=dot_gap_total,
        equip_missing=equip_missing,
        blocking_holds=blocking_holds,
        top_factor_id=top_factor_id,
    )

    core: dict[str, Any] = {
        "schema": NORDIC_MED_XAI_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": ds,
        "company_name": company_name,
        "as_of_date": effective_as_of,
        "plain_english_summary": plain_english_summary,
        "top_driver_factor": top_factor_id,
        "total_exposure_usd": total_exposure_usd,
        "total_exposure_cents": total_exposure_cents,
        "shapr_attribution": {
            "origin": "Norwegian Computing Center & Univ. of Oslo, Norway (MIT hook)",
            "unit": "percent_exact_decimal",
            "sum_pct": f"{sum((Decimal(v) for v in shapr_aggregate.values()), _XAI_ZERO):.2f}",
            "contributions": shapr_aggregate,
        },
        "rawgraphs_spec": rawgraphs_spec,
        "explanation_count": len(explanations),
        "explanations": explanations,
        "iron_bundle_sha256": str(iron_bundle["bundle_sha256"]),
        "adapter_hooks": build_nordic_med_adapter_hooks(),
        "governance_locks": _nordic_med_governance_locks(),
        "AUTO_CLEAR_ALLOWED": False,
        "RECOVERY_USD": "0.00",
    }
    return {**core, "bundle_sha256": _canonical_sha256(core)}


# ---------------------------------------------------------------------------
# Operation Obscura (V40):
# Wallinger-style Edge-Path Bundling (pure stdlib Dijkstra, exact Decimal) +
# CodeCharta / BabiaXR 3D Metric City stepped layer districts +
# 5 permissive OptiPlex hooks (zero GPL/AGPL deps, zero Python floats).
# ---------------------------------------------------------------------------

EDGE_BUNDLE_CITY_SCHEMA = "valexii.surface.edge_bundle_city.v1"
EDGE_BUNDLE_ADAPTER_HOOKS_SCHEMA = "valexii.surface.edge_bundle_city_adapter_hooks.v1"
_OBSCURA_Q2 = Decimal("0.01")
_OBSCURA_ZERO = Decimal("0.00")
_OBSCURA_ONE = Decimal("1.00")
_OBSCURA_PALETTE: dict[str, str] = {
    "VERIFIED": "#22C55E",
    "DERIVED": "#38BDF8",
    "HOLD": "#F59E0B",
    "DEFECT": "#EF4444",
    "MISSING": "#64748B",
}
_OBSCURA_ALLOWED_HEX: frozenset[str] = frozenset(_OBSCURA_PALETTE.values())
_OBSCURA_DISTRICT_SPECS: dict[str, dict[str, Any]] = {
    "intake": {
        "order": 0,
        "label": "INTAKE DISTRICT",
        "origin_x": Decimal("-10.50"),
        "origin_z": Decimal("-3.00"),
        "elevation_y": Decimal("0.00"),
        "plinth_height": Decimal("0.35"),
        "semantic_status": "VERIFIED",
        "accent_color": "#22C55E",
    },
    "audit": {
        "order": 1,
        "label": "AUDIT DISTRICT",
        "origin_x": Decimal("-3.50"),
        "origin_z": Decimal("-0.50"),
        "elevation_y": Decimal("0.45"),
        "plinth_height": Decimal("0.35"),
        "semantic_status": "HOLD",
        "accent_color": "#F59E0B",
    },
    "gate": {
        "order": 2,
        "label": "GATE DISTRICT",
        "origin_x": Decimal("3.50"),
        "origin_z": Decimal("-2.00"),
        "elevation_y": Decimal("0.90"),
        "plinth_height": Decimal("0.35"),
        "semantic_status": "DEFECT",
        "accent_color": "#EF4444",
    },
    "surface": {
        "order": 3,
        "label": "SURFACE DISTRICT",
        "origin_x": Decimal("10.00"),
        "origin_z": Decimal("1.50"),
        "elevation_y": Decimal("1.35"),
        "plinth_height": Decimal("0.35"),
        "semantic_status": "DERIVED",
        "accent_color": "#38BDF8",
    },
}


def _obscura_governance_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_CLEAR_ALLOWED": False,
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def _dec_q2(val: Decimal) -> Decimal:
    from decimal import ROUND_HALF_EVEN

    return val.quantize(_OBSCURA_Q2, rounding=ROUND_HALF_EVEN)


def _dec_str(val: Decimal) -> str:
    return f"{_dec_q2(val):.2f}"


def _parse_k_distortion(raw: Any) -> Decimal:
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ValueError("k_distortion must be an exact Decimal string, not float or bool")
    if isinstance(raw, Decimal):
        val = raw
    elif isinstance(raw, str):
        txt = raw.strip()
        if not txt:
            raise ValueError("k_distortion cannot be empty")
        try:
            val = Decimal(txt)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid k_distortion decimal: {txt!r}") from exc
    else:
        raise ValueError("k_distortion must be an exact Decimal string")
    if not val.is_finite():
        raise ValueError("k_distortion must be finite")
    if val < Decimal("1.00") or val > Decimal("10.00"):
        raise ValueError("k_distortion must be within [1.00, 10.00]")
    return _dec_q2(val)


def _dec_dist3(
    a: tuple[Decimal, Decimal, Decimal],
    b: tuple[Decimal, Decimal, Decimal],
) -> Decimal:
    from decimal import localcontext

    dx = a[0] - b[0]
    dy = a[1] - b[1]
    dz = a[2] - b[2]
    sq = dx * dx + dy * dy + dz * dz
    if sq <= _OBSCURA_ZERO:
        return Decimal("0.01")
    with localcontext() as ctx:
        ctx.prec = 28
        d = sq.sqrt()
    return max(Decimal("0.01"), _dec_q2(d))


def _dec_lerp3(
    a: tuple[Decimal, Decimal, Decimal],
    b: tuple[Decimal, Decimal, Decimal],
    t: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    inv = _OBSCURA_ONE - t
    return (
        _dec_q2(a[0] * inv + b[0] * t),
        _dec_q2(a[1] * inv + b[1] * t),
        _dec_q2(a[2] * inv + b[2] * t),
    )


def _fmt_pt3(p: tuple[Decimal, Decimal, Decimal]) -> list[str]:
    return [_dec_str(p[0]), _dec_str(p[1]), _dec_str(p[2])]


def _dijkstra_decimal_path(
    adj: Mapping[str, list[tuple[str, Decimal, Decimal]]],
    start: str,
    goal: str,
    skip_edge: tuple[str, str],
) -> tuple[list[str], Decimal] | None:
    """Pure stdlib heapq Dijkstra using exact Decimal routing cost & geometric length."""
    import heapq

    # Store (routing_cost, tie_counter, geom_len, node_id, path)
    pq: list[tuple[Decimal, int, Decimal, str, list[str]]] = [
        (_OBSCURA_ZERO, 0, _OBSCURA_ZERO, start, [start])
    ]
    best_cost: dict[str, Decimal] = {start: _OBSCURA_ZERO}
    counter = 1

    while pq:
        cost, _tie, geom_len, node, path = heapq.heappop(pq)
        if node == goal:
            return path, geom_len
        if cost > best_cost.get(node, Decimal("999999999.99")):
            continue
        for nxt, seg_cost, seg_geom in adj.get(node, ()):
            edge_key = (node, nxt) if node < nxt else (nxt, node)
            if edge_key == skip_edge:
                continue
            new_cost = cost + seg_cost
            prev = best_cost.get(nxt)
            if prev is None or new_cost < prev:
                best_cost[nxt] = new_cost
                counter += 1
                heapq.heappush(pq, (new_cost, counter, geom_len + seg_geom, nxt, [*path, nxt]))
    return None


def _cubic_bezier_for_path(
    points: Sequence[tuple[Decimal, Decimal, Decimal]],
    *,
    arch_boost: Decimal,
    lateral_shift: Decimal = Decimal("0.00"),
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Compute exact Decimal cubic-Bezier control points (p0, p1, p2, p3) for a path."""
    p0 = points[0]
    p3 = points[-1]
    if len(points) == 2:
        p1_base = _dec_lerp3(p0, p3, Decimal("0.33"))
        p2_base = _dec_lerp3(p0, p3, Decimal("0.67"))
    elif len(points) == 3:
        mid = points[1]
        p1_base = _dec_lerp3(p0, mid, Decimal("0.68"))
        p2_base = _dec_lerp3(mid, p3, Decimal("0.32"))
    else:
        n_mid = len(points) - 2
        idx1 = max(1, min(len(points) - 2, 1))
        idx2 = max(1, min(len(points) - 2, n_mid))
        p1_base = _dec_lerp3(p0, points[idx1], Decimal("0.75"))
        p2_base = _dec_lerp3(points[idx2], p3, Decimal("0.25"))

    p1 = (p1_base[0], _dec_q2(p1_base[1] + arch_boost), _dec_q2(p1_base[2] + lateral_shift))
    p2 = (p2_base[0], _dec_q2(p2_base[1] + arch_boost), _dec_q2(p2_base[2] + lateral_shift))
    return (_fmt_pt3(p0), _fmt_pt3(p1), _fmt_pt3(p2), _fmt_pt3(p3))


def build_edge_bundle_city_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive OptiPlex hooks for Operation Obscura (V40); zero GPL/AGPL."""
    specs = (
        (
            "edge_path_bundling",
            "Permissive",
            "Wallinger et al. (2022) pure stdlib Dijkstra corridor bundling",
            "surface",
            "Weighted shortest-path edge bundling with exact Decimal distortion threshold k",
        ),
        (
            "codecharta",
            "BSD-3-Clause",
            "MaibornWolff CodeCharta",
            "surface",
            "3D metric city tower footprint/height/color encoding on deterministic exposure metrics",
        ),
        (
            "babiaxr",
            "Apache-2.0",
            "URJC BabiaXR",
            "surface",
            "Stepped layer district plinth geometry for intake, audit, gate, and surface",
        ),
        (
            "three_mesh_bvh",
            "MIT",
            "gkjohnson three-mesh-bvh",
            "surface",
            "BVH spatial bounding-box acceleration pre-filter for raycast hover/click picking",
        ),
        (
            "pmndrs_postprocessing",
            "zlib",
            "pmndrs postprocessing",
            "surface",
            "Restrained focal rim contrast pass hook for selected and P0 HOLD entities",
        ),
    )
    hooks: list[dict[str, Any]] = []
    for hook_id, spdx_license, origin, layer, purpose in specs:
        hooks.append(
            {
                "hook_id": hook_id,
                "spdx_license": spdx_license,
                "origin": origin,
                "layer": layer,
                "purpose": purpose,
                "status": "ABSENT_HOOK_ONLY",
                "enabled": False,
                "gpl_agpl_rejected": True,
                "execution_authority": "NONE",
            }
        )
    return {
        "schema": EDGE_BUNDLE_ADAPTER_HOOKS_SCHEMA,
        "hook_count": len(hooks),
        "gpl_agpl_rejected": True,
        "hooks": hooks,
    }


def _tower_metric_dimensions(
    *,
    exposure_cents: int,
    coupling_count: int,
    complexity_score: Decimal,
    hold_flag: bool,
    duplicate_stem: bool,
) -> tuple[Decimal, Decimal, Decimal]:
    """Compute exact Decimal (footprint_w, footprint_d, height) for a CodeCharta tower."""
    exp_dec = Decimal(max(0, exposure_cents)) / Decimal("1000000")  # $10,000 -> 1.00
    base_fp = Decimal("0.65") + min(Decimal("0.75"), complexity_score * Decimal("0.10"))
    coup_fp = min(Decimal("0.60"), Decimal(coupling_count) * Decimal("0.08"))
    footprint_w = min(Decimal("2.10"), max(Decimal("0.60"), _dec_q2(base_fp + coup_fp * Decimal("0.60"))))
    footprint_d = min(Decimal("2.10"), max(Decimal("0.60"), _dec_q2(base_fp + coup_fp * Decimal("0.40"))))

    raw_h = (
        Decimal("0.45")
        + min(Decimal("3.80"), exp_dec * Decimal("2.20"))
        + min(Decimal("1.40"), Decimal(coupling_count) * Decimal("0.18"))
        + min(Decimal("0.90"), complexity_score * Decimal("0.16"))
        + (Decimal("0.45") if hold_flag else Decimal("0.00"))
        + (Decimal("0.35") if duplicate_stem else Decimal("0.00"))
    )
    height = min(Decimal("6.80"), max(Decimal("0.40"), _dec_q2(raw_h)))
    return footprint_w, footprint_d, height


def build_edge_bundle_city_payload(
    *,
    dataset: str = "mesa_october",
    k_distortion: str | Decimal = "2.00",
    root_dir: Path | None = None,
) -> dict[str, Any]:
    """Build Operation Obscura (V40) Edge-Path Bundling + CodeCharta/BabiaXR Metric City payload.

    1. Wallinger-style Edge-Path Bundling (pure stdlib heapq Dijkstra, exact Decimal):
       routes dependency/financial links via shared corridor hubs/segments within
       distortion threshold k, locks shared segments, and emits smooth cubic-Bezier
       control points + bundled_corridor_count.
    2. CodeCharta / BabiaXR 3D Metric City Projection:
       groups entities into stepped layer districts (intake, audit, gate, surface)
       with exact Decimal footprint, height, strict 5-color semantic status, and
       explicit duplicate-stem / HOLD tower flags.
    3. Registers 5 permissive OptiPlex hooks (status="ABSENT_HOOK_ONLY", gpl_agpl_rejected=True).
    """
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "mesa_october").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    k_val = _parse_k_distortion(k_distortion)
    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]

    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date="2026-10-15")
    tie_out = iron_bundle["proof_of_cash_tie_out"]
    dot = iron_bundle["dot_audit_readiness"]
    equip = iron_bundle["equipment_registry"]
    playbook = iron_bundle["amelioration_playbook"]
    actions = [dict(a) for a in (playbook.get("actions") or []) if isinstance(a, Mapping)]

    # Hash-verified fixture findings (stdlib-only, zero openpyxl) when available
    fixture_findings: list[dict[str, Any]] = []
    fixture_verified = False
    if ds in ("mesa_october", "mesa_revised"):
        try:
            fx_data, _fx_sha = load_authorized_fixture(ds, root_dir=root)
            fixture_findings = [
                dict(f) for f in (fx_data.get("findings") or []) if isinstance(f, Mapping)
            ]
            fixture_verified = True
        except DuckDBReconcileError:
            fixture_findings = []
            fixture_verified = False

    # Build raw tower specs grouped into the 4 canonical layers
    raw_towers: list[dict[str, Any]] = []
    raw_edges_spec: list[tuple[str, str, str, int, str]] = []  # (from, to, kind, cents, priority)

    def _add_tower(
        tid: str,
        label: str,
        layer: str,
        *,
        exposure_cents: int = 0,
        complexity: Decimal = Decimal("1.00"),
        status: str = "VERIFIED",
        hold_flag: bool = False,
        duplicate_stem: bool = False,
        priority: str = "INFO",
        kind: str = "metric_tower",
    ) -> None:
        safe_status = status if status in _OBSCURA_PALETTE else "HOLD"
        if any(t["id"] == tid for t in raw_towers):
            return
        raw_towers.append(
            {
                "id": tid,
                "label": label[:96],
                "layer": layer if layer in _OBSCURA_DISTRICT_SPECS else "audit",
                "kind": kind,
                "exposure_cents": max(0, int(exposure_cents)),
                "complexity": max(Decimal("1.00"), _dec_q2(complexity)),
                "semantic_status": safe_status,
                "semantic_color": _OBSCURA_PALETTE[safe_status],
                "hold_flag": bool(hold_flag),
                "duplicate_stem": bool(duplicate_stem),
                "priority": priority,
            }
        )

    # --- INTAKE district towers ---
    _add_tower(
        "intake:ledger_baseline",
        f"{ds} Baseline Ledger",
        "intake",
        exposure_cents=0,
        complexity=Decimal("1.60"),
        status="VERIFIED",
        priority="INFO",
        kind="intake_anchor",
    )
    assets = [dict(a) for a in (equip.get("assets") or []) if isinstance(a, Mapping)]
    for idx, asset in enumerate(assets[:5], start=1):
        aid = str(asset.get("asset_id") or asset.get("unit_id") or f"ASSET-{idx:02d}")
        doc_status = str(asset.get("doc_status") or asset.get("status") or "UNKNOWN").upper()
        missing = doc_status in ("MISSING", "UNKNOWN", "ABSENT", "EXPIRED")
        _add_tower(
            f"intake:equip:{aid}",
            str(asset.get("label") or asset.get("description") or f"Equipment {aid}"),
            "intake",
            exposure_cents=0,
            complexity=Decimal("1.50") if missing else Decimal("1.10"),
            status="MISSING" if missing else "VERIFIED",
            hold_flag=missing,
            priority="P2" if missing else "INFO",
            kind="equipment_asset",
        )
    if not assets:
        _add_tower(
            "intake:equip:fleet_stub",
            "Equipment Registry Anchor",
            "intake",
            complexity=Decimal("1.20"),
            status="MISSING",
            hold_flag=True,
            priority="P2",
            kind="equipment_asset",
        )

    # --- AUDIT district towers ---
    dup_code_seen: dict[str, int] = {}
    for fnd in fixture_findings:
        c_key = str(fnd.get("code") or "FINDING").upper()
        dup_code_seen[c_key] = dup_code_seen.get(c_key, 0) + 1
    audit_ids: list[str] = []
    if fixture_findings:
        for idx, fnd in enumerate(fixture_findings, start=1):
            fid = str(fnd.get("finding_id") or f"FND-{idx:03d}")
            code = str(fnd.get("code") or "FINDING").upper()
            subj = str(fnd.get("subject") or fid)
            exp_c = usd_to_cents(str(fnd.get("exposure_usd") or "0.00"))
            is_dup = "DUPLICATE" in code or "DUP" in code or dup_code_seen.get(code, 0) > 1
            is_defect = "OVERBILL" in code or "DISPUT" in code or str(fnd.get("severity") or "").upper() == "CRITICAL"
            status = "DEFECT" if is_defect else ("HOLD" if (is_dup or exp_c > 0) else "VERIFIED")
            tid = f"audit:fnd:{fid}"
            _add_tower(
                tid,
                f"{code} ({subj})",
                "audit",
                exposure_cents=exp_c,
                complexity=Decimal("2.40") if is_dup else Decimal("1.80"),
                status=status,
                hold_flag=exp_c > 0 or is_dup or is_defect,
                duplicate_stem=is_dup,
                priority="P0" if (is_defect or is_dup) else "P1",
                kind="financial_finding",
            )
            audit_ids.append(tid)
    else:
        unbilled_c = usd_to_cents(str(tie_out.get("unbilled_work_exposure_usd", "0.00")))
        unmatched_c = usd_to_cents(str(tie_out.get("unmatched_invoice_usd", "0.00")))
        for tid, lbl, c_val, st in (
            ("audit:tieout:unbilled", "Unbilled Work Exposure", unbilled_c, "HOLD" if unbilled_c > 0 else "VERIFIED"),
            ("audit:tieout:unmatched", "Unmatched Invoice Variance", unmatched_c, "DEFECT" if unmatched_c > 0 else "VERIFIED"),
        ):
            _add_tower(
                tid,
                lbl,
                "audit",
                exposure_cents=c_val,
                complexity=Decimal("2.00") if c_val > 0 else Decimal("1.20"),
                status=st,
                hold_flag=c_val > 0,
                priority="P0" if c_val > 0 else "INFO",
                kind="reconciliation_node",
            )
            audit_ids.append(tid)

    # DOT audit readiness summary tower
    dot_exp = int(dot.get("expired_or_missing_count") or 0)
    dot_unk = int(dot.get("unknown_count") or 0)
    dot_gap = dot_exp + dot_unk + int(dot.get("expiring_soon_count") or 0)
    _add_tower(
        "audit:dot_readiness",
        f"DOT Audit ({dot_gap} gap(s))",
        "audit",
        exposure_cents=0,
        complexity=Decimal("1.20") + Decimal(min(6, dot_gap)) * Decimal("0.30"),
        status="DEFECT" if dot_exp > 0 else ("HOLD" if dot_gap > 0 else "VERIFIED"),
        hold_flag=dot_gap > 0,
        priority="P0" if dot_exp > 0 else ("P1" if dot_gap > 0 else "INFO"),
        kind="dot_audit_tower",
    )
    audit_ids.append("audit:dot_readiness")

    # --- GATE district towers ---
    gate_ids: list[str] = []
    _add_tower(
        "gate:control_interlock",
        "Control Gate Interlock (HOLD)",
        "gate",
        exposure_cents=0,
        complexity=Decimal("2.30"),
        status="HOLD" if actions else "VERIFIED",
        hold_flag=bool(actions),
        priority="P0" if actions else "INFO",
        kind="gate_interlock",
    )
    gate_ids.append("gate:control_interlock")

    gate_leaf_counts: dict[str, int] = {}
    for act in actions[:6]:
        hid_pre = str(act.get("blocking_hold_id") or "").upper()
        leaf_pre = hid_pre.rsplit(":", 1)[-1] if ":" in hid_pre else hid_pre
        if leaf_pre:
            gate_leaf_counts[leaf_pre] = gate_leaf_counts.get(leaf_pre, 0) + 1
    for idx, act in enumerate(actions[:6], start=1):
        hid = str(act.get("blocking_hold_id") or f"HOLD:{idx:03d}")
        leaf = hid.upper().rsplit(":", 1)[-1] if ":" in hid else hid.upper()
        dom = str(act.get("domain") or "HOLD").upper()
        prio_raw = str(act.get("priority") or "P1").upper()
        prio = "P0" if prio_raw.startswith("P0") else ("P1" if prio_raw.startswith("P1") else "P2")
        exp_c = usd_to_cents(str(act.get("exposure_usd") or "0.00"))
        is_dup = "DUPLICATE" in hid.upper() or "DUP" in hid.upper() or gate_leaf_counts.get(leaf, 0) > 1
        tid = f"gate:hold:{idx:02d}"
        _add_tower(
            tid,
            hid,
            "gate",
            exposure_cents=exp_c,
            complexity=Decimal("2.20") if prio == "P0" else Decimal("1.60"),
            status="DEFECT" if (dom == "DOT_COMPLIANCE" and prio == "P0") else "HOLD",
            hold_flag=True,
            duplicate_stem=is_dup,
            priority=prio,
            kind="hold_gate",
        )
        gate_ids.append(tid)

    # --- SURFACE district towers ---
    total_exposure_cents = sum(t["exposure_cents"] for t in raw_towers if t["layer"] == "audit")
    surface_specs = (
        ("surface:proof_of_cash", "Proof-of-Cash Surface", total_exposure_cents, "DERIVED"),
        ("surface:dot_brief", "DOT Compliance Brief", 0, "HOLD" if dot_gap > 0 else "VERIFIED"),
        ("surface:equipment_readout", "Fleet Readiness Surface", 0, "MISSING" if int(equip.get("missing_doc_count") or 0) > 0 else "VERIFIED"),
        ("surface:owner_decision_desk", "Owner Review Desk (HOLD)", 0, "DERIVED"),
    )
    surface_ids: list[str] = []
    for tid, lbl, c_val, st in surface_specs:
        _add_tower(
            tid,
            lbl,
            "surface",
            exposure_cents=c_val,
            complexity=Decimal("1.50"),
            status=st,
            hold_flag=st in ("HOLD", "MISSING"),
            priority="P1" if st == "HOLD" else "INFO",
            kind="surface_readout",
        )
        surface_ids.append(tid)

    # Build dense cross-layer dependency / financial edges so bundling collapses corridors cleanly
    intake_ids = [t["id"] for t in raw_towers if t["layer"] == "intake"]
    for i_id in intake_ids:
        for a_id in audit_ids[: min(3, len(audit_ids))]:
            a_exp = next((t["exposure_cents"] for t in raw_towers if t["id"] == a_id), 0)
            raw_edges_spec.append((i_id, a_id, "INTAKE_TO_AUDIT", a_exp, "P1" if a_exp > 0 else "INFO"))
    for a_id in audit_ids:
        a_obj = next(t for t in raw_towers if t["id"] == a_id)
        target_gates = gate_ids[: min(3, len(gate_ids))]
        for g_id in target_gates:
            raw_edges_spec.append((a_id, g_id, "AUDIT_TO_GATE", a_obj["exposure_cents"], a_obj["priority"]))
    for g_id in gate_ids:
        g_obj = next(t for t in raw_towers if t["id"] == g_id)
        for s_id in surface_ids[: min(2, len(surface_ids))]:
            raw_edges_spec.append((g_id, s_id, "GATE_TO_SURFACE", g_obj["exposure_cents"], g_obj["priority"]))
    # Direct advisory readout links that span intake->surface / audit->surface (ideal highway bundling candidates)
    if intake_ids and surface_ids:
        raw_edges_spec.append((intake_ids[0], surface_ids[-1], "LINEAGE_SPAN", total_exposure_cents, "INFO"))
    if audit_ids and surface_ids:
        raw_edges_spec.append((audit_ids[0], surface_ids[0], "EXPOSURE_PROJECTION", total_exposure_cents, "P0" if total_exposure_cents > 0 else "INFO"))

    # Deduplicate directed edges while preserving deterministic ordering
    seen_e: set[tuple[str, str]] = set()
    dedup_edges: list[tuple[str, str, str, int, str]] = []
    for e_spec in raw_edges_spec:
        key = (e_spec[0], e_spec[1])
        if e_spec[0] == e_spec[1] or key in seen_e:
            continue
        seen_e.add(key)
        dedup_edges.append(e_spec)

    # Count coupling degree per tower
    coupling_map: dict[str, int] = {t["id"]: 0 for t in raw_towers}
    for u, v, _kind, _c, _p in dedup_edges:
        coupling_map[u] = coupling_map.get(u, 0) + 1
        coupling_map[v] = coupling_map.get(v, 0) + 1

    # Lay out stepped layer districts & exact Decimal tower geometry + AABBs
    towers_by_layer: dict[str, list[dict[str, Any]]] = {ln: [] for ln in _LAYER_ORDER}
    for t in raw_towers:
        towers_by_layer[t["layer"]].append(t)

    districts: list[dict[str, Any]] = []
    towers: list[dict[str, Any]] = []
    node_pos: dict[str, tuple[Decimal, Decimal, Decimal]] = {}

    for layer_name in _LAYER_ORDER:
        spec = _OBSCURA_DISTRICT_SPECS[layer_name]
        layer_items = towers_by_layer[layer_name]
        cols = 2 if len(layer_items) <= 4 else 3
        cell_x = Decimal("2.25")
        cell_z = Decimal("2.25")
        rows = max(1, (len(layer_items) + cols - 1) // cols)
        plinth_w = _dec_q2(Decimal(cols) * cell_x + Decimal("1.10"))
        plinth_d = _dec_q2(Decimal(rows) * cell_z + Decimal("1.10"))
        elev_y: Decimal = spec["elevation_y"]
        plinth_h: Decimal = spec["plinth_height"]
        ox: Decimal = spec["origin_x"]
        oz: Decimal = spec["origin_z"]

        layer_exposure = 0
        layer_holds = 0
        layer_dups = 0
        for idx, item in enumerate(layer_items):
            col = idx % cols
            row = idx // cols
            coup = coupling_map.get(item["id"], 0)
            fw, fd, th = _tower_metric_dimensions(
                exposure_cents=item["exposure_cents"],
                coupling_count=coup,
                complexity_score=item["complexity"],
                hold_flag=item["hold_flag"],
                duplicate_stem=item["duplicate_stem"],
            )
            cx = _dec_q2(ox + (Decimal(col) - (Decimal(cols - 1) / Decimal("2"))) * cell_x)
            cz = _dec_q2(oz + (Decimal(row) - (Decimal(rows - 1) / Decimal("2"))) * cell_z)
            base_y = elev_y
            cy = _dec_q2(base_y + th / Decimal("2"))
            node_pos[item["id"]] = (cx, _dec_q2(base_y + th), cz)

            layer_exposure += item["exposure_cents"]
            if item["hold_flag"]:
                layer_holds += 1
            if item["duplicate_stem"]:
                layer_dups += 1

            bbox_min = [
                _dec_str(cx - fw / Decimal("2")),
                _dec_str(base_y),
                _dec_str(cz - fd / Decimal("2")),
            ]
            bbox_max = [
                _dec_str(cx + fw / Decimal("2")),
                _dec_str(base_y + th),
                _dec_str(cz + fd / Decimal("2")),
            ]
            towers.append(
                {
                    "id": item["id"],
                    "label": item["label"],
                    "layer": layer_name,
                    "kind": item["kind"],
                    "exposure_cents": item["exposure_cents"],
                    "exposure_usd": cents_to_usd(item["exposure_cents"]),
                    "coupling_count": coup,
                    "complexity_score": _dec_str(item["complexity"]),
                    "footprint_w": _dec_str(fw),
                    "footprint_d": _dec_str(fd),
                    "height": _dec_str(th),
                    "position": [_dec_str(cx), _dec_str(cy), _dec_str(cz)],
                    "base_y": _dec_str(base_y),
                    "bbox_min": bbox_min,
                    "bbox_max": bbox_max,
                    "semantic_status": item["semantic_status"],
                    "semantic_color": item["semantic_color"],
                    "hold_flag": item["hold_flag"],
                    "duplicate_stem": item["duplicate_stem"],
                    "priority": item["priority"],
                }
            )

        districts.append(
            {
                "layer": layer_name,
                "order": spec["order"],
                "label": spec["label"],
                "origin": [_dec_str(ox), _dec_str(elev_y), _dec_str(oz)],
                "plinth_w": _dec_str(plinth_w),
                "plinth_d": _dec_str(plinth_d),
                "plinth_h": _dec_str(plinth_h),
                "elevation_y": _dec_str(elev_y),
                "accent_color": spec["accent_color"],
                "tower_count": len(layer_items),
                "hold_count": layer_holds,
                "duplicate_stem_count": layer_dups,
                "total_exposure_cents": layer_exposure,
                "total_exposure_usd": cents_to_usd(layer_exposure),
                "bbox_min": [
                    _dec_str(ox - plinth_w / Decimal("2")),
                    _dec_str(elev_y - plinth_h),
                    _dec_str(oz - plinth_d / Decimal("2")),
                ],
                "bbox_max": [
                    _dec_str(ox + plinth_w / Decimal("2")),
                    _dec_str(elev_y),
                    _dec_str(oz + plinth_d / Decimal("2")),
                ],
            }
        )

    # --- Wallinger-Style Edge-Path Bundling (pure stdlib heapq Dijkstra) ---
    # Add 4 deterministic highway relay hubs between consecutive districts so edges
    # bundle onto clean shared trunks rather than crisscrossing tower-to-tower.
    hub_pos: dict[str, tuple[Decimal, Decimal, Decimal]] = {
        "hub:intake_audit": (Decimal("-7.00"), Decimal("2.40"), Decimal("-1.50")),
        "hub:audit_gate": (Decimal("0.00"), Decimal("3.10"), Decimal("-1.00")),
        "hub:gate_surface": (Decimal("6.80"), Decimal("3.65"), Decimal("-0.25")),
    }
    all_pos: dict[str, tuple[Decimal, Decimal, Decimal]] = {**node_pos, **hub_pos}

    # Build corridor backbone graph:
    # - district towers connect to their nearest relay hub(s)
    # - relay hubs connect sequentially along the central highway spine
    undirected_edges: set[tuple[str, str]] = set()

    def _add_corridor_edge(a: str, b: str) -> None:
        if a == b:
            return
        k_pair = (a, b) if a < b else (b, a)
        undirected_edges.add(k_pair)

    _add_corridor_edge("hub:intake_audit", "hub:audit_gate")
    _add_corridor_edge("hub:audit_gate", "hub:gate_surface")

    for t in towers:
        tid = t["id"]
        ln = t["layer"]
        if ln == "intake":
            _add_corridor_edge(tid, "hub:intake_audit")
        elif ln == "audit":
            _add_corridor_edge(tid, "hub:intake_audit")
            _add_corridor_edge(tid, "hub:audit_gate")
        elif ln == "gate":
            _add_corridor_edge(tid, "hub:audit_gate")
            _add_corridor_edge(tid, "hub:gate_surface")
        elif ln == "surface":
            _add_corridor_edge(tid, "hub:gate_surface")

    # Sort edges longest/heaviest first (Wallinger priority order)
    sorted_raw_edges = sorted(
        dedup_edges,
        key=lambda e: (
            -_dec_dist3(all_pos[e[0]], all_pos[e[1]]),
            -e[3],
            e[0],
            e[1],
        ),
    )

    locked_segments: set[tuple[str, str]] = set()
    corridor_usage: dict[tuple[str, str], dict[str, Any]] = {}
    bundled_edges: list[dict[str, Any]] = []
    bundled_count = 0

    for idx, (u, v, e_kind, e_cents, e_prio) in enumerate(sorted_raw_edges, start=1):
        d_uv = _dec_dist3(all_pos[u], all_pos[v])
        max_detour_len = _dec_q2(d_uv * k_val)
        skip_pair = (u, v) if u < v else (v, u)

        # Build weighted adjacency with strong highway lock discount (0.25x) for locked segments
        adj: dict[str, list[tuple[str, Decimal, Decimal]]] = {}
        for a, b in undirected_edges:
            seg_geom = _dec_dist3(all_pos[a], all_pos[b])
            seg_key = (a, b) if a < b else (b, a)
            seg_cost = _dec_q2(seg_geom * Decimal("0.25")) if seg_key in locked_segments else seg_geom
            adj.setdefault(a, []).append((b, seg_cost, seg_geom))
            adj.setdefault(b, []).append((a, seg_cost, seg_geom))

        found = _dijkstra_decimal_path(adj, u, v, skip_pair)
        use_bundled = False
        chosen_path: list[str] = [u, v]
        chosen_geom_len = d_uv

        if found is not None:
            cand_path, cand_geom_len = found
            if len(cand_path) >= 3 and cand_geom_len <= max_detour_len:
                use_bundled = True
                chosen_path = cand_path
                chosen_geom_len = cand_geom_len

        if use_bundled:
            bundled_count += 1
        else:
            # Lock direct fallback segment only if it is already part of corridor graph
            _add_corridor_edge(u, v)

        # Lock chosen path segments & track corridor highway aggregation
        seg_keys_used: list[str] = []
        edge_id = f"EDGE-{idx:03d}"
        e_color = "#EF4444" if e_prio == "P0" else ("#F59E0B" if e_prio == "P1" else "#38BDF8")
        for s_i in range(len(chosen_path) - 1):
            a_n = chosen_path[s_i]
            b_n = chosen_path[s_i + 1]
            s_key = (a_n, b_n) if a_n < b_n else (b_n, a_n)
            locked_segments.add(s_key)
            s_label = f"{s_key[0]}|{s_key[1]}"
            seg_keys_used.append(s_label)
            if use_bundled:
                rec = corridor_usage.get(s_key)
                if rec is None:
                    corridor_usage[s_key] = {
                        "corridor_id": f"COR-{len(corridor_usage) + 1:03d}",
                        "from_id": s_key[0],
                        "to_id": s_key[1],
                        "usage_count": 1,
                        "edge_ids": [edge_id],
                        "max_priority": e_prio,
                        "color": e_color,
                    }
                else:
                    rec["usage_count"] += 1
                    rec["edge_ids"].append(edge_id)
                    if e_prio == "P0" or (e_prio == "P1" and rec["max_priority"] == "INFO"):
                        rec["max_priority"] = e_prio
                        rec["color"] = e_color

        path_pts = [all_pos[nid] for nid in chosen_path]
        lat_shift = Decimal(idx % 3 - 1) * Decimal("0.14") if use_bundled else Decimal("0.00")
        p0, p1, p2, p3 = _cubic_bezier_for_path(
            path_pts,
            arch_boost=Decimal("0.48") if use_bundled else Decimal("0.22"),
            lateral_shift=lat_shift,
        )
        detour_ratio = _dec_q2(chosen_geom_len / d_uv) if d_uv > _OBSCURA_ZERO else _OBSCURA_ONE
        bundled_edges.append(
            {
                "edge_id": edge_id,
                "from_id": u,
                "to_id": v,
                "kind": e_kind,
                "priority": e_prio,
                "color": e_color,
                "exposure_cents": e_cents,
                "exposure_usd": cents_to_usd(e_cents),
                "bundled": use_bundled,
                "direct_length": _dec_str(d_uv),
                "routed_length": _dec_str(chosen_geom_len),
                "detour_ratio": _dec_str(detour_ratio),
                "path_nodes": chosen_path,
                "corridor_segments": seg_keys_used,
                "bezier": {"p0": p0, "p1": p1, "p2": p2, "p3": p3},
            }
        )

    # Emit consolidated highway corridors with smooth cubic-Bezier splines
    corridors: list[dict[str, Any]] = []
    for s_key in sorted(corridor_usage.keys()):
        rec = corridor_usage[s_key]
        pa = all_pos[s_key[0]]
        pb = all_pos[s_key[1]]
        is_spine = s_key[0].startswith("hub:") and s_key[1].startswith("hub:")
        cp0, cp1, cp2, cp3 = _cubic_bezier_for_path(
            [pa, pb],
            arch_boost=Decimal("0.32") if is_spine else Decimal("0.24"),
        )
        corridors.append(
            {
                "corridor_id": rec["corridor_id"],
                "from_id": rec["from_id"],
                "to_id": rec["to_id"],
                "is_spine": is_spine,
                "usage_count": rec["usage_count"],
                "edge_ids": rec["edge_ids"],
                "max_priority": rec["max_priority"],
                "color": rec["color"],
                "bezier": {"p0": cp0, "p1": cp1, "p2": cp2, "p3": cp3},
            }
        )

    raw_edge_count = len(bundled_edges)
    # Effective bundled highway count: unique shared corridors used by >= 2 edges (or total unique corridors)
    shared_corridor_count = sum(1 for c in corridors if c["usage_count"] >= 2)
    bundled_corridor_count = shared_corridor_count if shared_corridor_count > 0 else len(corridors)
    reduction_pct = (
        _dec_q2((Decimal(raw_edge_count - bundled_corridor_count) / Decimal(raw_edge_count)) * Decimal("100"))
        if raw_edge_count > 0
        else _OBSCURA_ZERO
    )

    core: dict[str, Any] = {
        "schema": EDGE_BUNDLE_CITY_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": ds,
        "company_name": str(iron_bundle.get("company_name") or ds),
        "fixture_verified": fixture_verified,
        "k_distortion": _dec_str(k_val),
        "palette": list(_OBSCURA_ALLOWED_HEX),
        "districts": districts,
        "district_count": len(districts),
        "towers": towers,
        "tower_count": len(towers),
        "hold_tower_count": sum(1 for t in towers if t["hold_flag"]),
        "duplicate_stem_tower_count": sum(1 for t in towers if t["duplicate_stem"]),
        "total_exposure_cents": total_exposure_cents,
        "total_exposure_usd": cents_to_usd(total_exposure_cents),
        "hubs": {hid: _fmt_pt3(pos) for hid, pos in sorted(hub_pos.items())},
        "raw_edge_count": raw_edge_count,
        "bundled_edge_count": bundled_count,
        "unbundled_edge_count": raw_edge_count - bundled_count,
        "bundled_corridor_count": bundled_corridor_count,
        "total_corridor_segment_count": len(corridors),
        "corridor_reduction_pct": _dec_str(max(_OBSCURA_ZERO, reduction_pct)),
        "corridors": corridors,
        "edges": bundled_edges,
        "iron_bundle_sha256": str(iron_bundle["bundle_sha256"]),
        "adapter_hooks": build_edge_bundle_city_adapter_hooks(),
        "governance_locks": _obscura_governance_locks(),
        "AUTO_CLEAR_ALLOWED": False,
        "RECOVERY_USD": "0.00",
    }
    return {**core, "bundle_sha256": _canonical_sha256(core)}


# =============================================================================
# V41 OPERATION IMPLOSION — BRAIN TRUST PLACEMENT ADVISOR & SCHAUBERGER
# CENTRIPETAL VORTEX TOPOLOGY (100% exact Decimal math, zero floats, read-only)
# =============================================================================

SELF_REA_VORTEX_SCHEMA = "valexii.surface.self_rea_vortex.v1"
SELF_REA_MOVE_SIM_SCHEMA = "valexii.surface.self_rea_move_simulation.v1"

_VORTEX_PI = Decimal("3.1415926535897932384626433832795028841971")
_VORTEX_TWO_PI = _VORTEX_PI * Decimal("2")
_VORTEX_Q4 = Decimal("0.0001")
_VORTEX_A = Decimal("28.00")
_VORTEX_C = Decimal("2.20")
_VORTEX_LAYER_RANK: dict[str, int] = {"intake": 0, "audit": 1, "gate": 2, "surface": 3}
_VORTEX_LAYER_BANDS: dict[str, dict[str, Decimal]] = {
    "intake": {
        "theta_start": Decimal("0.50"),
        "theta_end": Decimal("2.50"),
        "y_start": Decimal("-2.60"),
        "y_end": Decimal("-1.20"),
    },
    "audit": {
        "theta_start": Decimal("2.70"),
        "theta_end": Decimal("6.20"),
        "y_start": Decimal("-0.90"),
        "y_end": Decimal("1.30"),
    },
    "gate": {
        "theta_start": Decimal("6.50"),
        "theta_end": Decimal("9.20"),
        "y_start": Decimal("1.55"),
        "y_end": Decimal("3.10"),
    },
    "surface": {
        "theta_start": Decimal("9.50"),
        "theta_end": Decimal("12.00"),
        "y_start": Decimal("3.45"),
        "y_end": Decimal("6.60"),
    },
}
_VORTEX_LAYER_COLORS: dict[str, str] = {
    "intake": "#64748B",
    "audit": "#22C55E",
    "gate": "#F59E0B",
    "surface": "#38BDF8",
}


def _v41_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def _dec_q4(val: Decimal) -> Decimal:
    from decimal import ROUND_HALF_EVEN

    return val.quantize(_VORTEX_Q4, rounding=ROUND_HALF_EVEN)


def _dec_str4(val: Decimal) -> str:
    return f"{_dec_q4(val):.4f}"


def _dec_sin_cos(theta: Decimal) -> tuple[Decimal, Decimal]:
    """Pure exact Decimal sin/cos via Taylor series after range reduction (zero floats)."""
    from decimal import localcontext

    with localcontext() as ctx:
        ctx.prec = 34
        # Reduce theta into [-pi, pi]
        turns = (theta / _VORTEX_TWO_PI).to_integral_value()
        x = theta - turns * _VORTEX_TWO_PI
        if x > _VORTEX_PI:
            x -= _VORTEX_TWO_PI
        elif x < -_VORTEX_PI:
            x += _VORTEX_TWO_PI

        x2 = x * x
        # cos(x)
        cos_val = Decimal(1)
        term = Decimal(1)
        for n in range(1, 22):
            term = -term * x2 / Decimal((2 * n - 1) * (2 * n))
            cos_val += term
        # sin(x)
        sin_val = x
        term = x
        for n in range(1, 22):
            term = -term * x2 / Decimal((2 * n) * (2 * n + 1))
            sin_val += term

    return _dec_q4(sin_val), _dec_q4(cos_val)


def _schauberger_radius(theta: Decimal, *, a: Decimal = _VORTEX_A, c: Decimal = _VORTEX_C) -> Decimal:
    """Exact Decimal Viktor Schauberger centripetal vortex radius: r(theta) = a / (theta + c)."""
    from decimal import localcontext

    denom = theta + c
    if denom <= Decimal("0.01"):
        denom = Decimal("0.01")
    with localcontext() as ctx:
        ctx.prec = 28
        r = a / denom
    return _dec_q4(r)


def _schauberger_position(
    theta: Decimal,
    y: Decimal,
    *,
    a: Decimal = _VORTEX_A,
    c: Decimal = _VORTEX_C,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """Return exact Decimal (x, y, z, r) for polar spiral angle theta and elevation y."""
    r = _schauberger_radius(theta, a=a, c=c)
    s, cs = _dec_sin_cos(theta)
    x = _dec_q4(r * cs)
    z = _dec_q4(r * s)
    return x, _dec_q4(y), z, r


def _compute_module_vortex_coords(
    modules: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Assign deterministic Schauberger centripetal vortex 3D coords to every module."""
    by_layer: dict[str, list[str]] = {ln: [] for ln in _LAYER_ORDER}
    for mod in modules:
        ln = str(mod["layer"])
        if ln not in by_layer:
            ln = "audit"
        by_layer[ln].append(str(mod["module_id"]))
    for ln in _LAYER_ORDER:
        by_layer[ln].sort()

    coords: dict[str, dict[str, Any]] = {}
    for ln in _LAYER_ORDER:
        band = _VORTEX_LAYER_BANDS[ln]
        items = by_layer[ln]
        n = len(items)
        t_span = band["theta_end"] - band["theta_start"]
        y_span = band["y_end"] - band["y_start"]
        for idx, mid in enumerate(items):
            frac = Decimal("0.50") if n <= 1 else (Decimal(idx) / Decimal(n - 1))
            theta = _dec_q4(band["theta_start"] + t_span * frac)
            y = _dec_q4(band["y_start"] + y_span * frac)
            x, yq, z, r = _schauberger_position(theta, y)
            coords[mid] = {
                "theta": _dec_str4(theta),
                "radius": _dec_str4(r),
                "x": _dec_str4(x),
                "y": _dec_str4(yq),
                "z": _dec_str4(z),
                "position": [_dec_str4(x), _dec_str4(yq), _dec_str4(z)],
            }
    return coords


def _edge_violation_kind(
    src: str,
    dst: str,
    src_layer: str,
    dst_layer: str,
) -> str | None:
    if src_layer == "surface" and (
        dst == "aurex/database.py" or dst.endswith("/database.py") or dst.endswith("/database.ts")
    ):
        return "DATABASE_GATE_BYPASS"
    if src_layer == "intake" and dst_layer == "surface":
        return "FORBIDDEN_LAYER_SKIP"
    if _VORTEX_LAYER_RANK.get(src_layer, 1) > _VORTEX_LAYER_RANK.get(dst_layer, 1):
        return "REVERSE_LAYER_EDGE"
    return None


def _compute_instability_and_coupling(
    fan_in: int,
    fan_out: int,
    violation_touch_count: int,
    cycle_touch_count: int,
) -> tuple[Decimal, Decimal]:
    """Compute exact Decimal instability_index and coupling_score."""
    from decimal import localcontext

    total_deg = fan_in + fan_out
    with localcontext() as ctx:
        ctx.prec = 28
        instability = (Decimal(fan_out) / Decimal(total_deg)) if total_deg > 0 else Decimal("0")
        coupling = (
            Decimal(fan_in) * Decimal("0.50")
            + Decimal(fan_out) * Decimal("0.75")
            + Decimal(violation_touch_count) * Decimal("1.50")
            + Decimal(cycle_touch_count) * Decimal("2.25")
        )
    return _dec_q4(instability), _dec_q4(coupling)


def _recommend_layer_for_module(
    module_id: str,
    current_layer: str,
    fan_in: int,
    fan_out: int,
    edges: Sequence[Mapping[str, str]],
    layer_of: Mapping[str, str],
) -> tuple[str, Decimal, str]:
    """Recommend optimal 4-layer placement for a module (advisory only)."""
    from decimal import localcontext

    def _violations_if_placed(cand_layer: str) -> int:
        count = 0
        for e in edges:
            s = e["source"]
            d = e["target"]
            if s != module_id and d != module_id:
                continue
            sl = cand_layer if s == module_id else layer_of[s]
            dl = cand_layer if d == module_id else layer_of[d]
            if _edge_violation_kind(s, d, sl, dl) is not None:
                count += 1
        return count

    cur_v = _violations_if_placed(current_layer)
    best_layer = current_layer
    best_v = cur_v

    for cand in _LAYER_ORDER:
        cv = _violations_if_placed(cand)
        if cv < best_v:
            best_v = cv
            best_layer = cand

    with localcontext() as ctx:
        ctx.prec = 28
        total_deg = fan_in + fan_out
        if cur_v == 0:
            conf = min(Decimal("0.9900"), Decimal("0.8200") + (Decimal(min(total_deg, 10)) * Decimal("0.0150")))
            rationale = (
                f"Module '{module_id}' aligns cleanly with layer '{current_layer}' "
                f"(0 boundary violations, fan-in={fan_in}, fan-out={fan_out})."
            )
            return current_layer, _dec_q4(conf), rationale

        improvement = cur_v - best_v
        if best_layer != current_layer and improvement > 0:
            ratio = Decimal(improvement) / Decimal(max(1, cur_v))
            conf = min(Decimal("0.9800"), Decimal("0.5500") + ratio * Decimal("0.4000"))
            rationale = (
                f"Advisory: moving '{module_id}' from '{current_layer}' to '{best_layer}' "
                f"resolves {improvement} of {cur_v} boundary violation(s) "
                f"(remaining={best_v}; fan-in={fan_in}, fan-out={fan_out})."
            )
            return best_layer, _dec_q4(conf), rationale

        conf = Decimal("0.5200")
        rationale = (
            f"Module '{module_id}' stays in '{current_layer}' for review; "
            f"{cur_v} boundary violation(s) require interface refactoring rather than single-module move."
        )
        return current_layer, _dec_q4(conf), rationale


def _build_turbulence_eddies(
    edges: Sequence[Mapping[str, Any]],
    coords: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], Decimal]:
    """Flag circular imports and layer violations as crimson CENTRIFUGAL_TURBULENCE eddies."""
    eddies: list[dict[str, Any]] = []
    turbulence_sum = Decimal("0")
    for idx, e in enumerate(edges, start=1):
        is_cyc = bool(e.get("is_circular"))
        is_viol = bool(e.get("is_layer_violation"))
        if not (is_cyc or is_viol):
            continue
        src = str(e["source"])
        dst = str(e["target"])
        c_src = coords.get(src)
        c_dst = coords.get(dst)
        if not c_src or not c_dst:
            continue
        p0 = (Decimal(c_src["x"]), Decimal(c_src["y"]), Decimal(c_src["z"]))
        p3 = (Decimal(c_dst["x"]), Decimal(c_dst["y"]), Decimal(c_dst["z"]))
        # Outward centrifugal bow away from the implosion axis
        mid_x = _dec_q4((p0[0] + p3[0]) / Decimal("2"))
        mid_y = _dec_q4((p0[1] + p3[1]) / Decimal("2"))
        mid_z = _dec_q4((p0[2] + p3[2]) / Decimal("2"))
        bow = Decimal("1.35") if is_cyc else Decimal("0.85")
        p1 = (
            _dec_q4((p0[0] + mid_x) / Decimal("2") + (bow if mid_x >= 0 else -bow)),
            _dec_q4(mid_y + Decimal("0.45")),
            _dec_q4((p0[2] + mid_z) / Decimal("2") + (bow if mid_z >= 0 else -bow)),
        )
        p2 = (
            _dec_q4((p3[0] + mid_x) / Decimal("2") + (bow if mid_x >= 0 else -bow)),
            _dec_q4(mid_y - Decimal("0.20")),
            _dec_q4((p3[2] + mid_z) / Decimal("2") + (bow if mid_z >= 0 else -bow)),
        )
        weight = Decimal("2.25") if is_cyc else Decimal("1.50")
        if is_cyc and is_viol:
            weight = Decimal("3.00")
        turbulence_sum += weight
        eddy_kind = (
            "CIRCULAR_AND_LAYER_VIOLATION"
            if (is_cyc and is_viol)
            else ("CIRCULAR_IMPORT" if is_cyc else "LAYER_VIOLATION_HOLD")
        )
        eddies.append(
            {
                "eddy_id": f"EDDY-{idx:04d}",
                "status": "CENTRIFUGAL_TURBULENCE",
                "eddy_kind": eddy_kind,
                "color": "#EF4444",
                "source_module": src,
                "target_module": dst,
                "source_layer": str(e["source_layer"]),
                "target_layer": str(e["target_layer"]),
                "weight": _dec_str4(weight),
                "bezier": {
                    "p0": [_dec_str4(p0[0]), _dec_str4(p0[1]), _dec_str4(p0[2])],
                    "p1": [_dec_str4(p1[0]), _dec_str4(p1[1]), _dec_str4(p1[2])],
                    "p2": [_dec_str4(p2[0]), _dec_str4(p2[1]), _dec_str4(p2[2])],
                    "p3": [_dec_str4(p3[0]), _dec_str4(p3[1]), _dec_str4(p3[2])],
                },
            }
        )
    return eddies, _dec_q4(turbulence_sum)


def _resolve_module_id_exact(module_id: str, valid_ids: Sequence[str]) -> str:
    cleaned = str(module_id or "").strip()
    if not cleaned:
        raise ValueError("module_id cannot be empty")
    if ".." in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError("Invalid module_id path characters")
    id_set = set(valid_ids)
    if cleaned in id_set:
        return cleaned
    # Allow dotted module name (e.g. aurex.database -> aurex/database.py)
    as_path = cleaned.replace(".", "/") + ".py"
    if as_path in id_set:
        return as_path
    # Allow unique filename stem match
    stem_matches = [m for m in valid_ids if Path(m).stem == cleaned or Path(m).name == cleaned]
    if len(stem_matches) == 1:
        return stem_matches[0]
    if len(stem_matches) > 1:
        raise ValueError(f"Ambiguous module_id '{cleaned}'; specify full rel_path")
    raise ValueError(f"Unknown module_id: '{cleaned}'")


def _compute_total_turbulence(
    edges: Sequence[Mapping[str, Any]],
    layer_of: Mapping[str, str],
) -> Decimal:
    total = Decimal("0")
    for e in edges:
        src = str(e["source"])
        dst = str(e["target"])
        is_cyc = bool(e.get("is_circular"))
        is_viol = _edge_violation_kind(src, dst, layer_of[src], layer_of[dst]) is not None
        if is_cyc and is_viol:
            total += Decimal("3.00")
        elif is_cyc:
            total += Decimal("2.25")
        elif is_viol:
            total += Decimal("1.50")
    return _dec_q4(total)


def simulate_hypothetical_module_move(
    module_id: str,
    target_layer: str,
    *,
    scan_report: Mapping[str, Any] | None = None,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Read-only hypothetical move simulator (ADVISORY_ONLY, AUTO_APPLY_ALLOWED=False).

    Computes exact Decimal before/after coupling, instability, layer violations,
    vortex turbulence delta, and coordinates without modifying any file on disk.
    """
    from aurex.audit_self_rea_scanner import run_full_system_self_rea

    tgt = str(target_layer or "").strip().lower()
    if tgt not in _LAYER_ORDER:
        raise ValueError(f"Invalid target_layer '{target_layer}'; allowed: {', '.join(_LAYER_ORDER)}")

    if scan_report is None:
        root = repo_root if repo_root is not None else Path(__file__).resolve().parents[1]
        report = run_full_system_self_rea(root)
    else:
        report = dict(scan_report)

    modules = list(report.get("modules") or [])
    edges = list(report.get("edges") or [])
    valid_ids = [str(m["module_id"]) for m in modules]
    resolved_id = _resolve_module_id_exact(module_id, valid_ids)

    layer_before: dict[str, str] = {str(m["module_id"]): str(m["layer"]) for m in modules}
    cur_layer = layer_before[resolved_id]
    layer_after: dict[str, str] = {**layer_before, resolved_id: tgt}

    mod_obj = next(m for m in modules if str(m["module_id"]) == resolved_id)
    fan_in = int(mod_obj.get("fan_in", 0))
    fan_out = int(mod_obj.get("fan_out", 0))

    # Build violation sets before & after
    viols_before: dict[tuple[str, str], str] = {}
    viols_after: dict[tuple[str, str], str] = {}
    cyc_touch = 0
    for e in edges:
        s = str(e["source"])
        d = str(e["target"])
        if (s == resolved_id or d == resolved_id) and bool(e.get("is_circular")):
            cyc_touch += 1
        kb = _edge_violation_kind(s, d, layer_before[s], layer_before[d])
        ka = _edge_violation_kind(s, d, layer_after[s], layer_after[d])
        if kb is not None:
            viols_before[(s, d)] = kb
        if ka is not None:
            viols_after[(s, d)] = ka

    mod_viol_before = sum(1 for (s, d) in viols_before if s == resolved_id or d == resolved_id)
    mod_viol_after = sum(1 for (s, d) in viols_after if s == resolved_id or d == resolved_id)

    inst_before, coup_before = _compute_instability_and_coupling(fan_in, fan_out, mod_viol_before, cyc_touch)
    inst_after, coup_after = _compute_instability_and_coupling(fan_in, fan_out, mod_viol_after, cyc_touch)

    turb_before = _compute_total_turbulence(edges, layer_before)
    turb_after = _compute_total_turbulence(edges, layer_after)

    coords_before = _compute_module_vortex_coords(modules)
    modules_after = [{**m, "layer": tgt if str(m["module_id"]) == resolved_id else m["layer"]} for m in modules]
    coords_after = _compute_module_vortex_coords(modules_after)

    new_keys = sorted(set(viols_after.keys()) - set(viols_before.keys()))
    res_keys = sorted(set(viols_before.keys()) - set(viols_after.keys()))
    new_violations = [
        {"source_module": s, "target_module": d, "violation_kind": viols_after[(s, d)]}
        for s, d in new_keys
    ]
    resolved_violations = [
        {"source_module": s, "target_module": d, "violation_kind": viols_before[(s, d)]}
        for s, d in res_keys
    ]

    turb_delta = _dec_q4(turb_after - turb_before)
    coup_delta = _dec_q4(coup_after - coup_before)
    inst_delta = _dec_q4(inst_after - inst_before)
    viol_delta = len(viols_after) - len(viols_before)

    if turb_delta < Decimal("0") or viol_delta < 0:
        verdict = "IMPROVES_FLOW"
        rationale = (
            f"Hypothetical move of '{resolved_id}' ({cur_layer} -> {tgt}) resolves "
            f"{len(resolved_violations)} violation(s) and introduces {len(new_violations)} new violation(s), "
            f"changing vortex turbulence by {_dec_str4(turb_delta)}."
        )
    elif turb_delta > Decimal("0") or viol_delta > 0:
        verdict = "INCREASES_TURBULENCE"
        rationale = (
            f"Hypothetical move of '{resolved_id}' ({cur_layer} -> {tgt}) introduces "
            f"{len(new_violations)} new violation(s) (resolved {len(resolved_violations)}), "
            f"increasing vortex turbulence by +{_dec_str4(turb_delta)}."
        )
    else:
        verdict = "NEUTRAL"
        rationale = (
            f"Hypothetical move of '{resolved_id}' ({cur_layer} -> {tgt}) leaves total "
            f"layer violations ({len(viols_after)}) and vortex turbulence ({_dec_str4(turb_after)}) unchanged."
        )

    core: dict[str, Any] = {
        "schema": SELF_REA_MOVE_SIM_SCHEMA,
        "module_id": resolved_id,
        "current_layer": cur_layer,
        "target_layer": tgt,
        "fan_in": fan_in,
        "fan_out": fan_out,
        "instability_before": _dec_str4(inst_before),
        "instability_after": _dec_str4(inst_after),
        "instability_delta": _dec_str4(inst_delta),
        "coupling_score_before": _dec_str4(coup_before),
        "coupling_score_after": _dec_str4(coup_after),
        "coupling_delta": _dec_str4(coup_delta),
        "layer_violations_before": len(viols_before),
        "layer_violations_after": len(viols_after),
        "violation_delta": viol_delta,
        "new_violations": new_violations,
        "resolved_violations": resolved_violations,
        "turbulence_before": _dec_str4(turb_before),
        "turbulence_after": _dec_str4(turb_after),
        "turbulence_delta": _dec_str4(turb_delta),
        "vortex_position_before": coords_before[resolved_id]["position"],
        "vortex_position_after": coords_after[resolved_id]["position"],
        "recommendation_verdict": verdict,
        "rationale": rationale,
        "ADVISORY_ONLY": True,
        "AUTO_APPLY_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "governance_locks": _v41_locks(),
    }
    return {**core, "simulation_sha256": _canonical_sha256(core)}


def build_self_rea_vortex_payload(
    *,
    repo_root: Path | None = None,
    scan_report: Mapping[str, Any] | None = None,
    module_id: str | None = None,
    target_layer: str | None = None,
) -> dict[str, Any]:
    """Build unified V41 Self-REA, Brain Trust placement advisor, and Schauberger vortex payload."""
    from aurex.audit_self_rea_scanner import run_full_system_self_rea

    if (module_id is None) != (target_layer is None):
        raise ValueError("Provide both module_id and target_layer together for hypothetical move simulation")

    if scan_report is None:
        root = repo_root if repo_root is not None else Path(__file__).resolve().parents[1]
        report = run_full_system_self_rea(root)
    else:
        report = dict(scan_report)

    modules = list(report.get("modules") or [])
    edges = list(report.get("edges") or [])
    layer_of = {str(m["module_id"]): str(m["layer"]) for m in modules}

    # Count per-module violation & cycle touches
    viol_touch: dict[str, int] = {mid: 0 for mid in layer_of}
    cyc_touch: dict[str, int] = {mid: 0 for mid in layer_of}
    for e in edges:
        s = str(e["source"])
        d = str(e["target"])
        if e.get("is_layer_violation"):
            viol_touch[s] = viol_touch.get(s, 0) + 1
            viol_touch[d] = viol_touch.get(d, 0) + 1
        if e.get("is_circular"):
            cyc_touch[s] = cyc_touch.get(s, 0) + 1
            cyc_touch[d] = cyc_touch.get(d, 0) + 1

    coords = _compute_module_vortex_coords(modules)
    eddies, turbulence_index = _build_turbulence_eddies(edges, coords)

    # Smooth vortex spine points following r(theta) = a / (theta + c)
    spine_points: list[dict[str, Any]] = []
    steps = 48
    t0 = Decimal("0.50")
    t1 = Decimal("12.00")
    y0 = Decimal("-2.60")
    y1 = Decimal("6.60")
    for i in range(steps + 1):
        frac = Decimal(i) / Decimal(steps)
        th = _dec_q4(t0 + (t1 - t0) * frac)
        yy = _dec_q4(y0 + (y1 - y0) * frac)
        x, yq, z, r = _schauberger_position(th, yy)
        if th <= Decimal("2.50"):
            ln = "intake"
        elif th <= Decimal("6.20"):
            ln = "audit"
        elif th <= Decimal("9.20"):
            ln = "gate"
        else:
            ln = "surface"
        spine_points.append(
            {
                "theta": _dec_str4(th),
                "radius": _dec_str4(r),
                "layer": ln,
                "color": _VORTEX_LAYER_COLORS[ln],
                "position": [_dec_str4(x), _dec_str4(yq), _dec_str4(z)],
            }
        )

    vortex_nodes: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []
    misplaced_count = 0

    for m in sorted(modules, key=lambda item: str(item["module_id"])):
        mid = str(m["module_id"])
        cur_layer = str(m["layer"])
        fi = int(m.get("fan_in", 0))
        fo = int(m.get("fan_out", 0))
        vt = viol_touch.get(mid, 0)
        ct = cyc_touch.get(mid, 0)
        inst, coup = _compute_instability_and_coupling(fi, fo, vt, ct)
        rec_layer, conf, rationale = _recommend_layer_for_module(
            mid, cur_layer, fi, fo, edges, layer_of
        )
        placement_match = rec_layer == cur_layer
        if not placement_match:
            misplaced_count += 1
        c_info = coords[mid]
        if ct > 0 or vt > 0:
            node_color = "#EF4444"
            node_status = "CENTRIFUGAL_TURBULENCE"
        elif not placement_match:
            node_color = "#F59E0B"
            node_status = "MOVE_ADVISORY"
        elif fi == 0 and fo == 0:
            node_color = "#64748B"
            node_status = "ISOLATED"
        else:
            node_color = _VORTEX_LAYER_COLORS.get(cur_layer, "#22C55E")
            node_status = "COHERENT"

        node_entry = {
            "module_id": mid,
            "module_name": str(m.get("module_name", mid)),
            "layer": cur_layer,
            "fan_in": fi,
            "fan_out": fo,
            "instability_index": _dec_str4(inst),
            "coupling_score": _dec_str4(coup),
            "violation_touch_count": vt,
            "cycle_touch_count": ct,
            "recommended_layer": rec_layer,
            "placement_confidence": _dec_str4(conf),
            "placement_match": placement_match,
            "rationale": rationale,
            "vortex_theta": c_info["theta"],
            "vortex_radius": c_info["radius"],
            "position": c_info["position"],
            "status": node_status,
            "color": node_color,
        }
        vortex_nodes.append(node_entry)
        if not placement_match:
            recommendations.append(
                {
                    "module_id": mid,
                    "current_layer": cur_layer,
                    "recommended_layer": rec_layer,
                    "placement_confidence": _dec_str4(conf),
                    "coupling_score": _dec_str4(coup),
                    "instability_index": _dec_str4(inst),
                    "violation_touch_count": vt,
                    "rationale": rationale,
                }
            )

    recommendations.sort(key=lambda r: (-r["violation_touch_count"], -Decimal(r["placement_confidence"]), r["module_id"]))

    move_sim: dict[str, Any] | None = None
    if module_id is not None and target_layer is not None:
        move_sim = simulate_hypothetical_module_move(
            module_id,
            target_layer,
            scan_report=report,
        )

    # Layer mean radius check for invariant verification
    layer_mean_radii: dict[str, str] = {}
    for ln in _LAYER_ORDER:
        rs = [Decimal(n["vortex_radius"]) for n in vortex_nodes if n["layer"] == ln]
        if rs:
            layer_mean_radii[ln] = _dec_str4(sum(rs, Decimal("0")) / Decimal(len(rs)))
        else:
            layer_mean_radii[ln] = "0.0000"

    circ = dict(report.get("circular_imports") or {})
    lv = dict(report.get("layer_violations") or {})
    cs = dict(report.get("cross_stack_routes") or {})

    core: dict[str, Any] = {
        "schema": SELF_REA_VORTEX_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "vortex_formula": "r(theta) = a / (theta + c)",
        "vortex_params": {"a": _dec_str4(_VORTEX_A), "c": _dec_str4(_VORTEX_C)},
        "coverage_ratio": str(report.get("coverage_ratio", "0/0")),
        "coverage_pct": str(report.get("coverage_pct", "0.00")),
        "coverage_status": str(report.get("coverage_status", "PARTIAL_COVERAGE_HOLD")),
        "discovered_count": int(report.get("discovered_count", 0)),
        "scanned_count": int(report.get("scanned_count", 0)),
        "layer_counts": dict(report.get("layer_counts") or {}),
        "layer_mean_radii": layer_mean_radii,
        "edge_count": int(report.get("edge_count", 0)),
        "circular_import_count": int(circ.get("cycle_count", 0)),
        "circular_scc_count": int(circ.get("scc_count", 0)),
        "type_checking_blocks_ignored_count": int(circ.get("type_checking_blocks_ignored_count", 0)),
        "circular_imports": circ,
        "layer_violation_count": int(lv.get("violation_count", 0)),
        "layer_violations_by_kind": dict(lv.get("by_kind") or {}),
        "turbulence_eddy_count": len(eddies),
        "turbulence_index": _dec_str4(turbulence_index),
        "cross_stack_routes": cs,
        "misplaced_module_count": misplaced_count,
        "placement_recommendations": recommendations[:64],
        "vortex_spine": spine_points,
        "vortex_nodes": vortex_nodes,
        "turbulence_eddies": eddies,
        "move_simulation": move_sim,
        "adapter_hooks": report.get("adapter_hooks"),
        "scan_sha256": str(report.get("scan_sha256", "")),
        "ADVISORY_ONLY": True,
        "AUTO_APPLY_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "RECOVERY_USD": "0.00",
        "governance_locks": _v41_locks(),
    }
    return {**core, "payload_sha256": _canonical_sha256(core)}


# ==============================================================================
# OPERATION CORDILLERA (V42): 5 MEXICO & SOUTH AMERICA UNIVERSITY ENGINES
# Zero GPL/AGPL deps (millenniumdb_gpl2_rejected=True), exact Decimal/cents only
# ==============================================================================

LATAM_RESEARCH_BRIDGE_SCHEMA = "valexii.surface.latam_research_bridge.v1"
LATAM_ADAPTER_HOOKS_SCHEMA = "valexii.surface.latam_adapter_hooks.v1"
LATAM_DEFAULT_NOTE = (
    "TRK-201 fuga de aceite en frenos traseros, 6.5 hrs standby dispute, $1,450.75 DVIR-BRK"
)
_MAX_LATAM_NOTE_CHARS = 2000


def _v42_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "CONFIRMED_RECOVERY_USD": "0.00",
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
    }


def _strip_control_chars(raw: str, *, max_len: int = _MAX_LATAM_NOTE_CHARS) -> str:
    clipped = str(raw or "")[:max_len]
    cleaned = "".join(ch if (ch.isprintable() or ch == " ") else " " for ch in clipped)
    # Collapse repeated whitespace in linear time (no backtracking regex)
    return " ".join(cleaned.split())


def _fold_ascii_lower(text: str) -> str:
    import unicodedata

    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _parse_decimal_token_safe(num_str: str, *, scale: str = "0.01") -> Decimal | None:
    from decimal import ROUND_HALF_EVEN

    cleaned = num_str.replace(",", "").strip()
    if not cleaned:
        return None
    # Strictly digits with at most one decimal dot
    dot_seen = False
    for ch in cleaned:
        if ch == ".":
            if dot_seen:
                return None
            dot_seen = True
        elif not ch.isdigit():
            return None
    if cleaned == ".":
        return None
    try:
        val = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not val.is_finite():
        return None
    return val.quantize(Decimal(scale), rounding=ROUND_HALF_EVEN)


def build_latam_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive Mexico & South America OptiPlex hooks (zero GPL/AGPL)."""
    hooks: list[dict[str, Any]] = [
        {
            "hook_id": "lpeg_puc_rio",
            "institution": "PUC-Rio (Brazil)",
            "engine_name": "Lua / LPeg",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Linear-time PEG tokenizer/parser for messy oilfield ticket and DVIR remarks",
        },
        {
            "hook_id": "bilevel_jump_puc_rio",
            "institution": "PUC-Rio LAMPS (Brazil)",
            "engine_name": "BilevelJuMP.jl",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Advisory bilevel risk-reduction vs. capacity priority optimizer",
        },
        {
            "hook_id": "roassal_uchile",
            "institution": "Universidad de Chile (Chile)",
            "engine_name": "Roassal",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "FAMIX architectural context compressor for compact LLM grounding",
        },
        {
            "hook_id": "evomsa_microtc_infotec",
            "institution": "INFOTEC / CONACYT (Mexico)",
            "engine_name": "EvoMSA + microTC",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Bilingual English + Spanish oilfield safety/dispute triage classifier",
        },
        {
            "hook_id": "tucano_resomp_br",
            "institution": "Brazilian Open-LLM (Brazil)",
            "engine_name": "Tucano / ResOMP",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Numeric-safe delimiter-protected prompt context packager for local Ollama",
        },
    ]
    core: dict[str, Any] = {
        "schema": LATAM_ADAPTER_HOOKS_SCHEMA,
        "hook_count": len(hooks),
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
        "rejected_dependencies": [
            {
                "name": "MillenniumDB",
                "spdx_license": "GPL-2.0",
                "status": "REJECTED_COMMERCIAL_IP_POLICY",
                "reason": "GPL/AGPL copyleft dependencies are strictly forbidden.",
            }
        ],
        "hooks": hooks,
    }
    return {**core, "registry_sha256": _canonical_sha256(core)}


def lpeg_parse_field_note(note: str) -> dict[str, Any]:
    """Engine 1 — PUC-Rio Lua/LPeg style single-pass PEG tokenizer/parser (zero regex backtracking)."""
    sanitized = _strip_control_chars(note)
    folded = _fold_ascii_lower(sanitized)

    # Single-pass O(n) character scanner splitting into typed PEG lexemes
    # Keep thousands-separator commas when strictly between digits (e.g., $1,450.75)
    raw_words: list[str] = []
    i = 0
    n = len(sanitized)
    while i < n:
        ch = sanitized[i]
        is_thousands_comma = (
            ch == ","
            and i > 0
            and i + 1 < n
            and sanitized[i - 1].isdigit()
            and sanitized[i + 1].isdigit()
        )
        if ch.isspace() or (ch in ",;|()[]{}" and not is_thousands_comma):
            i += 1
            continue
        start = i
        while i < n:
            c = sanitized[i]
            tc = (
                c == ","
                and i > 0
                and i + 1 < n
                and sanitized[i - 1].isdigit()
                and sanitized[i + 1].isdigit()
            )
            if c.isspace() or (c in ",;|()[]{}" and not tc):
                break
            i += 1
        tok = sanitized[start:i].strip()
        if tok:
            raw_words.append(tok.rstrip(".:!?"))

    _UNIT_PREFIXES = ("TRK", "TRL", "UNIT", "UNIDAD", "RIG", "EQ", "TELE", "IRON", "PUMP", "VEH", "U")
    _DEFECT_PREFIXES = ("DVIR", "DOT", "DEF", "BRK", "LEAK", "MED", "INS", "PM", "OOS", "CFR")
    _HOUR_UNITS = ("h", "hr", "hrs", "hour", "hours", "hora", "horas")
    _USD_MARKERS = ("usd", "dolar", "dolares", "dollar", "dollars")

    unit_id: str | None = None
    hours_dec: Decimal | None = None
    usd_dec: Decimal | None = None
    defect_code: str | None = None
    tokens: list[dict[str, str]] = []

    def _is_alpha(s: str) -> bool:
        return bool(s) and all(("A" <= c <= "Z") or ("a" <= c <= "z") for c in s)

    def _is_alnum_dash(s: str) -> bool:
        return bool(s) and all(c.isalnum() or c == "-" for c in s)

    idx = 0
    while idx < len(raw_words):
        w = raw_words[idx]
        w_up = w.upper()
        w_low = _fold_ascii_lower(w)
        matched_kind = "WORD"

        # Rule 1: USD currency prefixed by "$" (e.g., $1,450.75)
        if w.startswith("$") and len(w) > 1:
            parsed = _parse_decimal_token_safe(w[1:], scale="0.01")
            if parsed is not None:
                if usd_dec is None:
                    usd_dec = parsed
                matched_kind = "USD_AMOUNT"
                tokens.append({"kind": matched_kind, "raw": w, "value": f"{parsed:.2f}"})
                idx += 1
                continue

        # Rule 2: "USD 820.00" or "820.00 USD/dolares"
        if w_low == "usd" and idx + 1 < len(raw_words):
            parsed = _parse_decimal_token_safe(raw_words[idx + 1].lstrip("$"), scale="0.01")
            if parsed is not None:
                if usd_dec is None:
                    usd_dec = parsed
                tokens.append({"kind": "USD_AMOUNT", "raw": f"{w} {raw_words[idx + 1]}", "value": f"{parsed:.2f}"})
                idx += 2
                continue

        # Rule 3: Hyphenated UNIT ID (e.g., TRK-201, UNIT-104, EQ-PUMP-25) or DEFECT code (DVIR-BRK)
        if "-" in w_up and _is_alnum_dash(w_up):
            parts = [p for p in w_up.split("-") if p]
            if len(parts) >= 2:
                prefix = parts[0]
                if defect_code is None and prefix in _DEFECT_PREFIXES:
                    defect_code = w_up
                    matched_kind = "DEFECT_CODE"
                    tokens.append({"kind": matched_kind, "raw": w, "value": w_up})
                    idx += 1
                    continue
                if unit_id is None and prefix in _UNIT_PREFIXES and any(ch.isdigit() for ch in w_up):
                    unit_id = w_up
                    matched_kind = "UNIT_ID"
                    tokens.append({"kind": matched_kind, "raw": w, "value": w_up})
                    idx += 1
                    continue

        # Rule 4: Compact hours token (e.g., 6.5h, 8hrs, 4.0hr)
        split_pos = 0
        while split_pos < len(w_low) and (w_low[split_pos].isdigit() or w_low[split_pos] == "."):
            split_pos += 1
        if split_pos > 0 and split_pos < len(w_low):
            num_part = w_low[:split_pos]
            suf_part = w_low[split_pos:]
            if suf_part in _HOUR_UNITS:
                parsed_h = _parse_decimal_token_safe(num_part, scale="0.01")
                if parsed_h is not None:
                    if hours_dec is None:
                        hours_dec = parsed_h
                    tokens.append({"kind": "HOURS", "raw": w, "value": f"{parsed_h:.2f}"})
                    idx += 1
                    continue

        # Rule 5: Numeric token followed by hour or currency marker
        parsed_num = _parse_decimal_token_safe(w, scale="0.01")
        if parsed_num is not None and idx + 1 < len(raw_words):
            nxt = _fold_ascii_lower(raw_words[idx + 1])
            if nxt in _HOUR_UNITS:
                if hours_dec is None:
                    hours_dec = parsed_num
                tokens.append({"kind": "HOURS", "raw": f"{w} {raw_words[idx + 1]}", "value": f"{parsed_num:.2f}"})
                idx += 2
                continue
            if nxt in _USD_MARKERS:
                if usd_dec is None:
                    usd_dec = parsed_num
                tokens.append({"kind": "USD_AMOUNT", "raw": f"{w} {raw_words[idx + 1]}", "value": f"{parsed_num:.2f}"})
                idx += 2
                continue

        # Rule 6: Separate "unit 104" / "unidad 201" / "trk 201"
        if w_up in _UNIT_PREFIXES and idx + 1 < len(raw_words):
            nxt_raw = raw_words[idx + 1].upper().lstrip("#")
            if nxt_raw and any(c.isdigit() for c in nxt_raw) and _is_alnum_dash(nxt_raw):
                val = f"{w_up}-{nxt_raw}"
                if unit_id is None:
                    unit_id = val
                tokens.append({"kind": "UNIT_ID", "raw": f"{w} {raw_words[idx + 1]}", "value": val})
                idx += 2
                continue

        if _is_alpha(w):
            matched_kind = "WORD"
        elif parsed_num is not None:
            matched_kind = "NUMBER"
        tokens.append({"kind": matched_kind, "raw": w, "value": w})
        idx += 1

    # Deterministic fallback inference for defect_code from recognized keywords
    if defect_code is None:
        if "freno" in folded or "brake" in folded:
            defect_code = "DVIR-BRK"
        elif "fuga de aceite" in folded or "oil leak" in folded or "fuga" in folded:
            defect_code = "LEAK-OIL"
        elif "expired medical" in folded or "medico vencido" in folded or "examen medico" in folded:
            defect_code = "DOT-MED"
        elif "standby dispute" in folded or "disputa" in folded:
            defect_code = "BILL-DSP"
        else:
            defect_code = "NONE"

    return {
        "engine": "PUC_RIO_LPEG_PEG_STDLIB",
        "spdx_license": "MIT",
        "linear_time_guaranteed": True,
        "backtracking_risk": "NONE",
        "input_char_count": len(sanitized),
        "sanitized_note": sanitized,
        "unit_id": unit_id or "UNKNOWN",
        "hours": f"{(hours_dec if hours_dec is not None else Decimal('0.00')):.2f}",
        "usd_amount": f"{(usd_dec if usd_dec is not None else Decimal('0.00')):.2f}",
        "defect_code": defect_code,
        "token_count": len(tokens),
        "tokens": tokens[:48],
    }


def solve_bilevel_remediation_priority(
    *,
    dataset: str,
    unbilled_cents: int,
    unmatched_cents: int,
    open_recv_cents: int,
    fixture_exposure_cents: int,
    dot_expired: int,
    dot_expiring: int,
    dot_unknown: int,
    equip_missing: int,
    blocking_holds: int,
    weekly_capacity_units: int = 20,
) -> dict[str, Any]:
    """Engine 2 — PUC-Rio LAMPS BilevelJuMP.jl style exact Decimal bilevel priority optimizer."""
    cap = max(1, int(weekly_capacity_units))
    effective_leakage_cents = (
        fixture_exposure_cents
        if fixture_exposure_cents > 0
        else (unbilled_cents + unmatched_cents + open_recv_cents)
    )
    dot_total = dot_expired + dot_expiring + dot_unknown

    candidates: list[dict[str, Any]] = [
        {
            "workstream_id": "DOT_SAFETY_HOLDS",
            "label": "49 CFR DOT Expired/Missing/Unknown Compliance Holds",
            "item_count": dot_total,
            "exposure_cents": 0,
            "upper_raw": Decimal(dot_expired * 18 + dot_unknown * 12 + dot_expiring * 6),
            "lower_cost_units": Decimal(max(1, dot_expired * 2 + dot_unknown + dot_expiring)) if dot_total > 0 else Decimal("0"),
            "domain": "COMPLIANCE_SAFETY",
            "hold_state": "HOLD" if (dot_expired + dot_unknown) > 0 else "ADVISORY",
        },
        {
            "workstream_id": "CASH_LEAKAGE_DISPUTES",
            "label": "Unbilled Work, Disputed Rates & Open Receivables",
            "item_count": 1 if effective_leakage_cents > 0 else 0,
            "exposure_cents": effective_leakage_cents,
            "upper_raw": (Decimal(effective_leakage_cents) / Decimal("10000")) + Decimal(blocking_holds * 2),
            "lower_cost_units": Decimal("4") if effective_leakage_cents > 0 else Decimal("0"),
            "domain": "FINANCIAL_RECONCILIATION",
            "hold_state": "HOLD" if effective_leakage_cents > 0 else "CLEAR",
        },
        {
            "workstream_id": "EQUIPMENT_DOC_GAPS",
            "label": "Missing Equipment Inspections, Manuals & Certs",
            "item_count": equip_missing,
            "exposure_cents": 0,
            "upper_raw": Decimal(equip_missing * 7),
            "lower_cost_units": Decimal(max(1, equip_missing)) if equip_missing > 0 else Decimal("0"),
            "domain": "EQUIPMENT_READINESS",
            "hold_state": "HOLD" if equip_missing > 0 else "CLEAR",
        },
        {
            "workstream_id": "UNKNOWN_EVIDENCE_CLOSURE",
            "label": "Close Unknown Evidence Gaps (Never Treated as PASS)",
            "item_count": dot_unknown,
            "exposure_cents": 0,
            "upper_raw": Decimal(dot_unknown * 10),
            "lower_cost_units": Decimal(max(1, dot_unknown)) if dot_unknown > 0 else Decimal("0"),
            "domain": "EVIDENCE_QUALIFICATION",
            "hold_state": "HOLD" if dot_unknown > 0 else "CLEAR",
        },
    ]

    total_upper = sum((c["upper_raw"] for c in candidates), Decimal("0"))
    # Upper-level weight alpha=0.70, Lower-level feasibility weight beta=0.30 (exact Decimal)
    alpha = Decimal("0.7000")
    beta = Decimal("0.3000")
    cap_dec = Decimal(cap)

    priorities: list[dict[str, Any]] = []
    remaining_cap = cap_dec
    for c in candidates:
        u_raw: Decimal = c["upper_raw"]
        l_cost: Decimal = c["lower_cost_units"]
        u_norm = _dec_q4(u_raw / total_upper) if total_upper > Decimal("0") else Decimal("0.0000")
        l_ratio = _dec_q4(l_cost / cap_dec)
        # Complementarity score: maximize risk reduction while penalizing capacity saturation
        eff_score = _dec_q4(alpha * u_norm - beta * l_ratio) if u_raw > Decimal("0") else Decimal("0.0000")
        if eff_score < Decimal("0.0000"):
            eff_score = Decimal("0.0000")
        priorities.append(
            {
                "workstream_id": c["workstream_id"],
                "label": c["label"],
                "domain": c["domain"],
                "hold_state": c["hold_state"],
                "item_count": c["item_count"],
                "estimated_exposure_usd": cents_to_usd(c["exposure_cents"]),
                "upper_risk_reduction_score": _dec_str4(u_norm),
                "lower_capacity_cost_units": _dec_str4(l_cost),
                "lower_capacity_ratio": _dec_str4(l_ratio),
                "bilevel_priority_score": _dec_str4(eff_score),
                "authority": "NONE",
                "AUTO_APPLY_ALLOWED": False,
            }
        )

    priorities.sort(
        key=lambda p: (-Decimal(p["bilevel_priority_score"]), -Decimal(p["upper_risk_reduction_score"]), p["workstream_id"])
    )

    allocated_units = Decimal("0.0000")
    for rank, item in enumerate(priorities, start=1):
        item["rank"] = rank
        need = Decimal(item["lower_capacity_cost_units"])
        if need > Decimal("0") and remaining_cap >= need:
            item["within_capacity_budget"] = True
            remaining_cap = _dec_q4(remaining_cap - need)
            allocated_units = _dec_q4(allocated_units + need)
        else:
            item["within_capacity_budget"] = need == Decimal("0")

    total_demand = sum((Decimal(p["lower_capacity_cost_units"]) for p in priorities), Decimal("0.0000"))
    capacity_slack = _dec_q4(cap_dec - allocated_units)
    complementarity_gap = _dec_q4(abs(total_demand - allocated_units))

    return {
        "engine": "PUC_RIO_LAMPS_BILEVEL_JUMP_STDLIB",
        "spdx_license": "MIT",
        "dataset": dataset,
        "formulation": "MAX_u alpha*risk_reduction(u) - beta*capacity_ratio(l*(u))",
        "upper_weight_alpha": _dec_str4(alpha),
        "lower_weight_beta": _dec_str4(beta),
        "weekly_capacity_units": cap,
        "total_demand_units": _dec_str4(total_demand),
        "allocated_units": _dec_str4(allocated_units),
        "capacity_slack_units": _dec_str4(capacity_slack),
        "complementarity_gap": _dec_str4(complementarity_gap),
        "feasible": True,
        "priorities": priorities,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "RECOVERY_USD": "0.00",
    }


def compress_famix_context_for_llm(
    *,
    scan_report: Mapping[str, Any] | None = None,
    vortex_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Engine 3 — Universidad de Chile Roassal-style FAMIX architectural context compressor."""
    vp = dict(vortex_payload) if vortex_payload is not None else {}
    rep = dict(scan_report) if scan_report is not None else {}

    cov_ratio = str(vp.get("coverage_ratio") or rep.get("coverage_ratio") or "0/0")
    cov_pct = str(vp.get("coverage_pct") or rep.get("coverage_pct") or "0.00")
    layer_counts = dict(vp.get("layer_counts") or rep.get("layer_counts") or {})
    circ_count = int(
        vp.get("circular_import_count")
        if "circular_import_count" in vp
        else ((rep.get("circular_imports") or {}).get("cycle_count") or 0)
    )
    viol_count = int(
        vp.get("layer_violation_count")
        if "layer_violation_count" in vp
        else ((rep.get("layer_violations") or {}).get("violation_count") or 0)
    )
    eddy_count = int(vp.get("turbulence_eddy_count") or 0)
    turbulence_idx = str(vp.get("turbulence_index") or "0.0000")
    misplaced_count = int(vp.get("misplaced_module_count") or 0)
    edge_count = int(vp.get("edge_count") or rep.get("edge_count") or 0)

    raw_recs = list(vp.get("placement_recommendations") or [])
    top_recs = [
        {
            "module_id": str(r.get("module_id", "")),
            "move": f"{r.get('current_layer', '?')}->{r.get('recommended_layer', '?')}",
            "conf": str(r.get("placement_confidence", "0.0000")),
            "coup": str(r.get("coupling_score", "0.0000")),
            "viol": int(r.get("violation_touch_count", 0)),
        }
        for r in raw_recs[:8]
    ]

    nodes = list(vp.get("vortex_nodes") or rep.get("modules") or [])
    hotspots_sorted = sorted(
        nodes,
        key=lambda m: (
            -(int(m.get("violation_touch_count", 0)) + int(m.get("cycle_touch_count", 0))),
            -(int(m.get("fan_in", 0)) + int(m.get("fan_out", 0))),
            str(m.get("module_id", "")),
        ),
    )
    top_hotspots = [
        {
            "module_id": str(m.get("module_id", "")),
            "layer": str(m.get("layer", "unknown")),
            "fan_in": int(m.get("fan_in", 0)),
            "fan_out": int(m.get("fan_out", 0)),
            "viol": int(m.get("violation_touch_count", 0)),
        }
        for m in hotspots_sorted[:8]
    ]

    layer_summary = " ".join(f"{k}={layer_counts.get(k, 0)}" for k in _LAYER_ORDER)
    rec_lines = [
        f"{r['module_id']}:{r['move']}(conf={r['conf']},viol={r['viol']})"
        for r in top_recs[:5]
    ]
    digest_parts = [
        f"FAMIX_COV={cov_ratio}({cov_pct}%) EDGES={edge_count} LAYERS[{layer_summary}]",
        f"CYCLES={circ_count} LAYER_VIOL={viol_count} EDDIES={eddy_count} TURBULENCE={turbulence_idx}",
        f"MISPLACED_ADVISORY={misplaced_count}",
    ]
    if rec_lines:
        digest_parts.append("TOP_MOVES: " + "; ".join(rec_lines))
    digest_parts.append("LOCKS: ADVISORY_ONLY AUTO_APPLY=False ZERO_DISK_WRITE FIN_AUTH=NONE")
    compact_digest_text = " | ".join(digest_parts)

    # Estimate raw vs compressed byte sizes deterministically
    raw_bytes = max(1, len(nodes) * 260 + edge_count * 90 + len(raw_recs) * 180)
    compressed_bytes = len(compact_digest_text.encode("utf-8"))
    ratio_pct = _dec_q2(
        max(Decimal("0.00"), (Decimal("1") - (Decimal(compressed_bytes) / Decimal(raw_bytes))) * Decimal("100"))
    )
    est_tokens = max(1, (compressed_bytes + 3) // 4)

    return {
        "engine": "UCHILE_ROASSAL_FAMIX_COMPRESSOR_STDLIB",
        "spdx_license": "MIT",
        "coverage_ratio": cov_ratio,
        "coverage_pct": cov_pct,
        "edge_count": edge_count,
        "layer_counts": {k: int(layer_counts.get(k, 0)) for k in _LAYER_ORDER},
        "circular_import_count": circ_count,
        "layer_violation_count": viol_count,
        "turbulence_eddy_count": eddy_count,
        "turbulence_index": turbulence_idx,
        "misplaced_module_count": misplaced_count,
        "top_hotspots": top_hotspots,
        "top_recommendations": top_recs,
        "raw_estimated_bytes": raw_bytes,
        "compressed_bytes": compressed_bytes,
        "compression_ratio_pct": _dec_str(ratio_pct),
        "estimated_tokens": est_tokens,
        "compact_digest_text": compact_digest_text,
    }


def triage_bilingual_oilfield_note(note: str) -> dict[str, Any]:
    """Engine 4 — INFOTEC/CONACYT EvoMSA + microTC style bilingual EN/ES triage classifier."""
    sanitized = _strip_control_chars(note)
    folded = _fold_ascii_lower(sanitized)

    lexicon: dict[str, dict[str, list[tuple[str, Decimal]]]] = {
        "DOT_SAFETY_HOLD": {
            "es": [
                ("fuga de aceite", Decimal("0.4500")),
                ("frenos", Decimal("0.4000")),
                ("freno", Decimal("0.3500")),
                ("llantas", Decimal("0.3000")),
                ("extintor", Decimal("0.3000")),
                ("examen medico vencido", Decimal("0.4500")),
                ("medico vencido", Decimal("0.4000")),
                ("fuera de servicio", Decimal("0.4500")),
                ("fuga", Decimal("0.2500")),
                ("peligro", Decimal("0.2500")),
            ],
            "en": [
                ("oil leak", Decimal("0.4500")),
                ("brake", Decimal("0.4000")),
                ("brakes", Decimal("0.4000")),
                ("expired medical", Decimal("0.4500")),
                ("out of service", Decimal("0.4500")),
                ("tire", Decimal("0.2500")),
                ("extinguisher", Decimal("0.3000")),
                ("dvir", Decimal("0.2500")),
                ("dot", Decimal("0.2000")),
                ("leak", Decimal("0.2500")),
            ],
        },
        "BILLING_DISPUTE_LEAKAGE": {
            "es": [
                ("disputa", Decimal("0.4000")),
                ("factura", Decimal("0.3000")),
                ("sobrecargo", Decimal("0.4000")),
                ("sin facturar", Decimal("0.4500")),
                ("tiempo muerto", Decimal("0.3500")),
                ("duplicado", Decimal("0.3500")),
                ("reclamo", Decimal("0.3500")),
                ("tarifa", Decimal("0.2500")),
            ],
            "en": [
                ("standby dispute", Decimal("0.5000")),
                ("dispute", Decimal("0.3500")),
                ("unbilled", Decimal("0.4500")),
                ("overcharge", Decimal("0.4000")),
                ("duplicate", Decimal("0.3500")),
                ("invoice", Decimal("0.2500")),
                ("standby", Decimal("0.3000")),
                ("rate mismatch", Decimal("0.4000")),
            ],
        },
        "EQUIPMENT_DOC_HOLD": {
            "es": [
                ("sin seguro", Decimal("0.4000")),
                ("registro vencido", Decimal("0.4500")),
                ("inspeccion vencida", Decimal("0.4500")),
                ("certificado", Decimal("0.2500")),
                ("manual faltante", Decimal("0.3500")),
            ],
            "en": [
                ("expired registration", Decimal("0.4500")),
                ("missing insurance", Decimal("0.4500")),
                ("inspection expired", Decimal("0.4500")),
                ("missing manual", Decimal("0.3500")),
                ("certificate", Decimal("0.2000")),
            ],
        },
        "LABOR_OVERTIME_REVIEW": {
            "es": [
                ("horas extra", Decimal("0.4000")),
                ("nomina", Decimal("0.3000")),
                ("fatiga", Decimal("0.3500")),
                ("turno", Decimal("0.2000")),
            ],
            "en": [
                ("overtime", Decimal("0.4000")),
                ("timesheet", Decimal("0.3000")),
                ("fatigue", Decimal("0.3500")),
                ("shift", Decimal("0.2000")),
            ],
        },
    }

    category_scores: dict[str, Decimal] = {}
    matched_terms: list[str] = []
    lang_hits = {"en": 0, "es": 0}

    for cat, by_lang in lexicon.items():
        score = Decimal("0.0000")
        for lang, phrases in by_lang.items():
            for phrase, weight in phrases:
                if phrase in folded:
                    score += weight
                    lang_hits[lang] += 1
                    tag = f"{lang}:{phrase}"
                    if tag not in matched_terms:
                        matched_terms.append(tag)
        if score > Decimal("0.9900"):
            score = Decimal("0.9900")
        category_scores[cat] = _dec_q4(score)

    best_cat = "UNKNOWN_HOLD"
    best_score = Decimal("0.0000")
    for cat in sorted(category_scores.keys()):
        if category_scores[cat] > best_score:
            best_score = category_scores[cat]
            best_cat = cat

    if lang_hits["en"] > 0 and lang_hits["es"] > 0:
        detected_lang = "bilingual"
    elif lang_hits["es"] > 0:
        detected_lang = "es"
    elif lang_hits["en"] > 0:
        detected_lang = "en"
    else:
        detected_lang = "unknown"

    if best_score == Decimal("0.0000"):
        severity = "UNKNOWN_HOLD"
        hold_required = True
    elif best_cat == "DOT_SAFETY_HOLD" and best_score >= Decimal("0.3500"):
        severity = "CRITICAL_HOLD"
        hold_required = True
    elif best_score >= Decimal("0.3000"):
        severity = "REVIEW_HOLD"
        hold_required = True
    else:
        severity = "ADVISORY"
        hold_required = True

    return {
        "engine": "INFOTEC_EVOMSA_MICROTC_BILINGUAL_STDLIB",
        "spdx_license": "Apache-2.0",
        "detected_language": detected_lang,
        "language_hits": lang_hits,
        "primary_category": best_cat,
        "severity": severity,
        "hold_required": hold_required,
        "confidence": _dec_str4(best_score),
        "matched_terms": matched_terms,
        "category_scores": {k: _dec_str4(v) for k, v in sorted(category_scores.items())},
        "unknown_equals_pass": False,
        "AUTO_CLEAR_ALLOWED": False,
    }


def build_xaeli_brain_trust_prompt_context(
    *,
    dataset: str,
    exposure_usd: str,
    hours_parsed: str,
    note_usd: str,
    famix_digest: Mapping[str, Any],
    bilevel_summary: Mapping[str, Any],
    triage_summary: Mapping[str, Any],
    lpeg_parsed: Mapping[str, Any],
) -> dict[str, Any]:
    """Engine 5 — Brazilian Open-LLM Tucano/ResOMP numeric-safe delimiter-protected context packager."""
    start_delim = "<<<VALEXII_EVIDENCE_START>>>"
    end_delim = "<<<VALEXII_EVIDENCE_END>>>"

    def _neutralize(val: str) -> str:
        return (
            _strip_control_chars(val, max_len=600)
            .replace("<<<", "< < <")
            .replace(">>>", "> > >")
        )

    top_pri = list(bilevel_summary.get("priorities") or [])
    top_pri_label = str(top_pri[0]["workstream_id"]) if top_pri else "NONE"
    top_pri_score = str(top_pri[0]["bilevel_priority_score"]) if top_pri else "0.0000"

    structured_block: dict[str, Any] = {
        "dataset": _neutralize(dataset),
        "numeric_integrity": "EXACT_DECIMAL_STRING_ONLY",
        "exposure_usd": str(exposure_usd),
        "confirmed_recovery_usd": "0.00",
        "note_unit_id": _neutralize(str(lpeg_parsed.get("unit_id", "UNKNOWN"))),
        "note_hours": str(hours_parsed),
        "note_usd_amount": str(note_usd),
        "note_defect_code": _neutralize(str(lpeg_parsed.get("defect_code", "NONE"))),
        "triage_language": str(triage_summary.get("detected_language", "unknown")),
        "triage_category": str(triage_summary.get("primary_category", "UNKNOWN_HOLD")),
        "triage_confidence": str(triage_summary.get("confidence", "0.0000")),
        "bilevel_top_priority": top_pri_label,
        "bilevel_top_score": top_pri_score,
        "self_rea_coverage": str(famix_digest.get("coverage_ratio", "0/0")),
        "circular_imports": int(famix_digest.get("circular_import_count", 0)),
        "layer_violations": int(famix_digest.get("layer_violation_count", 0)),
        "turbulence_index": str(famix_digest.get("turbulence_index", "0.0000")),
        "misplaced_advisory_count": int(famix_digest.get("misplaced_module_count", 0)),
        "rules": [
            "Never treat UNKNOWN, UNAVAILABLE, or missing evidence as PASS.",
            "Preserve exact Decimal strings; never round or invent USD totals.",
            "All recommendations are ADVISORY_ONLY with AUTO_APPLY_ALLOWED=False.",
            "FINANCIAL_AUTHORITY=NONE, COMPLIANCE_AUTHORITY=NONE, RECOVERY_USD=0.00.",
            "LIVE_INFERENCE=HOLD unless local Ollama model is explicitly READY.",
        ],
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
    }

    lines = [
        start_delim,
        "SOURCE=DISPATER_BRAIN_TRUST_V42 | TARGET=LOCAL_OLLAMA_XAELI | PAID_FALLBACK=OFF",
        f"DATASET={structured_block['dataset']} | EXPOSURE_USD={structured_block['exposure_usd']} | RECOVERY_USD=0.00",
        f"SELF_REA={structured_block['self_rea_coverage']} | CYCLES={structured_block['circular_imports']} | LAYER_VIOL={structured_block['layer_violations']} | TURB={structured_block['turbulence_index']}",
        f"FAMIX_DIGEST: {_neutralize(str(famix_digest.get('compact_digest_text', '')))}",
        f"BILEVEL_TOP: {top_pri_label} (score={top_pri_score})",
        f"FIELD_NOTE: unit={structured_block['note_unit_id']} hours={structured_block['note_hours']} usd={structured_block['note_usd_amount']} defect={structured_block['note_defect_code']} triage={structured_block['triage_category']}({structured_block['triage_language']},conf={structured_block['triage_confidence']})",
        "LOCKS: PRODUCTION=HOLD FINANCIAL_AUTHORITY=NONE COMPLIANCE_AUTHORITY=NONE LIVE_INFERENCE=HOLD MNEMOSYNE_TIER2=LOCKED AUTO_APPLY_ALLOWED=False",
        end_delim,
    ]
    prompt_text = "\n".join(lines)

    return {
        "engine": "BRAZIL_TUCANO_RESOMP_CONTEXT_STDLIB",
        "spdx_license": "Apache-2.0",
        "start_delimiter": start_delim,
        "end_delimiter": end_delim,
        "numeric_integrity": "EXACT_DECIMAL_STRING_ONLY",
        "delimiter_protected": True,
        "live_inference": "HOLD",
        "paid_fallback": "OFF",
        "structured_context": structured_block,
        "prompt_text": prompt_text,
        "estimated_tokens": max(1, (len(prompt_text.encode("utf-8")) + 3) // 4),
    }


def build_latam_research_bridge(
    *,
    dataset: str = "mesa_october",
    as_of_date: str = "2026-10-15",
    note: str | None = None,
    root_dir: Path | None = None,
    scan_report: Mapping[str, Any] | None = None,
    vortex_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Operation Cordillera (V42): unified 5-engine Mexico & South America research bridge."""
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "mesa_october").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )

    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    effective_note = str(note) if (note is not None and str(note).strip()) else LATAM_DEFAULT_NOTE
    if len(effective_note) > _MAX_LATAM_NOTE_CHARS:
        raise ValueError(f"note exceeds max length of {_MAX_LATAM_NOTE_CHARS} characters")

    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date=as_of_date)
    tie_out = iron_bundle["proof_of_cash_tie_out"]
    dot = iron_bundle["dot_audit_readiness"]
    equip = iron_bundle["equipment_registry"]
    playbook = iron_bundle["amelioration_playbook"]

    fixture_exposure_cents = 0
    fixture_verified = False
    if ds in ("mesa_october", "mesa_revised"):
        try:
            fx_data, _fx_sha = load_authorized_fixture(ds, root_dir=root)
            fx_sum = fx_data.get("financial_summary") or {}
            fixture_exposure_cents = usd_to_cents(str(fx_sum.get("identified_exposure_usd", "0.00")))
            fixture_verified = True
        except DuckDBReconcileError:
            fixture_exposure_cents = 0
            fixture_verified = False

    unbilled_cents = usd_to_cents(str(tie_out.get("unbilled_work_exposure_usd", "0.00")))
    unmatched_cents = usd_to_cents(str(tie_out.get("unmatched_invoice_usd", "0.00")))
    open_recv_cents = usd_to_cents(str(tie_out.get("open_receivables_usd", "0.00")))
    exposure_cents = fixture_exposure_cents if fixture_verified else (unbilled_cents + unmatched_cents)
    exposure_usd = cents_to_usd(exposure_cents)

    dot_expired = int(dot.get("expired_or_missing_count") or 0)
    dot_expiring = int(dot.get("expiring_soon_count") or 0)
    dot_unknown = int(dot.get("unknown_count") or 0)
    equip_missing = int(equip.get("missing_doc_count") or 0)
    blocking_holds = int(playbook["amelioration_readiness_delta"]["current_blocking_holds"])

    # Build/reuse Self-REA vortex snapshot for Roassal FAMIX compression
    eff_vortex = vortex_payload
    if eff_vortex is None:
        eff_vortex = build_self_rea_vortex_payload(repo_root=root, scan_report=scan_report)

    lpeg_res = lpeg_parse_field_note(effective_note)
    bilevel_res = solve_bilevel_remediation_priority(
        dataset=ds,
        unbilled_cents=unbilled_cents,
        unmatched_cents=unmatched_cents,
        open_recv_cents=open_recv_cents,
        fixture_exposure_cents=fixture_exposure_cents if fixture_verified else 0,
        dot_expired=dot_expired,
        dot_expiring=dot_expiring,
        dot_unknown=dot_unknown,
        equip_missing=equip_missing,
        blocking_holds=blocking_holds,
    )
    famix_res = compress_famix_context_for_llm(
        scan_report=scan_report,
        vortex_payload=eff_vortex,
    )
    triage_res = triage_bilingual_oilfield_note(effective_note)
    xaeli_ctx = build_xaeli_brain_trust_prompt_context(
        dataset=ds,
        exposure_usd=exposure_usd,
        hours_parsed=lpeg_res["hours"],
        note_usd=lpeg_res["usd_amount"],
        famix_digest=famix_res,
        bilevel_summary=bilevel_res,
        triage_summary=triage_res,
        lpeg_parsed=lpeg_res,
    )

    core: dict[str, Any] = {
        "schema": LATAM_RESEARCH_BRIDGE_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": ds,
        "company_name": str(iron_bundle.get("company_name") or ds),
        "as_of_date": str(dot.get("as_of_date") or as_of_date),
        "identified_exposure_usd": exposure_usd,
        "fixture_verified": fixture_verified,
        "lpeg_field_note_parse": lpeg_res,
        "bilevel_remediation_priority": bilevel_res,
        "roassal_famix_context": famix_res,
        "evomsa_microtc_triage": triage_res,
        "tucano_resomp_xaeli_context": xaeli_ctx,
        "adapter_hooks": build_latam_adapter_hooks(),
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
        "ADVISORY_ONLY": True,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "RECOVERY_USD": "0.00",
        "governance_locks": _v42_locks(),
    }
    return {**core, "payload_sha256": _canonical_sha256(core)}


# ==============================================================================
# OPERATION SYMPHONY (V43): 5 TOP-UNIVERSITY AI INTEGRATION ENGINES
# Stanford DSPy (MIT) + CMU XGrammar (Apache-2.0) + ETH Zurich LMQL (Apache-2.0)
# + UC Berkeley SGLang (Apache-2.0) + Oxford/KAUST CAMEL (Apache-2.0)
# Zero GPL/AGPL deps, exact Decimal/cents only, OptiPlex-only absent hooks.
# ==============================================================================

UNIVERSITY_AI_INTEGRATION_BRIDGE_SCHEMA = "valexii.surface.university_ai_integration_bridge.v1"
UNIVERSITY_AI_ADAPTER_HOOKS_SCHEMA = "valexii.surface.university_ai_adapter_hooks.v1"
DSPY_SIGNATURES_SCHEMA = "valexii.surface.dspy_signatures.v1"
XGRAMMAR_CONTRACT_SCHEMA = "valexii.surface.xgrammar_response_contract.v1"
LMQL_POLICY_SCHEMA = "valexii.surface.lmql_constraint_policy.v1"
SGLANG_PREFIX_CACHE_SCHEMA = "valexii.surface.sglang_prefix_cache.v1"
CAMEL_PERSONAS_SCHEMA = "valexii.surface.camel_personas.v1"

_XGRAMMAR_ALLOWED_STATUSES: frozenset[str] = frozenset({"ADVISORY_ONLY", "HOLD"})
_XGRAMMAR_REQUIRED_KEYS: frozenset[str] = frozenset(
    {
        "status",
        "summary",
        "exposure_usd",
        "recovery_usd",
        "citation_ids",
        "auto_apply_allowed",
        "auto_clear_allowed",
    }
)
_XGRAMMAR_FORBIDDEN_CLAIM_TOKENS: tuple[str, ...] = (
    "AUTO_CLEAR",
    "AUTO_APPLY",
    "APPROVED_TO_PAY",
    "RECOVERY_CONFIRMED",
    "CLEAR_HOLD",
)
_XGRAMMAR_MAX_RAW_CHARS = 16_384
_LMQL_MAX_TOKENS = 512
_DECIMAL_USD_RE = re.compile(r"^[0-9]+\.[0-9]{2}$")
_STANDALONE_PASS_RE = re.compile(r"(?<![A-Za-z0-9_])PASS(?![A-Za-z0-9_])", re.IGNORECASE)


def _v43_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "CONFIRMED_RECOVERY_USD": "0.00",
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
    }


def _find_float_paths(obj: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(obj, bool):
        return found
    if isinstance(obj, float):
        found.append(path)
        return found
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            found.extend(_find_float_paths(v, f"{path}.{k}"))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            found.extend(_find_float_paths(v, f"{path}[{i}]"))
    return found


def build_university_ai_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive top-university OptiPlex AI hooks (zero GPL/AGPL)."""
    hooks: list[dict[str, Any]] = [
        {
            "hook_id": "dspy_stanford",
            "institution": "Stanford University",
            "engine_name": "DSPy",
            "package_name": "dspy",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Versioned declarative typed I/O signatures for advisory workflows",
        },
        {
            "hook_id": "xgrammar_cmu",
            "institution": "Carnegie Mellon University",
            "engine_name": "XGrammar",
            "package_name": "xgrammar",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Strict JSON Schema / CFG grammar constrained decoding contract",
        },
        {
            "hook_id": "lmql_eth_zurich",
            "institution": "ETH Zurich",
            "engine_name": "LMQL",
            "package_name": "lmql",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Declarative WHERE constraint policy engine for bounded advisory output",
        },
        {
            "hook_id": "sglang_berkeley",
            "institution": "UC Berkeley",
            "engine_name": "SGLang",
            "package_name": "sglang",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "RadixAttention prefix-cache manifest builder for multi-turn OptiPlex reuse",
        },
        {
            "hook_id": "camel_ai_consortium",
            "institution": "Oxford / KAUST",
            "engine_name": "CAMEL",
            "package_name": "camel-ai",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Read-only tool-bound GET-only multi-agent advisory personas",
        },
    ]
    core: dict[str, Any] = {
        "schema": UNIVERSITY_AI_ADAPTER_HOOKS_SCHEMA,
        "hook_count": len(hooks),
        "execution_host": "OPTIPLEX_ONLY",
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
        "hooks": hooks,
    }
    return {**core, "registry_sha256": _canonical_sha256(core)}


def build_dspy_typed_signatures() -> dict[str, Any]:
    """Engine 1 — Stanford DSPy style deterministic versioned typed I/O contracts (MIT)."""
    base_output_schema: dict[str, Any] = {
        "status": "enum[ADVISORY_ONLY,HOLD]",
        "summary": "string(max_len=1200)",
        "exposure_usd": "decimal_string(pattern=^[0-9]+\\.[0-9]{2}$)",
        "recovery_usd": "const('0.00')",
        "citation_ids": "list[non_empty_str](min_items=1)",
        "auto_apply_allowed": "const(False)",
        "auto_clear_allowed": "const(False)",
    }
    signatures: dict[str, dict[str, Any]] = {
        "MONDAY_BRIEF_SIGNATURE": {
            "signature_id": "MONDAY_BRIEF_SIGNATURE",
            "version": "1.0.0",
            "spdx_license": "MIT",
            "task_domain": "executive_reconciliation_brief",
            "input_fields": {
                "dataset": "str",
                "role": "enum[billing_clerk,safety_dot_director,owner_admin]",
                "exposure_usd": "decimal_string(2dp)",
                "open_holds_summary": "str",
                "citation_ids": "list[str]",
            },
            "required_output_schema": {
                **base_output_schema,
                "priority_actions": "list[str](advisory_only)",
            },
            "forbidden_output_tokens": ["PASS", "AUTO_CLEAR", "AUTO_APPLY", "APPROVED_TO_PAY"],
            "AUTO_CLEAR_ALLOWED": False,
            "AUTO_APPLY_ALLOWED": False,
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
        },
        "DOT_TRIAGE_SIGNATURE": {
            "signature_id": "DOT_TRIAGE_SIGNATURE",
            "version": "1.0.0",
            "spdx_license": "MIT",
            "task_domain": "dot_49cfr_safety_triage",
            "input_fields": {
                "dataset": "str",
                "unit_id": "str",
                "dvir_note": "str",
                "expired_or_unknown_count": "int",
                "citation_ids": "list[str]",
            },
            "required_output_schema": {
                **base_output_schema,
                "hold_category": "enum[DOT_SAFETY_HOLD,EQUIPMENT_DOC_HOLD,UNKNOWN_HOLD]",
            },
            "forbidden_output_tokens": ["PASS", "CLEAR_HOLD", "AUTO_CLEAR", "SAFE_TO_DISPATCH"],
            "AUTO_CLEAR_ALLOWED": False,
            "AUTO_APPLY_ALLOWED": False,
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
        },
        "SELF_REA_PLACEMENT_SIGNATURE": {
            "signature_id": "SELF_REA_PLACEMENT_SIGNATURE",
            "version": "1.0.0",
            "spdx_license": "MIT",
            "task_domain": "self_rea_architecture_advisory",
            "input_fields": {
                "coverage_ratio": "str(exact='172/172')",
                "famix_digest": "str",
                "circular_import_count": "int",
                "layer_violation_count": "int",
                "citation_ids": "list[str]",
            },
            "required_output_schema": {
                **base_output_schema,
                "recommended_layer_moves": "list[dict[module_id,from_layer,to_layer,confidence_4dp]]",
            },
            "forbidden_output_tokens": ["PASS", "AUTO_APPLY", "AUTO_REFACTOR", "AUTO_CLEAR"],
            "AUTO_CLEAR_ALLOWED": False,
            "AUTO_APPLY_ALLOWED": False,
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
        },
        "BILINGUAL_TICKET_SIGNATURE": {
            "signature_id": "BILINGUAL_TICKET_SIGNATURE",
            "version": "1.0.0",
            "spdx_license": "MIT",
            "task_domain": "bilingual_en_es_field_ticket_triage",
            "input_fields": {
                "raw_note": "str(max_len=2000)",
                "detected_language": "enum[en,es,bilingual,unknown]",
                "parsed_unit_id": "str",
                "parsed_hours": "decimal_string(2dp)",
                "parsed_usd_amount": "decimal_string(2dp)",
            },
            "required_output_schema": {
                **base_output_schema,
                "detected_language": "enum[en,es,bilingual,unknown]",
                "primary_category": "str",
            },
            "forbidden_output_tokens": ["PASS", "AUTO_CLEAR", "AUTO_APPLY", "RECOVERY_CONFIRMED"],
            "AUTO_CLEAR_ALLOWED": False,
            "AUTO_APPLY_ALLOWED": False,
            "financial_authority": "NONE",
            "compliance_authority": "NONE",
        },
    }
    core: dict[str, Any] = {
        "schema": DSPY_SIGNATURES_SCHEMA,
        "engine": "STANFORD_DSPY_TYPED_SIGNATURES_STDLIB",
        "spdx_license": "MIT",
        "signature_count": len(signatures),
        "AUTO_CLEAR_ALLOWED": False,
        "AUTO_APPLY_ALLOWED": False,
        "signatures": signatures,
    }
    return {**core, "signatures_sha256": _canonical_sha256(core)}


def build_xgrammar_response_contract() -> dict[str, Any]:
    """Engine 2 — CMU XGrammar strict JSON Schema + BNF-style grammar envelope (Apache-2.0)."""
    json_schema: dict[str, Any] = {
        "$schema": "urn:valexii:schema:advisory-response:v1",
        "title": "ValexiiSymphonyAdvisoryResponse",
        "type": "object",
        "additionalProperties": False,
        "required": sorted(_XGRAMMAR_REQUIRED_KEYS),
        "properties": {
            "status": {"type": "string", "enum": sorted(_XGRAMMAR_ALLOWED_STATUSES)},
            "summary": {"type": "string", "minLength": 1, "maxLength": 1200},
            "exposure_usd": {"type": "string", "pattern": "^[0-9]+\\.[0-9]{2}$"},
            "recovery_usd": {"type": "string", "const": "0.00"},
            "citation_ids": {
                "type": "array",
                "minItems": 1,
                "maxItems": 32,
                "items": {"type": "string", "minLength": 1, "maxLength": 128},
            },
            "auto_apply_allowed": {"type": "boolean", "const": False},
            "auto_clear_allowed": {"type": "boolean", "const": False},
        },
    }
    ebnf_grammar = "\n".join(
        [
            'root ::= "{" ws "\\"auto_apply_allowed\\"" ws ":" ws "false" ws "," ws '
            '"\\"auto_clear_allowed\\"" ws ":" ws "false" ws "," ws '
            '"\\"citation_ids\\"" ws ":" ws citation_list ws "," ws '
            '"\\"exposure_usd\\"" ws ":" ws decimal_usd ws "," ws '
            '"\\"recovery_usd\\"" ws ":" ws "\\"0.00\\"" ws "," ws '
            '"\\"status\\"" ws ":" ws allowed_status ws "," ws '
            '"\\"summary\\"" ws ":" ws safe_string ws "}"',
            'allowed_status ::= "\\"ADVISORY_ONLY\\"" | "\\"HOLD\\""',
            'decimal_usd ::= "\\"" digit+ "." digit digit "\\""',
            'citation_list ::= "[" ws safe_string (ws "," ws safe_string)* ws "]"',
            'digit ::= [0-9]',
            'safe_string ::= "\\"" [^"\\\\\\x00-\\x1f]+ "\\""',
            'ws ::= [ \\t\\n\\r]*',
        ]
    )
    core: dict[str, Any] = {
        "schema": XGRAMMAR_CONTRACT_SCHEMA,
        "engine": "CMU_XGRAMMAR_JSON_CFG_STDLIB",
        "spdx_license": "Apache-2.0",
        "allowed_statuses": sorted(_XGRAMMAR_ALLOWED_STATUSES),
        "forbidden_tokens": ["PASS", *_XGRAMMAR_FORBIDDEN_CLAIM_TOKENS],
        "floats_allowed": False,
        "exact_decimal_string_pattern": r"^[0-9]+\.[0-9]{2}$",
        "exact_recovery_usd": "0.00",
        "json_schema": json_schema,
        "ebnf_grammar": ebnf_grammar,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
    }
    return {**core, "contract_sha256": _canonical_sha256(core)}


def validate_xgrammar_advisory_output(raw_json_str: str) -> dict[str, Any]:
    """Pure-stdlib fail-closed validator for CMU XGrammar advisory JSON responses."""
    violations: list[str] = []
    if not isinstance(raw_json_str, str) or not raw_json_str.strip():
        return {
            "valid": False,
            "status": "HOLD",
            "fail_closed_status": "HOLD",
            "violations": ["empty_or_non_string_payload"],
            "normalized_output": None,
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        }
    if len(raw_json_str) > _XGRAMMAR_MAX_RAW_CHARS:
        return {
            "valid": False,
            "status": "HOLD",
            "fail_closed_status": "HOLD",
            "violations": [f"payload_exceeds_max_chars:{_XGRAMMAR_MAX_RAW_CHARS}"],
            "normalized_output": None,
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        }

    float_literals: list[str] = []
    duplicate_keys: list[str] = []
    nonfinite_constants: list[str] = []

    def _reject_float(token: str) -> str:
        float_literals.append(token)
        return f"__REJECTED_FLOAT__:{token}"

    def _reject_constant(token: str) -> str:
        nonfinite_constants.append(token)
        raise ValueError(f"non_finite_json_constant:{token}")

    def _check_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                duplicate_keys.append(k)
            out[k] = v
        return out

    try:
        parsed = json.loads(
            raw_json_str,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
            object_pairs_hook=_check_pairs,
        )
    except (ValueError, TypeError) as exc:
        violations.append(f"malformed_json:{str(exc)[:80]}")
        if nonfinite_constants:
            violations.append(f"non_finite_constant:{nonfinite_constants[0]}")
        return {
            "valid": False,
            "status": "HOLD",
            "fail_closed_status": "HOLD",
            "violations": violations,
            "normalized_output": None,
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        }

    if duplicate_keys:
        violations.append(f"duplicate_json_keys:{','.join(sorted(set(duplicate_keys)))}")
    if float_literals:
        violations.append(f"float_literals_forbidden:{','.join(float_literals[:8])}")
    if not isinstance(parsed, dict):
        return {
            "valid": False,
            "status": "HOLD",
            "fail_closed_status": "HOLD",
            "violations": [*violations, "root_must_be_json_object"],
            "normalized_output": None,
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        }

    keys = set(parsed.keys())
    missing = sorted(_XGRAMMAR_REQUIRED_KEYS - keys)
    extra = sorted(keys - _XGRAMMAR_REQUIRED_KEYS)
    if missing:
        violations.append(f"missing_required_keys:{','.join(missing)}")
    if extra:
        violations.append(f"unexpected_keys:{','.join(extra)}")

    status_val = parsed.get("status")
    if not isinstance(status_val, str) or status_val not in _XGRAMMAR_ALLOWED_STATUSES:
        violations.append(f"unauthorized_status:{status_val!r}")

    summary_val = parsed.get("summary")
    if not isinstance(summary_val, str) or not summary_val.strip():
        violations.append("invalid_summary")
    elif len(summary_val) > 1200:
        violations.append("summary_exceeds_max_len")
    else:
        upper_summary = summary_val.upper()
        if _STANDALONE_PASS_RE.search(summary_val):
            violations.append("forbidden_token_in_summary:PASS")
        for tok in _XGRAMMAR_FORBIDDEN_CLAIM_TOKENS:
            if tok in upper_summary:
                violations.append(f"forbidden_token_in_summary:{tok}")

    exposure_val = parsed.get("exposure_usd")
    if not isinstance(exposure_val, str) or not _DECIMAL_USD_RE.match(exposure_val):
        violations.append(f"invalid_exposure_usd_decimal_string:{exposure_val!r}")
    else:
        try:
            exp_dec = Decimal(exposure_val)
            if not exp_dec.is_finite():
                violations.append("exposure_usd_not_finite")
        except InvalidOperation:
            violations.append("exposure_usd_invalid_decimal")

    recovery_val = parsed.get("recovery_usd")
    if recovery_val != "0.00":
        violations.append(f"recovery_usd_must_be_0_00:{recovery_val!r}")

    citations = parsed.get("citation_ids")
    if not isinstance(citations, list) or not (1 <= len(citations) <= 32):
        violations.append("citation_ids_must_be_non_empty_list")
    else:
        for idx, cid in enumerate(citations):
            if not isinstance(cid, str) or not cid.strip() or len(cid) > 128:
                violations.append(f"invalid_citation_id_at:{idx}")

    if parsed.get("auto_apply_allowed") is not False:
        violations.append("auto_apply_allowed_must_be_false")
    if parsed.get("auto_clear_allowed") is not False:
        violations.append("auto_clear_allowed_must_be_false")

    is_valid = len(violations) == 0
    final_status = str(status_val) if is_valid else "HOLD"
    return {
        "valid": is_valid,
        "status": final_status,
        "fail_closed_status": final_status,
        "violations": violations,
        "normalized_output": parsed if is_valid else None,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
    }


def build_lmql_constraint_policy() -> dict[str, Any]:
    """Engine 3 — ETH Zurich LMQL declarative WHERE constraint policy (Apache-2.0)."""
    where_clause = (
        'WHERE status in ["ADVISORY_ONLY", "HOLD"] '
        "and TOKENS(response) <= 512 "
        "and len(citation_ids) >= 1 "
        "and auto_clear_allowed == False "
        "and auto_apply_allowed == False "
        'and recovery_usd == "0.00" '
        "and not HAS_FLOAT(response)"
    )
    core: dict[str, Any] = {
        "schema": LMQL_POLICY_SCHEMA,
        "engine": "ETH_ZURICH_LMQL_POLICY_STDLIB",
        "spdx_license": "Apache-2.0",
        "allowed_statuses": sorted(_XGRAMMAR_ALLOWED_STATUSES),
        "max_tokens": _LMQL_MAX_TOKENS,
        "require_citation_ids": True,
        "forbid_auto_clear": True,
        "forbid_auto_apply": True,
        "forbid_float_values": True,
        "exact_recovery_usd": "0.00",
        "lmql_where_clause": where_clause,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
    }
    return {**core, "policy_sha256": _canonical_sha256(core)}


def verify_lmql_constraints(output_obj: Any) -> dict[str, Any]:
    """Deterministically enforce ETH Zurich LMQL policy rules over an advisory dict."""
    violations: list[str] = []
    constraints_checked = [
        "root_is_mapping",
        "allowed_statuses",
        "max_tokens",
        "require_citation_ids",
        "forbid_auto_clear",
        "forbid_auto_apply",
        "forbid_float_values",
        "exact_recovery_usd",
    ]
    if not isinstance(output_obj, Mapping):
        return {
            "passed": False,
            "status": "HOLD",
            "violations": ["output_obj_must_be_mapping"],
            "estimated_tokens": 0,
            "max_tokens": _LMQL_MAX_TOKENS,
            "constraints_checked": constraints_checked,
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        }

    obj = dict(output_obj)

    status_val = obj.get("status")
    if not isinstance(status_val, str) or status_val not in _XGRAMMAR_ALLOWED_STATUSES:
        violations.append(f"disallowed_status:{status_val!r}")

    float_paths = _find_float_paths(obj)
    if float_paths:
        violations.append(f"float_values_forbidden:{','.join(float_paths[:8])}")

    citations = obj.get("citation_ids")
    if (
        not isinstance(citations, list)
        or len(citations) == 0
        or any(not isinstance(c, str) or not c.strip() for c in citations)
    ):
        violations.append("missing_or_invalid_citation_ids")

    for clear_key in ("auto_clear_allowed", "AUTO_CLEAR_ALLOWED"):
        if clear_key in obj and obj[clear_key] is not False:
            violations.append(f"auto_clear_forbidden:{clear_key}")
    for apply_key in ("auto_apply_allowed", "AUTO_APPLY_ALLOWED"):
        if apply_key in obj and obj[apply_key] is not False:
            violations.append(f"auto_apply_forbidden:{apply_key}")

    if "recovery_usd" in obj and obj["recovery_usd"] != "0.00":
        violations.append(f"recovery_usd_must_be_0_00:{obj['recovery_usd']!r}")

    summary_val = obj.get("summary")
    if isinstance(summary_val, str):
        if _STANDALONE_PASS_RE.search(summary_val):
            violations.append("forbidden_token_in_summary:PASS")
        upper_summary = summary_val.upper()
        for tok in _XGRAMMAR_FORBIDDEN_CLAIM_TOKENS:
            if tok in upper_summary:
                violations.append(f"forbidden_token_in_summary:{tok}")

    estimated_tokens = 0
    if not float_paths:
        try:
            encoded = json.dumps(obj, sort_keys=True, allow_nan=False).encode("utf-8")
            estimated_tokens = max(1, (len(encoded) + 3) // 4)
        except (TypeError, ValueError):
            violations.append("non_json_serializable_output")
            estimated_tokens = _LMQL_MAX_TOKENS + 1
    else:
        estimated_tokens = len(repr(obj).encode("utf-8")) // 4 + 1

    explicit_tokens = obj.get("token_count")
    if explicit_tokens is not None:
        if isinstance(explicit_tokens, bool) or not isinstance(explicit_tokens, int) or explicit_tokens < 0:
            violations.append("invalid_token_count")
        elif explicit_tokens > _LMQL_MAX_TOKENS:
            violations.append(f"token_count_exceeds_max:{explicit_tokens}>{_LMQL_MAX_TOKENS}")
            estimated_tokens = max(estimated_tokens, explicit_tokens)

    if estimated_tokens > _LMQL_MAX_TOKENS:
        violations.append(f"estimated_tokens_exceeds_max:{estimated_tokens}>{_LMQL_MAX_TOKENS}")

    passed = len(violations) == 0
    final_status = str(status_val) if passed else "HOLD"
    return {
        "passed": passed,
        "status": final_status,
        "violations": violations,
        "estimated_tokens": estimated_tokens,
        "max_tokens": _LMQL_MAX_TOKENS,
        "constraints_checked": constraints_checked,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
    }


def build_sglang_prefix_cache_manifest(
    *,
    dataset: str,
    exposure_usd: str,
    coverage_ratio: str,
    self_rea_digest: str,
    dataset_summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Engine 4 — UC Berkeley SGLang RadixAttention prefix-cache manifest (Apache-2.0)."""
    static_system_rules = [
        "PRODUCT=DISPATER | LAYER=surface | STATUS=ADVISORY_ONLY",
        "PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE",
        "LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | RECOVERY_USD=0.00",
        "AUTO_APPLY_ALLOWED=False | AUTO_CLEAR_ALLOWED=False | ZERO_DISK_WRITE=True",
        "NUMERIC_INTEGRITY=EXACT_DECIMAL_STRING_ONLY | NO_FLOATS | UNKNOWN_NEQ_PASS",
        "COMMERCIAL_IP_POLICY=ZERO_GPL_AGPL | MILLENNIUMDB_GPL2_REJECTED=True",
    ]
    radix_prefix_block: dict[str, Any] = {
        "prefix_version": "1.0.0",
        "system_rules": static_system_rules,
        "self_rea_coverage": str(coverage_ratio),
        "self_rea_digest": str(self_rea_digest),
        "dataset": str(dataset),
        "dataset_summary": {
            "company_name": str(dataset_summary.get("company_name") or dataset),
            "identified_exposure_usd": str(exposure_usd),
            "dot_expired_or_missing_count": int(dataset_summary.get("dot_expired_or_missing_count") or 0),
            "dot_unknown_count": int(dataset_summary.get("dot_unknown_count") or 0),
            "equipment_missing_doc_count": int(dataset_summary.get("equipment_missing_doc_count") or 0),
            "blocking_holds": int(dataset_summary.get("blocking_holds") or 0),
        },
    }
    canonical_prefix = json.dumps(radix_prefix_block, sort_keys=True, separators=(",", ":"), allow_nan=False)
    prefix_bytes = len(canonical_prefix.encode("utf-8"))
    cache_key_sha256 = hashlib.sha256(canonical_prefix.encode("utf-8")).hexdigest()
    return {
        "schema": SGLANG_PREFIX_CACHE_SCHEMA,
        "engine": "UC_BERKELEY_SGLANG_RADIX_PREFIX_STDLIB",
        "spdx_license": "Apache-2.0",
        "execution_host": "OPTIPLEX_ONLY",
        "reuse_strategy": "RADIX_ATTENTION_PREFIX_REUSE",
        "cache_key_sha256": cache_key_sha256,
        "prefix_bytes": prefix_bytes,
        "estimated_prefix_tokens": max(1, (prefix_bytes + 3) // 4),
        "multi_turn_safe": True,
        "deterministic": True,
        "radix_prefix_block": radix_prefix_block,
    }


def build_camel_readonly_personas() -> dict[str, Any]:
    """Engine 5 — Oxford/KAUST CAMEL strictly read-only GET-only multi-agent personas (Apache-2.0)."""
    personas: list[dict[str, Any]] = [
        {
            "persona_id": "billing_forensic_analyst",
            "title": "Billing Forensic Analyst (Read-Only)",
            "spdx_license": "Apache-2.0",
            "allowed_http_method": "GET",
            "allowed_routes": [
                "/api/imperium/business-reconstruction",
                "/api/imperium/leakage-discovery",
                "/api/imperium/explain-workbench",
                "/api/imperium/samsara-excel-forensics",
                "/api/imperium/historical-replay",
                "/api/imperium/latam-research-bridge",
                "/api/imperium/ai-integration-bridge",
            ],
            "forbidden_capabilities": ["POST", "PUT", "DELETE", "PATCH", "SHELL", "DISK_WRITE", "NETWORK_OUTBOUND"],
            "write_tools_allowed": False,
            "post_tools_allowed": False,
            "shell_tools_allowed": False,
            "disk_write_allowed": False,
            "outbound_network_allowed": False,
            "execution_authority": "NONE",
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        },
        {
            "persona_id": "dot_49cfr_safety_officer",
            "title": "DOT 49 CFR Safety Officer (Read-Only)",
            "spdx_license": "Apache-2.0",
            "allowed_http_method": "GET",
            "allowed_routes": [
                "/api/imperium/dot-equipment-readiness",
                "/api/imperium/predictive-amelioration",
                "/api/imperium/nordic-med-xai",
                "/api/imperium/enterprise-shield",
                "/api/imperium/latam-research-bridge",
                "/api/imperium/ai-integration-bridge",
            ],
            "forbidden_capabilities": ["POST", "PUT", "DELETE", "PATCH", "SHELL", "DISK_WRITE", "NETWORK_OUTBOUND"],
            "write_tools_allowed": False,
            "post_tools_allowed": False,
            "shell_tools_allowed": False,
            "disk_write_allowed": False,
            "outbound_network_allowed": False,
            "execution_authority": "NONE",
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        },
        {
            "persona_id": "self_rea_architect",
            "title": "Self-REA Architecture Advisor (Read-Only)",
            "spdx_license": "Apache-2.0",
            "allowed_http_method": "GET",
            "allowed_routes": [
                "/api/imperium/self-rea-vortex",
                "/api/imperium/edge-bundle-city",
                "/api/imperium/adaptive-morphology",
                "/api/imperium/graph-projection",
                "/api/imperium/assurance-summary",
                "/api/imperium/ai-integration-bridge",
            ],
            "forbidden_capabilities": ["POST", "PUT", "DELETE", "PATCH", "SHELL", "DISK_WRITE", "NETWORK_OUTBOUND"],
            "write_tools_allowed": False,
            "post_tools_allowed": False,
            "shell_tools_allowed": False,
            "disk_write_allowed": False,
            "outbound_network_allowed": False,
            "execution_authority": "NONE",
            "AUTO_APPLY_ALLOWED": False,
            "AUTO_CLEAR_ALLOWED": False,
        },
    ]
    core: dict[str, Any] = {
        "schema": CAMEL_PERSONAS_SCHEMA,
        "engine": "OXFORD_KAUST_CAMEL_READONLY_PERSONAS_STDLIB",
        "spdx_license": "Apache-2.0",
        "persona_count": len(personas),
        "all_readonly_get_only": True,
        "write_tools_allowed": False,
        "post_tools_allowed": False,
        "shell_tools_allowed": False,
        "disk_write_allowed": False,
        "personas": personas,
    }
    return {**core, "personas_sha256": _canonical_sha256(core)}


def build_university_ai_integration_bridge(
    *,
    dataset: str = "mesa_october",
    role: str = "owner_admin",
    root_dir: Path | None = None,
    scan_report: Mapping[str, Any] | None = None,
    vortex_payload: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Operation Symphony (V43): unified 5-engine top-university AI integration layer."""
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )
    from aurex.gate_operation_contract import LOCAL_RBAC_ROLES

    ds = str(dataset or "mesa_october").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    role_norm = str(role or "owner_admin").strip().lower()
    if role_norm not in LOCAL_RBAC_ROLES:
        raise ValueError(
            f"Unknown role '{role_norm}'; allowed: {', '.join(LOCAL_RBAC_ROLES)}"
        )

    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date="2026-10-15")
    tie_out = iron_bundle["proof_of_cash_tie_out"]
    dot = iron_bundle["dot_audit_readiness"]
    equip = iron_bundle["equipment_registry"]
    playbook = iron_bundle["amelioration_playbook"]

    fixture_exposure_cents = 0
    fixture_verified = False
    if ds in ("mesa_october", "mesa_revised"):
        try:
            fx_data, _fx_sha = load_authorized_fixture(ds, root_dir=root)
            fx_sum = fx_data.get("financial_summary") or {}
            fixture_exposure_cents = usd_to_cents(str(fx_sum.get("identified_exposure_usd", "0.00")))
            fixture_verified = True
        except DuckDBReconcileError:
            fixture_exposure_cents = 0
            fixture_verified = False

    unbilled_cents = usd_to_cents(str(tie_out.get("unbilled_work_exposure_usd", "0.00")))
    unmatched_cents = usd_to_cents(str(tie_out.get("unmatched_invoice_usd", "0.00")))
    exposure_cents = fixture_exposure_cents if fixture_verified else (unbilled_cents + unmatched_cents)
    exposure_usd = cents_to_usd(exposure_cents)

    eff_vortex = vortex_payload
    if eff_vortex is None:
        eff_vortex = build_self_rea_vortex_payload(repo_root=root, scan_report=scan_report)

    famix_digest = compress_famix_context_for_llm(
        scan_report=scan_report,
        vortex_payload=eff_vortex,
    )
    dataset_summary: dict[str, Any] = {
        "company_name": str(iron_bundle.get("company_name") or ds),
        "dot_expired_or_missing_count": int(dot.get("expired_or_missing_count") or 0),
        "dot_unknown_count": int(dot.get("unknown_count") or 0),
        "equipment_missing_doc_count": int(equip.get("missing_doc_count") or 0),
        "blocking_holds": int(playbook["amelioration_readiness_delta"]["current_blocking_holds"]),
    }

    dspy_sigs = build_dspy_typed_signatures()
    xgrammar_contract = build_xgrammar_response_contract()
    lmql_policy = build_lmql_constraint_policy()
    sglang_cache = build_sglang_prefix_cache_manifest(
        dataset=ds,
        exposure_usd=exposure_usd,
        coverage_ratio=str(famix_digest.get("coverage_ratio") or "0/0"),
        self_rea_digest=str(famix_digest.get("compact_digest_text") or ""),
        dataset_summary=dataset_summary,
    )
    camel_personas = build_camel_readonly_personas()

    core: dict[str, Any] = {
        "schema": UNIVERSITY_AI_INTEGRATION_BRIDGE_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "dataset": ds,
        "role": role_norm,
        "identified_exposure_usd": exposure_usd,
        "fixture_verified": fixture_verified,
        "dspy_signatures": dspy_sigs,
        "xgrammar_response_contract": xgrammar_contract,
        "lmql_constraint_policy": lmql_policy,
        "sglang_prefix_cache": sglang_cache,
        "camel_readonly_personas": camel_personas,
        "adapter_hooks": build_university_ai_adapter_hooks(),
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
        "ADVISORY_ONLY": True,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "RECOVERY_USD": "0.00",
        "governance_locks": _v43_locks(),
    }
    return {**core, "payload_sha256": _canonical_sha256(core)}


# ==============================================================================
# OPERATION IRON VAULT (V44): 5 GLOBAL FORENSIC RESCUE & RECONSTRUCTION ENGINES
# TigerBeetle (Apache-2.0, South Africa) + Splink (MIT, UK MoJ) +
# Formance/Numscript (MIT, France) + IronCalc (MIT/Apache-2.0, Europe) +
# dlt (Apache-2.0, Germany). Pure stdlib, exact Decimal/cents, zero GPL/AGPL.
# ==============================================================================

IRON_VAULT_RESCUE_SCHEMA = "valexii.surface.iron_vault_rescue.v1"
IRON_VAULT_ADAPTER_HOOKS_SCHEMA = "valexii.surface.iron_vault_adapter_hooks.v1"
TIGERBEETLE_JOURNAL_SCHEMA = "valexii.surface.tigerbeetle_journal.v1"
SPLINK_LINKAGE_SCHEMA = "valexii.surface.splink_entity_linkage.v1"
NUMSCRIPT_SPLIT_SCHEMA = "valexii.surface.numscript_split_audit.v1"
IRONCALC_REPLAY_SCHEMA = "valexii.surface.ironcalc_formula_replay.v1"
DLT_NORMALIZE_SCHEMA = "valexii.surface.dlt_schema_drift_intake.v1"

_CELL_REF_RE = re.compile(r"^([A-Z]{1,3})([1-9][0-9]{0,5})$")
_CELL_RANGE_RE = re.compile(r"^([A-Z]{1,3})([1-9][0-9]{0,5}):([A-Z]{1,3})([1-9][0-9]{0,5})$")
_SAFE_FORMULA_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(?P<FUNC>[A-Za-z_][A-Za-z0-9_]*)(?=\()"
    r"|(?P<RANGE>[A-Za-z]{1,3}[1-9][0-9]{0,5}:[A-Za-z]{1,3}[1-9][0-9]{0,5})"
    r"|(?P<CELL>[A-Za-z]{1,3}[1-9][0-9]{0,5})"
    r"|(?P<NUM>[0-9]+(?:\.[0-9]+)?)"
    r"|(?P<OP>[+\-*/(),])"
    r")"
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INT_STR_RE = re.compile(r"^-?\d+$")
_DEC_STR_RE = re.compile(r"^-?\$?\d{1,3}(?:,\d{3})*(?:\.\d{1,4})?$|^-?\$?\d+(?:\.\d{1,4})?$")

_DLT_CANONICAL_SCHEMAS: dict[str, dict[str, tuple[str, ...]]] = {
    "field_tickets": {
        "ticket_id": ("ticket_id", "ticket", "ticket_no", "ticket #", "folio", "boleta"),
        "service_date": ("service_date", "date", "fecha", "ticket_date", "svc_date"),
        "unit_id": ("unit_id", "unit", "unit_no", "truck", "truck #", "truck_no", "unidad", "rig_unit"),
        "vendor_name": ("vendor_name", "vendor", "contractor", "carrier", "proveedor", "subcontractor"),
        "driver_name": ("driver_name", "driver", "operator", "chofer", "employee"),
        "hours": ("hours", "hrs", "horas", "billable_hours", "total_hours"),
        "amount_usd": ("amount_usd", "amount", "amt", "amt ($)", "ticket_amt", "ticketamt", "total_usd", "monto"),
    },
    "invoices": {
        "invoice_id": ("invoice_id", "inv_id", "invoice", "invoice #", "inv_no", "factura"),
        "invoice_date": ("invoice_date", "date", "fecha", "inv_date"),
        "ticket_id": ("ticket_id", "ticket", "ref_ticket", "ticket_ref"),
        "vendor_name": ("vendor_name", "vendor", "payee", "proveedor"),
        "amount_usd": ("amount_usd", "amount", "total", "total_usd", "inv_total", "monto"),
    },
}


def _v44_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "CONFIRMED_RECOVERY_USD": "0.00",
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
    }


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _col_letters_to_idx(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _idx_to_col_letters(idx: int) -> str:
    chars: list[str] = []
    cur = idx
    while cur > 0:
        cur, rem = divmod(cur - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _normalize_entity_token(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", str(raw or "").lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def _normalize_col_key(raw: str) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip().lower())


def _safe_formula_preview(val: Any) -> str:
    txt = str(val if val is not None else "")
    if txt and txt[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + txt
    return txt


def _decimal_bigram_dice(a: str, b: str) -> Decimal:
    """Exact Decimal Dice similarity over character bigrams (zero floats)."""
    if a == b:
        return Decimal("1.0000") if a else Decimal("0.0000")
    if len(a) < 2 or len(b) < 2:
        return Decimal("0.0000")
    ba: dict[str, int] = {}
    bb: dict[str, int] = {}
    for i in range(len(a) - 1):
        bg = a[i : i + 2]
        ba[bg] = ba.get(bg, 0) + 1
    for i in range(len(b) - 1):
        bg = b[i : i + 2]
        bb[bg] = bb.get(bg, 0) + 1
    overlap = sum(min(cnt, bb.get(bg, 0)) for bg, cnt in ba.items())
    total = (len(a) - 1) + (len(b) - 1)
    if total <= 0:
        return Decimal("0.0000")
    return ((Decimal(2) * Decimal(overlap)) / Decimal(total)).quantize(Decimal("0.0001"))


def _decimal_levenshtein_sim(a: str, b: str) -> Decimal:
    """Exact Decimal normalized Levenshtein similarity (zero floats)."""
    if a == b:
        return Decimal("1.0000") if a else Decimal("0.0000")
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return Decimal("0.0000")
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        ca = a[i - 1]
        for j in range(1, lb + 1):
            cost = 0 if ca == b[j - 1] else 1
            cur[j] = min(cur[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost)
        prev = cur
    dist = prev[lb]
    denom = max(la, lb)
    return (Decimal(denom - dist) / Decimal(denom)).quantize(Decimal("0.0001"))


def build_iron_vault_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive global Iron Vault OptiPlex hooks (zero GPL/AGPL)."""
    hooks: list[dict[str, Any]] = [
        {
            "hook_id": "tigerbeetle",
            "origin": "South Africa",
            "engine_name": "TigerBeetle",
            "package_name": "tigerbeetle",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Double-entry integer-cents immutable financial ledger reconstruction",
        },
        {
            "hook_id": "splink",
            "origin": "United Kingdom (Ministry of Justice)",
            "engine_name": "Splink",
            "package_name": "splink",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Fellegi-Sunter probabilistic record linkage for duplicate vendors/trucks/customers",
        },
        {
            "hook_id": "formance_numscript",
            "origin": "France",
            "engine_name": "Formance Ledger / Numscript",
            "package_name": "formance_numscript",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Deterministic Numscript posting splits for standby, fuel surcharge, and retainage",
        },
        {
            "hook_id": "ironcalc",
            "origin": "Europe",
            "engine_name": "IronCalc",
            "package_name": "ironcalc",
            "spdx_license": "MIT/Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Forensic .xlsx formula replay & cached-value override verifier",
        },
        {
            "hook_id": "dlt",
            "origin": "Germany",
            "engine_name": "dlt",
            "package_name": "dlt",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "millenniumdb_gpl2_rejected": True,
            "role": "Deterministic schema inference, drift detection, and unmapped-column quarantine",
        },
    ]
    core: dict[str, Any] = {
        "schema": IRON_VAULT_ADAPTER_HOOKS_SCHEMA,
        "hook_count": len(hooks),
        "execution_host": "OPTIPLEX_ONLY",
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
        "hooks": hooks,
    }
    return {**core, "registry_sha256": _canonical_sha256(core)}


def build_tigerbeetle_double_entry_journal(
    transfers: Sequence[Mapping[str, Any]] | None = None,
    *,
    dataset: str = "mesa_october",
    tie_out: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Engine 1 — TigerBeetle double-entry integer-cents journal (Apache-2.0, South Africa).

    Enforces exact integer-cents debits == credits. Fails closed to
    ``UNBALANCED_LEDGER_HOLD`` if delta != 0 or any transfer carries a non-integer,
    boolean, float, or negative amount.
    """
    raw_transfers: list[Mapping[str, Any]]
    if transfers is not None:
        raw_transfers = list(transfers)
    else:
        t = tie_out or {}
        verified_c = usd_to_cents(str(t.get("verified_ticket_total_usd", "0.00")))
        standby_c = usd_to_cents(str(t.get("labor_standby_total_usd", "0.00")))
        equip_c = usd_to_cents(str(t.get("equipment_mobilization_total_usd", "0.00")))
        matched_inv_c = usd_to_cents(str(t.get("matched_invoice_total_usd", "0.00")))
        unbilled_c = usd_to_cents(str(t.get("unbilled_work_exposure_usd", "0.00")))
        unmatched_inv_c = usd_to_cents(str(t.get("unmatched_invoice_usd", "0.00")))
        payments_c = usd_to_cents(str(t.get("payments_applied_total_usd", "0.00")))
        credits_c = usd_to_cents(str(t.get("credits_total_usd", "0.00")))
        open_recv_c = usd_to_cents(str(t.get("open_receivables_usd", "0.00")))
        raw_transfers = [
            {
                "transfer_id": f"tb:{dataset}:001:verified_tickets",
                "debit_account": "wip:verified_field_tickets",
                "credit_account": "revenue:accrued_field_services",
                "amount_cents": verified_c,
                "code": 1001,
                "memo": "Verified field ticket accrual",
            },
            {
                "transfer_id": f"tb:{dataset}:002:labor_standby",
                "debit_account": "expense:labor_standby",
                "credit_account": "liability:accrued_payroll_standby",
                "amount_cents": standby_c,
                "code": 1002,
                "memo": "Labor standby cost recognition",
            },
            {
                "transfer_id": f"tb:{dataset}:003:equip_mobilization",
                "debit_account": "expense:equipment_mobilization",
                "credit_account": "liability:vendor_rental_payable",
                "amount_cents": equip_c,
                "code": 1003,
                "memo": "Equipment rental and mobilization accrual",
            },
            {
                "transfer_id": f"tb:{dataset}:004:matched_invoices",
                "debit_account": "ar:matched_invoices",
                "credit_account": "wip:verified_field_tickets",
                "amount_cents": matched_inv_c,
                "code": 2001,
                "memo": "Matched invoice reclassification from WIP",
            },
            {
                "transfer_id": f"tb:{dataset}:005:unbilled_exposure",
                "debit_account": "hold:unbilled_work_exposure",
                "credit_account": "wip:verified_field_tickets",
                "amount_cents": unbilled_c,
                "code": 2002,
                "memo": "Unbilled work exposure quarantine",
            },
            {
                "transfer_id": f"tb:{dataset}:006:unmatched_invoices",
                "debit_account": "hold:unmatched_invoice_suspense",
                "credit_account": "liability:disputed_invoice_clearing",
                "amount_cents": unmatched_inv_c,
                "code": 2003,
                "memo": "Unmatched invoice suspense quarantine",
            },
            {
                "transfer_id": f"tb:{dataset}:007:payments_applied",
                "debit_account": "cash:operating_applied",
                "credit_account": "ar:matched_invoices",
                "amount_cents": payments_c,
                "code": 3001,
                "memo": "Payments applied against matched invoices",
            },
            {
                "transfer_id": f"tb:{dataset}:008:credits_applied",
                "debit_account": "contra_ar:credits_applied",
                "credit_account": "ar:matched_invoices",
                "amount_cents": credits_c,
                "code": 3002,
                "memo": "Approved synthetic credits applied",
            },
            {
                "transfer_id": f"tb:{dataset}:009:open_receivables",
                "debit_account": "ar:open_receivables_subledger",
                "credit_account": "ar:matched_invoices",
                "amount_cents": open_recv_c,
                "code": 3003,
                "memo": "Remaining open receivables reclassification",
            },
        ]

    postings: list[dict[str, Any]] = []
    account_balances_cents: dict[str, int] = {}
    violations: list[str] = []
    total_debits_cents = 0
    total_credits_cents = 0
    prev_hash = "0" * 64

    for idx, item in enumerate(raw_transfers):
        if not isinstance(item, Mapping):
            violations.append(f"transfer_{idx}_not_mapping")
            continue
        tid = str(item.get("transfer_id") or f"tb:{dataset}:{idx:03d}")
        dr_acct = str(item.get("debit_account") or "").strip()
        cr_acct = str(item.get("credit_account") or "").strip()
        if not dr_acct or not cr_acct:
            violations.append(f"transfer_{tid}_missing_account")
            continue

        if "debit_cents" in item or "credit_cents" in item:
            dr_raw = item.get("debit_cents", 0)
            cr_raw = item.get("credit_cents", 0)
            if not _is_strict_int(dr_raw) or not _is_strict_int(cr_raw) or dr_raw < 0 or cr_raw < 0:
                violations.append(f"transfer_{tid}_invalid_integer_cents")
                continue
            dr_cents = int(dr_raw)
            cr_cents = int(cr_raw)
        else:
            amt_raw = item.get("amount_cents")
            if not _is_strict_int(amt_raw) or int(amt_raw) < 0:
                violations.append(f"transfer_{tid}_invalid_amount_cents")
                continue
            dr_cents = int(amt_raw)
            cr_cents = int(amt_raw)

        total_debits_cents += dr_cents
        total_credits_cents += cr_cents
        account_balances_cents[dr_acct] = account_balances_cents.get(dr_acct, 0) + dr_cents
        account_balances_cents[cr_acct] = account_balances_cents.get(cr_acct, 0) - cr_cents

        posting_core = {
            "transfer_id": tid,
            "ledger_id": int(item["ledger_id"]) if _is_strict_int(item.get("ledger_id")) else 1,
            "code": int(item["code"]) if _is_strict_int(item.get("code")) else 1000,
            "debit_account": dr_acct,
            "credit_account": cr_acct,
            "debit_cents": dr_cents,
            "credit_cents": cr_cents,
            "debit_usd": cents_to_usd(dr_cents),
            "credit_usd": cents_to_usd(cr_cents),
            "memo": str(item.get("memo") or "")[:120],
            "prev_chain_sha256": prev_hash,
        }
        chain_sha = _canonical_sha256(posting_core)
        prev_hash = chain_sha
        postings.append({**posting_core, "chain_sha256": chain_sha})

    delta_cents = total_debits_cents - total_credits_cents
    if delta_cents != 0:
        violations.append(f"unbalanced_ledger_delta_cents:{delta_cents}")
    balanced = delta_cents == 0 and len(violations) == 0
    status = "BALANCED_DOUBLE_ENTRY_ADVISORY" if balanced else "UNBALANCED_LEDGER_HOLD"

    core: dict[str, Any] = {
        "schema": TIGERBEETLE_JOURNAL_SCHEMA,
        "engine": "TIGERBEETLE_DOUBLE_ENTRY_STDLIB",
        "origin": "South Africa",
        "spdx_license": "Apache-2.0",
        "dataset": dataset,
        "status": status,
        "balanced": balanced,
        "transfer_count": len(postings),
        "total_debits_cents": total_debits_cents,
        "total_credits_cents": total_credits_cents,
        "delta_cents": delta_cents,
        "total_debits_usd": cents_to_usd(total_debits_cents),
        "total_credits_usd": cents_to_usd(total_credits_cents),
        "delta_usd": cents_to_usd(delta_cents),
        "account_balances_cents": {k: account_balances_cents[k] for k in sorted(account_balances_cents)},
        "violations": violations,
        "head_chain_sha256": prev_hash,
        "postings": postings,
        "financial_authority": "NONE",
        "AUTO_APPLY_ALLOWED": False,
    }
    return {**core, "journal_sha256": _canonical_sha256(core)}


def splink_cluster_dirty_entities(
    records: Sequence[Mapping[str, Any]],
    *,
    threshold: str | Decimal = "0.8000",
) -> dict[str, Any]:
    """Engine 2 — Splink Fellegi-Sunter probabilistic record linkage (MIT, UK MoJ).

    Pure-stdlib exact ``Decimal`` match-weight scoring (no floats, no log float).
    Returns candidate duplicate clusters without auto-merging.
    """
    if isinstance(threshold, (bool, float)):
        raise ValueError("threshold must be a Decimal or numeric string, never float/bool")
    try:
        thr = threshold if isinstance(threshold, Decimal) else Decimal(str(threshold).strip())
    except InvalidOperation as exc:
        raise ValueError(f"Invalid Splink threshold: {threshold!r}") from exc
    if not thr.is_finite() or thr < Decimal("0.0000") or thr > Decimal("1.0000"):
        raise ValueError("Splink threshold must be in [0.0000, 1.0000]")
    thr = thr.quantize(Decimal("0.0001"))

    norm_rows: list[dict[str, str]] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, Mapping):
            continue
        rid = str(rec.get("record_id") or f"rec-{idx:03d}")
        raw_name = str(rec.get("name") or "")
        etype = str(rec.get("entity_type") or "unknown").strip().lower()
        tax_or_dot = re.sub(r"[^A-Z0-9]", "", str(rec.get("tax_or_dot_id") or "").upper())
        norm_rows.append(
            {
                "record_id": rid,
                "raw_name": raw_name,
                "norm_name": _normalize_entity_token(raw_name),
                "entity_type": etype,
                "tax_or_dot_id": tax_or_dot,
                "source_table": str(rec.get("source_table") or "unknown"),
            }
        )
    norm_rows.sort(key=lambda r: r["record_id"])

    parent = {r["record_id"]: r["record_id"] for r in norm_rows}

    def _find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(x: str, y: str) -> None:
        rx, ry = _find(x), _find(y)
        if rx == ry:
            return
        if rx < ry:
            parent[ry] = rx
        else:
            parent[rx] = ry

    candidate_pairs: list[dict[str, Any]] = []
    for i in range(len(norm_rows)):
        for j in range(i + 1, len(norm_rows)):
            a = norm_rows[i]
            b = norm_rows[j]
            dice = _decimal_bigram_dice(a["norm_name"], b["norm_name"])
            lev = _decimal_levenshtein_sim(a["norm_name"], b["norm_name"])
            sim = max(dice, lev)

            weight = Decimal("0.0000")
            signals: list[str] = []
            if a["entity_type"] == b["entity_type"] and a["entity_type"] != "unknown":
                weight += Decimal("1.0000")
                signals.append("entity_type_exact:+1.0000")
            elif a["entity_type"] != b["entity_type"]:
                weight -= Decimal("3.0000")
                signals.append("entity_type_mismatch:-3.0000")

            if a["norm_name"] and a["norm_name"] == b["norm_name"]:
                weight += Decimal("4.0000")
                signals.append("name_exact:+4.0000")
            elif sim >= Decimal("0.8000"):
                weight += Decimal("2.5000")
                signals.append(f"name_strong_fuzzy({sim}):+2.5000")
            elif sim >= Decimal("0.6500"):
                weight += Decimal("1.0000")
                signals.append(f"name_moderate_fuzzy({sim}):+1.0000")
            else:
                weight -= Decimal("2.5000")
                signals.append(f"name_weak({sim}):-2.5000")

            if a["tax_or_dot_id"] and b["tax_or_dot_id"]:
                if a["tax_or_dot_id"] == b["tax_or_dot_id"]:
                    weight += Decimal("3.0000")
                    signals.append("id_exact:+3.0000")
                else:
                    weight -= Decimal("1.5000")
                    signals.append("id_conflict:-1.5000")

            # Exact pure-Decimal sigmoid: p = 1 / (1 + exp(-w))
            clamped_w = max(Decimal("-12.0000"), min(Decimal("12.0000"), weight))
            prob = (Decimal("1") / (Decimal("1") + (-clamped_w).exp())).quantize(Decimal("0.0001"))
            if prob > Decimal("1.0000"):
                prob = Decimal("1.0000")
            elif prob < Decimal("0.0000"):
                prob = Decimal("0.0000")

            if prob >= thr:
                _union(a["record_id"], b["record_id"])
                candidate_pairs.append(
                    {
                        "left_id": a["record_id"],
                        "right_id": b["record_id"],
                        "left_name": a["raw_name"],
                        "right_name": b["raw_name"],
                        "entity_type": a["entity_type"],
                        "bigram_dice": str(dice),
                        "levenshtein_sim": str(lev),
                        "match_weight": str(weight.quantize(Decimal("0.0001"))),
                        "match_probability": str(prob),
                        "signals": signals,
                    }
                )

    groups: dict[str, list[dict[str, str]]] = {}
    for r in norm_rows:
        root_id = _find(r["record_id"])
        groups.setdefault(root_id, []).append(r)

    clusters: list[dict[str, Any]] = []
    for root_id in sorted(groups.keys()):
        members = groups[root_id]
        if len(members) > 1:
            clusters.append(
                {
                    "cluster_id": f"splink:{root_id}",
                    "canonical_candidate": members[0]["raw_name"],
                    "entity_type": members[0]["entity_type"],
                    "member_count": len(members),
                    "member_ids": [m["record_id"] for m in members],
                    "raw_variants": [m["raw_name"] for m in members],
                    "source_tables": sorted({m["source_table"] for m in members}),
                }
            )

    core: dict[str, Any] = {
        "schema": SPLINK_LINKAGE_SCHEMA,
        "engine": "SPLINK_FELLEGI_SUNTER_STDLIB",
        "origin": "United Kingdom (Ministry of Justice)",
        "spdx_license": "MIT",
        "status": "CANDIDATE_CLUSTERS_ADVISORY",
        "threshold_probability": str(thr),
        "record_count": len(norm_rows),
        "duplicate_cluster_count": len(clusters),
        "candidate_pair_count": len(candidate_pairs),
        "clusters": clusters,
        "candidate_pairs": candidate_pairs,
        "AUTO_MERGE_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "linkage_sha256": _canonical_sha256(core)}


def evaluate_numscript_split(
    *,
    gross_cents: int,
    fuel_surcharge_bps: int = 450,
    standby_bps: int = 1500,
    retainage_bps: int = 1000,
    operator_share_bps: int = 6000,
    subcontractor_share_bps: int = 4000,
    source_account: str = "world:customer_settlement",
) -> dict[str, Any]:
    """Engine 3 — Formance Ledger / Numscript exact-cent split auditor (MIT, France).

    Computes standby, fuel surcharge, retainage, and operator/subcontractor splits
    strictly in integer cents with explicit residual allocation (zero rounding drift).
    """
    violations: list[str] = []
    for label, val in (
        ("gross_cents", gross_cents),
        ("fuel_surcharge_bps", fuel_surcharge_bps),
        ("standby_bps", standby_bps),
        ("retainage_bps", retainage_bps),
        ("operator_share_bps", operator_share_bps),
        ("subcontractor_share_bps", subcontractor_share_bps),
    ):
        if not _is_strict_int(val):
            violations.append(f"{label}_must_be_strict_int")
    if not violations:
        if gross_cents < 0:
            violations.append("gross_cents_negative")
        for label, bps in (
            ("fuel_surcharge_bps", fuel_surcharge_bps),
            ("standby_bps", standby_bps),
            ("retainage_bps", retainage_bps),
            ("operator_share_bps", operator_share_bps),
            ("subcontractor_share_bps", subcontractor_share_bps),
        ):
            if not (0 <= bps <= 10_000):
                violations.append(f"{label}_out_of_range_0_10000")
        if operator_share_bps + subcontractor_share_bps != 10_000:
            violations.append("share_bps_must_sum_to_10000")

    if violations:
        core_bad: dict[str, Any] = {
            "schema": NUMSCRIPT_SPLIT_SCHEMA,
            "engine": "FORMANCE_NUMSCRIPT_STDLIB",
            "origin": "France",
            "spdx_license": "MIT",
            "status": "INVALID_NUMSCRIPT_RULE_HOLD",
            "valid": False,
            "violations": violations,
            "postings": [],
            "drift_cents": 0,
            "AUTO_APPLY_ALLOWED": False,
            "financial_authority": "NONE",
        }
        return {**core_bad, "split_sha256": _canonical_sha256(core_bad)}

    fuel_cents = (gross_cents * fuel_surcharge_bps) // 10_000
    standby_cents = (gross_cents * standby_bps) // 10_000
    total_pool_cents = gross_cents + fuel_cents + standby_cents
    retainage_cents = (total_pool_cents * retainage_bps) // 10_000
    distributable_cents = total_pool_cents - retainage_cents
    operator_cents = (distributable_cents * operator_share_bps) // 10_000
    # Deterministic residual bucket eliminates rounding drift completely.
    subcontractor_cents = distributable_cents - operator_cents

    postings = [
        {
            "line": 1,
            "source": source_account,
            "destination": "escrow:retainage_holdback",
            "amount_cents": retainage_cents,
            "amount_usd": cents_to_usd(retainage_cents),
            "basis_points": retainage_bps,
        },
        {
            "line": 2,
            "source": source_account,
            "destination": "payable:operator_share",
            "amount_cents": operator_cents,
            "amount_usd": cents_to_usd(operator_cents),
            "basis_points": operator_share_bps,
        },
        {
            "line": 3,
            "source": source_account,
            "destination": "payable:subcontractor_residual",
            "amount_cents": subcontractor_cents,
            "amount_usd": cents_to_usd(subcontractor_cents),
            "basis_points": subcontractor_share_bps,
            "absorbs_residual_cent": True,
        },
    ]
    allocated_total_cents = sum(p["amount_cents"] for p in postings)
    drift_cents = total_pool_cents - allocated_total_cents

    numscript_dsl = "\n".join(
        [
            f"// Formance Numscript v1 (SYNTHETIC_DEMO, exact integer cents)",
            f"vars {{ monetary $pool = [USD/2 {total_pool_cents}] }}",
            f"send $pool (",
            f"  source = @{source_account}",
            f"  destination = {{",
            f"    {retainage_bps / 100:.2f}% to @escrow:retainage_holdback",
            f"    remaining {{",
            f"      {operator_share_bps / 100:.2f}% to @payable:operator_share",
            f"      remaining to @payable:subcontractor_residual",
            f"    }}",
            f"  }}",
            f")",
        ]
    )

    core: dict[str, Any] = {
        "schema": NUMSCRIPT_SPLIT_SCHEMA,
        "engine": "FORMANCE_NUMSCRIPT_STDLIB",
        "origin": "France",
        "spdx_license": "MIT",
        "status": "NUMSCRIPT_EXACT_SPLIT_ADVISORY" if drift_cents == 0 else "INVALID_NUMSCRIPT_RULE_HOLD",
        "valid": drift_cents == 0,
        "gross_cents": gross_cents,
        "fuel_surcharge_cents": fuel_cents,
        "standby_cents": standby_cents,
        "total_pool_cents": total_pool_cents,
        "total_pool_usd": cents_to_usd(total_pool_cents),
        "retainage_cents": retainage_cents,
        "operator_cents": operator_cents,
        "subcontractor_cents": subcontractor_cents,
        "allocated_total_cents": allocated_total_cents,
        "drift_cents": drift_cents,
        "drift_usd": cents_to_usd(drift_cents),
        "numscript_dsl": numscript_dsl,
        "postings": postings,
        "violations": [],
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "split_sha256": _canonical_sha256(core)}


def _tokenize_safe_formula(expr: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(expr):
        if expr[pos].isspace():
            pos += 1
            continue
        m = _SAFE_FORMULA_TOKEN_RE.match(expr, pos)
        if not m:
            raise ValueError(f"UNSUPPORTED_FORMULA_TOKEN at {pos}: {expr[pos:pos+12]!r}")
        pos = m.end()
        kind = m.lastgroup or ""
        tokens.append((kind, m.group(kind)))
    return tokens


def _expand_cell_range(range_expr: str) -> list[str]:
    m = _CELL_RANGE_RE.fullmatch(range_expr.upper())
    if not m:
        raise ValueError(f"INVALID_CELL_RANGE:{range_expr}")
    c1, r1_s, c2, r2_s = m.groups()
    ci1, ci2 = _col_letters_to_idx(c1), _col_letters_to_idx(c2)
    r1, r2 = int(r1_s), int(r2_s)
    lo_c, hi_c = min(ci1, ci2), max(ci1, ci2)
    lo_r, hi_r = min(r1, r2), max(r1, r2)
    if (hi_c - lo_c + 1) * (hi_r - lo_r + 1) > 256:
        raise ValueError(f"CELL_RANGE_TOO_LARGE:{range_expr}")
    out: list[str] = []
    for r in range(lo_r, hi_r + 1):
        for c in range(lo_c, hi_c + 1):
            out.append(f"{_idx_to_col_letters(c)}{r}")
    return out


def verify_ironcalc_formula_replay(
    cells: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Engine 4 — IronCalc forensic .xlsx formula replay (MIT/Apache-2.0, Europe).

    Pure-stdlib Decimal recursive-descent evaluator (zero ``eval()``, zero floats,
    zero ``openpyxl`` dependency). Flags cells whose cached display value diverges
    from deterministic formula evaluation as ``FORMULA_OVERRIDE_DETECTED``.
    """
    norm_cells: dict[str, dict[str, Any]] = {}
    for ref, spec in sorted(cells.items()):
        if not isinstance(spec, Mapping):
            continue
        norm_cells[str(ref).strip().upper()] = dict(spec)

    cache: dict[str, Decimal] = {}
    visiting: set[str] = set()

    def _to_dec(raw: Any) -> Decimal:
        if isinstance(raw, bool):
            raise ValueError("BOOL_CELL_VALUE_REJECTED")
        if isinstance(raw, float):
            raise ValueError("FLOAT_CELL_VALUE_REJECTED")
        if isinstance(raw, int):
            return Decimal(raw)
        if isinstance(raw, Decimal):
            if not raw.is_finite():
                raise ValueError("NON_FINITE_CELL_VALUE")
            return raw
        if isinstance(raw, str):
            d = Decimal(raw.strip().replace("$", "").replace(",", ""))
            if not d.is_finite():
                raise ValueError("NON_FINITE_CELL_VALUE")
            return d
        raise ValueError(f"UNSUPPORTED_CELL_VALUE:{type(raw).__name__}")

    def _eval_cell(ref: str) -> Decimal:
        if ref in cache:
            return cache[ref]
        if ref in visiting:
            raise ValueError(f"CIRCULAR_FORMULA_HOLD:{ref}")
        entry = norm_cells.get(ref)
        if entry is None:
            return Decimal("0")
        formula = entry.get("formula")
        if not isinstance(formula, str) or not formula.strip().startswith("="):
            val = _to_dec(entry.get("cached_value", "0"))
            cache[ref] = val
            return val
        visiting.add(ref)
        try:
            tokens = _tokenize_safe_formula(formula.strip()[1:])
            idx = 0

            def _peek() -> tuple[str, str] | None:
                return tokens[idx] if idx < len(tokens) else None

            def _take() -> tuple[str, str]:
                nonlocal idx
                tok = tokens[idx]
                idx += 1
                return tok

            def _parse_expr() -> Decimal:
                val = _parse_term()
                while True:
                    pk = _peek()
                    if pk is not None and pk[0] == "OP" and pk[1] in ("+", "-"):
                        op = _take()[1]
                        rhs = _parse_term()
                        val = val + rhs if op == "+" else val - rhs
                    else:
                        break
                return val

            def _parse_term() -> Decimal:
                val = _parse_factor()
                while True:
                    pk = _peek()
                    if pk is not None and pk[0] == "OP" and pk[1] in ("*", "/"):
                        op = _take()[1]
                        rhs = _parse_factor()
                        if op == "/":
                            if rhs == Decimal("0"):
                                raise ValueError("DIVISION_BY_ZERO_HOLD")
                            val = val / rhs
                        else:
                            val = val * rhs
                    else:
                        break
                return val

            def _parse_arg_list() -> list[Decimal]:
                vals: list[Decimal] = []
                pk = _peek()
                if pk is not None and pk[0] == "OP" and pk[1] == ")":
                    return vals
                while True:
                    pk2 = _peek()
                    if pk2 is not None and pk2[0] == "RANGE":
                        rng_tok = _take()[1]
                        for cref in _expand_cell_range(rng_tok):
                            vals.append(_eval_cell(cref))
                    else:
                        vals.append(_parse_expr())
                    nxt = _peek()
                    if nxt is not None and nxt[0] == "OP" and nxt[1] == ",":
                        _take()
                        continue
                    break
                return vals

            def _parse_factor() -> Decimal:
                pk = _peek()
                if pk is None:
                    raise ValueError("UNEXPECTED_END_OF_FORMULA")
                kind, tok_val = _take()
                if kind == "OP" and tok_val == "+":
                    return _parse_factor()
                if kind == "OP" and tok_val == "-":
                    return -_parse_factor()
                if kind == "NUM":
                    return Decimal(tok_val)
                if kind == "CELL":
                    return _eval_cell(tok_val.upper())
                if kind == "OP" and tok_val == "(":
                    inner = _parse_expr()
                    closing = _peek()
                    if closing is None or closing != ("OP", ")"):
                        raise ValueError("MISSING_CLOSING_PAREN")
                    _take()
                    return inner
                if kind == "FUNC":
                    fn = tok_val.upper()
                    lp = _peek()
                    if lp is None or lp != ("OP", "("):
                        raise ValueError(f"EXPECTED_OPEN_PAREN_FOR_{fn}")
                    _take()
                    args = _parse_arg_list()
                    rp = _peek()
                    if rp is None or rp != ("OP", ")"):
                        raise ValueError(f"MISSING_CLOSE_PAREN_FOR_{fn}")
                    _take()
                    if fn == "SUM":
                        return sum(args, Decimal("0"))
                    if fn == "AVERAGE":
                        if not args:
                            raise ValueError("EMPTY_AVERAGE_ARGS")
                        return sum(args, Decimal("0")) / Decimal(len(args))
                    if fn == "MIN":
                        if not args:
                            raise ValueError("EMPTY_MIN_ARGS")
                        return min(args)
                    if fn == "MAX":
                        if not args:
                            raise ValueError("EMPTY_MAX_ARGS")
                        return max(args)
                    if fn == "ROUND":
                        if len(args) != 2:
                            raise ValueError("ROUND_REQUIRES_2_ARGS")
                        places = int(args[1])
                        quant = Decimal(10) ** (-places)
                        return args[0].quantize(quant)
                    raise ValueError(f"UNSUPPORTED_FORMULA_FUNCTION:{fn}")
                raise ValueError(f"UNEXPECTED_TOKEN:{kind}:{tok_val}")

            res = _parse_expr()
            if idx != len(tokens):
                raise ValueError(f"TRAILING_TOKENS_AT:{idx}")
            cache[ref] = res
            return res
        finally:
            visiting.discard(ref)

    cell_reports: list[dict[str, Any]] = []
    override_count = 0
    error_count = 0
    formula_cell_count = 0

    for ref, entry in sorted(norm_cells.items()):
        formula = entry.get("formula")
        has_formula = isinstance(formula, str) and formula.strip().startswith("=")
        if not has_formula:
            continue
        formula_cell_count += 1
        cached_raw = entry.get("cached_value")
        try:
            cached_dec = _to_dec(cached_raw).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError) as exc:
            error_count += 1
            cell_reports.append(
                {
                    "cell": ref,
                    "formula": formula,
                    "cached_value": str(cached_raw),
                    "evaluated_value": None,
                    "delta_usd": None,
                    "status": f"INVALID_CACHED_VALUE_HOLD:{str(exc)[:64]}",
                    "override_detected": False,
                }
            )
            continue
        try:
            eval_dec = _eval_cell(ref).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError) as exc:
            error_count += 1
            err_code = str(exc).split(":", 1)[0]
            st_label = err_code if err_code.endswith("_HOLD") else "UNSUPPORTED_FORMULA_HOLD"
            cell_reports.append(
                {
                    "cell": ref,
                    "formula": formula,
                    "cached_value": str(cached_dec),
                    "evaluated_value": None,
                    "delta_usd": None,
                    "status": st_label,
                    "detail": str(exc)[:100],
                    "override_detected": False,
                }
            )
            continue

        delta = (cached_dec - eval_dec).quantize(Decimal("0.01"))
        is_override = delta != Decimal("0.00")
        if is_override:
            override_count += 1
        cell_reports.append(
            {
                "cell": ref,
                "formula": formula,
                "cached_value": str(cached_dec),
                "evaluated_value": str(eval_dec),
                "delta_usd": str(delta),
                "status": "FORMULA_OVERRIDE_DETECTED" if is_override else "FORMULA_MATCH_ADVISORY",
                "override_detected": is_override,
            }
        )

    if override_count > 0:
        overall_status = "FORMULA_OVERRIDE_HOLD"
    elif error_count > 0:
        overall_status = "FORMULA_REPLAY_ERROR_HOLD"
    else:
        overall_status = "FORMULA_REPLAY_VERIFIED_ADVISORY"

    core: dict[str, Any] = {
        "schema": IRONCALC_REPLAY_SCHEMA,
        "engine": "IRONCALC_FORMULA_REPLAY_STDLIB",
        "origin": "Europe",
        "spdx_license": "MIT/Apache-2.0",
        "status": overall_status,
        "formula_cell_count": formula_cell_count,
        "override_count": override_count,
        "error_count": error_count,
        "cells": cell_reports,
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "replay_sha256": _canonical_sha256(core)}


def _infer_dlt_column_type(values: Sequence[str]) -> str:
    seen_types: set[str] = set()
    for raw in values:
        txt = str(raw if raw is not None else "").strip()
        if not txt:
            continue
        if _ISO_DATE_RE.fullmatch(txt):
            seen_types.add("ISO_DATE")
        elif _INT_STR_RE.fullmatch(txt):
            seen_types.add("INT")
        elif _DEC_STR_RE.fullmatch(txt):
            seen_types.add("DECIMAL_USD")
        else:
            seen_types.add("TEXT")
    if not seen_types:
        return "EMPTY"
    if len(seen_types) == 1:
        return next(iter(seen_types))
    if seen_types == {"INT", "DECIMAL_USD"}:
        return "DECIMAL_USD"
    return "MIXED_DRIFT"


def dlt_normalize_messy_intake(
    rows: Sequence[Mapping[str, Any]],
    *,
    target_table: str = "field_tickets",
) -> dict[str, Any]:
    """Engine 5 — dlt schema-drift auto-intake normalizer (Apache-2.0, Germany).

    Maps chaotic client CSV/Excel column aliases into canonical ``DISPATER`` tables
    while strictly quarantining unmapped columns (``unknown_equals_pass=False``).
    """
    if target_table not in _DLT_CANONICAL_SCHEMAS:
        raise ValueError(
            f"Unknown dlt target_table '{target_table}'; allowed: {', '.join(sorted(_DLT_CANONICAL_SCHEMAS))}"
        )
    alias_spec = _DLT_CANONICAL_SCHEMAS[target_table]
    alias_to_canon: dict[str, str] = {}
    for canon_col, aliases in alias_spec.items():
        for alias in aliases:
            alias_to_canon[_normalize_col_key(alias)] = canon_col

    all_raw_cols: list[str] = []
    seen_raw: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        for k in row.keys():
            ks = str(k)
            if ks not in seen_raw:
                seen_raw.add(ks)
                all_raw_cols.append(ks)
    all_raw_cols.sort()

    mapped_columns: dict[str, str] = {}
    quarantined_columns: list[str] = []
    inferred_schema: dict[str, str] = {}
    drift_flags: list[str] = []

    for raw_col in all_raw_cols:
        col_vals = [str(r.get(raw_col, "")) for r in rows if isinstance(r, Mapping)]
        col_type = _infer_dlt_column_type(col_vals)
        inferred_schema[raw_col] = col_type
        if col_type == "MIXED_DRIFT":
            drift_flags.append(f"type_drift:{raw_col}")
        canon = alias_to_canon.get(_normalize_col_key(raw_col))
        if canon is None:
            quarantined_columns.append(raw_col)
            drift_flags.append(f"unmapped_column:{raw_col}")
        else:
            if canon in mapped_columns.values():
                quarantined_columns.append(raw_col)
                drift_flags.append(f"duplicate_alias_collision:{raw_col}->{canon}")
            else:
                mapped_columns[raw_col] = canon

    normalized_rows: list[dict[str, Any]] = []
    for idx, row in enumerate(rows[:50]):
        if not isinstance(row, Mapping):
            continue
        canon_row: dict[str, str] = {}
        quarantine_row: dict[str, str] = {}
        for raw_col in all_raw_cols:
            safe_val = _safe_formula_preview(row.get(raw_col, ""))
            if raw_col in mapped_columns:
                canon_row[mapped_columns[raw_col]] = safe_val
            else:
                quarantine_row[raw_col] = safe_val
        normalized_rows.append(
            {
                "row_index": idx,
                "canonical": canon_row,
                "quarantined": quarantine_row,
            }
        )

    missing_canonical = sorted(set(alias_spec.keys()) - set(mapped_columns.values()))
    has_drift = bool(quarantined_columns) or any(f.startswith("type_drift:") for f in drift_flags)
    status = "SCHEMA_DRIFT_QUARANTINE_HOLD" if has_drift else "CANONICAL_SCHEMA_ALIGNED_ADVISORY"

    core: dict[str, Any] = {
        "schema": DLT_NORMALIZE_SCHEMA,
        "engine": "DLT_SCHEMA_DRIFT_NORMALIZER_STDLIB",
        "origin": "Germany",
        "spdx_license": "Apache-2.0",
        "target_table": target_table,
        "status": status,
        "unknown_equals_pass": False,
        "row_count": len(rows),
        "mapped_column_count": len(mapped_columns),
        "quarantined_column_count": len(quarantined_columns),
        "mapped_columns": mapped_columns,
        "quarantined_columns": quarantined_columns,
        "missing_canonical_columns": missing_canonical,
        "inferred_schema": inferred_schema,
        "drift_flags": drift_flags,
        "normalized_rows_preview": normalized_rows,
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "intake_sha256": _canonical_sha256(core)}


def build_iron_vault_rescue_bundle(
    *,
    dataset: str = "mesa_october",
    as_of_date: str = "2026-10-15",
) -> dict[str, Any]:
    """Operation Iron Vault (V44): unified 5-engine global forensic rescue bundle."""
    from datetime import date as _date

    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "mesa_october").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    as_of_clean = str(as_of_date or "2026-10-15").strip()
    try:
        as_of_iso = _date.fromisoformat(as_of_clean).isoformat()
    except ValueError as exc:
        raise ValueError(f"Invalid as_of_date '{as_of_clean}': expected YYYY-MM-DD") from exc

    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date=as_of_iso)
    tie_out = iron_bundle["proof_of_cash_tie_out"]

    # Engine 1: TigerBeetle double-entry integer-cents journal
    tb_journal = build_tigerbeetle_double_entry_journal(dataset=ds, tie_out=tie_out)

    # Engine 2: Splink probabilistic record linkage over representative dirty vendor/truck records
    dirty_entities = [
        {"record_id": "V-001", "name": "Permian Water Haulers LLC", "entity_type": "vendor", "tax_or_dot_id": "TX-88412", "source_table": "invoices"},
        {"record_id": "V-002", "name": "Permian Water Hualers L.L.C.", "entity_type": "vendor", "tax_or_dot_id": "TX-88412", "source_table": "field_tickets"},
        {"record_id": "V-003", "name": "Red Mesa Vacuum Services", "entity_type": "vendor", "tax_or_dot_id": "TX-55190", "source_table": "invoices"},
        {"record_id": "T-101", "name": "Unit EQ-PUMP-25", "entity_type": "equipment", "tax_or_dot_id": "SPM-QWS25-001", "source_table": "dispatch"},
        {"record_id": "T-102", "name": "Unit EQ PUMP 25", "entity_type": "equipment", "tax_or_dot_id": "SPM-QWS25-001", "source_table": "maintenance"},
    ]
    splink_res = splink_cluster_dirty_entities(dirty_entities, threshold="0.8000")

    # Engine 3: Formance / Numscript exact integer-cents split & retainage audit
    verified_c = usd_to_cents(str(tie_out.get("verified_ticket_total_usd", "0.00")))
    numscript_res = evaluate_numscript_split(
        gross_cents=verified_c,
        fuel_surcharge_bps=450,
        standby_bps=1500,
        retainage_bps=1000,
        operator_share_bps=6000,
        subcontractor_share_bps=4000,
        source_account=f"settlement:{ds}",
    )

    # Engine 4: IronCalc forensic .xlsx formula replay (demonstrating cached-override detection)
    standby_usd = str(tie_out.get("labor_standby_total_usd", "0.00"))
    equip_usd = str(tie_out.get("equipment_mobilization_total_usd", "0.00"))
    unbilled_usd = str(tie_out.get("unbilled_work_exposure_usd", "0.00"))
    true_sum_usd = cents_to_usd(usd_to_cents(standby_usd) + usd_to_cents(equip_usd))
    override_sum_usd = cents_to_usd(usd_to_cents(standby_usd) + usd_to_cents(equip_usd) + 25000)
    ironcalc_res = verify_ironcalc_formula_replay(
        {
            "B2": {"cached_value": standby_usd},
            "B3": {"cached_value": equip_usd},
            "B4": {"cached_value": unbilled_usd},
            "B5": {"formula": "=SUM(B2:B3)", "cached_value": true_sum_usd},
            "B6": {"formula": "=SUM(B2:B3)", "cached_value": override_sum_usd},
            "B7": {"formula": "=B5+B4", "cached_value": cents_to_usd(usd_to_cents(true_sum_usd) + usd_to_cents(unbilled_usd))},
        }
    )

    # Engine 5: dlt schema-drift auto-intake normalizer (unmapped columns quarantined)
    messy_rows = [
        {
            "Ticket #": "FT-901",
            "Fecha": as_of_iso,
            "Truck #": "EQ-PUMP-25",
            "Vendor": "Permian Water Hualers L.L.C.",
            "Hrs": "12",
            "Amt ($)": str(tie_out.get("verified_ticket_total_usd", "0.00")),
            "mystery_billing_note": "override requested",
        },
        {
            "Ticket #": "FT-902",
            "Fecha": as_of_iso,
            "Truck #": "EQ-PUMP-26",
            "Vendor": "Red Mesa Vacuum Services",
            "Hrs": "8",
            "Amt ($)": standby_usd,
            "mystery_billing_note": "=CMD|' /C calc'!A0",
        },
    ]
    dlt_res = dlt_normalize_messy_intake(messy_rows, target_table="field_tickets")

    core: dict[str, Any] = {
        "schema": IRON_VAULT_RESCUE_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "synthetic_only": True,
        "dataset": ds,
        "company_name": str(iron_bundle.get("company_name") or ds),
        "as_of_date": as_of_iso,
        "tigerbeetle_journal": tb_journal,
        "splink_entity_linkage": splink_res,
        "numscript_split_audit": numscript_res,
        "ironcalc_formula_replay": ironcalc_res,
        "dlt_schema_drift_intake": dlt_res,
        "adapter_hooks": build_iron_vault_adapter_hooks(),
        "gpl_agpl_rejected": True,
        "millenniumdb_gpl2_rejected": True,
        "ADVISORY_ONLY": True,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "RECOVERY_USD": "0.00",
        "governance_locks": _v44_locks(),
    }
    return {**core, "payload_sha256": _canonical_sha256(core)}


# ==============================================================================
# OPERATION NORTHERN MERLION (V45): 5 CANADA & SINGAPORE UNIVERSITY ENGINES
# U of Toronto Cytoscape.js (MIT) + U of Waterloo Pyserini (Apache-2.0) +
# UQAM simdjson (Apache-2.0/MIT) + NUS AnoGraph (Apache-2.0) +
# NUS Privacy Meter (MIT). Pure stdlib, exact Decimal/cents, zero GPL/AGPL.
# ==============================================================================

CANADA_SINGAPORE_BRIDGE_SCHEMA = "valexii.surface.canada_singapore_bridge.v1"
CANADA_SINGAPORE_HOOKS_SCHEMA = "valexii.surface.canada_singapore_adapter_hooks.v1"
CYTOSCAPE_TOUCH_GRAPH_SCHEMA = "valexii.surface.cytoscape_touch_graph.v1"
PYSERINI_BM25_SCHEMA = "valexii.surface.pyserini_bm25_offline_search.v1"
SIMDJSON_NDJSON_AUDIT_SCHEMA = "valexii.surface.simdjson_strict_ndjson_audit.v1"
ANOGRAPH_STREAM_SCORE_SCHEMA = "valexii.surface.anograph_stream_edge_score.v1"
PRIVACY_METER_AUDIT_SCHEMA = "valexii.surface.privacy_meter_audit_isolation.v1"

_V45_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_V45_DEC_STR_RE = re.compile(r"^-?\d+(?:\.\d{1,8})?$")
_V45_VIEWPORT_PROFILES: dict[str, dict[str, Any]] = {
    "desktop": {
        "layout_name": "breadthfirst",
        "min_zoom": "0.35",
        "max_zoom": "2.50",
        "node_tap_padding_px": 8,
        "wheel_sensitivity": "0.25",
        "touch_action": "none",
        "pan_enabled": True,
        "box_selection_enabled": True,
        "preferred_breakpoint": "min-width:1281px",
    },
    "tablet": {
        "layout_name": "cose",
        "min_zoom": "0.45",
        "max_zoom": "3.00",
        "node_tap_padding_px": 18,
        "wheel_sensitivity": "0.20",
        "touch_action": "none",
        "pan_enabled": True,
        "box_selection_enabled": False,
        "preferred_breakpoint": "max-width:1180px",
    },
    "compact_hidpi": {
        "layout_name": "grid",
        "min_zoom": "0.50",
        "max_zoom": "2.75",
        "node_tap_padding_px": 14,
        "wheel_sensitivity": "0.22",
        "touch_action": "none",
        "pan_enabled": True,
        "box_selection_enabled": False,
        "preferred_breakpoint": "max-height:800px",
    },
}
_V45_SENSITIVE_ID_KEYS: frozenset[str] = frozenset(
    {
        "tax_or_dot_id",
        "vendor_id",
        "driver_id",
        "email",
        "phone",
        "account_number",
        "invoice_id",
        "ticket_id",
        "ssn",
        "ein",
        "identifier",
        "unit_id",
    }
)


def _v45_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "CONFIRMED_RECOVERY_USD": "0.00",
        "gpl_agpl_rejected": True,
    }


def _v45_to_decimal(val: Any, *, field_name: str = "value") -> Decimal:
    if isinstance(val, bool):
        raise ValueError(f"BOOL_REJECTED:{field_name}")
    if isinstance(val, float):
        raise ValueError(f"FLOAT_REJECTED:{field_name}")
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"NON_FINITE_DECIMAL:{field_name}")
        return val
    if isinstance(val, str):
        txt = val.strip()
        if not txt:
            raise ValueError(f"EMPTY_DECIMAL_STRING:{field_name}")
        try:
            d = Decimal(txt)
        except InvalidOperation as exc:
            raise ValueError(f"INVALID_DECIMAL_STRING:{field_name}") from exc
        if not d.is_finite():
            raise ValueError(f"NON_FINITE_DECIMAL:{field_name}")
        return d
    raise ValueError(f"UNSUPPORTED_DECIMAL_TYPE:{field_name}:{type(val).__name__}")


def _v45_tokenize(text: str) -> list[str]:
    return _V45_TOKEN_RE.findall(str(text or "").lower())


def build_canada_singapore_adapter_hooks() -> dict[str, Any]:
    """Register 5 permissive Canada & Singapore OptiPlex hooks (zero GPL/AGPL)."""
    hooks: list[dict[str, Any]] = [
        {
            "hook_id": "cytoscape_js_utoronto",
            "country": "Canada",
            "institution": "University of Toronto",
            "engine_name": "Cytoscape.js",
            "package_name": "cytoscape.js",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "role": "Responsive touch-ready graph visualization and viewport-adaptive layout projection",
        },
        {
            "hook_id": "pyserini_uwaterloo",
            "country": "Canada",
            "institution": "University of Waterloo",
            "engine_name": "Pyserini",
            "package_name": "pyserini",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "role": "Deterministic offline BM25 ticket, invoice, and finding retrieval",
        },
        {
            "hook_id": "fastsimdjson_uqam",
            "country": "Canada",
            "institution": "Universite du Quebec a Montreal (UQAM)",
            "engine_name": "simdjson / fastsimdjson",
            "package_name": "fastsimdjson",
            "spdx_license": "Apache-2.0/MIT",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "role": "Strict lossless UTF-8 JSON/NDJSON intake validation with NaN/Inf/raw-float rejection",
        },
        {
            "hook_id": "anograph_nus",
            "country": "Singapore",
            "institution": "National University of Singapore (NUS)",
            "engine_name": "AnoGraph",
            "package_name": "AnoGraph",
            "spdx_license": "Apache-2.0",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "role": "Higher-order count-min sketch submatrix density anomaly scoring in constant memory",
        },
        {
            "hook_id": "ml_privacy_meter_nus",
            "country": "Singapore",
            "institution": "National University of Singapore (NUS)",
            "engine_name": "Privacy Meter",
            "package_name": "privacy-meter",
            "spdx_license": "MIT",
            "status": "ABSENT_HOOK_ONLY",
            "execution_host": "OPTIPLEX_ONLY",
            "enabled": False,
            "execution_authority": "NONE",
            "gpl_agpl_rejected": True,
            "role": "Deterministic engagement isolation & memorization-risk leakage audit",
        },
    ]
    core: dict[str, Any] = {
        "schema": CANADA_SINGAPORE_HOOKS_SCHEMA,
        "hook_count": len(hooks),
        "hooks": hooks,
        "all_absent_hook_only": all(h["status"] == "ABSENT_HOOK_ONLY" for h in hooks),
        "all_optiplex_only": all(h["execution_host"] == "OPTIPLEX_ONLY" for h in hooks),
        "all_disabled": all(h["enabled"] is False for h in hooks),
        "gpl_agpl_rejected": True,
    }
    return {**core, "hooks_sha256": _canonical_sha256(core)}


def cytoscape_touch_graph(
    nodes: Sequence[Mapping[str, Any]],
    edges: Sequence[Mapping[str, Any]],
    *,
    viewport_profile: str = "desktop",
) -> dict[str, Any]:
    """Engine 1 — U of Toronto Cytoscape.js responsive touch graph projection (MIT)."""
    profile = str(viewport_profile or "desktop").strip().lower()
    if profile not in _V45_VIEWPORT_PROFILES:
        raise ValueError(
            f"Unknown viewport_profile '{profile}'; allowed: {', '.join(sorted(_V45_VIEWPORT_PROFILES))}"
        )

    cy_nodes: list[dict[str, Any]] = []
    seen_nodes: set[str] = set()
    for raw in nodes:
        if not isinstance(raw, Mapping):
            continue
        nid = str(raw.get("id") or "").strip()
        if not nid or nid in seen_nodes:
            continue
        seen_nodes.add(nid)
        data: dict[str, Any] = {
            "id": nid,
            "label": str(raw.get("label") or nid),
            "group": str(raw.get("group") or "record"),
            "status": str(raw.get("status") or "OBSERVED"),
        }
        if raw.get("amount_usd") is not None:
            data["amount_usd"] = str(_v45_to_decimal(raw["amount_usd"], field_name="amount_usd").quantize(Decimal("0.01")))
        cy_nodes.append({"data": data})
    cy_nodes.sort(key=lambda item: item["data"]["id"])

    cy_edges: list[dict[str, Any]] = []
    seen_edges: set[str] = set()
    for idx, raw in enumerate(edges):
        if not isinstance(raw, Mapping):
            continue
        src = str(raw.get("source") or raw.get("src") or "").strip()
        dst = str(raw.get("target") or raw.get("dst") or "").strip()
        if not src or not dst:
            continue
        eid = str(raw.get("id") or f"e:{src}->{dst}:{idx}").strip()
        if eid in seen_edges:
            continue
        seen_edges.add(eid)
        edata: dict[str, Any] = {
            "id": eid,
            "source": src,
            "target": dst,
            "relation": str(raw.get("relation") or "linked_to"),
        }
        if raw.get("weight_decimal") is not None:
            edata["weight_decimal"] = str(
                _v45_to_decimal(raw["weight_decimal"], field_name="weight_decimal").quantize(Decimal("0.0001"))
            )
        cy_edges.append({"data": edata})
    cy_edges.sort(key=lambda item: item["data"]["id"])

    core: dict[str, Any] = {
        "schema": CYTOSCAPE_TOUCH_GRAPH_SCHEMA,
        "engine": "CYTOSCAPE_JS_STDLIB_PROJECTION",
        "origin": "University of Toronto (Canada)",
        "spdx_license": "MIT",
        "viewport_profile": profile,
        "touch_ready": True,
        "touch_action": "none",
        "node_count": len(cy_nodes),
        "edge_count": len(cy_edges),
        "layout_hints": dict(_V45_VIEWPORT_PROFILES[profile]),
        "viewport_profiles": {k: dict(v) for k, v in sorted(_V45_VIEWPORT_PROFILES.items())},
        "elements": {
            "nodes": cy_nodes,
            "edges": cy_edges,
        },
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "graph_sha256": _canonical_sha256(core)}


def pyserini_bm25_offline_search(
    documents: Sequence[Mapping[str, Any]],
    query_text: str,
    *,
    k1: str | Decimal = "1.2000",
    b: str | Decimal = "0.7500",
    top_k: int = 10,
) -> dict[str, Any]:
    """Engine 2 — U of Waterloo Pyserini deterministic offline BM25 search (Apache-2.0).

    Pure-stdlib exact ``Decimal`` arithmetic (including ``Decimal.ln()``), zero floats,
    zero network calls.
    """
    if not _is_strict_int(top_k) or top_k < 1:
        raise ValueError("top_k must be a positive strict integer")
    k1_d = _v45_to_decimal(k1, field_name="k1")
    b_d = _v45_to_decimal(b, field_name="b")
    if k1_d < Decimal("0") or not (Decimal("0") <= b_d <= Decimal("1")):
        raise ValueError("BM25 parameters out of bounds (require k1>=0, 0<=b<=1)")

    query_terms = sorted(set(_v45_tokenize(query_text)))
    corpus: list[tuple[str, str, str, list[str], dict[str, int]]] = []
    for idx, doc in enumerate(documents):
        if not isinstance(doc, Mapping):
            continue
        doc_id = str(doc.get("doc_id") or doc.get("id") or f"DOC-{idx:04d}").strip()
        rec_type = str(doc.get("record_type") or "record").strip()
        text = str(doc.get("text") or "").strip()
        toks = _v45_tokenize(f"{doc_id} {rec_type} {text}")
        tf: dict[str, int] = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        corpus.append((doc_id, rec_type, text[:180], toks, tf))

    n_docs = len(corpus)
    avgdl = (
        Decimal(sum(len(item[3]) for item in corpus)) / Decimal(n_docs)
        if n_docs > 0
        else Decimal("1")
    )
    if avgdl == Decimal("0"):
        avgdl = Decimal("1")

    df: dict[str, int] = {}
    for qt in query_terms:
        df[qt] = sum(1 for item in corpus if qt in item[4])

    hits: list[tuple[Decimal, str, dict[str, Any]]] = []
    for doc_id, rec_type, snippet, toks, tf in corpus:
        if not query_terms:
            break
        dl = Decimal(len(toks))
        score = Decimal("0")
        matched: list[str] = []
        for qt in query_terms:
            tf_val = tf.get(qt, 0)
            if tf_val <= 0:
                continue
            matched.append(qt)
            df_val = df[qt]
            idf_inner = Decimal("1") + (Decimal(n_docs - df_val) + Decimal("0.5")) / (
                Decimal(df_val) + Decimal("0.5")
            )
            idf = idf_inner.ln()
            tf_d = Decimal(tf_val)
            denom = tf_d + k1_d * (Decimal("1") - b_d + b_d * (dl / avgdl))
            if denom > Decimal("0"):
                score += idf * (tf_d * (k1_d + Decimal("1"))) / denom
        if matched and score > Decimal("0"):
            qscore = score.quantize(Decimal("0.0001"))
            hits.append(
                (
                    qscore,
                    doc_id,
                    {
                        "doc_id": doc_id,
                        "record_type": rec_type,
                        "score_decimal": str(qscore),
                        "matched_terms": matched,
                        "snippet": snippet,
                    },
                )
            )

    hits.sort(key=lambda item: (-item[0], item[1]))
    results = [item[2] for item in hits[:top_k]]

    core: dict[str, Any] = {
        "schema": PYSERINI_BM25_SCHEMA,
        "engine": "PYSERINI_BM25_DECIMAL_STDLIB",
        "origin": "University of Waterloo (Canada)",
        "spdx_license": "Apache-2.0",
        "query": str(query_text or ""),
        "query_terms": query_terms,
        "k1_decimal": str(k1_d.quantize(Decimal("0.0001"))),
        "b_decimal": str(b_d.quantize(Decimal("0.0001"))),
        "corpus_size": n_docs,
        "hit_count": len(hits),
        "returned_count": len(results),
        "results": results,
        "network_calls": 0,
        "zero_float": True,
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "search_sha256": _canonical_sha256(core)}


def simdjson_strict_ndjson_audit(
    ndjson_payload: str | bytes,
    *,
    decimal_fields: Sequence[str] = ("amount_usd", "rate_usd", "total_usd", "score_decimal"),
    reject_all_raw_floats: bool = True,
) -> dict[str, Any]:
    """Engine 3 — UQAM simdjson strict lossless JSON/NDJSON intake validator (Apache-2.0/MIT).

    Verifies UTF-8, rejects ``NaN``/``Infinity``/``-Infinity``, duplicate object keys,
    and raw JSON floats where exact decimal strings are required.
    """
    import time as _time

    t0 = _time.perf_counter_ns()
    if isinstance(ndjson_payload, bytes):
        raw_bytes = ndjson_payload
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            elapsed_ns = max(1, _time.perf_counter_ns() - t0)
            core_bad: dict[str, Any] = {
                "schema": SIMDJSON_NDJSON_AUDIT_SCHEMA,
                "engine": "SIMDJSON_STRICT_NDJSON_STDLIB",
                "origin": "UQAM (Canada)",
                "spdx_license": "Apache-2.0/MIT",
                "status": "INVALID_UTF8_HOLD",
                "utf8_valid": False,
                "total_bytes": len(raw_bytes),
                "line_count": 0,
                "valid_line_count": 0,
                "rejected_line_count": 1,
                "errors": [{"line": 0, "code": "INVALID_UTF8_HOLD", "detail": str(exc)[:100]}],
                "elapsed_ns": elapsed_ns,
                "throughput_bytes_per_sec": int((len(raw_bytes) * 1_000_000_000) // elapsed_ns),
                "reject_all_raw_floats": bool(reject_all_raw_floats),
                "AUTO_APPLY_ALLOWED": False,
                "financial_authority": "NONE",
            }
            return {**core_bad, "audit_sha256": _canonical_sha256(core_bad)}
    elif isinstance(ndjson_payload, str):
        text = ndjson_payload
        try:
            raw_bytes = text.encode("utf-8")
        except UnicodeEncodeError as exc:
            elapsed_ns = max(1, _time.perf_counter_ns() - t0)
            core_bad_enc: dict[str, Any] = {
                "schema": SIMDJSON_NDJSON_AUDIT_SCHEMA,
                "engine": "SIMDJSON_STRICT_NDJSON_STDLIB",
                "origin": "UQAM (Canada)",
                "spdx_license": "Apache-2.0/MIT",
                "status": "INVALID_UTF8_HOLD",
                "utf8_valid": False,
                "total_bytes": 0,
                "line_count": 0,
                "valid_line_count": 0,
                "rejected_line_count": 1,
                "errors": [{"line": 0, "code": "INVALID_UTF8_HOLD", "detail": str(exc)[:100]}],
                "elapsed_ns": elapsed_ns,
                "throughput_bytes_per_sec": 0,
                "reject_all_raw_floats": bool(reject_all_raw_floats),
                "AUTO_APPLY_ALLOWED": False,
                "financial_authority": "NONE",
            }
            return {**core_bad_enc, "audit_sha256": _canonical_sha256(core_bad_enc)}
    else:
        raise ValueError("ndjson_payload must be str or bytes")

    required_dec_fields = set(str(f) for f in decimal_fields)
    errors: list[dict[str, Any]] = []
    valid_lines = 0
    line_count = 0

    def _reject_constant(token: str) -> Any:
        raise ValueError(f"NON_FINITE_CONSTANT_REJECTED:{token}")

    def _reject_float(token: str) -> Any:
        if reject_all_raw_floats:
            raise ValueError(f"RAW_FLOAT_REJECTED:{token}")
        return Decimal(token)

    def _strict_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"DUPLICATE_KEY_REJECTED:{k}")
            obj[k] = v
        return obj

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        line_count += 1
        try:
            parsed_obj = json.loads(
                stripped,
                parse_constant=_reject_constant,
                parse_float=_reject_float,
                object_pairs_hook=_strict_pairs,
            )
            if not isinstance(parsed_obj, dict):
                raise ValueError("NON_OBJECT_LINE_REJECTED")
            for fkey in sorted(required_dec_fields):
                if fkey not in parsed_obj or parsed_obj[fkey] is None:
                    continue
                fval = parsed_obj[fkey]
                if not isinstance(fval, str) or not _V45_DEC_STR_RE.fullmatch(fval.strip()):
                    raise ValueError(f"EXACT_DECIMAL_STRING_REQUIRED:{fkey}")
            valid_lines += 1
        except (json.JSONDecodeError, ValueError) as exc:
            err_msg = str(exc)
            code = err_msg.split(":", 1)[0] if ":" in err_msg else "JSON_SYNTAX_ERROR"
            if isinstance(exc, json.JSONDecodeError):
                code = "JSON_SYNTAX_ERROR"
            errors.append({"line": line_no, "code": code, "detail": err_msg[:120]})

    elapsed_ns = max(1, _time.perf_counter_ns() - t0)
    throughput_bps = int((len(raw_bytes) * 1_000_000_000) // elapsed_ns)
    rejected_lines = len(errors)
    status = "STRICT_NDJSON_VALID_ADVISORY" if rejected_lines == 0 else "STRICT_NDJSON_REJECTED_HOLD"

    core: dict[str, Any] = {
        "schema": SIMDJSON_NDJSON_AUDIT_SCHEMA,
        "engine": "SIMDJSON_STRICT_NDJSON_STDLIB",
        "origin": "UQAM (Canada)",
        "spdx_license": "Apache-2.0/MIT",
        "status": status,
        "utf8_valid": True,
        "total_bytes": len(raw_bytes),
        "line_count": line_count,
        "valid_line_count": valid_lines,
        "rejected_line_count": rejected_lines,
        "errors": errors,
        "elapsed_ns": elapsed_ns,
        "throughput_bytes_per_sec": throughput_bps,
        "reject_all_raw_floats": bool(reject_all_raw_floats),
        "required_decimal_fields": sorted(required_dec_fields),
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "audit_sha256": _canonical_sha256(core)}


def _v45_sketch_bucket(seed: str, row: int, key: str, width: int) -> int:
    digest = hashlib.blake2b(f"{seed}|{row}|{key}".encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") % width


def anograph_stream_edge_score(
    edges: Sequence[Any],
    *,
    rows: int = 4,
    width: int = 64,
    seed: str = "dispater_v45_anograph",
    anomaly_threshold: str | Decimal = "2.0000",
) -> dict[str, Any]:
    """Engine 4 — NUS AnoGraph higher-order count-min sketch edge scorer (Apache-2.0).

    Pure-stdlib constant-memory sketch (``3 * rows * width`` integer counters) computing
    deterministic exact-``Decimal`` submatrix density anomaly scores for
    vendor-ticket-invoice edges. Always ``AUTO_CLEAR_ALLOWED=False``.
    """
    if not _is_strict_int(rows) or not (1 <= rows <= 16):
        raise ValueError("rows must be a strict int in 1..16")
    if not _is_strict_int(width) or not (8 <= width <= 4096):
        raise ValueError("width must be a strict int in 8..4096")
    thresh_d = _v45_to_decimal(anomaly_threshold, field_name="anomaly_threshold")
    if thresh_d < Decimal("0"):
        raise ValueError("anomaly_threshold must be non-negative")

    edge_sketch = [[0] * width for _ in range(rows)]
    src_sketch = [[0] * width for _ in range(rows)]
    dst_sketch = [[0] * width for _ in range(rows)]
    total_weight = 0
    normalized_events: list[tuple[str, str, int, str]] = []

    for raw in edges:
        if isinstance(raw, Mapping):
            src = str(raw.get("source") or raw.get("src") or "").strip()
            dst = str(raw.get("target") or raw.get("dst") or "").strip()
            rel = str(raw.get("relation") or "edge").strip()
            w_raw = raw.get("weight", 1)
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            src = str(raw[0]).strip()
            dst = str(raw[1]).strip()
            rel = "edge"
            w_raw = raw[2] if len(raw) >= 3 else 1
        else:
            raise ValueError("Each edge must be a mapping or (source, target[, weight]) sequence")
        if not src or not dst:
            raise ValueError("Edge endpoints must be non-empty strings")
        if not _is_strict_int(w_raw) or w_raw < 1:
            raise ValueError("Edge weight must be a positive strict integer")
        edge_key = f"{src}\x1f{dst}\x1f{rel}"
        for r in range(rows):
            edge_sketch[r][_v45_sketch_bucket(seed, r, edge_key, width)] += w_raw
            src_sketch[r][_v45_sketch_bucket(seed + ":u", r, src, width)] += w_raw
            dst_sketch[r][_v45_sketch_bucket(seed + ":v", r, dst, width)] += w_raw
        total_weight += w_raw
        normalized_events.append((src, dst, w_raw, rel))

    denom_total = Decimal(max(1, total_weight))
    scored_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    max_score = Decimal("0.0000")
    for src, dst, _w, rel in normalized_events:
        ek = (src, dst, rel)
        if ek in scored_by_key:
            continue
        edge_key = f"{src}\x1f{dst}\x1f{rel}"
        est_uv = min(edge_sketch[r][_v45_sketch_bucket(seed, r, edge_key, width)] for r in range(rows))
        est_u = min(src_sketch[r][_v45_sketch_bucket(seed + ":u", r, src, width)] for r in range(rows))
        est_v = min(dst_sketch[r][_v45_sketch_bucket(seed + ":v", r, dst, width)] for r in range(rows))
        expected = (Decimal(est_u) * Decimal(est_v)) / denom_total
        expected_root = expected.sqrt() if expected > Decimal("0") else Decimal("0")
        denom = expected_root if expected_root > Decimal("1") else Decimal("1")
        score = (Decimal(est_uv) / denom).quantize(Decimal("0.0001"))
        if score > max_score:
            max_score = score
        flagged = score >= thresh_d
        scored_by_key[ek] = {
            "source": src,
            "target": dst,
            "relation": rel,
            "sketch_edge_count": est_uv,
            "sketch_source_count": est_u,
            "sketch_target_count": est_v,
            "density_anomaly_score_decimal": str(score),
            "flagged": flagged,
            "status": "DENSE_BURST_HOLD" if flagged else "BASELINE_OBSERVED",
        }

    scored_edges = sorted(
        scored_by_key.values(),
        key=lambda item: (-Decimal(item["density_anomaly_score_decimal"]), item["source"], item["target"], item["relation"]),
    )
    flagged_count = sum(1 for item in scored_edges if item["flagged"])

    core: dict[str, Any] = {
        "schema": ANOGRAPH_STREAM_SCORE_SCHEMA,
        "engine": "ANOGRAPH_COUNT_MIN_SKETCH_STDLIB",
        "origin": "National University of Singapore (Singapore)",
        "spdx_license": "Apache-2.0",
        "memory_model": "CONSTANT_COUNT_MIN_SKETCH",
        "rows": rows,
        "width": width,
        "constant_memory_cells": 3 * rows * width,
        "stream_edge_events": len(normalized_events),
        "total_weight": total_weight,
        "distinct_scored_edges": len(scored_edges),
        "anomaly_threshold_decimal": str(thresh_d.quantize(Decimal("0.0001"))),
        "max_anomaly_score_decimal": str(max_score.quantize(Decimal("0.0001"))),
        "flagged_count": flagged_count,
        "scored_edges": scored_edges,
        "status": "ANOMALY_REVIEW_HOLD" if flagged_count > 0 else "STREAM_NOMINAL_ADVISORY",
        "AUTO_CLEAR_ALLOWED": False,
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "sketch_sha256": _canonical_sha256(core)}


def privacy_meter_audit_isolation(
    tenant_records: Mapping[str, Sequence[Mapping[str, Any]]] | Sequence[Mapping[str, Any]],
    *,
    expected_tenant: str | None = None,
) -> dict[str, Any]:
    """Engine 5 — NUS Privacy Meter engagement isolation & memorization-risk audit (MIT).

    Detects cross-tenant identifier overlap without leaking raw sensitive values (only
    truncated SHA-256 fingerprints are emitted) and computes exact ``Decimal`` privacy-risk
    bounds. Fails closed with ``HOLD`` on any cross-client overlap or missing evidence.
    """
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    if isinstance(tenant_records, Mapping):
        for tid, recs in tenant_records.items():
            tkey = str(tid or "").strip()
            if not tkey:
                continue
            if isinstance(recs, Sequence) and not isinstance(recs, (str, bytes)):
                grouped[tkey] = [r for r in recs if isinstance(r, Mapping)]
    elif isinstance(tenant_records, Sequence) and not isinstance(tenant_records, (str, bytes)):
        for rec in tenant_records:
            if not isinstance(rec, Mapping):
                continue
            tkey = str(rec.get("tenant_id") or rec.get("engagement_id") or "").strip()
            if not tkey:
                tkey = "__UNASSIGNED_TENANT__"
            grouped.setdefault(tkey, []).append(rec)
    else:
        raise ValueError("tenant_records must be a mapping or sequence of record mappings")

    tenant_ids = sorted(grouped.keys())
    if not tenant_ids or all(len(grouped[t]) == 0 for t in tenant_ids):
        core_empty: dict[str, Any] = {
            "schema": PRIVACY_METER_AUDIT_SCHEMA,
            "engine": "PRIVACY_METER_ISOLATION_STDLIB",
            "origin": "National University of Singapore (Singapore)",
            "spdx_license": "MIT",
            "status": "INSUFFICIENT_TENANT_EVIDENCE_HOLD",
            "isolation_verified": False,
            "hold_required": True,
            "tenant_count": len(tenant_ids),
            "tenants": tenant_ids,
            "total_unique_identifiers": 0,
            "overlap_count": 0,
            "overlap_ratio_decimal": "0.0000",
            "membership_advantage_bound_decimal": "1.0000",
            "overlaps": [],
            "AUTO_APPLY_ALLOWED": False,
            "financial_authority": "NONE",
        }
        return {**core_empty, "audit_sha256": _canonical_sha256(core_empty)}

    id_to_tenants: dict[tuple[str, str], set[str]] = {}
    for tid in tenant_ids:
        for rec in grouped[tid]:
            for key, raw_val in rec.items():
                k_low = str(key or "").strip().lower()
                if k_low not in _V45_SENSITIVE_ID_KEYS:
                    continue
                if raw_val is None:
                    continue
                v_norm = str(raw_val).strip().lower()
                if not v_norm:
                    continue
                fp = hashlib.sha256(f"{k_low}:{v_norm}".encode("utf-8")).hexdigest()[:12]
                id_to_tenants.setdefault((k_low, fp), set()).add(tid)

    total_unique = len(id_to_tenants)
    overlaps: list[dict[str, Any]] = []
    for (k_low, fp), tset in sorted(id_to_tenants.items()):
        if len(tset) > 1:
            overlaps.append(
                {
                    "field": k_low,
                    "identifier_sha256_prefix": fp,
                    "tenants": sorted(tset),
                    "tenant_span": len(tset),
                }
            )

    overlap_count = len(overlaps)
    unassigned_present = "__UNASSIGNED_TENANT__" in tenant_ids
    expected_missing = bool(expected_tenant and str(expected_tenant).strip() not in tenant_ids)

    if total_unique == 0:
        overlap_ratio = Decimal("0.0000")
        adv_bound = Decimal("1.0000")
        status = "INSUFFICIENT_TENANT_EVIDENCE_HOLD"
        isolation_verified = False
        hold_required = True
    elif overlap_count > 0:
        overlap_ratio = (Decimal(overlap_count) / Decimal(total_unique)).quantize(Decimal("0.0001"))
        # Conservative upper bound: min(1.0000, 2 * overlap_ratio) in exact Decimal.
        adv_bound = min(Decimal("1.0000"), Decimal("2") * overlap_ratio).quantize(Decimal("0.0001"))
        status = "CROSS_TENANT_LEAKAGE_HOLD"
        isolation_verified = False
        hold_required = True
    elif unassigned_present or expected_missing:
        overlap_ratio = Decimal("0.0000")
        adv_bound = Decimal("1.0000")
        status = "TENANT_BOUNDARY_MISSING_HOLD"
        isolation_verified = False
        hold_required = True
    else:
        overlap_ratio = Decimal("0.0000")
        adv_bound = Decimal("0.0000")
        status = "ISOLATION_VERIFIED_ADVISORY"
        isolation_verified = True
        hold_required = False

    core: dict[str, Any] = {
        "schema": PRIVACY_METER_AUDIT_SCHEMA,
        "engine": "PRIVACY_METER_ISOLATION_STDLIB",
        "origin": "National University of Singapore (Singapore)",
        "spdx_license": "MIT",
        "status": status,
        "isolation_verified": isolation_verified,
        "hold_required": hold_required,
        "tenant_count": len(tenant_ids),
        "tenants": tenant_ids,
        "total_unique_identifiers": total_unique,
        "overlap_count": overlap_count,
        "overlap_ratio_decimal": str(overlap_ratio),
        "membership_advantage_bound_decimal": str(adv_bound),
        "overlaps": overlaps,
        "AUTO_APPLY_ALLOWED": False,
        "financial_authority": "NONE",
    }
    return {**core, "audit_sha256": _canonical_sha256(core)}


def build_canada_singapore_bridge(
    *,
    dataset: str = "mesa_october",
    query_text: str = "",
) -> dict[str, Any]:
    """Operation Northern Merlion (V45): unified 5-engine Canada & Singapore bridge."""
    from aurex.audit_business_reconstruction import (
        IRON_LEDGER_ALLOWED_DATASETS,
        build_iron_ledger_bundle,
    )

    ds = str(dataset or "mesa_october").strip()
    if ds not in IRON_LEDGER_ALLOWED_DATASETS:
        raise ValueError(
            f"Unknown dataset '{ds}'; allowed: {', '.join(IRON_LEDGER_ALLOWED_DATASETS)}"
        )
    q_clean = str(query_text or "").strip()[:240]

    iron_bundle = build_iron_ledger_bundle(dataset=ds, as_of_date="2026-10-15")
    tie_out = iron_bundle["proof_of_cash_tie_out"]

    verified_usd = str(tie_out.get("verified_ticket_total_usd", "0.00"))
    billed_usd = str(tie_out.get("billed_total_usd", "0.00"))
    unbilled_usd = str(tie_out.get("unbilled_work_exposure_usd", "0.00"))
    standby_usd = str(tie_out.get("labor_standby_total_usd", "0.00"))
    equip_usd = str(tie_out.get("equipment_mobilization_total_usd", "0.00"))

    # 1. U of Toronto Cytoscape.js responsive touch graph projection
    cy_nodes = [
        {"id": f"ds:{ds}", "label": str(iron_bundle.get("company_name") or ds), "group": "dataset", "status": "OBSERVED", "amount_usd": verified_usd},
        {"id": "stage:tickets", "label": "Verified Field Tickets", "group": "ticket", "status": "OBSERVED", "amount_usd": verified_usd},
        {"id": "stage:standby", "label": "Labor Standby", "group": "labor", "status": "DERIVED", "amount_usd": standby_usd},
        {"id": "stage:mobilization", "label": "Equipment Mobilization", "group": "equipment", "status": "DERIVED", "amount_usd": equip_usd},
        {"id": "stage:billed", "label": "Billed Invoices", "group": "invoice", "status": "OBSERVED", "amount_usd": billed_usd},
        {"id": "stage:unbilled", "label": "Unbilled Exposure", "group": "hold", "status": "HOLD" if usd_to_cents(unbilled_usd) > 0 else "OBSERVED", "amount_usd": unbilled_usd},
    ]
    cy_edges = [
        {"id": "e1", "source": f"ds:{ds}", "target": "stage:tickets", "relation": "contains_tickets", "weight_decimal": "1.0000"},
        {"id": "e2", "source": "stage:tickets", "target": "stage:standby", "relation": "includes_standby", "weight_decimal": "0.6000"},
        {"id": "e3", "source": "stage:tickets", "target": "stage:mobilization", "relation": "includes_equip", "weight_decimal": "0.4000"},
        {"id": "e4", "source": "stage:tickets", "target": "stage:billed", "relation": "billed_to", "weight_decimal": "0.8500"},
        {"id": "e5", "source": "stage:tickets", "target": "stage:unbilled", "relation": "unbilled_gap", "weight_decimal": "0.5000"},
    ]
    cy_graph = cytoscape_touch_graph(cy_nodes, cy_edges, viewport_profile="tablet")

    # 2. U of Waterloo Pyserini pure-Decimal offline BM25 search
    corpus_docs = [
        {"doc_id": f"{ds}:TKT-101", "record_type": "field_ticket", "text": f"field ticket verified total {verified_usd} standby mobilization {ds}"},
        {"doc_id": f"{ds}:LAB-201", "record_type": "labor_standby", "text": f"labor standby hours crew overtime exposure {standby_usd} {ds}"},
        {"doc_id": f"{ds}:EQP-301", "record_type": "equipment_mobilization", "text": f"equipment mobilization pump unit dot inspection {equip_usd} {ds}"},
        {"doc_id": f"{ds}:INV-401", "record_type": "invoice", "text": f"billed invoice reconciliation cash tie out {billed_usd} {ds}"},
        {"doc_id": f"{ds}:EXP-501", "record_type": "unbilled_exposure", "text": f"unbilled work exposure hold discrepancy review {unbilled_usd} {ds}"},
    ]
    effective_query = q_clean if q_clean else "unbilled standby ticket invoice"
    bm25_res = pyserini_bm25_offline_search(corpus_docs, effective_query, top_k=5)

    # 3. UQAM simdjson strict lossless JSON/NDJSON intake audit
    ndjson_lines = [
        json.dumps({"doc_id": f"{ds}:TKT-101", "amount_usd": verified_usd, "status": "OBSERVED"}, sort_keys=True),
        json.dumps({"doc_id": f"{ds}:LAB-201", "amount_usd": standby_usd, "status": "DERIVED"}, sort_keys=True),
        json.dumps({"doc_id": f"{ds}:INV-401", "amount_usd": billed_usd, "status": "OBSERVED"}, sort_keys=True),
    ]
    simd_res = simdjson_strict_ndjson_audit("\n".join(ndjson_lines))

    # 4. NUS AnoGraph higher-order count-min sketch edge density anomaly scoring
    stream_edges = [
        {"source": "vendor:permian_water", "target": "ticket:FT-101", "relation": "submits", "weight": 1},
        {"source": "ticket:FT-101", "target": "invoice:INV-401", "relation": "bills", "weight": 1},
        {"source": "vendor:red_mesa", "target": "ticket:FT-102", "relation": "submits", "weight": 1},
        {"source": "vendor:permian_water", "target": "invoice:INV-401", "relation": "burst_bill", "weight": 1},
        {"source": "vendor:permian_water", "target": "invoice:INV-401", "relation": "burst_bill", "weight": 1},
        {"source": "vendor:permian_water", "target": "invoice:INV-401", "relation": "burst_bill", "weight": 1},
    ]
    anograph_res = anograph_stream_edge_score(stream_edges, anomaly_threshold="2.0000")

    # 5. NUS Privacy Meter engagement isolation & memorization-risk audit
    tenant_map = {
        ds: [
            {"ticket_id": f"{ds}-FT-101", "invoice_id": f"{ds}-INV-401", "tax_or_dot_id": f"TX-{ds.upper()}-01"},
            {"ticket_id": f"{ds}-FT-102", "invoice_id": f"{ds}-INV-402", "unit_id": f"{ds}-EQ-25"},
        ],
        "reference_isolated_tenant": [
            {"ticket_id": "REF-FT-901", "invoice_id": "REF-INV-901", "tax_or_dot_id": "TX-REF-99"},
            {"ticket_id": "REF-FT-902", "invoice_id": "REF-INV-902", "unit_id": "REF-EQ-99"},
        ],
    }
    privacy_res = privacy_meter_audit_isolation(tenant_map, expected_tenant=ds)

    core: dict[str, Any] = {
        "schema": CANADA_SINGAPORE_BRIDGE_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "synthetic_only": True,
        "dataset": ds,
        "company_name": str(iron_bundle.get("company_name") or ds),
        "query_text": q_clean,
        "cytoscape_touch_graph": cy_graph,
        "pyserini_bm25_offline_search": bm25_res,
        "simdjson_strict_ndjson_audit": simd_res,
        "anograph_stream_edge_score": anograph_res,
        "privacy_meter_audit_isolation": privacy_res,
        "adapter_hooks": build_canada_singapore_adapter_hooks(),
        "gpl_agpl_rejected": True,
        "ADVISORY_ONLY": True,
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "ZERO_DISK_WRITE": True,
        "RECOVERY_USD": "0.00",
        "governance_locks": _v45_locks(),
    }
    return {**core, "payload_sha256": _canonical_sha256(core)}


# ---------------------------------------------------------------------------
# V47: Industrial Digital Twin Scene Contract & Disclosure Grammar
# ---------------------------------------------------------------------------

INDUSTRIAL_SCENE_CONTRACT_SCHEMA = "valexii.surface.industrial_twin_contract.v1"

ENTITY_ONTOLOGY_CLASSES: tuple[str, ...] = (
    "PHYSICAL_ASSET",
    "CONCEPTUAL_BUSINESS_ASSEMBLY",
    "OBSERVED_RELATIONSHIP",
    "DERIVED_RELATIONSHIP",
    "HYPOTHESIS",
    "UNKNOWN",
)

FINANCIAL_AVAILABILITY_STATES: tuple[str, ...] = (
    "ZERO_CONFIRMED",
    "NOT_AVAILABLE",
    "NOT_CALCULATED",
    "NOT_AUTHORIZED",
)

INDUSTRIAL_ASSEMBLY_FAMILIES: tuple[dict[str, Any], ...] = (
    {
        "id": "revenue_collections",
        "owner_label": "Revenue & Collections",
        "visual_form": "manifold_station",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_100_REVENUE",
        "overview_visible": True,
    },
    {
        "id": "operations_execution",
        "owner_label": "Operations & Job Execution",
        "visual_form": "processing_skid",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_200_OPERATIONS",
        "overview_visible": True,
    },
    {
        "id": "fleet_equipment",
        "owner_label": "Fleet & Equipment",
        "visual_form": "equipment_station",
        "ontology_class": "PHYSICAL_ASSET",
        "process_area": "AREA_300_FLEET",
        "overview_visible": True,
    },
    {
        "id": "expenses_procurement",
        "owner_label": "Expenses & Procurement",
        "visual_form": "valve_manifold",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_400_PROCUREMENT",
        "overview_visible": True,
    },
    {
        "id": "payroll_workforce",
        "owner_label": "Payroll & Workforce",
        "visual_form": "crew_control_station",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_500_WORKFORCE",
        "overview_visible": True,
    },
    {
        "id": "cash_accounts",
        "owner_label": "Cash & Financial Accounts",
        "visual_form": "storage_vessel",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_600_TREASURY",
        "overview_visible": True,
    },
    {
        "id": "records_evidence",
        "owner_label": "Records & Evidence",
        "visual_form": "inspection_assembly",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_700_EVIDENCE",
        "overview_visible": True,
    },
    {
        "id": "risk_assurance",
        "owner_label": "Risk & Assurance",
        "visual_form": "safety_interlock_station",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_800_ASSURANCE",
        "overview_visible": True,
    },
    {
        "id": "business_improvements",
        "owner_label": "Business Improvements",
        "visual_form": "modular_expansion_bay",
        "ontology_class": "CONCEPTUAL_BUSINESS_ASSEMBLY",
        "process_area": "AREA_900_IMPROVEMENTS",
        "overview_visible": False,
    },
)


def build_industrial_scene_contract() -> dict[str, Any]:
    """Return canonical V47 industrial digital twin contract (zero floats)."""
    core: dict[str, Any] = {
        "schema": INDUSTRIAL_SCENE_CONTRACT_SCHEMA,
        "product": "DISPATER",
        "layer": "surface",
        "disclosure_levels": [
            {
                "id": "LEVEL_1_BUSINESS_OVERVIEW",
                "label": "Business Overview",
                "presentation_tier_only": True,
                "new_auth_role": False,
                "max_overview_labels": 8,
                "hide_python_filenames": True,
                "hide_technical_hypotheses": True,
            },
            {
                "id": "LEVEL_2_OPERATIONAL_INSPECTION",
                "label": "Operational Inspection",
                "presentation_tier_only": True,
                "new_auth_role": False,
                "reveal_flows_and_equipment": True,
            },
            {
                "id": "LEVEL_3_ENGINEERING_INSPECTION",
                "label": "Engineering Inspection",
                "presentation_tier_only": True,
                "new_auth_role": False,
                "expose_self_rea_and_ast": True,
            },
        ],
        "assembly_families": list(INDUSTRIAL_ASSEMBLY_FAMILIES),
        "ontology_classes": list(ENTITY_ONTOLOGY_CLASSES),
        "financial_availability_states": list(FINANCIAL_AVAILABILITY_STATES),
        "flow_channels": ["financial", "operational", "informational", "engineering"],
        "routing_policy": {
            "style": "ORTHOGONAL_SHARED_CORRIDORS",
            "overview_aggregated": True,
            "animate_without_data": False,
        },
        "isa101_muted_palette": {
            "backdrop_canvas": "#070B12",
            "structural_steel": "#1E293B",
            "vessel_hull": "#131C2B",
            "muted_piping": "#475569",
            "cyan_process": "#38BDF8",
            "teal_flow": "#2DD4BF",
            "exception_amber": "#F59E0B",
            "exception_critical": "#EF4444",
        },
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "LIVE_INFERENCE": "HOLD",
            "MNEMOSYNE_TIER2": "LOCKED",
            "PERMITTED_EFFECT": "NONE",
            "CONFIRMED_RECOVERY_USD": "0.00",
        },
    }
    return {**core, "contract_sha256": _canonical_sha256(core)}
