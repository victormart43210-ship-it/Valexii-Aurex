"""Surface-layer live data adapter, stale-data guard, and 3D mechanical scene graph.

Renderer-independent JSON contract for VALEXII / DISPATER visual externalization.
Calls ``assess_local_workbook(..., authorize_read_only=True)`` live on allowlisted
synthetic workbooks; never hardcodes financial totals or findings and never trusts
stored JSON artifacts on workbook SHA-256 parity alone.

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface.
- Products: DISPATER, MEDAURUS.
- INDEPENDENT_ACCEPTANCE=HOLD, PRODUCTION=HOLD, FINANCIAL_AUTHORITY=NONE, PERMITTED_EFFECT=NONE.
- Never fabricate timestamps, agent heartbeats, or confirmed recovery.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from aurex.dispater_assessment import TENANT as DEFAULT_TENANT
from aurex.dispater_assessment import assess_local_workbook
from aurex.dispater_intelligence import (
    QUALIFICATION,
    RECEIVABLE_SEPARATED_QUALIFICATION,
    digest,
    verify_receipt,
)
from aurex.emet_store import EmetStore
from aurex.intake_reconstruction import (
    DECLARED_COMPLIANCE_PROFILES,
    DEFAULT_SYNTHETIC_AS_OF_DATE,
    has_formula_injection_prefix,
    neutralize_formula_text,
    parse_csv_snapshot,
    parse_exact_decimal,
    reconstruct_intake_snapshots,
    sha256_bytes,
    verify_exposure_conservation,
)
from aurex.relationships.explain import (
    explain_finding,
    explain_qualification_event,
    project_imperium_events,
)

SCENE_SCHEMA = "valexii.dispater.surface.scene_graph.v1"
SEARCH_INDEX_SCHEMA = "valexii.dispater.surface.search_index.v1"
REA_PATHWAY_GRAPH_SCHEMA = "dispater.rea_pathway_graph.v1"
REA_PATHWAY_INHIBITORS: tuple[str, ...] = (
    "HOLD",
    "EXPIRED_HOLD",
    "MISSING_EVIDENCE_HOLD",
    "PII_FIELD_BLOCKED",
    "LIVE_CONNECTOR_NOT_ACTIVE",
)
SEARCH_EMPTY_STATE = "NO_MATCH_IN_OBSERVED_SCENE"
MAX_SEARCH_TOKENS = 32
MAX_SEARCH_RESULTS = 10
SEARCH_RANKING_TIERS: tuple[str, ...] = (
    "EXACT_IDENTIFIER",
    "EXACT_PROVENANCE_REF",
    "IDENTIFIER_PREFIX",
    "FINDING_CLASSIFICATION",
    "ADAPTER_OR_GOVERNANCE_STATE",
    "GENERAL_TOKEN",
)
NON_QUALIFIABLE_STATES: tuple[str, ...] = (
    "UNVERIFIED",
    "NOT_VERIFIED",
    "STALE_UNQUALIFIED",
    "HOLD",
    "NOT_CONNECTED",
    "IMPORTED_CSV_SNAPSHOT_READ_ONLY",
    "COUPLED_SYNTHETIC_CSV_SNAPSHOT",
    "EXPIRED_HOLD",
    "MISSING_EVIDENCE_HOLD",
    "UNKNOWN_COMPLIANCE_HOLD",
    "AMBIGUOUS_IDENTITY_HOLD",
    "FROZEN_CONTRACT_HOLD",
)
ROOT = Path(__file__).resolve().parents[1]
WORKBOOKS_DIR = ROOT / "examples" / "industrial_synthetic"
STORED_RESULTS_DIR = WORKBOOKS_DIR / "results"

ALLOWED_DATASETS: dict[str, str] = {
    "mesa_october": "mesa_october.xlsx",
    "mesa_revised": "mesa_revised.xlsx",
}

SCENARIOS_DIR = WORKBOOKS_DIR / "scenarios"
SCENARIO_PACK_SCHEMA = "valexii.sax_os.scenario_pack.v1"
DISPATER_SCENARIOS: frozenset[str] = frozenset(
    {"permian_iron_hold", "hostile_intake_quarantine"}
)
ALLOWED_SCENARIOS: dict[str, dict[str, Any]] = {
    "permian_iron_hold": {
        "scenario_id": "permian_iron_hold",
        "title": "Permian Iron & CMMS Downtime Hold",
        "product": "DISPATER",
        "lens": "dispater",
        "endpoint": "/api/scene",
        "default_dataset": "mesa_october",
        "recommended_stage": "HOLD_QUARANTINE",
        "recommended_plane": "XY",
        "hull_signature": "CHAMFERED_BAY_DETACHED_STANDOFF",
    },
    "hostile_intake_quarantine": {
        "scenario_id": "hostile_intake_quarantine",
        "title": "Hostile Intake & Quarantine Boundary",
        "product": "DISPATER",
        "lens": "dispater",
        "endpoint": "/api/scene",
        "default_dataset": "mesa_october",
        "recommended_stage": "HOLD_QUARANTINE",
        "recommended_plane": "XY",
        "hull_signature": "CHAMFERED_BAY_DETACHED_STANDOFF",
    },
    "oss_rea_adaptation": {
        "scenario_id": "oss_rea_adaptation",
        "title": "OSS REA Adaptation & License Hold",
        "product": "VALEXII",
        "lens": "generic",
        "endpoint": "/api/sax-os/rea-scene",
        "default_dataset": None,
        "recommended_stage": "AXIAL_SPLIT",
        "recommended_plane": "XZ",
        "hull_signature": "STEPPED_NAMESPACE_HULL",
    },
    "medaurus_containment": {
        "scenario_id": "medaurus_containment",
        "title": "MEDAURUS Octagonal Latched Containment",
        "product": "MEDAURUS",
        "lens": "medaurus",
        "endpoint": "/api/sax-os/rea-scene",
        "default_dataset": None,
        "recommended_stage": "HOLD_QUARANTINE",
        "recommended_plane": "XY",
        "hull_signature": "OCTAGONAL_LATCHED_CONTAINMENT",
    },
}

# Read-only verified procedural model keys from dispater-web/equipment-models.mjs (MODEL_INFO).
# Three.js / WebGL is NOT rendered in this Canvas2D surface; hints are presentation metadata only.
EQUIPMENT_MODELS_MJS_KEYS: frozenset[str] = frozenset({"frac-tree", "tow-truck"})
THREEJS_MODEL_KEY_BY_ASSET_CLASS: dict[str, str] = {
    "PRESSURE_IRON": "frac-tree",
    "DOT_VEHICLE": "tow-truck",
    "HEAVY_EQUIPMENT": "UNMAPPED_PRISM_FALLBACK",
}
LEDGER_CONSUMER_CONTRACT = "aurex.imperium.consumer_projection.v1"

LAYERS: tuple[str, ...] = ("intake", "audit", "gate", "surface")
PRIMITIVES: frozenset[str] = frozenset({"prism", "plate", "chamber", "latch", "filament"})
TELEMETRY_CLASSES: frozenset[str] = frozenset(
    {
        "OBSERVED_EVENT",
        "DERIVED_RELATIONSHIP",
        "HISTORICAL_REPLAY",
        "SYNTHETIC_DEMO",
        "PRESENTATION_INTERPOLATION",
    }
)

_RECEIVABLE_CODES = frozenset({"PARTIAL_PAYMENT", "OVERDUE_BALANCE"})
_COMPARED_SUMMARY_KEYS: tuple[str, ...] = (
    "identified_exposure_usd",
    "potential_underbilling_usd",
    "potential_overbilling_usd",
    "potential_duplicate_expense_usd",
    "unverified_exposure_usd",
    "outstanding_receivables_usd",
    "receivable_separation",
    "withheld_unresolved_usd",
    "confirmed_recovery_usd",
    "human_confirmed_discrepancy_usd",
    "event_separation",
)


class StaleArtifactError(ValueError):
    """Raised when a stored JSON artifact conflicts with live workbook assessment."""


def _usd_to_cents(value: str) -> int:
    dec = Decimal(str(value)).quantize(Decimal("0.01"))
    return int(dec * 100)


def _depth_key(pos: list[float]) -> float:
    """Deterministic isometric orthographic depth ordering key."""
    return round(pos[0] * 0.62 - pos[1] * 0.34 + pos[2] * 0.71, 4)


def _camera_presets() -> dict[str, dict[str, Any]]:
    """Renderer-independent orthographic camera presets."""
    return {
        "overview": {
            "id": "overview",
            "label": "Overview",
            "projection": "orthographic",
            "position": [15.5, 13.5, 22.0],
            "target": [-0.4, -0.4, 0.8],
            "orientation": {
                "yaw_deg": -33.0,
                "pitch_deg": 27.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 0.94,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "adapters": {
            "id": "adapters",
            "label": "Adapters",
            "projection": "orthographic",
            "position": [-6.5, 8.6, 15.2],
            "target": [-13.0, 0.05, 0.0],
            "orientation": {
                "yaw_deg": -22.0,
                "pitch_deg": 25.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.32,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "intake_lock": {
            "id": "intake_lock",
            "label": "Intake Lock",
            "projection": "orthographic",
            "position": [-2.0, 7.5, 14.0],
            "target": [-8.8, 0.2, 0.0],
            "orientation": {
                "yaw_deg": -24.0,
                "pitch_deg": 24.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.45,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "audit_core": {
            "id": "audit_core",
            "label": "Audit Core",
            "projection": "orthographic",
            "position": [7.2, 9.4, 15.8],
            "target": [0.0, -0.6, 1.8],
            "orientation": {
                "yaw_deg": -26.0,
                "pitch_deg": 28.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.32,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "gate_interlock": {
            "id": "gate_interlock",
            "label": "Gate Interlock",
            "projection": "orthographic",
            "position": [16.5, 8.2, 13.5],
            "target": [8.4, 0.2, 0.0],
            "orientation": {
                "yaw_deg": -36.0,
                "pitch_deg": 26.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.42,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
    }


def _reverify_live_accounting(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """Independent surface-side Decimal re-sum and hash check over the live assessment."""
    engine_report = assessment["engine_report"]
    receipt_ok = verify_receipt(engine_report)
    findings = assessment["findings"]

    finding_hashes_ok = True
    for finding in findings:
        core_keys = (
            "finding_id",
            "code",
            "subject",
            "severity",
            "exposure_usd",
            "exposure_class",
            "exposure_event_id",
            "qualification",
            "evidence",
            "authority",
            "xaeli_explanation",
        )
        candidate = {k: finding[k] for k in core_keys if k in finding}
        if "event_relation" in finding:
            candidate["event_relation"] = finding["event_relation"]
        if digest(candidate) != finding.get("finding_sha256"):
            finding_hashes_ok = False
            break

    summed_exposure = sum(
        (Decimal(str(item["exposure_usd"])) for item in findings),
        Decimal("0.00"),
    )
    summary = assessment["financial_summary"]
    declared_exposure = Decimal(str(summary["identified_exposure_usd"]))
    summed_receivables = sum(
        (Decimal(str(row["outstanding_usd"])) for row in assessment["payment_reconciliation"]),
        Decimal("0.00"),
    )
    declared_receivables = Decimal(str(summary.get("outstanding_receivables_usd", "0.00")))

    exposure_match = summed_exposure == declared_exposure
    receivables_match = summed_receivables == declared_receivables
    assessment_body = {k: v for k, v in assessment.items() if k != "assessment_sha256"}
    assessment_hash_ok = digest(assessment_body) == assessment.get("assessment_sha256")

    status = (
        "VERIFIED_MATCH"
        if (
            receipt_ok
            and finding_hashes_ok
            and exposure_match
            and receivables_match
            and assessment_hash_ok
        )
        else "DISPUTED_REPORT"
    )
    return {
        "status": status,
        "receipt_verified": receipt_ok,
        "finding_hashes_verified": finding_hashes_ok,
        "assessment_hash_verified": assessment_hash_ok,
        "resummed_identified_exposure_usd": f"{summed_exposure:.2f}",
        "declared_identified_exposure_usd": f"{declared_exposure:.2f}",
        "exposure_sum_match": exposure_match,
        "resummed_outstanding_receivables_usd": f"{summed_receivables:.2f}",
        "declared_outstanding_receivables_usd": f"{declared_receivables:.2f}",
        "receivables_sum_match": receivables_match,
        "guards_enforced": ["DISPUTED_FINDING", "DISPUTED_REPORT"],
    }


def validate_stored_artifact(
    live_assessment: Mapping[str, Any],
    stored_artifact: Mapping[str, Any],
    *,
    source_label: str = "stored_json",
    reject_on_conflict: bool = False,
) -> dict[str, Any]:
    """Compare a stored JSON artifact against live assessment output.

    Workbook SHA-256 parity alone does NOT prove algorithm freshness. Any conflict
    against live output stamps ``STALE_UNQUALIFIED`` (and optionally raises
    :class:`StaleArtifactError` when ``reject_on_conflict=True``).
    """
    if not isinstance(stored_artifact, Mapping):
        verdict = {
            "source_label": source_label,
            "status": "STALE_UNQUALIFIED",
            "admitted": False,
            "workbook_sha256_match": False,
            "assessment_sha256_match": False,
            "receipt_sha256_match": False,
            "algorithm_freshness_verified": False,
            "freshness_rule": "Workbook SHA-256 parity alone does not prove algorithm freshness.",
            "conflicts": [{"field": "root", "stored": type(stored_artifact).__name__, "live": "Mapping"}],
            "live_output_used": True,
        }
        if reject_on_conflict:
            raise StaleArtifactError("STALE_UNQUALIFIED: stored artifact is not a JSON object")
        return verdict

    live_wb_sha = live_assessment.get("source_sha256")
    stored_wb_sha = stored_artifact.get("source_sha256")
    workbook_sha256_match = bool(live_wb_sha and stored_wb_sha == live_wb_sha)

    live_assess_sha = live_assessment.get("assessment_sha256")
    stored_assess_sha = stored_artifact.get("assessment_sha256")
    assessment_sha256_match = bool(live_assess_sha and stored_assess_sha == live_assess_sha)

    live_receipt_sha = live_assessment.get("source_hashes", {}).get("receipt_sha256")
    stored_receipt_sha = (
        stored_artifact.get("source_hashes", {}).get("receipt_sha256")
        if isinstance(stored_artifact.get("source_hashes"), Mapping)
        else None
    )
    receipt_sha256_match = bool(live_receipt_sha and stored_receipt_sha == live_receipt_sha)

    conflicts: list[dict[str, Any]] = []
    if not workbook_sha256_match:
        conflicts.append(
            {
                "field": "source_sha256",
                "stored": stored_wb_sha,
                "live": live_wb_sha,
            }
        )
    if not assessment_sha256_match:
        conflicts.append(
            {
                "field": "assessment_sha256",
                "stored": stored_assess_sha,
                "live": live_assess_sha,
            }
        )
    if not receipt_sha256_match:
        conflicts.append(
            {
                "field": "source_hashes.receipt_sha256",
                "stored": stored_receipt_sha,
                "live": live_receipt_sha,
            }
        )

    live_summary = live_assessment.get("financial_summary", {})
    stored_summary = stored_artifact.get("financial_summary", {})
    if not isinstance(stored_summary, Mapping):
        conflicts.append({"field": "financial_summary", "stored": None, "live": "present"})
        stored_summary = {}

    for key in _COMPARED_SUMMARY_KEYS:
        if stored_summary.get(key) != live_summary.get(key):
            conflicts.append(
                {
                    "field": f"financial_summary.{key}",
                    "stored": stored_summary.get(key),
                    "live": live_summary.get(key),
                }
            )

    live_findings = {f["finding_id"]: f for f in live_assessment.get("findings", [])}
    raw_stored_findings = stored_artifact.get("findings", [])
    stored_findings = (
        {f["finding_id"]: f for f in raw_stored_findings if isinstance(f, Mapping) and "finding_id" in f}
        if isinstance(raw_stored_findings, list)
        else {}
    )
    if set(stored_findings.keys()) != set(live_findings.keys()):
        conflicts.append(
            {
                "field": "findings.ids",
                "stored": sorted(stored_findings.keys()),
                "live": sorted(live_findings.keys()),
            }
        )
    else:
        for fid in sorted(live_findings.keys()):
            lf = live_findings[fid]
            sf = stored_findings[fid]
            for attr in ("exposure_usd", "qualification", "emet_claim_state", "finding_sha256"):
                if sf.get(attr) != lf.get(attr):
                    conflicts.append(
                        {
                            "field": f"findings[{fid}].{attr}",
                            "stored": sf.get(attr),
                            "live": lf.get(attr),
                        }
                    )

    is_fresh = len(conflicts) == 0
    verdict = {
        "source_label": source_label,
        "status": "FRESH_MATCH" if is_fresh else "STALE_UNQUALIFIED",
        "admitted": is_fresh,
        "workbook_sha256_match": workbook_sha256_match,
        "assessment_sha256_match": assessment_sha256_match,
        "receipt_sha256_match": receipt_sha256_match,
        "algorithm_freshness_verified": is_fresh,
        "freshness_rule": "Workbook SHA-256 parity alone does not prove algorithm freshness.",
        "stored_identified_exposure_usd": stored_summary.get("identified_exposure_usd"),
        "live_identified_exposure_usd": live_summary.get("identified_exposure_usd"),
        "stored_outstanding_receivables_usd": stored_summary.get("outstanding_receivables_usd"),
        "live_outstanding_receivables_usd": live_summary.get("outstanding_receivables_usd"),
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
        "live_output_used": True,
    }
    if not is_fresh and reject_on_conflict:
        raise StaleArtifactError(
            f"STALE_UNQUALIFIED: stored artifact '{source_label}' conflicts with live assessment "
            f"({len(conflicts)} conflict(s); workbook_sha256_match={workbook_sha256_match})"
        )
    return verdict


def inspect_stored_result_guard(
    dataset: str,
    live_assessment: Mapping[str, Any],
    *,
    stored_path: Path | None = None,
    reject_on_conflict: bool = False,
) -> dict[str, Any]:
    """Inspect the repository's stored JSON result (if present) against live output."""
    path = stored_path if stored_path is not None else (STORED_RESULTS_DIR / f"{dataset}.json")
    rel_label = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
    if not path.is_file():
        return {
            "source_label": rel_label,
            "status": "NO_STORED_ARTIFACT",
            "admitted": False,
            "workbook_sha256_match": False,
            "assessment_sha256_match": False,
            "receipt_sha256_match": False,
            "algorithm_freshness_verified": False,
            "freshness_rule": "Workbook SHA-256 parity alone does not prove algorithm freshness.",
            "conflict_count": 0,
            "conflicts": [],
            "live_output_used": True,
        }
    try:
        stored_obj = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        if reject_on_conflict:
            raise StaleArtifactError(f"STALE_UNQUALIFIED: unreadable stored JSON ({exc})") from exc
        return {
            "source_label": rel_label,
            "status": "STALE_UNQUALIFIED",
            "admitted": False,
            "workbook_sha256_match": False,
            "assessment_sha256_match": False,
            "receipt_sha256_match": False,
            "algorithm_freshness_verified": False,
            "freshness_rule": "Workbook SHA-256 parity alone does not prove algorithm freshness.",
            "conflict_count": 1,
            "conflicts": [{"field": "json_parse", "stored": str(exc), "live": "valid_json"}],
            "live_output_used": True,
        }
    return validate_stored_artifact(
        live_assessment,
        stored_obj,
        source_label=rel_label,
        reject_on_conflict=reject_on_conflict,
    )


def extract_contract_flags(assessment: Mapping[str, Any]) -> dict[str, Any]:
    """Surface observed contract flags honestly without hiding divergences."""
    summary = assessment["financial_summary"]
    engine_report = assessment["engine_report"]
    partial_findings = [
        f for f in assessment["findings"] if f.get("code") == "PARTIAL_PAYMENT"
    ]
    observed_partial_quals = sorted({str(f.get("qualification")) for f in partial_findings})
    base_partial_qual = QUALIFICATION.get("PARTIAL_PAYMENT")
    sep_partial_qual = RECEIVABLE_SEPARATED_QUALIFICATION.get("PARTIAL_PAYMENT")

    return {
        "event_separation": summary.get("event_separation"),
        "engine_report_top_level_event_separation": engine_report.get("event_separation"),
        "receivable_separation": summary.get("receivable_separation"),
        "partial_payment_qualification_contract": {
            "code": "PARTIAL_PAYMENT",
            "base_qualification_map_value": base_partial_qual,
            "receivable_separated_map_value": sep_partial_qual,
            "observed_live_qualifications": observed_partial_quals,
            "diverges_from_base_qualification_map": any(
                q != base_partial_qual for q in observed_partial_quals
            ),
            "explanation": (
                "separate_receivables=True uses RECEIVABLE_SEPARATED_QUALIFICATION['PARTIAL_PAYMENT'] "
                f"({sep_partial_qual}) instead of base QUALIFICATION['PARTIAL_PAYMENT'] ({base_partial_qual})."
            ),
        },
        "source_identity": assessment.get("source_identity"),
        "emet_evidence_state": assessment.get("emet_evidence_state"),
        "independent_verification": assessment.get("independent_verification"),
        "evidence_roots": assessment.get("evidence_roots"),
        "veritas": assessment.get("veritas"),
        "model_execution": assessment.get("model_execution"),
        "formula_status_counts": assessment.get("workbook_intelligence", {}).get(
            "formula_status_counts", {}
        ),
        "governance_locks": {
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "PRODUCTION": "HOLD",
            "FINANCIAL_AUTHORITY": assessment.get("financial_authority"),
            "COMPLIANCE_AUTHORITY": "NONE",
            "PERMITTED_EFFECT": assessment.get("permitted_effect"),
            "STATUS": assessment.get("status"),
            "AUTHORITY_STATE": assessment.get("authority_state"),
            "HUMAN_REVIEW_REQUIRED": assessment.get("human_review_required"),
            "CONFIRMED_RECOVERY_USD": assessment.get("confirmed_recovery_usd"),
        },
    }


def _exposure_height(usd_str: str) -> float:
    val = float(Decimal(usd_str))
    if val <= 0.0:
        return 0.42
    return round(min(2.85, 0.55 + math.sqrt(val) * 0.029), 3)


def _exposure_style_role(finding: Mapping[str, Any]) -> str:
    cls = str(finding.get("exposure_class", ""))
    if cls == "POTENTIAL_UNDERBILLING":
        return "underbilling"
    if cls == "POTENTIAL_OVERBILLING":
        return "overbilling"
    if cls == "POTENTIAL_DUPLICATE_EXPENSE":
        return "duplicate_expense"
    return "unverified"


def _normalize_term(value: str) -> str:
    return " ".join(str(value).strip().lower().split())


def _tokenize_bounded(*values: Any, limit: int = MAX_SEARCH_TOKENS) -> list[str]:
    """Extract a bounded, deterministic list of lowercase search tokens."""
    seen: set[str] = set()
    ordered: list[str] = []

    def _push(raw: str) -> None:
        if len(ordered) >= limit:
            return
        cleaned = raw.strip().lower()
        if len(cleaned) < 2 or cleaned in seen:
            return
        seen.add(cleaned)
        ordered.append(cleaned)

    for val in values:
        if val is None:
            continue
        if isinstance(val, (list, tuple, set)):
            for item in val:
                for tok in _tokenize_bounded(item, limit=limit):
                    _push(tok)
            continue
        text = str(val).strip()
        if not text:
            continue
        # Preserve compound identifiers and cell references before splitting
        for piece in text.replace(",", " ").replace("(", " ").replace(")", " ").replace("·", " ").split():
            _push(piece)
            for sub in piece.replace("/", " ").replace(":", " ").replace("_", " ").replace("!", " ").split():
                _push(sub)
            if len(ordered) >= limit:
                break
        if len(ordered) >= limit:
            break
    return ordered[:limit]


def _build_adapter_manifold(
    *,
    intake_x: float,
    assessment: Mapping[str, Any],
    hashes: Mapping[str, str],
    adapter_snapshots: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Build renderer-independent intake docking collar and 5 reconciliation adapters.

    Fail-closed honesty:
    - ``adapter:spreadsheets_xlsx`` is physically coupled (synthetic local workbook).
    - External bays with imported read-only CSV snapshots show
      ``IMPORTED_CSV_SNAPSHOT_READ_ONLY`` (or ``COUPLED_SYNTHETIC_CSV_SNAPSHOT``) with
      ``live_connector_active=False`` and ``integration_mode="STATIC_EXPORT_SNAPSHOT"``.
    - Unuploaded external bays stay physically detached stand-off bays with
      ``coupling_state="NOT_CONNECTED"``, ``live_records_count=0``,
      ``monetary_value="NOT_APPLICABLE"``, ``authority_state="HOLD"``, and
      ``verification_status="UNCONNECTED_CONTRACT_ONLY"``.
    """
    collar_id = "intake:adapter_dock_collar"
    collar_x = intake_x - 2.0
    collar_width = 0.65
    collar_left_face = collar_x - collar_width * 0.5  # -11.125
    active_csv_map = dict(adapter_snapshots or {})
    coupled_ids = ["adapter:spreadsheets_xlsx"]
    not_connected_ids = [
        aid
        for aid in (
            "adapter:adp",
            "adapter:paycom",
            "adapter:financial_records",
            "adapter:maintenance",
        )
        if aid not in active_csv_map
    ]
    for aid in (
        "adapter:adp",
        "adapter:paycom",
        "adapter:financial_records",
        "adapter:maintenance",
    ):
        if aid in active_csv_map:
            coupled_ids.append(aid)

    adapter_entities: list[dict[str, Any]] = [
        _make_entity(
            entity_id=collar_id,
            label=(
                f"Intake Adapter Docking Collar ({len(coupled_ids)} Coupled / "
                f"{len(not_connected_ids)} Detached)"
            ),
            layer="intake",
            primitive="latch",
            position=[collar_x, 0.0, 0.0],
            size=[collar_width, 1.05, 7.6],
            parent_id="intake:chassis",
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[-3.5, 0.0, 0.0],
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            style={
                "role": "adapter_dock_collar",
                "silhouette": "docking_collar",
                "wireframe": False,
                "opacity": 0.94,
            },
            inspector={
                "kind": "ADAPTER_DOCKING_COLLAR",
                "docking_collar_id": collar_id,
                "coupled_adapters": coupled_ids,
                "not_connected_adapters": not_connected_ids,
                "authority_state": "HOLD",
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "HOLD",
            },
        )
    ]

    counts_map = assessment.get("counts", {})
    live_local_records = sum(
        int(v) for v in counts_map.values() if isinstance(v, int) and not isinstance(v, bool)
    )

    xlsx_width = 1.45
    xlsx_x = round(collar_left_face - xlsx_width * 0.5, 4)  # Flush contact with collar
    xlsx_pos = [xlsx_x, 0.12, -3.0]
    xlsx_size = [xlsx_width, 1.12, 1.35]

    xlsx_contract: dict[str, Any] = {
        "id": "adapter:spreadsheets_xlsx",
        "selection_id": "adapter:spreadsheets_xlsx",
        "label": "Spreadsheets (.xlsx)",
        "assembly_layer": "intake",
        "silhouette": "stacked_workbook_cartridge",
        "coupling_state": "COUPLED_SYNTHETIC_LOCAL",
        "declaration_kind": "ACTIVE_LOCAL_SYNTHETIC_ADAPTER",
        "authority_state": "HOLD",
        "live_records_count": live_local_records,
        "monetary_value": "NOT_APPLICABLE",
        "verification_status": "LOCAL_SYNTHETIC_WORKBOOK_ONLY",
        "telemetry_class": "SYNTHETIC_DEMO",
        "physically_connected": True,
        "live_connector_active": False,
        "integration_mode": "STATIC_WORKBOOK_LOCAL",
        "docking_collar_id": collar_id,
        "standoff_gap_units": 0.0,
        "backed_by": "assess_local_workbook",
        "source_filename": assessment["source_filename"],
        "workbook_sha256": hashes["workbook_sha256"],
        "cross_reconciliation_executed": False,
        "cross_verify_mode": "CONDITIONAL_CROSS_VERIFY_ONLY",
        "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
        "connector_notice": (
            "Physically latched local synthetic .xlsx workbook backed by live assess_local_workbook "
            "and SHA-256 hashing. Workbook SHA-256 parity proves local byte identity only, not "
            "independent source identity or external cross-reconciliation."
        ),
        "conditional_candidate_findings": [
            {
                "finding_class": "EXTERNAL_ERP_PAYROLL_CROSS_VERIFICATION",
                "mode": "CONDITIONAL_CROSS_VERIFY_ONLY",
                "connector_status": "LIVE_CONNECTOR_NOT_ACTIVE",
                "executed": False,
            }
        ],
        "position": xlsx_pos,
        "size": xlsx_size,
    }

    adapter_entities.append(
        _make_entity(
            entity_id=xlsx_contract["id"],
            label=f"{xlsx_contract['label']} [COUPLED_SYNTHETIC_LOCAL]",
            layer="intake",
            primitive="prism",
            position=xlsx_pos,
            size=xlsx_size,
            parent_id=collar_id,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[-4.0, 0.25, -0.55],
            telemetry_class="SYNTHETIC_DEMO",
            hold_state="HOLD",
            style={
                "role": "adapter_coupled",
                "silhouette": xlsx_contract["silhouette"],
                "wireframe": False,
                "opacity": 0.95,
            },
            inspector={
                "kind": "RECONCILIATION_ADAPTER",
                **xlsx_contract,
                "hold_state": "HOLD",
            },
        )
    )

    adapter_filaments: list[dict[str, Any]] = [
        {
            "id": "filament:adapter_to_intake:spreadsheets_xlsx",
            "label": "Spreadsheets (.xlsx) -> Workbook Chassis",
            "primitive": "filament",
            "layer": "intake",
            "kind": "ADAPTER_COUPLING_FILAMENT",
            "from_id": "adapter:spreadsheets_xlsx",
            "to_id": "intake:chassis",
            "selection_id": "filament:adapter_to_intake:spreadsheets_xlsx",
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "hold_state": "HOLD",
            "inspector": {
                "kind": "ADAPTER_COUPLING_FILAMENT",
                "adapter_id": "adapter:spreadsheets_xlsx",
                "coupling_state": "COUPLED_SYNTHETIC_LOCAL",
                "docking_collar_id": collar_id,
                "source_filename": assessment["source_filename"],
                "workbook_sha256": hashes["workbook_sha256"],
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
            },
        }
    ]

    detached_specs: list[dict[str, Any]] = [
        {
            "id": "adapter:adp",
            "label": "ADP Payroll & Timekeeping",
            "silhouette": "chronograph_module",
            "z": -1.5,
            "size": [1.45, 0.92, 1.15],
            "candidates": [
                "PAYROLL_HOURS_VS_FIELD_TICKET_VARIANCE",
                "UNSUPPORTED_OVERTIME_BILLING_CANDIDATE",
            ],
        },
        {
            "id": "adapter:paycom",
            "label": "Paycom HR & Time",
            "silhouette": "dual_roster_bay",
            "z": 0.0,
            "size": [1.38, 1.08, 1.15],
            "candidates": [
                "ROSTER_ELIGIBILITY_VS_DISPATCH_MISMATCH",
                "DUPLICATE_TIME_ENTRY_CANDIDATE",
            ],
        },
        {
            "id": "adapter:financial_records",
            "label": "Financial Records / GL (ERP/AP/AR)",
            "silhouette": "ledger_vault_housing",
            "z": 1.5,
            "size": [1.55, 1.18, 1.2],
            "candidates": [
                "GL_POSTED_INVOICE_VS_TICKET_VARIANCE",
                "AP_AR_DUPLICATE_VOUCHER_CANDIDATE",
            ],
        },
        {
            "id": "adapter:maintenance",
            "label": "Maintenance & Equipment Logs (CMMS)",
            "silhouette": "telemetry_manifold_block",
            "z": 3.0,
            "size": [1.48, 0.86, 1.18],
            "candidates": [
                "EQUIPMENT_DOWNTIME_VS_BILLED_STANDBY_CANDIDATE",
                "ASSET_UTILIZATION_VS_TICKET_HOURS_CANDIDATE",
            ],
        },
    ]

    contracts: list[dict[str, Any]] = [xlsx_contract]
    standoff_center_x = intake_x - 6.0  # -14.8 -> >2.85 unit physical air-gap from collar

    for spec in detached_specs:
        sx, sy, sz = spec["size"]
        snap_info = active_csv_map.get(spec["id"])
        candidate_list = [
            {
                "finding_class": cls_name,
                "mode": "CONDITIONAL_CROSS_VERIFY_ONLY",
                "connector_status": "LIVE_CONNECTOR_NOT_ACTIVE",
                "executed": False,
            }
            for cls_name in spec["candidates"]
        ]
        if snap_info is not None:
            pos = [
                round(collar_left_face - sx * 0.5, 4),
                round(-0.2 + sy * 0.5, 4),
                round(float(spec["z"]), 4),
            ]
            c_state = str(snap_info["coupling_state"])
            t_class = str(snap_info.get("telemetry_class", "OBSERVED_EVENT"))
            contract: dict[str, Any] = {
                "id": spec["id"],
                "selection_id": spec["id"],
                "label": spec["label"],
                "assembly_layer": "intake",
                "silhouette": spec["silhouette"],
                "coupling_state": c_state,
                "declaration_kind": "IMPORTED_CSV_SNAPSHOT_CONTRACT",
                "authority_state": "HOLD",
                "live_records_count": int(snap_info.get("accepted_row_count", 0)),
                "monetary_value": "NOT_APPLICABLE",
                "verification_status": "STATIC_CSV_SNAPSHOT_UNVERIFIED",
                "telemetry_class": t_class,
                "physically_connected": True,
                "live_connector_active": False,
                "integration_mode": "STATIC_EXPORT_SNAPSHOT",
                "docking_collar_id": collar_id,
                "standoff_gap_units": 0.0,
                "source_filename": snap_info.get("filename"),
                "file_sha256": snap_info.get("file_sha256"),
                "contract_kind": snap_info.get("contract_kind"),
                "snapshot_status": snap_info.get("status"),
                "quarantined_row_count": int(snap_info.get("quarantined_row_count", 0)),
                "pii_fields_blocked": int(snap_info.get("pii_fields_blocked", 0)),
                "cross_reconciliation_executed": True,
                "cross_verify_mode": "STATIC_CSV_SNAPSHOT_CROSS_CHECK",
                "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
                "polling_active": False,
                "connector_notice": (
                    "Read-only static CSV export snapshot loaded in ephemeral session memory. "
                    "LIVE_CONNECTOR_NOT_ACTIVE: no live external API, credentials, or polling is active; "
                    "distinct file hashes never prove independent multi-system verification."
                ),
                "conditional_candidate_findings": candidate_list,
                "position": pos,
                "size": [round(float(v), 4) for v in spec["size"]],
            }
            contracts.append(contract)
            adapter_entities.append(
                _make_entity(
                    entity_id=contract["id"],
                    label=f"{contract['label']} [{c_state}]",
                    layer="intake",
                    primitive="prism",
                    position=pos,
                    size=contract["size"],
                    parent_id=collar_id,
                    assembled_offset=[0.0, 0.0, 0.0],
                    exploded_offset=[-4.0, 0.15, round(float(spec["z"]) * 0.18, 4)],
                    telemetry_class=t_class,
                    hold_state=c_state,
                    style={
                        "role": "adapter_csv_snapshot",
                        "silhouette": spec["silhouette"],
                        "wireframe": False,
                        "opacity": 0.94,
                    },
                    inspector={
                        "kind": "RECONCILIATION_ADAPTER",
                        **contract,
                        "hold_state": c_state,
                    },
                )
            )
            adapter_slug = spec["id"].removeprefix("adapter:")
            adapter_filaments.append(
                {
                    "id": f"filament:adapter_to_intake:{adapter_slug}",
                    "label": f"{spec['label']} (CSV Snapshot) -> Workbook Chassis",
                    "primitive": "filament",
                    "layer": "intake",
                    "kind": "CSV_SNAPSHOT_FILAMENT",
                    "from_id": spec["id"],
                    "to_id": "intake:chassis",
                    "selection_id": f"filament:adapter_to_intake:{adapter_slug}",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "CSV_SNAPSHOT_FILAMENT",
                        "adapter_id": spec["id"],
                        "coupling_state": c_state,
                        "integration_mode": "STATIC_EXPORT_SNAPSHOT",
                        "live_connector_active": False,
                        "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
                        "source_filename": snap_info.get("filename"),
                        "file_sha256": snap_info.get("file_sha256"),
                        "telemetry_class": "DERIVED_RELATIONSHIP",
                        "hold_state": "HOLD",
                    },
                }
            )
            continue

        pos = [round(standoff_center_x, 4), round(-0.2 + sy * 0.5, 4), round(float(spec["z"]), 4)]
        right_face = pos[0] + sx * 0.5
        gap = round(abs(collar_left_face - right_face), 3)
        contract = {
            "id": spec["id"],
            "selection_id": spec["id"],
            "label": spec["label"],
            "assembly_layer": "intake",
            "silhouette": spec["silhouette"],
            "coupling_state": "NOT_CONNECTED",
            "declaration_kind": "DECLARED_INTEGRATION_CONTRACT",
            "authority_state": "HOLD",
            "live_records_count": 0,
            "monetary_value": "NOT_APPLICABLE",
            "verification_status": "UNCONNECTED_CONTRACT_ONLY",
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "physically_connected": False,
            "live_connector_active": False,
            "integration_mode": "NONE",
            "docking_collar_id": collar_id,
            "standoff_gap_units": gap,
            "cross_reconciliation_executed": False,
            "cross_verify_mode": "CONDITIONAL_CROSS_VERIFY_ONLY",
            "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
            "polling_active": False,
            "connector_notice": (
                "Declared integration contract only. Physically detached stand-off bay; "
                "no live connector, credentials, polling, or cross-reconciliation is active."
            ),
            "conditional_candidate_findings": candidate_list,
            "position": pos,
            "size": [round(float(v), 4) for v in spec["size"]],
        }
        contracts.append(contract)

        adapter_entities.append(
            _make_entity(
                entity_id=contract["id"],
                label=f"{contract['label']} [NOT_CONNECTED]",
                layer="intake",
                primitive="chamber",
                position=pos,
                size=contract["size"],
                parent_id=None,
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[-5.8, -0.2, round(float(spec["z"]) * 0.22, 4)],
                telemetry_class="DERIVED_RELATIONSHIP",
                hold_state="NOT_CONNECTED",
                style={
                    "role": "adapter_detached",
                    "silhouette": spec["silhouette"],
                    "wireframe": True,
                    "opacity": 0.86,
                },
                inspector={
                    "kind": "RECONCILIATION_ADAPTER",
                    **contract,
                    "hold_state": "NOT_CONNECTED",
                },
            )
        )

    manifold = {
        "assembly_layer": "intake",
        "docking_collar_id": collar_id,
        "coupled_count": sum(1 for c in contracts if c["coupling_state"] != "NOT_CONNECTED"),
        "not_connected_count": sum(1 for c in contracts if c["coupling_state"] == "NOT_CONNECTED"),
        "contracts": contracts,
    }
    return adapter_entities, adapter_filaments, manifold


def _build_search_index(
    entities: list[dict[str, Any]],
    filaments: list[dict[str, Any]],
    adapters: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a deterministic renderer-agnostic search index once per scene revision."""
    entity_by_id = {e["id"]: e for e in entities}
    adapter_by_id = {c["id"]: c for c in adapters.get("contracts", [])}

    # Build direct filament incidence maps (strictly observed scene links)
    filaments_from: dict[str, list[dict[str, Any]]] = {}
    filaments_to: dict[str, list[dict[str, Any]]] = {}
    for fil in filaments:
        filaments_from.setdefault(fil["from_id"], []).append(fil)
        filaments_to.setdefault(fil["to_id"], []).append(fil)

    def _supported_chain_for_finding_or_receivable(node_id: str) -> set[str]:
        rel: set[str] = set()
        # Incoming provenance filaments + anchors
        for fil in filaments_to.get(node_id, []):
            rel.add(fil["id"])
            rel.add(fil["from_id"])
            src_ent = entity_by_id.get(fil["from_id"])
            if src_ent and src_ent.get("parent_id"):
                rel.add(src_ent["parent_id"])
        # Outgoing gate latch filaments + gate targets
        for fil in filaments_from.get(node_id, []):
            rel.add(fil["id"])
            rel.add(fil["to_id"])
        # Detached receivable also links cleanly to its chamber and chamber->gate filament
        ent = entity_by_id.get(node_id)
        if ent and ent.get("parent_id") == "audit:receivable_chamber":
            rel.add("audit:receivable_chamber")
            for fil in filaments_from.get("audit:receivable_chamber", []):
                rel.add(fil["id"])
                rel.add(fil["to_id"])
        rel.discard(node_id)
        return rel

    def _related_ids_for_entity(ent: Mapping[str, Any]) -> list[str]:
        eid = ent["id"]
        info = ent.get("inspector", {})
        # Fail-closed: NOT_CONNECTED adapters have zero live connections in the scene
        if info.get("coupling_state") == "NOT_CONNECTED":
            return []

        rel: set[str] = set()
        if eid.startswith("audit:finding:") or eid.startswith("audit:receivable:"):
            rel.update(_supported_chain_for_finding_or_receivable(eid))
        elif eid.startswith("intake:anchor:"):
            if ent.get("parent_id"):
                rel.add(ent["parent_id"])
            for fil in filaments_from.get(eid, []):
                rel.add(fil["id"])
                target = fil["to_id"]
                rel.add(target)
                # Follow supported chain from anchor -> finding/receivable -> gate latch
                for out_fil in filaments_from.get(target, []):
                    rel.add(out_fil["id"])
                    rel.add(out_fil["to_id"])
                target_ent = entity_by_id.get(target)
                if target_ent and target_ent.get("parent_id") == "audit:receivable_chamber":
                    rel.add("audit:receivable_chamber")
                    for ch_fil in filaments_from.get("audit:receivable_chamber", []):
                        rel.add(ch_fil["id"])
                        rel.add(ch_fil["to_id"])
        elif eid == "adapter:spreadsheets_xlsx" or eid.startswith("adapter:"):
            if ent.get("parent_id"):
                rel.add(ent["parent_id"])
            for fil in filaments_from.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["to_id"])
        elif eid.startswith("intake:employee:") or eid.startswith("intake:equipment:"):
            if ent.get("parent_id"):
                rel.add(ent["parent_id"])
            for fil in filaments_to.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["from_id"])
            for fil in filaments_from.get(eid, []):
                rel.add(fil["id"])
                target = fil["to_id"]
                rel.add(target)
                for out_fil in filaments_from.get(target, []):
                    rel.add(out_fil["id"])
                    rel.add(out_fil["to_id"])
        elif eid.startswith("audit:xcsv:"):
            for fil in filaments_to.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["from_id"])
            for fil in filaments_from.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["to_id"])
        elif eid == "intake:adapter_dock_collar":
            if ent.get("parent_id"):
                rel.add(ent["parent_id"])
            for other in entities:
                if other.get("parent_id") == eid:
                    rel.add(other["id"])
        elif eid == "audit:receivable_chamber":
            for other in entities:
                if other.get("parent_id") == eid:
                    rel.add(other["id"])
            for fil in filaments_from.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["to_id"])
        else:
            # 1-hop observed filaments only (never fabricate cross-entity jumps)
            for fil in filaments_from.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["to_id"])
            for fil in filaments_to.get(eid, []):
                rel.add(fil["id"])
                rel.add(fil["from_id"])
            if ent.get("parent_id") and ent["parent_id"] in entity_by_id:
                rel.add(ent["parent_id"])

        rel.discard(eid)
        return sorted(rel)

    def _related_ids_for_filament(fil: Mapping[str, Any]) -> list[str]:
        fid = fil["id"]
        rel: set[str] = {fil["from_id"], fil["to_id"]}
        if fil["kind"] == "PROVENANCE_FILAMENT":
            rel.update(_supported_chain_for_finding_or_receivable(fil["to_id"]))
        elif fil["kind"] == "GATE_LATCH_FILAMENT":
            rel.update(_supported_chain_for_finding_or_receivable(fil["from_id"]))
        rel.discard(fid)
        return sorted(rel)

    def _provenance_refs_from_inspector(info: Mapping[str, Any]) -> list[str]:
        refs: list[str] = []
        seen: set[str] = set()

        def _add_ref(ref: str) -> None:
            r = ref.strip()
            if r and r not in seen:
                seen.add(r)
                refs.append(r)

        if "sheet" in info and "row" in info:
            sheet = str(info["sheet"])
            row = str(info["row"])
            _add_ref(f"{sheet}!row{row}")
            for _, cell in sorted((info.get("cells") or {}).items()):
                _add_ref(f"{sheet}!{cell}")
        for cell_ref in info.get("cell_refs") or []:
            _add_ref(str(cell_ref))
        for src in info.get("source_rows") or []:
            sheet = str(src.get("sheet", ""))
            row = str(src.get("row", ""))
            if sheet and row:
                _add_ref(f"{sheet}!row{row}")
            for _, cell in sorted((src.get("cells") or {}).items()):
                if sheet and cell:
                    _add_ref(f"{sheet}!{cell}")
        for prov in info.get("provenance") or []:
            if isinstance(prov, Mapping):
                fname = str(prov.get("filename", ""))
                pref = str(prov.get("provenance_ref", ""))
                if pref:
                    _add_ref(pref)
                    if fname:
                        _add_ref(f"{fname}:{pref}")
        for cprov in info.get("csv_provenance") or []:
            if isinstance(cprov, Mapping):
                fname = str(cprov.get("filename", ""))
                pref = str(cprov.get("provenance_ref", ""))
                if pref:
                    _add_ref(pref)
                    if fname:
                        _add_ref(f"{fname}:{pref}")
        return refs

    entries: list[dict[str, Any]] = []

    for ent in entities:
        info = ent.get("inspector", {})
        eid = ent["id"]
        subject_id = str(
            info.get("employee_id")
            or info.get("asset_id")
            or info.get("discrepancy_id")
            or info.get("subject")
            or info.get("invoice_id")
            or info.get("record_id")
            or info.get("finding_id")
            or (eid if eid.startswith("adapter:") else None)
            or info.get("source_filename")
            or eid
        )
        aliases: list[str] = []
        for candidate in (
            eid,
            subject_id,
            info.get("employee_id"),
            info.get("display_name"),
            info.get("asset_id"),
            info.get("unit_name"),
            info.get("serial_number"),
            info.get("usdot_number"),
            info.get("discrepancy_id"),
            info.get("work_order_id"),
            info.get("finding_id"),
            info.get("invoice_id"),
            info.get("record_id"),
        ):
            if candidate:
                c_str = str(candidate)
                if c_str not in aliases:
                    aliases.append(c_str)
        for jid in info.get("linked_job_ids") or []:
            j_str = str(jid)
            if j_str and j_str not in aliases:
                aliases.append(j_str)

        provenance_refs = _provenance_refs_from_inspector(info)

        # Tier 4: observed finding & reconstructed compliance/discrepancy classifications
        classification_terms: list[str] = []
        if info.get("kind") in (
            "AUDIT_FINDING_BLOCK",
            "DETACHED_RECEIVABLE_BLOCK",
            "CROSS_CSV_DISCREPANCY_BLOCK",
            "RECONSTRUCTED_EMPLOYEE_ENTITY",
            "RECONSTRUCTED_EQUIPMENT_ENTITY",
        ):
            for key in (
                "code",
                "exposure_class",
                "qualification",
                "classification",
                "severity",
                "asset_class",
                "compliance_status",
            ):
                val = info.get(key)
                if val:
                    classification_terms.append(str(val))
            for prof_id in info.get("compliance_profiles") or []:
                classification_terms.append(str(prof_id))
                prof_meta = DECLARED_COMPLIANCE_PROFILES.get(str(prof_id))
                if prof_meta:
                    classification_terms.extend(str(a) for a in prof_meta.get("search_aliases", ()))
            for req in info.get("compliance_requirements") or []:
                if isinstance(req, Mapping) and req.get("requirement_code"):
                    classification_terms.append(str(req["requirement_code"]))

        # Tier 5: adapter or governance state terms
        governance_terms: list[str] = []
        for key in (
            "coupling_state",
            "declaration_kind",
            "authority_state",
            "verification_status",
            "hold_state",
            "emet_claim_state",
            "status",
            "invariant",
            "cross_verify_mode",
            "connector_activity_state",
            "integration_mode",
            "profile_authority",
            "compliance_authority",
            "compliance_status",
            "receivable_separation",
            "silhouette",
        ):
            val = info.get(key)
            if val:
                governance_terms.append(str(val))
        for hf in info.get("hold_flags") or []:
            governance_terms.append(str(hf))
        if eid in adapter_by_id:
            governance_terms.append("adapter")
            governance_terms.append(eid.removeprefix("adapter:"))
            governance_terms.append(str(adapter_by_id[eid]["label"]))

        candidate_classes = [
            c.get("finding_class", "")
            for c in (info.get("conditional_candidate_findings") or [])
            if isinstance(c, Mapping)
        ]

        tokens = _tokenize_bounded(
            eid,
            subject_id,
            aliases,
            ent["label"],
            ent["layer"],
            info.get("kind"),
            provenance_refs,
            classification_terms,
            governance_terms,
            candidate_classes,
            info.get("source_filename"),
            info.get("sheet"),
        )
        entries.append(
            {
                "selection_id": ent["selection_id"],
                "assembly_layer": ent["layer"],
                "entity_kind": str(info.get("kind") or ent["primitive"]).upper(),
                "label": ent["label"],
                "subject_id": subject_id,
                "identifier_aliases": aliases,
                "provenance_refs": provenance_refs,
                "classification_terms": sorted(set(classification_terms)),
                "governance_terms": sorted(set(governance_terms)),
                "tokens": tokens,
                "related_selection_ids": _related_ids_for_entity(ent),
                "focus_target": list(ent["position"]),
                "telemetry_class": ent["telemetry_class"],
                "hold_state": ent["hold_state"],
            }
        )

    for fil in filaments:
        info = fil.get("inspector", {})
        fid = fil["id"]
        from_pos = entity_by_id[fil["from_id"]]["position"]
        to_pos = entity_by_id[fil["to_id"]]["position"]
        midpoint = [
            round((from_pos[0] + to_pos[0]) * 0.5, 4),
            round((from_pos[1] + to_pos[1]) * 0.5, 4),
            round((from_pos[2] + to_pos[2]) * 0.5, 4),
        ]
        subject_id = str(
            info.get("subject")
            or info.get("record_id")
            or info.get("adapter_id")
            or info.get("finding_id")
            or fid
        )
        aliases = [fid, subject_id]
        if info.get("finding_id") and str(info["finding_id"]) not in aliases:
            aliases.append(str(info["finding_id"]))

        provenance_refs = _provenance_refs_from_inspector(info)
        classification_terms = [
            str(info[k]) for k in ("qualification",) if info.get(k)
        ]
        governance_terms = [
            str(info[k])
            for k in ("hold_state", "emet_claim_state", "coupling_state")
            if info.get(k)
        ]
        tokens = _tokenize_bounded(
            fid,
            subject_id,
            fil["label"],
            fil["layer"],
            fil["kind"],
            provenance_refs,
            classification_terms,
            governance_terms,
        )
        entries.append(
            {
                "selection_id": fil["selection_id"],
                "assembly_layer": fil["layer"],
                "entity_kind": str(fil["kind"]),
                "label": fil["label"],
                "subject_id": subject_id,
                "identifier_aliases": aliases,
                "provenance_refs": provenance_refs,
                "classification_terms": sorted(set(classification_terms)),
                "governance_terms": sorted(set(governance_terms)),
                "tokens": tokens,
                "related_selection_ids": _related_ids_for_filament(fil),
                "focus_target": midpoint,
                "telemetry_class": fil["telemetry_class"],
                "hold_state": fil["hold_state"],
            }
        )

    entries.sort(key=lambda item: item["selection_id"])
    return {
        "schema": SEARCH_INDEX_SCHEMA,
        "revision_scope": "BUILT_ONCE_PER_SCENE_REVISION",
        "empty_state": SEARCH_EMPTY_STATE,
        "max_tokens_per_entry": MAX_SEARCH_TOKENS,
        "max_visible_results": MAX_SEARCH_RESULTS,
        "ranking_tiers": list(SEARCH_RANKING_TIERS),
        "entry_count": len(entries),
        "entries": entries,
    }


def _match_search_tier(entry: Mapping[str, Any], normalized_query: str, query_tokens: list[str]) -> int | None:
    """Return 1..6 deterministic ranking tier for an entry, or None on no match."""
    if not normalized_query:
        return None

    # Tier 1: Exact identifier match (subject_id / selection_id / identifier_aliases)
    exact_ids = {
        _normalize_term(entry.get("selection_id", "")),
        _normalize_term(entry.get("subject_id", "")),
        *(_normalize_term(a) for a in entry.get("identifier_aliases", [])),
    }
    if normalized_query in exact_ids:
        return 1

    # Tier 2: Exact provenance reference match (sheet/row/cell)
    prov_refs = {_normalize_term(r) for r in entry.get("provenance_refs", [])}
    if normalized_query in prov_refs:
        return 2

    # Tier 3: Identifier prefix match
    if any(ident.startswith(normalized_query) for ident in exact_ids if ident):
        return 3

    # Tier 4: Finding classification match
    cls_terms = [_normalize_term(t) for t in entry.get("classification_terms", []) if t]
    if any(
        normalized_query == ct or ct.startswith(normalized_query) or normalized_query in ct
        for ct in cls_terms
    ):
        return 4

    # Tier 5: Adapter or governance-state match
    gov_terms = [_normalize_term(t) for t in entry.get("governance_terms", []) if t]
    if any(
        normalized_query == gt or gt.startswith(normalized_query) or normalized_query in gt
        for gt in gov_terms
    ):
        return 5

    # Tier 6: General token match (all query tokens match tokens/label/provenance/kind/layer)
    haystack_tokens = [_normalize_term(t) for t in entry.get("tokens", [])]
    label_norm = _normalize_term(entry.get("label", ""))
    kind_norm = _normalize_term(entry.get("entity_kind", ""))
    layer_norm = _normalize_term(entry.get("assembly_layer", ""))
    if query_tokens and all(
        any(tok.startswith(qt) or qt in tok for tok in haystack_tokens)
        or qt in label_norm
        or qt in kind_norm
        or qt == layer_norm
        or any(qt in pr for pr in prov_refs)
        for qt in query_tokens
    ):
        return 6

    return None


def search_scene_index(
    search_index: Mapping[str, Any],
    query: str,
    *,
    limit: int = MAX_SEARCH_RESULTS,
) -> dict[str, Any]:
    """Deterministically rank live search_index entries with 6-tier precedence."""
    normalized = _normalize_term(query)
    if not normalized:
        return {
            "query": "",
            "status": "EMPTY_QUERY",
            "total_matches": 0,
            "results": [],
        }

    query_tokens = [tok for tok in normalized.split() if tok]
    bounded_limit = max(1, min(int(limit), MAX_SEARCH_RESULTS))
    scored: list[tuple[int, str, dict[str, Any]]] = []

    for entry in search_index.get("entries", []):
        tier = _match_search_tier(entry, normalized, query_tokens)
        if tier is not None:
            scored.append((tier, str(entry["selection_id"]), dict(entry)))

    scored.sort(key=lambda item: (item[0], item[1]))
    results = [
        {
            **entry,
            "match_tier": tier,
            "match_tier_name": SEARCH_RANKING_TIERS[tier - 1],
        }
        for tier, _, entry in scored[:bounded_limit]
    ]
    return {
        "query": normalized,
        "status": "MATCHED" if results else SEARCH_EMPTY_STATE,
        "total_matches": len(scored),
        "results": results,
    }


def _make_entity(
    *,
    entity_id: str,
    label: str,
    layer: str,
    primitive: str,
    position: list[float],
    size: list[float],
    parent_id: str | None,
    assembled_offset: list[float],
    exploded_offset: list[float],
    telemetry_class: str,
    hold_state: str,
    style: dict[str, Any],
    inspector: dict[str, Any],
) -> dict[str, Any]:
    if layer not in LAYERS:
        raise ValueError(f"Invalid layer: {layer}")
    if primitive not in PRIMITIVES:
        raise ValueError(f"Invalid primitive: {primitive}")
    if telemetry_class not in TELEMETRY_CLASSES:
        raise ValueError(f"Invalid telemetry_class: {telemetry_class}")
    pos = [round(float(v), 4) for v in position]
    return {
        "id": entity_id,
        "label": label,
        "layer": layer,
        "primitive": primitive,
        "position": pos,
        "size": [round(float(v), 4) for v in size],
        "parent_id": parent_id,
        "assembled_offset": [round(float(v), 4) for v in assembled_offset],
        "exploded_offset": [round(float(v), 4) for v in exploded_offset],
        "depth_key": _depth_key(pos),
        "selection_id": entity_id,
        "telemetry_class": telemetry_class,
        "hold_state": hold_state,
        "style": style,
        "inspector": inspector,
    }


def _build_threejs_model_hint(asset_class: str) -> dict[str, Any]:
    """Attach Dell-ready Three.js model key hint without claiming WebGL rendering here."""
    model_key = THREEJS_MODEL_KEY_BY_ASSET_CLASS.get(asset_class, "UNMAPPED_PRISM_FALLBACK")
    matched = model_key in EQUIPMENT_MODELS_MJS_KEYS
    return {
        "model_key": model_key,
        "matched_in_equipment_models_mjs": matched,
        "source_module": "dispater-web/equipment-models.mjs",
        "telemetry_class": "PRESENTATION_INTERPOLATION",
        "classification": "ILLUSTRATIVE_3D_MODEL",
        "live_telemetry": False,
        "rendered_in_active_viewport": False,
        "active_renderer": "CANVAS2D_ORTHOGRAPHIC",
    }


def _project_readonly_emet_ledger(
    emet_db_path: str | Path | None,
    tenant_id: str,
    *,
    limit: int = 50,
) -> dict[str, Any]:
    """Mount existing EmetStore + project_imperium_events strictly read-only.

    Never initializes SQLite schema, never writes to disk, and never invents events.
    When emet_db_path is None, returns the explicit NO_LEDGER_MOUNTED contract without
    emitting any fabricated timestamps.
    """
    if emet_db_path is None:
        return {
            "status": "NO_LEDGER_MOUNTED",
            "event_count": 0,
            "consumer_contract": LEDGER_CONSUMER_CONTRACT,
            "projection_mode": "DERIVED_REPLAY_ONLY",
        }

    # Explicitly use existing EmetStore.read_events + explain_qualification_event via project_imperium_events.
    # Keep reference to EmetStore.read_events read-only contract without ever calling EmetStore(path) writes.
    _ = EmetStore.read_events
    raw_projection = project_imperium_events(str(emet_db_path), tenant_id, limit=limit)
    db_state = str(raw_projection.get("database_state", "ABSENT"))
    if db_state == "ABSENT":
        return {
            "status": "NO_LEDGER_MOUNTED",
            "database_state": "ABSENT",
            "event_count": 0,
            "consumer_contract": str(raw_projection.get("schema", LEDGER_CONSUMER_CONTRACT)),
            "projection_mode": "DERIVED_REPLAY_ONLY",
        }

    raw_events = list(raw_projection.get("events") or [])
    if not raw_events:
        return {
            "status": "EMET_LEDGER_EMPTY",
            "database_state": "PRESENT",
            "event_count": 0,
            "consumer_contract": str(raw_projection.get("schema", LEDGER_CONSUMER_CONTRACT)),
            "projection_mode": "PERSISTED_EMET_LEDGER_READ_ONLY",
            "events": [],
        }

    # Chronological replay order for persisted OBSERVED_EVENT history
    ordered_events = sorted(
        raw_events,
        key=lambda ev: (str(ev.get("occurred_at") or ""), str(ev.get("event_id") or "")),
    )
    annotated: list[dict[str, Any]] = []
    for ev in ordered_events:
        annotated.append(
            {
                **dict(ev),
                "replay_class": "HISTORICAL_REPLAY",
                "telemetry_class": "OBSERVED_EVENT",
            }
        )
    return {
        "status": "EMET_LEDGER_REPLAY",
        "database_state": "PRESENT",
        "event_count": len(annotated),
        "consumer_contract": str(raw_projection.get("schema", LEDGER_CONSUMER_CONTRACT)),
        "projection_mode": "PERSISTED_EMET_LEDGER_READ_ONLY",
        "telemetry_class": "HISTORICAL_REPLAY",
        "event_telemetry_class": "OBSERVED_EVENT",
        "tenant_id": str(raw_projection.get("tenant_id", tenant_id)),
        "authority": "NONE",
        "financial_authority": "NONE",
        "production": "HOLD",
        "events": annotated,
    }


def _structured_finding_explanation(finding: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind finding explanations to the NOW -> CHANGED -> NEXT -> WHY -> PROOF spine."""
    if isinstance(finding.get("xaeli"), Mapping) and isinstance(finding["xaeli"].get("workflow"), Mapping):
        contract_obj = dict(finding["xaeli"])
        workflow = {
            k: contract_obj["workflow"].get(k)
            for k in ("now", "changed", "next", "why", "proof")
        }
        return workflow, contract_obj
    explained = explain_finding(dict(finding))
    workflow = {
        k: explained["workflow"].get(k)
        for k in ("now", "changed", "next", "why", "proof")
    }
    return workflow, explained


def _fmt_decimal_str(value: Any) -> str:
    """Format an exact Decimal string (never binary float)."""
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError("BINARY_FLOAT_OR_BOOL_REJECTED_IN_REA_PATHWAY_GRAPH")
    return f"{Decimal(str(value)).quantize(Decimal('0.01')):.2f}"


def summarize_rea_pathway_graph(graph: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return deterministic pool, reaction, and inhibitor counts for an REA pathway graph."""
    if not isinstance(graph, Mapping):
        return {
            "schema": REA_PATHWAY_GRAPH_SCHEMA,
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "pool_count": 0,
            "reaction_count": 0,
            "inhibitor_count": 0,
            "distinct_inhibitors": [],
        }
    pools = graph.get("pools")
    reactions = graph.get("reactions")
    pool_list = list(pools) if isinstance(pools, Sequence) and not isinstance(pools, (str, bytes)) else []
    reaction_list = (
        list(reactions) if isinstance(reactions, Sequence) and not isinstance(reactions, (str, bytes)) else []
    )
    distinct: set[str] = set()
    inhibitor_total = 0
    for rxn in reaction_list:
        if not isinstance(rxn, Mapping):
            continue
        for inh in rxn.get("inhibitors") or ():
            code = str(inh)
            if code in REA_PATHWAY_INHIBITORS:
                inhibitor_total += 1
                distinct.add(code)
    return {
        "schema": str(graph.get("schema") or REA_PATHWAY_GRAPH_SCHEMA),
        "telemetry_class": str(graph.get("telemetry_class") or "DERIVED_RELATIONSHIP"),
        "pool_count": len(pool_list),
        "reaction_count": len(reaction_list),
        "inhibitor_count": inhibitor_total,
        "distinct_inhibitors": sorted(distinct),
    }


def _build_rea_pathway_graph(
    *,
    dataset: str,
    assessment: Mapping[str, Any],
    intake_recon: Mapping[str, Any],
    adapter_manifold: Mapping[str, Any],
    resum_check: Mapping[str, Any],
    exposure_conservation: Mapping[str, Any],
    hashes: Mapping[str, str],
    core_findings_count: int,
    detached_subjects: Sequence[str],
    recon_by_invoice: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Build deterministic, renderer-independent REA pathway projection (zero floats)."""
    summary = assessment["financial_summary"]
    workbook_sha = str(hashes["workbook_sha256"])
    dataset_sha = str(hashes["dataset_sha256"])
    receipt_sha = str(hashes["receipt_sha256"])
    assessment_sha = str(assessment["assessment_sha256"])
    identified_exposure_usd = _fmt_decimal_str(summary["identified_exposure_usd"])
    outstanding_receivables_usd = _fmt_decimal_str(summary.get("outstanding_receivables_usd", "0.00"))
    confirmed_recovery_usd = _fmt_decimal_str(summary.get("confirmed_recovery_usd", "0.00"))
    counts_map = assessment.get("counts", {})
    workbook_record_count = sum(
        int(v) for v in counts_map.values() if isinstance(v, int) and not isinstance(v, bool)
    )

    pools: list[dict[str, Any]] = []
    reactions: list[dict[str, Any]] = []

    wb_pool_id = f"pool:intake:workbook:{dataset}"
    pools.append(
        {
            "pool_id": wb_pool_id,
            "species_kind": "WORKBOOK_SOURCE",
            "layer": "intake",
            "label": f"Workbook ({assessment['source_filename']})",
            "traits": ["TIntakeSource", "TReadOnlyArtifact", "TWorkbookSource"],
            "amount_usd": "NOT_APPLICABLE",
            "record_count": workbook_record_count,
            "hold_state": "HOLD",
            "source_sha256": workbook_sha,
            "telemetry_class": "DERIVED_RELATIONSHIP",
        }
    )

    for contract in adapter_manifold.get("contracts") or []:
        if contract.get("coupling_state") != "NOT_CONNECTED":
            continue
        slug = str(contract["id"]).removeprefix("adapter:")
        pools.append(
            {
                "pool_id": f"pool:intake:adapter:{slug}",
                "species_kind": "UNCONNECTED_ADAPTER_CONTRACT",
                "layer": "intake",
                "label": str(contract["label"]),
                "traits": ["TIntakeSource", "TNoLiveConnector", "TUnconnectedContract"],
                "amount_usd": "NOT_APPLICABLE",
                "record_count": 0,
                "hold_state": "NOT_CONNECTED",
                "source_sha256": workbook_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )

    for snap in intake_recon.get("snapshots") or []:
        ckind = str(snap["contract_kind"])
        snap_sha = str(snap.get("file_sha256") or workbook_sha)
        snap_pool_id = f"pool:intake:csv:{ckind}"
        pii_blocked = int(snap.get("pii_fields_blocked", 0))
        pools.append(
            {
                "pool_id": snap_pool_id,
                "species_kind": "CSV_SNAPSHOT",
                "layer": "intake",
                "label": f"{ckind} ({snap['filename']})",
                "traits": ["TIntakeSource", "TReadOnlyArtifact", "TStaticCsvSnapshot"],
                "amount_usd": "NOT_APPLICABLE",
                "record_count": int(snap.get("accepted_row_count", 0)),
                "quarantined_row_count": int(snap.get("quarantined_row_count", 0)),
                "pii_fields_blocked": pii_blocked,
                "hold_state": str(snap.get("coupling_state", "IMPORTED_CSV_SNAPSHOT_READ_ONLY")),
                "source_sha256": snap_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )
        snap_inhibitors = {"HOLD", "LIVE_CONNECTOR_NOT_ACTIVE"}
        if pii_blocked > 0:
            snap_inhibitors.add("PII_FIELD_BLOCKED")
        reactions.append(
            {
                "reaction_id": f"rxn:intake_to_audit:csv:{ckind}",
                "from_pool_id": snap_pool_id,
                "to_pool_id": "pool:audit:exposure_core",
                "from_layer": "intake",
                "to_layer": "audit",
                "pathway_stage": "intake->audit",
                "conservation_kind": "STATIC_CSV_CROSS_CHECK_CONSERVATION",
                "amount_usd": "0.00",
                "conserved": bool(exposure_conservation.get("cross_csv_excluded_from_exposure", True)),
                "inhibitors": sorted(snap_inhibitors),
                "source_sha256": snap_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )

    for emp in intake_recon.get("employees") or []:
        emp_id = str(emp["employee_id"])
        emp_pool_id = f"pool:intake:employee:{emp_id}"
        emp_prov = emp.get("provenance") or []
        emp_sha = str(emp_prov[0].get("file_sha256")) if emp_prov and emp_prov[0].get("file_sha256") else workbook_sha
        emp_status = str(emp.get("compliance_status", "UNKNOWN_COMPLIANCE_HOLD"))
        emp_labor_usd = _fmt_decimal_str(emp.get("total_paid_labor_usd", "0.00"))
        emp_hours = _fmt_decimal_str(emp.get("total_paid_hours", "0.00"))
        pools.append(
            {
                "pool_id": emp_pool_id,
                "species_kind": "EMPLOYEE_HUB",
                "layer": "intake",
                "label": f"{emp_id} · {emp['display_name']}",
                "traits": ["TComplianceSubject", "TEmployeeHub", "TReconstructedEntity"],
                "amount_usd": emp_labor_usd,
                "paid_hours": emp_hours,
                "record_count": len(emp.get("timeline") or []),
                "compliance_status": emp_status,
                "hold_state": emp_status,
                "source_sha256": emp_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )
        emp_inhibitors = {"HOLD", "LIVE_CONNECTOR_NOT_ACTIVE"}
        req_statuses = {emp_status} | {
            str(r.get("status", "")) for r in (emp.get("compliance_requirements") or [])
        }
        if "EXPIRED_HOLD" in req_statuses:
            emp_inhibitors.add("EXPIRED_HOLD")
        if "MISSING_EVIDENCE_HOLD" in req_statuses:
            emp_inhibitors.add("MISSING_EVIDENCE_HOLD")
        reactions.append(
            {
                "reaction_id": f"rxn:intake_to_audit:employee:{emp_id}",
                "from_pool_id": emp_pool_id,
                "to_pool_id": "pool:audit:exposure_core",
                "from_layer": "intake",
                "to_layer": "audit",
                "pathway_stage": "intake->audit",
                "conservation_kind": "EMPLOYEE_COMPLIANCE_AND_LABOR_TRACE",
                "amount_usd": emp_labor_usd,
                "conserved": bool(exposure_conservation.get("conserved", False)),
                "inhibitors": sorted(emp_inhibitors),
                "source_sha256": emp_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )

    asset_trait_by_class = {
        "PRESSURE_IRON": "TPressureIronHub",
        "DOT_VEHICLE": "TDotVehicleHub",
        "HEAVY_EQUIPMENT": "THeavyEquipmentHub",
    }
    for eq in intake_recon.get("equipment") or []:
        asset_id = str(eq["asset_id"])
        asset_class = str(eq["asset_class"])
        eq_pool_id = f"pool:intake:equipment:{asset_id}"
        eq_prov = eq.get("provenance") or []
        eq_sha = str(eq_prov[0].get("file_sha256")) if eq_prov and eq_prov[0].get("file_sha256") else workbook_sha
        eq_status = str(eq.get("compliance_status", "UNKNOWN_COMPLIANCE_HOLD"))
        asset_trait = asset_trait_by_class.get(asset_class, "TEquipmentAsset")
        pools.append(
            {
                "pool_id": eq_pool_id,
                "species_kind": "PRESSURE_IRON_HUB" if asset_class == "PRESSURE_IRON" else "EQUIPMENT_HUB",
                "layer": "intake",
                "label": f"{asset_id} · {asset_class}",
                "traits": sorted({"TComplianceSubject", "TEquipmentHub", "TReconstructedEntity", asset_trait}),
                "asset_class": asset_class,
                "amount_usd": "NOT_APPLICABLE",
                "record_count": len(eq.get("timeline") or []),
                "compliance_status": eq_status,
                "hold_state": eq_status,
                "source_sha256": eq_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )
        eq_inhibitors = {"HOLD", "LIVE_CONNECTOR_NOT_ACTIVE"}
        req_statuses = {eq_status} | {
            str(r.get("status", "")) for r in (eq.get("compliance_requirements") or [])
        }
        if "EXPIRED_HOLD" in req_statuses:
            eq_inhibitors.add("EXPIRED_HOLD")
        if "MISSING_EVIDENCE_HOLD" in req_statuses:
            eq_inhibitors.add("MISSING_EVIDENCE_HOLD")
        reactions.append(
            {
                "reaction_id": f"rxn:intake_to_audit:equipment:{asset_id}",
                "from_pool_id": eq_pool_id,
                "to_pool_id": "pool:audit:exposure_core",
                "from_layer": "intake",
                "to_layer": "audit",
                "pathway_stage": "intake->audit",
                "conservation_kind": "ASSET_COMPLIANCE_AND_DISPATCH_TRACE",
                "amount_usd": "NOT_APPLICABLE",
                "conserved": bool(exposure_conservation.get("conserved", False)),
                "inhibitors": sorted(eq_inhibitors),
                "source_sha256": eq_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )

    pools.append(
        {
            "pool_id": "pool:audit:exposure_core",
            "species_kind": "AUDIT_EXPOSURE_CORE",
            "layer": "audit",
            "label": "Audit Core Identified Exposure",
            "traits": ["TAuditLedgerPool", "TDecimalAccounting", "TExposureCore"],
            "amount_usd": identified_exposure_usd,
            "confirmed_recovery_usd": confirmed_recovery_usd,
            "record_count": int(core_findings_count),
            "hold_state": "HOLD",
            "source_sha256": dataset_sha,
            "telemetry_class": "DERIVED_RELATIONSHIP",
        }
    )

    pools.append(
        {
            "pool_id": "pool:audit:receivable_chamber",
            "species_kind": "RECEIVABLE_CHAMBER",
            "layer": "audit",
            "label": "Detached Receivable Chamber (Separated)",
            "traits": [
                "TAuditLedgerPool",
                "TDecimalAccounting",
                "TDetachedReceivableChamber",
                "TSeparatedReceivable",
            ],
            "amount_usd": outstanding_receivables_usd,
            "finding_exposure_usd": "0.00",
            "detached_from_exposure_core": True,
            "receivable_separation": str(summary.get("receivable_separation", "SEPARATED")),
            "record_count": len(detached_subjects),
            "hold_state": "HOLD",
            "source_sha256": dataset_sha,
            "telemetry_class": "DERIVED_RELATIONSHIP",
        }
    )

    for inv_id in sorted(detached_subjects):
        recon_row = recon_by_invoice.get(inv_id, {})
        inv_outstanding = _fmt_decimal_str(recon_row.get("outstanding_usd", "0.00"))
        inv_pool_id = f"pool:audit:receivable:{inv_id}"
        pools.append(
            {
                "pool_id": inv_pool_id,
                "species_kind": "DETACHED_RECEIVABLE",
                "layer": "audit",
                "label": f"{inv_id} Detached Receivable",
                "traits": [
                    "TAuditLedgerPool",
                    "TDecimalAccounting",
                    "TDetachedReceivableChamber",
                    "TSeparatedReceivable",
                ],
                "invoice_id": inv_id,
                "amount_usd": inv_outstanding,
                "finding_exposure_usd": "0.00",
                "detached_from_exposure_core": True,
                "hold_state": str(recon_row.get("aging_state", "HOLD")),
                "source_sha256": workbook_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )
        reactions.append(
            {
                "reaction_id": f"rxn:audit_chamber_to_receivable:{inv_id}",
                "from_pool_id": "pool:audit:receivable_chamber",
                "to_pool_id": inv_pool_id,
                "from_layer": "audit",
                "to_layer": "audit",
                "pathway_stage": "audit->audit",
                "conservation_kind": "DETACHED_RECEIVABLE_ISOLATION",
                "amount_usd": inv_outstanding,
                "conserved": bool(resum_check.get("receivables_sum_match", False)),
                "inhibitors": ["HOLD"],
                "source_sha256": workbook_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            }
        )

    pools.append(
        {
            "pool_id": "pool:gate:interlock",
            "species_kind": "GATE_INTERLOCK",
            "layer": "gate",
            "label": "Gate Re-Sum, Hash & EMET Interlock",
            "traits": ["TConservationVerifier", "TGateInterlock", "TStopBlockBoundary"],
            "amount_usd": identified_exposure_usd,
            "outstanding_receivables_usd": outstanding_receivables_usd,
            "confirmed_recovery_usd": confirmed_recovery_usd,
            "resum_status": str(resum_check["status"]),
            "conservation_status": str(exposure_conservation["status"]),
            "record_count": len(assessment["findings"]),
            "hold_state": "HOLD",
            "source_sha256": receipt_sha,
            "telemetry_class": "DERIVED_RELATIONSHIP",
        }
    )

    pools.append(
        {
            "pool_id": "pool:surface:seer_lens",
            "species_kind": "SURFACE_PROJECTION",
            "layer": "surface",
            "label": "Surface Operator Seer-Mode Projection (Read-Only)",
            "traits": ["TNonAutonomousLens", "TReadOnlyArtifact", "TSurfaceProjection"],
            "amount_usd": identified_exposure_usd,
            "outstanding_receivables_usd": outstanding_receivables_usd,
            "confirmed_recovery_usd": confirmed_recovery_usd,
            "record_count": len(assessment["findings"]),
            "hold_state": "HOLD",
            "source_sha256": assessment_sha,
            "telemetry_class": "DERIVED_RELATIONSHIP",
        }
    )

    gate_inhibitors = {"HOLD"}
    if int(intake_recon.get("pii_fields_blocked", 0)) > 0:
        gate_inhibitors.add("PII_FIELD_BLOCKED")

    reactions.extend(
        [
            {
                "reaction_id": "rxn:intake_to_audit:workbook_exposure",
                "from_pool_id": wb_pool_id,
                "to_pool_id": "pool:audit:exposure_core",
                "from_layer": "intake",
                "to_layer": "audit",
                "pathway_stage": "intake->audit",
                "conservation_kind": "EXPOSURE_CONSERVATION",
                "amount_usd": identified_exposure_usd,
                "conserved": bool(
                    resum_check.get("exposure_sum_match", False)
                    and exposure_conservation.get("conserved", False)
                ),
                "inhibitors": ["HOLD", "LIVE_CONNECTOR_NOT_ACTIVE"],
                "source_sha256": workbook_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            },
            {
                "reaction_id": "rxn:intake_to_audit:workbook_receivables",
                "from_pool_id": wb_pool_id,
                "to_pool_id": "pool:audit:receivable_chamber",
                "from_layer": "intake",
                "to_layer": "audit",
                "pathway_stage": "intake->audit",
                "conservation_kind": "DETACHED_RECEIVABLE_CONSERVATION",
                "amount_usd": outstanding_receivables_usd,
                "conserved": bool(resum_check.get("receivables_sum_match", False)),
                "inhibitors": ["HOLD", "LIVE_CONNECTOR_NOT_ACTIVE"],
                "source_sha256": workbook_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            },
            {
                "reaction_id": "rxn:audit_to_gate:exposure_resum",
                "from_pool_id": "pool:audit:exposure_core",
                "to_pool_id": "pool:gate:interlock",
                "from_layer": "audit",
                "to_layer": "gate",
                "pathway_stage": "audit->gate",
                "conservation_kind": "INDEPENDENT_RESUM_AND_HASH_CHECK",
                "amount_usd": identified_exposure_usd,
                "conserved": bool(
                    resum_check.get("status") == "VERIFIED_MATCH"
                    and exposure_conservation.get("conserved", False)
                ),
                "inhibitors": sorted(gate_inhibitors),
                "source_sha256": receipt_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            },
            {
                "reaction_id": "rxn:audit_to_gate:receivable_separation",
                "from_pool_id": "pool:audit:receivable_chamber",
                "to_pool_id": "pool:gate:interlock",
                "from_layer": "audit",
                "to_layer": "gate",
                "pathway_stage": "audit->gate",
                "conservation_kind": "DETACHED_RECEIVABLE_RESUM_CHECK",
                "amount_usd": outstanding_receivables_usd,
                "conserved": bool(resum_check.get("receivables_sum_match", False)),
                "inhibitors": ["HOLD"],
                "source_sha256": receipt_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            },
            {
                "reaction_id": "rxn:gate_to_surface:readonly_projection",
                "from_pool_id": "pool:gate:interlock",
                "to_pool_id": "pool:surface:seer_lens",
                "from_layer": "gate",
                "to_layer": "surface",
                "pathway_stage": "gate->surface",
                "conservation_kind": "READ_ONLY_SURFACE_PROJECTION",
                "amount_usd": identified_exposure_usd,
                "conserved": bool(
                    resum_check.get("status") == "VERIFIED_MATCH"
                    and exposure_conservation.get("conserved", False)
                ),
                "inhibitors": ["HOLD", "LIVE_CONNECTOR_NOT_ACTIVE"],
                "source_sha256": assessment_sha,
                "telemetry_class": "DERIVED_RELATIONSHIP",
            },
        ]
    )

    pools.sort(key=lambda item: item["pool_id"])
    reactions.sort(key=lambda item: item["reaction_id"])

    inhibitor_counter: Counter[str] = Counter()
    for rxn in reactions:
        for inh in rxn["inhibitors"]:
            inhibitor_counter[inh] += 1

    graph: dict[str, Any] = {
        "schema": REA_PATHWAY_GRAPH_SCHEMA,
        "telemetry_class": "DERIVED_RELATIONSHIP",
        "authority": "NONE",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "production": "HOLD",
        "independent_acceptance": "HOLD",
        "pools": pools,
        "reactions": reactions,
        "inhibitor_counts": dict(sorted(inhibitor_counter.items())),
    }
    graph["summary"] = summarize_rea_pathway_graph(graph)
    return graph


def _build_event_explanation(event: Mapping[str, Any]) -> dict[str, Any]:
    """Expose explain_qualification_event binding cleanly for mounted EMET events."""
    return explain_qualification_event(event)


def _build_industrial_twin_metadata(
    *,
    dataset: str,
    entities: Sequence[Mapping[str, Any]],
    filaments: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
    wb_intel: Mapping[str, Any],
) -> dict[str, Any]:
    """Map observed scene entities and flows into industrial digital-twin assemblies."""
    entity_meta: dict[str, dict[str, Any]] = {}
    area_counts: Counter[str] = Counter()
    for ent in entities:
        eid = str(ent.get("id") or "")
        insp = ent.get("inspector") if isinstance(ent.get("inspector"), Mapping) else {}
        tclass = str(ent.get("telemetry_class") or "")
        if eid.startswith("intake:equipment:"):
            family = "fleet_equipment"
            ontology = "PHYSICAL_ASSET"
            level = "LEVEL_2_OPERATIONAL_INSPECTION"
            owner_lbl = f"Equipment {insp.get('asset_id') or eid.split(':')[-1]}"
        elif eid.startswith("intake:employee:"):
            family = "payroll_workforce"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_2_OPERATIONAL_INSPECTION"
            owner_lbl = f"Crew {insp.get('employee_id') or eid.split(':')[-1]}"
        elif eid.startswith("audit:receivable:") or eid == "audit:receivable_chamber":
            family = "revenue_collections"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_1_BUSINESS_OVERVIEW" if eid == "audit:receivable_chamber" else "LEVEL_2_OPERATIONAL_INSPECTION"
            owner_lbl = (
                f"Collections & Receivables (${summary.get('outstanding_receivables_usd', '0.00')})"
                if eid == "audit:receivable_chamber"
                else f"Invoice {insp.get('invoice_id') or eid.split(':')[-1]} (${insp.get('outstanding_usd', '0.00')})"
            )
        elif eid == "audit:core_frame":
            family = "cash_accounts"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_1_BUSINESS_OVERVIEW"
            owner_lbl = f"Cash & Billing Exposure (${summary.get('identified_exposure_usd', '0.00')})"
        elif eid.startswith("audit:finding:"):
            code = str(insp.get("code") or "")
            family = "expenses_procurement" if "DUPLICATE" in code or "VENDOR" in code else "operations_execution"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_2_OPERATIONAL_INSPECTION"
            owner_lbl = f"{insp.get('subject') or 'Finding'} (${insp.get('exposure_usd', '0.00')})"
        elif eid == "intake:chassis":
            family = "records_evidence"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_1_BUSINESS_OVERVIEW"
            owner_lbl = f"Source Records ({dataset.replace('_', ' ').title()})"
        elif eid == "gate:emet_claim_lattice":
            family = "risk_assurance"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_1_BUSINESS_OVERVIEW"
            owner_lbl = "Assurance & Review Gate (Hold)"
        elif eid.startswith("audit:hypothesis:") or eid.startswith("intake:ast:") or eid.startswith("intake:famix:"):
            family = "business_improvements" if "amelioration" in eid else "records_evidence"
            ontology = "HYPOTHESIS" if "hypothesis" in eid else "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_3_ENGINEERING_INSPECTION"
            owner_lbl = str(ent.get("label") or eid)
        elif eid.startswith("gate:stop:") or eid in ("gate:resum_latch", "gate:stale_artifact_guard", "intake:zip_xml_seal", "intake:sha256_stamp"):
            family = "risk_assurance"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_3_ENGINEERING_INSPECTION"
            owner_lbl = str(ent.get("label") or eid)
        elif eid.startswith("adapter:"):
            family = "expenses_procurement" if "financial" in eid else ("fleet_equipment" if "maintenance" in eid else "operations_execution")
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_2_OPERATIONAL_INSPECTION"
            owner_lbl = str(insp.get("label") or ent.get("label") or eid)
        elif eid == "surface:seer_lens":
            family = "business_improvements"
            ontology = "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_1_BUSINESS_OVERVIEW"
            owner_lbl = "Owner Review Console (Read-Only)"
        else:
            family = "records_evidence"
            ontology = "UNKNOWN" if "UNKNOWN" in tclass else "CONCEPTUAL_BUSINESS_ASSEMBLY"
            level = "LEVEL_2_OPERATIONAL_INSPECTION"
            owner_lbl = str(ent.get("label") or eid)

        area_counts[family] += 1
        entity_meta[eid] = {
            "assembly_family": family,
            "ontology_class": ontology,
            "disclosure_level": level,
            "owner_label": owner_lbl,
        }

    corridors: dict[tuple[str, str, str], dict[str, Any]] = {}
    for fil in filaments:
        fid = str(fil.get("from_id") or "")
        tid = str(fil.get("to_id") or "")
        src_fam = entity_meta.get(fid, {}).get("assembly_family", "records_evidence")
        dst_fam = entity_meta.get(tid, {}).get("assembly_family", "risk_assurance")
        kind = str(fil.get("kind") or "")
        if "RECEIVABLE" in kind or "FINDING" in kind:
            channel = "financial"
        elif "ADAPTER" in kind or "RECONSTRUCTED" in kind:
            channel = "operational"
        elif "PROVENANCE" in kind or "CSV" in kind:
            channel = "informational"
        else:
            channel = "engineering"
        tclass = str(fil.get("telemetry_class") or "DERIVED_RELATIONSHIP")
        rel_class = (
            "HYPOTHESIS"
            if "HYPOTHESIS" in tclass
            else ("OBSERVED_RELATIONSHIP" if "OBSERVED" in tclass else "DERIVED_RELATIONSHIP")
        )
        key = (src_fam, dst_fam, channel)
        if key not in corridors:
            corridors[key] = {
                "corridor_id": f"corridor:{src_fam}->{dst_fam}:{channel}",
                "source_family": src_fam,
                "target_family": dst_fam,
                "flow_channel": channel,
                "relationship_class": rel_class,
                "edge_count": 0,
            }
        corridors[key]["edge_count"] += 1

    wb_proc = str(wb_intel.get("processor") or "")
    return {
        "schema": "valexii.dispater.industrial_twin_metadata.v1",
        "dataset": dataset,
        "workbook_processor": wb_proc,
        "financial_availability": {
            "identified_exposure_usd": "CALCULATED_ADVISORY" if Decimal(str(summary.get("identified_exposure_usd", "0.00"))) >= 0 else "NOT_CALCULATED",
            "confirmed_recovery_usd": "ZERO_CONFIRMED",
            "automated_execution": "NOT_AUTHORIZED",
            "pdf_extraction": "NOT_AVAILABLE" if "stdlib" in wb_proc else "AVAILABLE",
        },
        "area_entity_counts": dict(sorted(area_counts.items())),
        "entity_classifications": entity_meta,
        "aggregated_corridors": [corridors[k] for k in sorted(corridors)],
    }


def build_scene_graph(
    dataset: str,
    assessment: Mapping[str, Any],
    *,
    stale_guard: Mapping[str, Any],
    csv_snapshots: Sequence[Mapping[str, Any]] = (),
    as_of_date: str = DEFAULT_SYNTHETIC_AS_OF_DATE,
    emet_db_path: str | Path | None = None,
    emet_limit: int = 50,
    crosswalk_overrides: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Construct the renderer-independent 3D mechanical scene graph from live output."""
    summary = assessment["financial_summary"]
    findings = list(assessment["findings"])
    recon_by_invoice = {
        row["invoice_id"]: row for row in assessment["payment_reconciliation"]
    }
    resum_check = _reverify_live_accounting(assessment)
    contract_flags = extract_contract_flags(assessment)
    wb_intel = assessment["workbook_intelligence"]
    hashes = assessment["source_hashes"]
    intake_recon = reconstruct_intake_snapshots(
        csv_snapshots,
        as_of_date=as_of_date,
        authorize_read_only=True,
        live_assessment=assessment,
        crosswalk_overrides=crosswalk_overrides,
    )
    exposure_conservation = verify_exposure_conservation(assessment, intake_recon)
    ledger_projection = _project_readonly_emet_ledger(
        emet_db_path,
        str(assessment["tenant_id"]),
        limit=emet_limit,
    )

    entities: list[dict[str, Any]] = []
    filaments: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # LAYER 1: INTAKE (workbook chassis, adapter manifold, ZIP/XML seal, SHA-256 stamp, cell anchors)
    # ------------------------------------------------------------------
    intake_x = -8.8
    adapter_entities, adapter_filaments, adapter_manifold = _build_adapter_manifold(
        intake_x=intake_x,
        assessment=assessment,
        hashes=hashes,
        adapter_snapshots=intake_recon["adapter_snapshots"],
    )
    entities.append(
        _make_entity(
            entity_id="intake:chassis",
            label=f"Workbook Chassis ({assessment['source_filename']})",
            layer="intake",
            primitive="prism",
            position=[intake_x, -0.3, 0.0],
            size=[3.2, 1.1, 7.6],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[-3.2, 0.0, 0.0],
            telemetry_class="OBSERVED_EVENT",
            hold_state="OBSERVED",
            style={"role": "intake_chassis", "wireframe": False, "opacity": 0.92},
            inspector={
                "kind": "WORKBOOK_CHASSIS",
                "source_filename": assessment["source_filename"],
                "tenant_id": assessment["tenant_id"],
                "dataset_type": assessment["dataset_type"],
                "workbook_sha256": hashes["workbook_sha256"],
                "worksheets": [w["name"] for w in wb_intel.get("worksheets", [])],
                "counts": assessment["counts"],
                "source_identity": assessment["source_identity"],
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "OBSERVED",
            },
        )
    )
    entities.append(
        _make_entity(
            entity_id="intake:zip_xml_seal",
            label="ZIP / XML Structural Seal",
            layer="intake",
            primitive="latch",
            position=[intake_x - 0.9, 0.95, -2.5],
            size=[1.2, 0.65, 2.0],
            parent_id="intake:chassis",
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[-3.8, 1.4, -1.2],
            telemetry_class="OBSERVED_EVENT",
            hold_state="OBSERVED",
            style={"role": "intake_seal", "wireframe": False, "opacity": 0.94},
            inspector={
                "kind": "ZIP_XML_SEAL",
                "processor": wb_intel.get("processor"),
                "formula_status_counts": wb_intel.get("formula_status_counts"),
                "broken_references": wb_intel.get("broken_references"),
                "external_links_present": wb_intel.get("external_links_present"),
                "cache_discrepancies": wb_intel.get("cache_discrepancies"),
                "source_sha256_verified": assessment["source_sha256_verified"],
                "workbook_sha256": hashes["workbook_sha256"],
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "OBSERVED",
            },
        )
    )
    entities.append(
        _make_entity(
            entity_id="intake:sha256_stamp",
            label="SHA-256 Evidence Stamp",
            layer="intake",
            primitive="plate",
            position=[intake_x - 0.9, 0.95, 2.5],
            size=[1.2, 0.35, 2.2],
            parent_id="intake:chassis",
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[-3.8, 1.4, 1.2],
            telemetry_class="OBSERVED_EVENT",
            hold_state="OBSERVED",
            style={"role": "sha256_stamp", "wireframe": False, "opacity": 0.95},
            inspector={
                "kind": "SHA256_STAMP",
                "workbook_sha256": hashes["workbook_sha256"],
                "dataset_sha256": hashes["dataset_sha256"],
                "receipt_sha256": hashes["receipt_sha256"],
                "assessment_sha256": assessment["assessment_sha256"],
                "freshness_note": "Workbook SHA-256 parity alone does not prove algorithm freshness.",
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "OBSERVED",
            },
        )
    )

    entities.extend(adapter_entities)
    filaments.extend(adapter_filaments)

    # Optional Employee Certifications CSV Snapshot plate + Reconstructed Entity Hubs (when CSVs loaded)
    cert_snaps = [
        s for s in intake_recon["snapshots"] if s.get("contract_kind") == "employee_certifications"
    ]
    if cert_snaps:
        csnap = cert_snaps[-1]
        cert_id = "intake:csv_snapshot:employee_certifications"
        entities.append(
            _make_entity(
                entity_id=cert_id,
                label=f"Employee Certifications CSV [{csnap['coupling_state']}]",
                layer="intake",
                primitive="plate",
                position=[intake_x - 0.9, 1.7, 0.0],
                size=[1.25, 0.34, 1.9],
                parent_id="intake:chassis",
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[-3.6, 2.0, 0.0],
                telemetry_class=str(csnap.get("telemetry_class", "OBSERVED_EVENT")),
                hold_state=str(csnap["coupling_state"]),
                style={"role": "adapter_csv_snapshot", "wireframe": False, "opacity": 0.94},
                inspector={
                    "kind": "CSV_SNAPSHOT_BAY",
                    "contract_kind": "employee_certifications",
                    "source_filename": csnap["filename"],
                    "file_sha256": csnap["file_sha256"],
                    "coupling_state": csnap["coupling_state"],
                    "integration_mode": "STATIC_EXPORT_SNAPSHOT",
                    "live_connector_active": False,
                    "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
                    "live_records_count": csnap["accepted_row_count"],
                    "quarantined_row_count": csnap["quarantined_row_count"],
                    "pii_fields_blocked": csnap["pii_fields_blocked"],
                    "profile_authority": "DECLARED_DEMO_PROFILE_UNVERIFIED",
                    "compliance_authority": "NONE",
                    "telemetry_class": csnap.get("telemetry_class", "OBSERVED_EVENT"),
                    "hold_state": csnap["coupling_state"],
                },
            )
        )
        filaments.append(
            {
                "id": "filament:csv_snapshot:employee_certifications",
                "label": "Employee Certifications CSV -> Workbook Chassis",
                "primitive": "filament",
                "layer": "intake",
                "kind": "CSV_SNAPSHOT_FILAMENT",
                "from_id": cert_id,
                "to_id": "intake:chassis",
                "selection_id": "filament:csv_snapshot:employee_certifications",
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
                "inspector": {
                    "kind": "CSV_SNAPSHOT_FILAMENT",
                    "contract_kind": "employee_certifications",
                    "coupling_state": csnap["coupling_state"],
                    "integration_mode": "STATIC_EXPORT_SNAPSHOT",
                    "live_connector_active": False,
                    "source_filename": csnap["filename"],
                    "file_sha256": csnap["file_sha256"],
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                },
            }
        )

    emp_entity_ids: dict[str, str] = {}
    for e_idx, emp in enumerate(intake_recon["employees"]):
        emp_eid = f"intake:employee:{emp['employee_id']}"
        emp_entity_ids[emp["employee_id"]] = emp_eid
        ez = -2.4 + e_idx * 1.45
        entities.append(
            _make_entity(
                entity_id=emp_eid,
                label=f"{emp['employee_id']} · {emp['display_name']} [{emp['compliance_status']}]",
                layer="intake",
                primitive="prism",
                position=[intake_x + 0.1, 2.55, ez],
                size=[0.78, 0.68, 0.92],
                parent_id="intake:chassis",
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[-2.6, 2.35, ez * 0.25],
                telemetry_class="DERIVED_RELATIONSHIP",
                hold_state=str(emp["compliance_status"]),
                style={"role": "reconstructed_employee", "wireframe": False, "opacity": 0.95},
                inspector={
                    "kind": "RECONSTRUCTED_EMPLOYEE_ENTITY",
                    **emp,
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": str(emp["compliance_status"]),
                },
            )
        )
        src_bay = (
            "adapter:adp"
            if "adapter:adp" in intake_recon["adapter_snapshots"]
            else "adapter:paycom"
            if "adapter:paycom" in intake_recon["adapter_snapshots"]
            else "intake:csv_snapshot:employee_certifications"
            if cert_snaps
            else "intake:chassis"
        )
        fil_id = f"filament:snapshot_to_employee:{emp['employee_id']}"
        filaments.append(
            {
                "id": fil_id,
                "label": f"{src_bay} -> {emp['employee_id']} ({emp['display_name']})",
                "primitive": "filament",
                "layer": "intake",
                "kind": "RECONSTRUCTED_ENTITY_FILAMENT",
                "from_id": src_bay,
                "to_id": emp_eid,
                "selection_id": fil_id,
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
                "inspector": {
                    "kind": "RECONSTRUCTED_ENTITY_FILAMENT",
                    "subject": emp["employee_id"],
                    "display_name": emp["display_name"],
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                },
            }
        )

    equip_entity_ids: dict[str, str] = {}
    for q_idx, eq in enumerate(intake_recon["equipment"]):
        eq_eid = f"intake:equipment:{eq['asset_id']}"
        equip_entity_ids[eq["asset_id"]] = eq_eid
        qz = 1.6 + q_idx * 1.35
        model_hint = _build_threejs_model_hint(str(eq["asset_class"]))
        eq["threejs_model_hint"] = model_hint
        eq_entity = _make_entity(
            entity_id=eq_eid,
            label=f"{eq['asset_id']} · {eq['asset_class']} [{eq['compliance_status']}]",
            layer="intake",
            primitive="prism",
            position=[intake_x + 1.15, 2.55, qz],
            size=[0.84, 0.68, 0.92],
            parent_id="intake:chassis",
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[-2.2, 2.35, qz * 0.25],
            telemetry_class="DERIVED_RELATIONSHIP",
            hold_state=str(eq["compliance_status"]),
            style={"role": "reconstructed_equipment", "wireframe": False, "opacity": 0.95},
            inspector={
                "kind": "RECONSTRUCTED_EQUIPMENT_ENTITY",
                **eq,
                "threejs_model_hint": model_hint,
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": str(eq["compliance_status"]),
            },
        )
        eq_entity["threejs_model_hint"] = model_hint
        entities.append(eq_entity)
        src_bay = (
            "adapter:maintenance"
            if "adapter:maintenance" in intake_recon["adapter_snapshots"]
            else "intake:chassis"
        )
        fil_id = f"filament:snapshot_to_equipment:{eq['asset_id']}"
        filaments.append(
            {
                "id": fil_id,
                "label": f"{src_bay} -> {eq['asset_id']} ({eq['asset_class']})",
                "primitive": "filament",
                "layer": "intake",
                "kind": "RECONSTRUCTED_ENTITY_FILAMENT",
                "from_id": src_bay,
                "to_id": eq_eid,
                "selection_id": fil_id,
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
                "inspector": {
                    "kind": "RECONSTRUCTED_ENTITY_FILAMENT",
                    "subject": eq["asset_id"],
                    "asset_class": eq["asset_class"],
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                },
            }
        )

    # Deduplicated cell-level provenance anchors directly from live finding source_rows
    unique_anchors: dict[tuple[str, str, str], dict[str, Any]] = {}
    for finding in findings:
        for src in finding.get("source_rows", []):
            key = (str(src["sheet"]), str(src["row"]), str(src["record_id"]))
            if key not in unique_anchors:
                unique_anchors[key] = src

    ordered_anchor_keys = sorted(
        unique_anchors.keys(), key=lambda item: (item[0], int(item[1]) if item[1].isdigit() else 0, item[2])
    )
    anchor_id_by_key: dict[tuple[str, str, str], str] = {}
    sheet_order = sorted({k[0] for k in ordered_anchor_keys})
    sheet_index = {name: idx for idx, name in enumerate(sheet_order)}
    per_sheet_counter: Counter[str] = Counter()

    for key in ordered_anchor_keys:
        sheet, row_num, rec_id = key
        src = unique_anchors[key]
        slot = per_sheet_counter[sheet]
        per_sheet_counter[sheet] += 1
        s_idx = sheet_index[sheet]
        z_pos = -3.1 + (s_idx * (6.2 / max(1, len(sheet_order) - 1))) if len(sheet_order) > 1 else 0.0
        y_pos = 0.55 + (slot % 4) * 0.44
        x_pos = intake_x + 0.85 + (slot // 4) * 0.48
        aid = f"intake:anchor:{sheet}:r{row_num}:{rec_id}"
        anchor_id_by_key[key] = aid
        cell_refs = [f"{sheet}!{cell}" for _, cell in sorted(src.get("cells", {}).items())]
        entities.append(
            _make_entity(
                entity_id=aid,
                label=f"{sheet}!row{row_num} ({rec_id})",
                layer="intake",
                primitive="plate",
                position=[x_pos, y_pos, z_pos],
                size=[0.42, 0.24, 0.62],
                parent_id="intake:chassis",
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[-2.4, 0.6 + (slot % 4) * 0.28, (z_pos * 0.22)],
                telemetry_class="OBSERVED_EVENT",
                hold_state="OBSERVED",
                style={"role": "provenance_anchor", "wireframe": False, "opacity": 0.95},
                inspector={
                    "kind": "CELL_PROVENANCE_ANCHOR",
                    "source_filename": src.get("source_filename"),
                    "sheet": sheet,
                    "row": row_num,
                    "record_id": rec_id,
                    "cells": src.get("cells", {}),
                    "cell_refs": cell_refs,
                    "values": src.get("values", {}),
                    "record_sha256": src.get("record_sha256"),
                    "workbook_sha256": hashes["workbook_sha256"],
                    "telemetry_class": "OBSERVED_EVENT",
                    "hold_state": "OBSERVED",
                },
            )
        )

    # ------------------------------------------------------------------
    # LAYER 2: AUDIT (Decimal/cents finding blocks + detached Receivable Chamber)
    # ------------------------------------------------------------------
    audit_x = -0.4
    entities.append(
        _make_entity(
            entity_id="audit:core_frame",
            label="Audit Core (Decimal / Cents Chamber)",
            layer="audit",
            primitive="chamber",
            position=[audit_x, -0.35, -0.4],
            size=[6.2, 0.85, 5.4],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[0.0, -0.5, -0.9],
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            style={"role": "audit_chamber", "wireframe": True, "opacity": 0.88},
            inspector={
                "kind": "AUDIT_CORE_CHAMBER",
                "identified_exposure_usd": summary["identified_exposure_usd"],
                "identified_exposure_cents": _usd_to_cents(summary["identified_exposure_usd"]),
                "potential_underbilling_usd": summary["potential_underbilling_usd"],
                "potential_overbilling_usd": summary["potential_overbilling_usd"],
                "potential_duplicate_expense_usd": summary.get("potential_duplicate_expense_usd", "0.00"),
                "unverified_exposure_usd": summary["unverified_exposure_usd"],
                "withheld_unresolved_usd": summary["withheld_unresolved_usd"],
                "confirmed_recovery_usd": summary["confirmed_recovery_usd"],
                "receivable_separation": summary.get("receivable_separation"),
                "event_separation": summary.get("event_separation"),
                "dataset_sha256": hashes["dataset_sha256"],
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "HOLD",
            },
        )
    )

    receivable_findings: list[dict[str, Any]] = []
    core_findings: list[dict[str, Any]] = []
    for finding in findings:
        is_detached_receivable = (
            summary.get("receivable_separation") == "SEPARATED"
            and finding.get("code") in _RECEIVABLE_CODES
            and Decimal(str(finding.get("exposure_usd", "0.00"))) == Decimal("0.00")
        )
        if is_detached_receivable:
            receivable_findings.append(finding)
        else:
            core_findings.append(finding)

    # Dynamic grid placement for live core findings
    cols = max(1, math.ceil(len(core_findings) / 2))
    finding_entity_ids: dict[str, str] = {}
    for idx, finding in enumerate(core_findings):
        col = idx % cols
        row = idx // cols
        fx = (audit_x - 2.15) + col * (4.3 / max(1, cols - 1)) if cols > 1 else audit_x
        fz = -1.65 + row * 2.5
        height = _exposure_height(finding["exposure_usd"])
        fy = 0.1 + height / 2.0
        eid = f"audit:finding:{finding['finding_id']}"
        finding_entity_ids[finding["finding_id"]] = eid
        expl_workflow, expl_contract = _structured_finding_explanation(finding)
        entities.append(
            _make_entity(
                entity_id=eid,
                label=f"{finding['subject']} · {finding['code']} (${finding['exposure_usd']})",
                layer="audit",
                primitive="prism",
                position=[fx, fy, fz],
                size=[0.98, height, 1.05],
                parent_id="audit:core_frame",
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[(col - (cols - 1) / 2.0) * 0.55, 0.95 + row * 0.35, -0.9 + row * 0.65],
                telemetry_class="OBSERVED_EVENT",
                hold_state="HOLD",
                style={
                    "role": _exposure_style_role(finding),
                    "wireframe": Decimal(finding["exposure_usd"]) == Decimal("0.00"),
                    "opacity": 0.93,
                },
                inspector={
                    "kind": "AUDIT_FINDING_BLOCK",
                    "finding_id": finding["finding_id"],
                    "code": finding["code"],
                    "subject": finding["subject"],
                    "severity": finding["severity"],
                    "exposure_class": finding["exposure_class"],
                    "exposure_usd": finding["exposure_usd"],
                    "exposure_cents": _usd_to_cents(finding["exposure_usd"]),
                    "confirmed_recovery_usd": "0.00",
                    "qualification": finding["qualification"],
                    "emet_claim_state": finding["emet_claim_state"],
                    "authority": finding["authority"],
                    "independent_verification": finding["independent_verification"],
                    "finding_sha256": finding["finding_sha256"],
                    "workbook_sha256": hashes["workbook_sha256"],
                    "source_rows": finding["source_rows"],
                    "explanation": expl_workflow,
                    "explanation_contract": expl_contract,
                    "recommended_review": finding.get("recommended_review"),
                    "telemetry_class": "OBSERVED_EVENT",
                    "hold_state": "HOLD",
                },
            )
        )

    # Physically detached Receivable Chamber (separate from Audit Core; parent_id=None)
    chamber_pos = [audit_x + 0.35, -1.75, 5.15]
    entities.append(
        _make_entity(
            entity_id="audit:receivable_chamber",
            label=f"Receivable Chamber — Detached (${summary.get('outstanding_receivables_usd', '0.00')})",
            layer="audit",
            primitive="chamber",
            position=chamber_pos,
            size=[4.0, 0.75, 2.7],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[0.0, -1.35, 2.75],
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            style={"role": "receivable_chamber", "wireframe": True, "opacity": 0.94},
            inspector={
                "kind": "DETACHED_RECEIVABLE_CHAMBER",
                "detached_from_discrepancy_core": True,
                "receivable_separation": summary.get("receivable_separation"),
                "outstanding_receivables_usd": summary.get("outstanding_receivables_usd", "0.00"),
                "outstanding_receivables_cents": _usd_to_cents(
                    summary.get("outstanding_receivables_usd", "0.00")
                ),
                "excluded_from_identified_exposure_usd": True,
                "confirmed_recovery_usd": "0.00",
                "workbook_sha256": hashes["workbook_sha256"],
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "HOLD",
            },
        )
    )

    # Populate detached receivable blocks dynamically from live receivable findings + reconciliation
    receivable_by_subject = {f["subject"]: f for f in receivable_findings}
    detached_subjects = list(receivable_by_subject.keys())
    for inv_id, row in recon_by_invoice.items():
        if Decimal(str(row.get("outstanding_usd", "0.00"))) > Decimal("0.00") and inv_id not in detached_subjects:
            detached_subjects.append(inv_id)

    for r_idx, inv_id in enumerate(detached_subjects):
        recon_row = recon_by_invoice.get(inv_id, {})
        finding = receivable_by_subject.get(inv_id)
        out_usd = str(recon_row.get("outstanding_usd", "0.00"))
        aging_state = str(recon_row.get("aging_state", "HOLD"))
        r_height = _exposure_height(out_usd)
        rx = chamber_pos[0] + (r_idx - (len(detached_subjects) - 1) / 2.0) * 1.45
        ry = chamber_pos[1] + 0.38 + r_height / 2.0
        rz = chamber_pos[2]
        rid = f"audit:receivable:{inv_id}"
        if finding is not None:
            finding_entity_ids[finding["finding_id"]] = rid
            recv_workflow, recv_expl_contract = _structured_finding_explanation(finding)
        else:
            recv_workflow, recv_expl_contract = {}, None
        entities.append(
            _make_entity(
                entity_id=rid,
                label=f"{inv_id} · Receivable (${out_usd} · aging={aging_state})",
                layer="audit",
                primitive="prism",
                position=[rx, ry, rz],
                size=[1.25, r_height, 1.25],
                parent_id="audit:receivable_chamber",
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[0.0, -0.75, 3.15],
                telemetry_class="OBSERVED_EVENT",
                hold_state=aging_state,
                style={"role": "receivable_detached", "wireframe": False, "opacity": 0.95},
                inspector={
                    "kind": "DETACHED_RECEIVABLE_BLOCK",
                    "detached_from_discrepancy_core": True,
                    "invoice_id": inv_id,
                    "outstanding_usd": out_usd,
                    "outstanding_cents": _usd_to_cents(out_usd),
                    "aging_state": aging_state,
                    "classification": recon_row.get("classification"),
                    "gross_usd": recon_row.get("gross_usd"),
                    "expected_usd": recon_row.get("expected_usd"),
                    "received_net_usd": recon_row.get("received_net_usd"),
                    "difference_cents": recon_row.get("difference_cents"),
                    "finding_id": finding["finding_id"] if finding else None,
                    "code": finding["code"] if finding else "OUTSTANDING_RECEIVABLE",
                    "finding_exposure_usd": finding["exposure_usd"] if finding else "0.00",
                    "qualification": finding["qualification"] if finding else None,
                    "base_qualification_map_value": (
                        QUALIFICATION.get(finding["code"]) if finding else None
                    ),
                    "receivable_separated_map_value": (
                        RECEIVABLE_SEPARATED_QUALIFICATION.get(finding["code"]) if finding else None
                    ),
                    "emet_claim_state": finding["emet_claim_state"] if finding else None,
                    "finding_sha256": finding["finding_sha256"] if finding else None,
                    "source_rows": finding["source_rows"] if finding else [],
                    "explanation": recv_workflow,
                    "explanation_contract": recv_expl_contract,
                    "workbook_sha256": hashes["workbook_sha256"],
                    "telemetry_class": "OBSERVED_EVENT",
                    "hold_state": aging_state,
                },
            )
        )

    # ------------------------------------------------------------------
    # LAYER 3: GATE (re-sum/hash latches, EMET claim states, stale guard, stop-blocks)
    # ------------------------------------------------------------------
    gate_x = 7.2
    entities.append(
        _make_entity(
            entity_id="gate:resum_latch",
            label="Re-Sum & Hash Latch (DISPUTED_FINDING / DISPUTED_REPORT)",
            layer="gate",
            primitive="latch",
            position=[gate_x - 0.8, 1.35, -2.0],
            size=[1.7, 1.15, 2.1],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[2.2, 1.1, -1.2],
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD" if resum_check["status"] != "VERIFIED_MATCH" else "OBSERVED",
            style={"role": "gate_latch", "wireframe": False, "opacity": 0.94},
            inspector={
                "kind": "INDEPENDENT_RESUM_HASH_LATCH",
                **resum_check,
                "exposure_conservation": exposure_conservation,
                "receipt_sha256": hashes["receipt_sha256"],
                "dataset_sha256": hashes["dataset_sha256"],
                "assessment_sha256": assessment["assessment_sha256"],
                "workbook_sha256": hashes["workbook_sha256"],
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "HOLD" if resum_check["status"] != "VERIFIED_MATCH" else "OBSERVED",
            },
        )
    )

    emet_counts = Counter(str(f.get("emet_claim_state", "UNKNOWN")) for f in findings)
    entities.append(
        _make_entity(
            entity_id="gate:emet_claim_lattice",
            label=f"EMET Claim States (DETECTED:{emet_counts.get('DETECTED', 0)} / SUSPECTED:{emet_counts.get('SUSPECTED', 0)})",
            layer="gate",
            primitive="chamber",
            position=[gate_x - 0.8, 1.35, 1.6],
            size=[1.7, 1.25, 2.3],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[2.2, 1.1, 1.2],
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            style={"role": "emet_chamber", "wireframe": False, "opacity": 0.92},
            inspector={
                "kind": "EMET_CLAIM_STATES",
                "emet_evidence_state": assessment["emet_evidence_state"],
                "evidence_roots": assessment["evidence_roots"],
                "independent_verification": assessment["independent_verification"],
                "veritas": assessment["veritas"],
                "model_execution": assessment["model_execution"],
                "ledger_projection": ledger_projection,
                "claim_state_counts": dict(sorted(emet_counts.items())),
                "claim_states_by_finding": [
                    {
                        "finding_id": f["finding_id"],
                        "subject": f["subject"],
                        "code": f["code"],
                        "qualification": f["qualification"],
                        "emet_claim_state": f["emet_claim_state"],
                    }
                    for f in findings
                ],
                "contract_flags": contract_flags,
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "HOLD",
            },
        )
    )

    # Stale-data guard marker (explicitly tagged HISTORICAL_REPLAY for stored artifact comparison)
    stale_status = str(stale_guard.get("status", "NO_STORED_ARTIFACT"))
    entities.append(
        _make_entity(
            entity_id="gate:stale_artifact_guard",
            label=f"Stored Artifact Guard ({stale_status})",
            layer="gate",
            primitive="latch",
            position=[gate_x - 0.8, -1.25, 4.1],
            size=[1.8, 0.82, 2.1],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[2.4, -1.25, 2.3],
            telemetry_class="HISTORICAL_REPLAY",
            hold_state=stale_status,
            style={"role": "stale_marker", "wireframe": False, "opacity": 0.95},
            inspector={
                "kind": "STALE_DATA_GUARD",
                **dict(stale_guard),
                "telemetry_class": "HISTORICAL_REPLAY",
                "hold_state": stale_status,
            },
        )
    )

    # Physical stop-blocks (hard non-delegable locks)
    stop_specs = [
        ("gate:stop:advisory_only", "STOP: ADVISORY_ONLY", "ADVISORY_ONLY", -2.4, assessment["status"]),
        (
            "gate:stop:financial_authority_none",
            "STOP: FINANCIAL_AUTHORITY=NONE",
            "NONE",
            -0.8,
            assessment["financial_authority"],
        ),
        (
            "gate:stop:permitted_effect_none",
            "STOP: PERMITTED_EFFECT=NONE",
            "NONE",
            0.8,
            assessment["permitted_effect"],
        ),
        ("gate:stop:production_hold", "STOP: PRODUCTION=HOLD", "HOLD", 2.4, "HOLD"),
    ]
    for s_id, s_label, s_hold, s_z, s_val in stop_specs:
        entities.append(
            _make_entity(
                entity_id=s_id,
                label=s_label,
                layer="gate",
                primitive="prism",
                position=[gate_x + 1.55, 0.25, s_z],
                size=[0.95, 2.15, 1.15],
                parent_id=None,
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[3.4, 0.35, s_z * 0.28],
                telemetry_class="OBSERVED_EVENT",
                hold_state=s_hold,
                style={"role": "stop_block", "wireframe": False, "opacity": 0.96},
                inspector={
                    "kind": "PHYSICAL_STOP_BLOCK",
                    "invariant": s_label.removeprefix("STOP: "),
                    "observed_value": s_val,
                    "independent_acceptance": "HOLD",
                    "production": "HOLD",
                    "financial_authority": assessment["financial_authority"],
                    "permitted_effect": assessment["permitted_effect"],
                    "human_review_required": assessment["human_review_required"],
                    "confirmed_recovery_usd": assessment["confirmed_recovery_usd"],
                    "telemetry_class": "OBSERVED_EVENT",
                    "hold_state": s_hold,
                },
            )
        )

    # ------------------------------------------------------------------
    # LAYER 4: SURFACE (operator Seer-mode inspection lens — never autonomous)
    # ------------------------------------------------------------------
    surface_x = 11.8
    entities.append(
        _make_entity(
            entity_id="surface:seer_lens",
            label="Operator Seer-Mode Inspection Lens (Read-Only)",
            layer="surface",
            primitive="plate",
            position=[surface_x, 0.45, 0.0],
            size=[0.42, 3.2, 5.6],
            parent_id=None,
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[5.1, 0.4, 0.0],
            telemetry_class="OBSERVED_EVENT",
            hold_state="ADVISORY_ONLY",
            style={"role": "surface_lens", "wireframe": True, "opacity": 0.86},
            inspector={
                "kind": "OPERATOR_SEER_INSPECTION_LENS",
                "autonomous": False,
                "operator_mode": "SEER_READ_ONLY_INSPECTION",
                "human_review_required": True,
                "financial_authority": "NONE",
                "permitted_effect": "NONE",
                "renderer_contract": SCENE_SCHEMA,
                "active_renderer": "CANVAS2D_ORTHOGRAPHIC (Three.js/WebGL not implemented)",
                "telemetry_class": "OBSERVED_EVENT",
                "hold_state": "ADVISORY_ONLY",
            },
        )
    )
    entities.append(
        _make_entity(
            entity_id="surface:synthetic_boundary",
            label="Synthetic Fixture Boundary (SYNTHETIC_ONLY)",
            layer="surface",
            primitive="plate",
            position=[surface_x, -1.65, 0.0],
            size=[0.55, 0.45, 4.8],
            parent_id="surface:seer_lens",
            assembled_offset=[0.0, 0.0, 0.0],
            exploded_offset=[5.1, -0.85, 0.0],
            telemetry_class="SYNTHETIC_DEMO",
            hold_state="HOLD",
            style={"role": "synthetic_boundary", "wireframe": False, "opacity": 0.9},
            inspector={
                "kind": "SYNTHETIC_DEMO_BOUNDARY",
                "dataset": dataset,
                "dataset_type": assessment["dataset_type"],
                "source_filename": assessment["source_filename"],
                "limits": assessment["limits"],
                "telemetry_class": "SYNTHETIC_DEMO",
                "hold_state": "HOLD",
            },
        )
    )

    # ------------------------------------------------------------------
    # FILAMENTS (finding -> intake sheet/row/col anchor & -> gate latch)
    # ------------------------------------------------------------------
    for finding in findings:
        fid = finding["finding_id"]
        target_eid = finding_entity_ids[fid]
        for s_idx, src in enumerate(finding.get("source_rows", [])):
            key = (str(src["sheet"]), str(src["row"]), str(src["record_id"]))
            aid = anchor_id_by_key[key]
            fil_id = f"filament:intake_to_audit:{fid}:{s_idx}"
            cell_refs = [f"{src['sheet']}!{cell}" for _, cell in sorted(src.get("cells", {}).items())]
            filaments.append(
                {
                    "id": fil_id,
                    "label": f"{src['sheet']}!row{src['row']} -> {finding['subject']}",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "PROVENANCE_FILAMENT",
                    "from_id": aid,
                    "to_id": target_eid,
                    "selection_id": fil_id,
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "PROVENANCE_FILAMENT",
                        "finding_id": fid,
                        "subject": finding["subject"],
                        "sheet": src["sheet"],
                        "row": src["row"],
                        "record_id": src["record_id"],
                        "cells": src.get("cells", {}),
                        "cell_refs": cell_refs,
                        "record_sha256": src.get("record_sha256"),
                        "finding_sha256": finding["finding_sha256"],
                        "telemetry_class": "DERIVED_RELATIONSHIP",
                        "hold_state": "HOLD",
                    },
                }
            )

        # Finding -> Gate re-sum/hash latch
        gate_target = (
            "gate:emet_claim_lattice"
            if Decimal(str(finding["exposure_usd"])) == Decimal("0.00")
            else "gate:resum_latch"
        )
        gate_fil_id = f"filament:audit_to_gate:{fid}"
        filaments.append(
            {
                "id": gate_fil_id,
                "label": f"{finding['subject']} -> {gate_target}",
                "primitive": "filament",
                "layer": "gate",
                "kind": "GATE_LATCH_FILAMENT",
                "from_id": target_eid,
                "to_id": gate_target,
                "selection_id": gate_fil_id,
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
                "inspector": {
                    "kind": "GATE_LATCH_FILAMENT",
                    "finding_id": fid,
                    "subject": finding["subject"],
                    "exposure_usd": finding["exposure_usd"],
                    "qualification": finding["qualification"],
                    "emet_claim_state": finding["emet_claim_state"],
                    "finding_sha256": finding["finding_sha256"],
                    "gate_target": gate_target,
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                },
            }
        )

    # Cross-CSV discrepancy prisms (audit layer, separate from workbook findings & totals)
    xcsv_entity_ids: dict[str, str] = {}
    for x_idx, disc in enumerate(intake_recon["cross_csv_discrepancies"]):
        did = disc["discrepancy_id"]
        xeid = f"audit:xcsv:{did}"
        xcsv_entity_ids[did] = xeid
        xx = (audit_x - 2.2) + (x_idx % 4) * 1.45
        xz = -3.85 - (x_idx // 4) * 1.15
        entities.append(
            _make_entity(
                entity_id=xeid,
                label=f"{disc['subject_id']} · {disc['code']} [HOLD]",
                layer="audit",
                primitive="prism",
                position=[xx, 0.72, xz],
                size=[0.92, 0.96, 0.86],
                parent_id="audit:core_frame",
                assembled_offset=[0.0, 0.0, 0.0],
                exploded_offset=[0.0, 1.35, -1.9],
                telemetry_class="DERIVED_RELATIONSHIP",
                hold_state="HOLD",
                style={"role": "cross_csv_discrepancy", "wireframe": False, "opacity": 0.94},
                inspector={
                    "kind": "CROSS_CSV_DISCREPANCY_BLOCK",
                    **disc,
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                },
            )
        )
        # Connect reconstructed source entities -> cross-CSV discrepancy -> Gate EMET lattice
        source_node_ids: list[str] = []
        for rel_emp in disc.get("related_employee_ids", []):
            if rel_emp in emp_entity_ids:
                source_node_ids.append(emp_entity_ids[rel_emp])
        if disc.get("subject_id") in equip_entity_ids:
            source_node_ids.append(equip_entity_ids[disc["subject_id"]])
        if not source_node_ids and "adapter:financial_records" in intake_recon["adapter_snapshots"]:
            source_node_ids.append("adapter:financial_records")
        for s_idx, src_node in enumerate(source_node_ids):
            fil_id = f"filament:xcsv_in:{did}:{s_idx}"
            filaments.append(
                {
                    "id": fil_id,
                    "label": f"{src_node} -> {did}",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "CROSS_CSV_LINK_FILAMENT",
                    "from_id": src_node,
                    "to_id": xeid,
                    "selection_id": fil_id,
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "CROSS_CSV_LINK_FILAMENT",
                        "discrepancy_id": did,
                        "subject": disc["subject_id"],
                        "telemetry_class": "DERIVED_RELATIONSHIP",
                        "hold_state": "HOLD",
                    },
                }
            )
        out_fil_id = f"filament:xcsv_to_gate:{did}"
        filaments.append(
            {
                "id": out_fil_id,
                "label": f"{did} -> gate:emet_claim_lattice",
                "primitive": "filament",
                "layer": "gate",
                "kind": "GATE_LATCH_FILAMENT",
                "from_id": xeid,
                "to_id": "gate:emet_claim_lattice",
                "selection_id": out_fil_id,
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
                "inspector": {
                    "kind": "GATE_LATCH_FILAMENT",
                    "discrepancy_id": did,
                    "subject": disc["subject_id"],
                    "gate_target": "gate:emet_claim_lattice",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                },
            }
        )

    # Detached receivable chamber -> Gate re-sum latch (separate accounting check)
    filaments.append(
        {
            "id": "filament:receivable_chamber_to_gate_resum",
            "label": "Receivable Chamber -> Gate Re-Sum Latch",
            "primitive": "filament",
            "layer": "gate",
            "kind": "RECEIVABLE_RECONCILIATION_FILAMENT",
            "from_id": "audit:receivable_chamber",
            "to_id": "gate:resum_latch",
            "selection_id": "filament:receivable_chamber_to_gate_resum",
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "hold_state": "HOLD",
            "inspector": {
                "kind": "RECEIVABLE_RECONCILIATION_FILAMENT",
                "outstanding_receivables_usd": summary.get("outstanding_receivables_usd", "0.00"),
                "receivable_separation": summary.get("receivable_separation"),
                "resum_match": resum_check["receivables_sum_match"],
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
            },
        }
    )

    # Gate -> Surface inspection conduits (read-only)
    for gate_src in ("gate:resum_latch", "gate:emet_claim_lattice"):
        cid = f"filament:{gate_src}_to_surface"
        filaments.append(
            {
                "id": cid,
                "label": f"{gate_src} -> Operator Seer Lens",
                "primitive": "filament",
                "layer": "surface",
                "kind": "SURFACE_INSPECTION_CONDUIT",
                "from_id": gate_src,
                "to_id": "surface:seer_lens",
                "selection_id": cid,
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "ADVISORY_ONLY",
                "inspector": {
                    "kind": "SURFACE_INSPECTION_CONDUIT",
                    "direction": "READ_ONLY_PROJECTION",
                    "permitted_effect": "NONE",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "ADVISORY_ONLY",
                },
            }
        )

    # ------------------------------------------------------------------
    # TRANSITIONS (assembled <-> exploded + DERIVED_REPLAY / HISTORICAL_REPLAY scrubber)
    # ------------------------------------------------------------------
    base_steps: list[dict[str, Any]] = [
        {
            "index": 0,
            "id": "step:intake",
            "layer": "intake",
            "label": "1. Intake — Workbook Seal & Cell Provenance",
            "camera_preset": "intake_lock",
            "active_layers": ["intake"],
            "replay_tag": "DERIVED_REPLAY",
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        {
            "index": 1,
            "id": "step:audit",
            "layer": "audit",
            "label": "2. Audit — Decimal Findings & Detached Receivable Chamber",
            "camera_preset": "audit_core",
            "active_layers": ["intake", "audit"],
            "replay_tag": "DERIVED_REPLAY",
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        {
            "index": 2,
            "id": "step:gate",
            "layer": "gate",
            "label": "3. Gate — Re-Sum/Hash Latches, EMET & Stop-Blocks",
            "camera_preset": "gate_interlock",
            "active_layers": ["intake", "audit", "gate"],
            "replay_tag": "DERIVED_REPLAY",
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        {
            "index": 3,
            "id": "step:surface",
            "layer": "surface",
            "label": "4. Surface — Operator Seer-Mode Inspection Lens",
            "camera_preset": "overview",
            "active_layers": ["intake", "audit", "gate", "surface"],
            "replay_tag": "DERIVED_REPLAY",
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
    ]

    mounted_ledger_events = list(ledger_projection.get("events") or [])
    ledger_steps: list[dict[str, Any]] = []
    for ev_idx, ev in enumerate(mounted_ledger_events):
        q_state = str((ev.get("review_status") or {}).get("qualification_state") or "HOLD")
        ledger_steps.append(
            {
                "index": len(base_steps) + ev_idx,
                "id": f"step:ledger:{ev['event_id']}",
                "layer": "gate",
                "label": f"EMET Event {ev_idx + 1} — {ev.get('event_type')} [{q_state}]",
                "camera_preset": "gate_interlock",
                "active_layers": ["intake", "audit", "gate", "surface"],
                "replay_tag": "HISTORICAL_REPLAY",
                "telemetry_class": "OBSERVED_EVENT",
                "event_id": ev.get("event_id"),
                "qualification_id": ev.get("qualification_id"),
                "occurred_at": ev.get("occurred_at"),
                "source_event_sha256": ev.get("source_event_sha256"),
                "workflow": ev.get("workflow"),
            }
        )

    has_ledger_replay = len(ledger_steps) > 0
    transitions = {
        "assembly_modes": {
            "assembled": {
                "factor": 0.0,
                "label": "Assembled",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
            "exploded": {
                "factor": 1.0,
                "label": "Exploded",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
        },
        "replay_scrubber": {
            "tag": "HISTORICAL_REPLAY" if has_ledger_replay else "DERIVED_REPLAY",
            "telemetry_class": "HISTORICAL_REPLAY" if has_ledger_replay else "PRESENTATION_INTERPOLATION",
            "projection_mode": ledger_projection["projection_mode"],
            "ledger_event_steps_count": len(ledger_steps),
            "note": (
                "Persisted EMET/IMPERIUM ledger events projected read-only alongside the "
                "4-layer structural pipeline walk (HISTORICAL_REPLAY / OBSERVED_EVENT)."
                if has_ledger_replay
                else (
                    "Derived structural pipeline walk (intake -> audit -> gate -> surface). "
                    "No real-time timestamps or agent heartbeats are fabricated."
                )
            ),
            "steps": [*base_steps, *ledger_steps],
        },
    }

    presets = _camera_presets()
    search_index = _build_search_index(entities, filaments, adapter_manifold)
    rea_pathway_graph = _build_rea_pathway_graph(
        dataset=dataset,
        assessment=assessment,
        intake_recon=intake_recon,
        adapter_manifold=adapter_manifold,
        resum_check=resum_check,
        exposure_conservation=exposure_conservation,
        hashes=hashes,
        core_findings_count=len(core_findings),
        detached_subjects=detached_subjects,
        recon_by_invoice=recon_by_invoice,
    )
    visual_semantics = {
        "focus_reticle": {
            "kind": "FOCUS_RETICLE",
            "shape": "OPEN_CORNER_BRACKETS",
            "label": "FOCUS · PRESENTATION_INTERPOLATION",
            "telemetry_class": "PRESENTATION_INTERPOLATION",
            "implies_qualification": False,
            "distinct_from_emet_seal": True,
        },
        "emet_qualification_seal": {
            "kind": "EMET_QUALIFICATION_SEAL",
            "shape": "OCTAGONAL_SEAL",
            "requires_independent_verification": True,
            "never_triggered_by_selection": True,
        },
        "non_qualifiable_states": list(NON_QUALIFIABLE_STATES),
        "workbook_sha256_parity_rule": (
            "Workbook SHA-256 parity proves local byte identity only; "
            "it never implies independent source identity, external verification, or algorithm freshness."
        ),
    }
    scene: dict[str, Any] = {
        "schema": SCENE_SCHEMA,
        "product": "DISPATER",
        "umbrella": "VALEXII",
        "layer": "surface",
        "dataset": dataset,
        "available_datasets": sorted(ALLOWED_DATASETS.keys()),
        "source_filename": assessment["source_filename"],
        "tenant_id": assessment["tenant_id"],
        "dataset_type": assessment["dataset_type"],
        "telemetry_classes": sorted(TELEMETRY_CLASSES),
        "governance": contract_flags["governance_locks"],
        "contract_flags": contract_flags,
        "stale_data_guard": dict(stale_guard),
        "resum_verification": resum_check,
        "exposure_conservation": exposure_conservation,
        "ledger_projection": ledger_projection,
        "source_hashes": {
            **hashes,
            "assessment_sha256": assessment["assessment_sha256"],
        },
        "financial_summary": summary,
        "owner_financial_flow": intake_recon["owner_financial_flow"],
        "intake_reconstruction": intake_recon,
        "counts": assessment["counts"],
        "assemblies": [
            {"id": "intake", "layer": "intake", "label": "1. Intake — Workbook Chassis, Adapter Manifold & Cell Anchors"},
            {"id": "audit", "layer": "audit", "label": "2. Audit — Decimal Core & Detached Receivable Chamber"},
            {"id": "gate", "layer": "gate", "label": "3. Gate — Re-Sum/Hash Latches, EMET & Stop-Blocks"},
            {"id": "surface", "layer": "surface", "label": "4. Surface — Operator Seer-Mode Inspection Lens"},
        ],
        "adapters": adapter_manifold,
        "rea_pathway_graph": rea_pathway_graph,
        "visual_semantics": visual_semantics,
        "search_index": search_index,
        "camera": {
            "projection": "orthographic",
            "default_preset": "overview",
            "position": presets["overview"]["position"],
            "target": presets["overview"]["target"],
            "orientation": presets["overview"]["orientation"],
            "zoom": presets["overview"]["zoom"],
            "presets": presets,
        },
        "entities": entities,
        "filaments": filaments,
        "transitions": transitions,
        "industrial_twin": _build_industrial_twin_metadata(
            dataset=dataset,
            entities=entities,
            filaments=filaments,
            summary=summary,
            wb_intel=wb_intel,
        ),
    }
    scene["scene_sha256"] = digest(scene)
    return scene


def load_live_scene(
    dataset: str = "mesa_october",
    *,
    tenant_id: str = DEFAULT_TENANT,
    workbooks_dir: Path | None = None,
    stored_results_dir: Path | None = None,
    csv_snapshots: Sequence[Mapping[str, Any]] = (),
    as_of_date: str = DEFAULT_SYNTHETIC_AS_OF_DATE,
    emet_db_path: str | Path | None = None,
    emet_limit: int = 50,
    crosswalk_overrides: Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run live read-only workbook assessment and build the 3D scene graph."""
    if dataset not in ALLOWED_DATASETS:
        raise ValueError(
            f"Unsupported dataset {dataset!r}; allowed: {', '.join(sorted(ALLOWED_DATASETS))}"
        )
    wb_dir = workbooks_dir if workbooks_dir is not None else WORKBOOKS_DIR
    res_dir = stored_results_dir if stored_results_dir is not None else STORED_RESULTS_DIR
    wb_path = wb_dir / ALLOWED_DATASETS[dataset]

    live_assessment = assess_local_workbook(
        wb_path,
        tenant_id=tenant_id,
        authorize_read_only=True,
    )
    stale_guard = inspect_stored_result_guard(
        dataset,
        live_assessment,
        stored_path=res_dir / f"{dataset}.json",
        reject_on_conflict=False,
    )
    return build_scene_graph(
        dataset,
        live_assessment,
        stale_guard=stale_guard,
        csv_snapshots=csv_snapshots,
        as_of_date=as_of_date,
        emet_db_path=emet_db_path,
        emet_limit=emet_limit,
        crosswalk_overrides=crosswalk_overrides,
    )


def _validate_scenario_id(scenario_id: str, allowed: frozenset[str] | set[str] | Sequence[str]) -> str:
    cleaned = str(scenario_id or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned or cleaned not in allowed:
        raise ValueError(
            f"Unsupported scenario {scenario_id!r}; allowed: {', '.join(sorted(allowed))}"
        )
    return cleaned


def _inspect_hostile_csv_diagnostics(
    raw_csv_text: str,
    *,
    filename: str,
) -> dict[str, Any]:
    """Read-only diagnostic probe for sub-cent precision and formula neutralization cues."""
    import csv as _csv
    import io as _io

    sub_cent_rejections: list[dict[str, Any]] = []
    formula_neutralizations: list[dict[str, Any]] = []
    reader = _csv.reader(_io.StringIO(raw_csv_text, newline=""))
    headers = next(reader, [])
    decimal_cols = {"regular_hours", "overtime_hours", "pay_rate_usd", "amount_usd"}

    for row_num, row in enumerate(reader, start=2):
        for col_idx, header in enumerate(headers):
            if col_idx >= len(row):
                continue
            h_clean = header.strip()
            raw_cell = row[col_idx]
            if h_clean in decimal_cols and raw_cell.strip():
                try:
                    parse_exact_decimal(raw_cell)
                except (ValueError, TypeError) as exc:
                    msg = str(exc)
                    if "SUB_CENT_PRECISION_REJECTED" in msg:
                        sub_cent_rejections.append(
                            {
                                "code": "SUB_CENT_PRECISION_REJECTED",
                                "filename": filename,
                                "row_number": row_num,
                                "field": h_clean,
                                "provenance_ref": f"csv:{row_num}:{col_idx + 1}",
                            }
                        )
            elif has_formula_injection_prefix(raw_cell):
                formula_neutralizations.append(
                    {
                        "code": "FORMULA_INJECTION_NEUTRALIZED",
                        "filename": filename,
                        "row_number": row_num,
                        "field": h_clean,
                        "neutralized_value": neutralize_formula_text(raw_cell),
                        "provenance_ref": f"csv:{row_num}:{col_idx + 1}",
                    }
                )
    return {
        "sub_cent_rejections": sub_cent_rejections,
        "formula_neutralizations": formula_neutralizations,
    }


def load_scenario_csv_snapshots(
    scenario_id: str,
    *,
    scenarios_dir: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], str, dict[str, Any]]:
    """Load and parse read-only CSV fixtures for an allowlisted DISPATER scenario."""
    sid = _validate_scenario_id(scenario_id, DISPATER_SCENARIOS)
    base_dir = (scenarios_dir if scenarios_dir is not None else SCENARIOS_DIR).resolve()
    scen_dir = (base_dir / sid).resolve()
    if not scen_dir.is_relative_to(base_dir) or not scen_dir.is_dir():
        raise ValueError(f"Scenario directory unavailable: {sid}")

    manifest_path = (scen_dir / "scenario_manifest.json").resolve()
    if not manifest_path.is_relative_to(scen_dir) or not manifest_path.is_file():
        raise ValueError(f"Scenario manifest missing: {sid}")
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = sha256_bytes(manifest_bytes)
    manifest = json.loads(manifest_bytes.decode("utf-8"))

    snapshots: list[dict[str, Any]] = []
    sub_cent_rejections: list[dict[str, Any]] = []
    formula_neutralizations: list[dict[str, Any]] = []

    for spec in manifest.get("csv_files", []):
        contract_kind = str(spec["contract_kind"])
        fname = str(spec["filename"])
        if "/" in fname or "\\" in fname or ".." in fname:
            raise ValueError(f"Invalid scenario fixture filename: {fname}")
        fpath = (scen_dir / fname).resolve()
        if not fpath.is_relative_to(scen_dir) or not fpath.is_file():
            raise ValueError(f"Scenario fixture missing: {fname}")
        raw_bytes = fpath.read_bytes()
        parsed = parse_csv_snapshot(
            contract_kind,
            raw_bytes,
            filename=fname,
            authorize_read_only=True,
            synthetic_demo=True,
        )
        snapshots.append(parsed)
        diag = _inspect_hostile_csv_diagnostics(raw_bytes.decode("utf-8-sig"), filename=fname)
        sub_cent_rejections.extend(diag["sub_cent_rejections"])
        formula_neutralizations.extend(diag["formula_neutralizations"])

    diagnostics = {
        "sub_cent_rejections": sub_cent_rejections,
        "formula_neutralizations": formula_neutralizations,
    }
    return manifest, snapshots, manifest_sha256, diagnostics


def load_scenario_scene(
    scenario_id: str,
    *,
    dataset: str | None = None,
    tenant_id: str = DEFAULT_TENANT,
    workbooks_dir: Path | None = None,
    stored_results_dir: Path | None = None,
    scenarios_dir: Path | None = None,
    as_of_date: str | None = None,
    emet_db_path: str | Path | None = None,
    emet_limit: int = 50,
) -> dict[str, Any]:
    """Load an allowlisted read-only DISPATER showcase scenario over live workbook assessment.

    Preserves mesa_october and mesa_revised live totals and never mutates session state.
    """
    sid = _validate_scenario_id(scenario_id, DISPATER_SCENARIOS)
    manifest, snapshots, manifest_sha256, diagnostics = load_scenario_csv_snapshots(
        sid,
        scenarios_dir=scenarios_dir,
    )
    target_dataset = dataset if dataset is not None else str(manifest.get("default_dataset") or "mesa_october")
    if target_dataset not in ALLOWED_DATASETS:
        raise ValueError(
            f"Unsupported dataset {target_dataset!r}; allowed: {', '.join(sorted(ALLOWED_DATASETS))}"
        )
    effective_as_of = as_of_date if as_of_date is not None else str(manifest.get("as_of_date") or DEFAULT_SYNTHETIC_AS_OF_DATE)

    scene = load_live_scene(
        target_dataset,
        tenant_id=tenant_id,
        workbooks_dir=workbooks_dir,
        stored_results_dir=stored_results_dir,
        csv_snapshots=snapshots,
        as_of_date=effective_as_of,
        emet_db_path=emet_db_path,
        emet_limit=emet_limit,
    )

    recon = scene["intake_reconstruction"]
    compliance_statuses: set[str] = set()
    for emp in recon.get("employees", []):
        if emp.get("compliance_status"):
            compliance_statuses.add(str(emp["compliance_status"]))
        for req in emp.get("compliance_requirements", []):
            if req.get("status"):
                compliance_statuses.add(str(req["status"]))
    for eq in recon.get("equipment", []):
        if eq.get("compliance_status"):
            compliance_statuses.add(str(eq["compliance_status"]))
        for req in eq.get("compliance_requirements", []):
            if req.get("status"):
                compliance_statuses.add(str(req["status"]))

    downtime_overlaps = [
        {
            "discrepancy_id": d["discrepancy_id"],
            "asset_id": d["subject_id"],
            "code": d["code"],
            "work_order_id": d.get("work_order_id", ""),
            "downtime_start": d.get("downtime_start", ""),
            "downtime_end": d.get("downtime_end", ""),
        }
        for d in recon.get("cross_csv_discrepancies", [])
        if "DOWNTIME" in str(d.get("code", ""))
    ]
    downtime_recorded_assets = sorted(
        str(eq["asset_id"])
        for eq in recon.get("equipment", [])
        if eq.get("downtime_windows")
    )
    frozen_holds = [
        {
            "contract_kind": s["contract_kind"],
            "filename": s["filename"],
            "status": s["status"],
            "missing_headers": list(s.get("missing_headers", [])),
            "file_sha256": s["file_sha256"],
        }
        for s in recon.get("snapshots", [])
        if s.get("status") == "FROZEN_CONTRACT_HOLD"
    ]
    quarantine_reasons = sorted(
        {str(q.get("reason", "")) for q in recon.get("quarantined_rows", []) if q.get("reason")}
    )
    formula_neutralized_rows = sum(
        int(row.get("formula_injection_neutralized", 0))
        for snap in snapshots
        for row in snap.get("accepted_rows", [])
    )

    observed_cues: set[str] = set(compliance_statuses)
    if downtime_overlaps:
        observed_cues.add("CMMS_DOWNTIME_OVERLAP")
    if frozen_holds:
        observed_cues.add("FROZEN_CONTRACT_HOLD")
    for qr in quarantine_reasons:
        observed_cues.add(qr)
    if diagnostics["sub_cent_rejections"]:
        observed_cues.add("SUB_CENT_PRECISION_REJECTED")
    if int(recon.get("pii_fields_blocked", 0)) > 0:
        observed_cues.add("PII_FIELD_BLOCKED")
    if formula_neutralized_rows > 0 or diagnostics["formula_neutralizations"]:
        observed_cues.add("FORMULA_INJECTION_NEUTRALIZED")

    scenario_meta = ALLOWED_SCENARIOS[sid]
    scene_core = {k: v for k, v in scene.items() if k != "scene_sha256"}
    scene_core["scenario_pack"] = {
        "schema": SCENARIO_PACK_SCHEMA,
        "scenario_id": sid,
        "title": str(manifest.get("title") or scenario_meta["title"]),
        "product": scenario_meta["product"],
        "lens": scenario_meta["lens"],
        "recommended_stage": scenario_meta["recommended_stage"],
        "recommended_plane": scenario_meta["recommended_plane"],
        "hull_signature": scenario_meta["hull_signature"],
        "synthetic_only": True,
        "manifest_sha256": manifest_sha256,
        "as_of_date": effective_as_of,
        "observed_cues": sorted(observed_cues),
        "compliance_statuses": sorted(compliance_statuses),
        "cmms_downtime_overlaps": downtime_overlaps,
        "cmms_downtime_recorded_assets": downtime_recorded_assets,
        "frozen_contract_holds": frozen_holds,
        "quarantine_reasons": quarantine_reasons,
        "sub_cent_rejections": diagnostics["sub_cent_rejections"],
        "formula_neutralizations": diagnostics["formula_neutralizations"],
        "formula_neutralized_count": formula_neutralized_rows,
        "pii_fields_blocked": int(recon.get("pii_fields_blocked", 0)),
        "telemetry_class": "SYNTHETIC_DEMO",
        "hold_state": "HOLD",
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
    }
    scene_core["scene_sha256"] = digest(scene_core)
    return scene_core
