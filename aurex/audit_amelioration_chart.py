"""Evidence-governed Amelioration continuous-improvement chart (audit layer).

Formalizes Amelioration around 10 interconnected nodes using Kaizen,
mistake-proofing (Poka-Yoke), and bounded iterative improvement principles.
Reuses existing audit/gate/surface artifacts without self-approval or
initiating deferred commercial workstreams (SEO/advertising).

100% Python stdlib. Every recommendation remains ADVISORY_ONLY until
independently qualified. ``independent_acceptance`` is strictly ``HOLD``.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aurex.gate_quota_continuity import probe_local_executor_availability

AMELIORATION_CHART_SCHEMA = "valexii.audit.amelioration_chart.v1"

REQUIRED_CHART_DIMENSIONS: tuple[str, ...] = (
    "current_state_architecture",
    "verified_baseline",
    "observed_deficiencies",
    "candidate_improvements",
    "dependencies",
    "expected_measurable_outcomes",
    "implementation_checkpoints",
    "regression_evidence",
    "independent_acceptance",
    "retained_engineering_knowledge",
)


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def topological_repair_order(
    nodes: Sequence[str],
    edges: Sequence[tuple[str, str]],
) -> tuple[list[str], bool]:
    """Return deterministic topological order (prerequisite -> dependent) and cycle flag."""
    node_set = set(nodes)
    adj: dict[str, set[str]] = {n: set() for n in node_set}
    indegree: dict[str, int] = {n: 0 for n in node_set}
    for src, dst in edges:
        if src in node_set and dst in node_set and dst not in adj[src]:
            adj[src].add(dst)
            indegree[dst] += 1

    ready = deque(sorted(n for n, deg in indegree.items() if deg == 0))
    order: list[str] = []
    while ready:
        cur = ready.popleft()
        order.append(cur)
        for nxt in sorted(adj[cur]):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    has_cycle = len(order) != len(node_set)
    return order, has_cycle


def _load_json_safe(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def build_amelioration_chart(
    *,
    root_dir: Path | None = None,
    capability_status: Mapping[str, Any] | None = None,
    self_rea_summary: Mapping[str, Any] | None = None,
    executor_availability: Mapping[str, Any] | None = None,
    optional_js_manifest: Mapping[str, Any] | None = None,
    regression_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the deterministic 10-dimension Amelioration improvement chart."""
    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]

    cap = (
        dict(capability_status)
        if isinstance(capability_status, Mapping)
        else _load_json_safe(root / "examples" / "industrial_synthetic" / "capability_lab" / "CAPABILITY_STATUS.json")
    )
    js_manifest = (
        dict(optional_js_manifest)
        if isinstance(optional_js_manifest, Mapping)
        else _load_json_safe(root / "docs" / "surface" / "OPTIONAL_JS_MANIFEST.json")
    )
    exec_avail = (
        dict(executor_availability)
        if isinstance(executor_availability, Mapping)
        else probe_local_executor_availability()
    )

    active_caps = int(cap.get("active_local_count", 0)) if isinstance(cap, Mapping) else 0
    hold_caps = int(cap.get("hold_count", 0)) if isinstance(cap, Mapping) else 0
    bundle_sha = cap.get("bundle_sha256") if isinstance(cap, Mapping) else None

    rea_cov = (
        self_rea_summary.get("coverage", {})
        if isinstance(self_rea_summary, Mapping) and isinstance(self_rea_summary.get("coverage"), Mapping)
        else {}
    )
    rea_scanned = rea_cov.get("scanned_modules")
    rea_total = rea_cov.get("total_discovered_modules")
    rea_complete = rea_cov.get("coverage_complete")

    deficiencies: list[dict[str, Any]] = [
        {
            "id": "DEF-01",
            "severity": "P0",
            "title": "Excluded first-party packages and PyPI deps block 77 full-suite test collections",
            "status": "OPEN_EXTERNAL_DEPENDENCY_HOLD",
            "observation_class": "OBSERVED_ARTIFACT",
            "evidence_ref": "pytest --collect-only -q tests/ (77 errors: fastapi, pydantic, httpx, tools/, aurex_workflows/, training/, dispater_proof/, workstation/, aurex_foundation/)",
            "layer": "gate",
        },
        {
            "id": "DEF-02",
            "severity": "P1",
            "title": "Legacy single-shot Self-REA capped at 48 modules",
            "status": "MITIGATED_BY_RESUMABLE_SCANNER",
            "observation_class": "OBSERVED_ARTIFACT",
            "evidence_ref": "aurex/audit_self_rea_scanner.py preserves MAX_SELF_REA_MODULES=48 per chunk with resumable coverage accounting",
            "layer": "audit",
        },
        {
            "id": "DEF-03",
            "severity": "P1",
            "title": "Optional JS rendering packages (Three.js, Cytoscape, D3, ELK) absent offline",
            "status": "HOLD_ABSENT_LOCAL_OFFLINE",
            "observation_class": "OBSERVED_ARTIFACT",
            "evidence_ref": "docs/surface/OPTIONAL_JS_MANIFEST.json (upstream_integrated=false, Canvas2D default preserved)",
            "layer": "surface",
        },
        {
            "id": "DEF-04",
            "severity": "P1",
            "title": "Real executor quotas unexposed and local GPU/NVIDIA runtime absent",
            "status": "HOLD_UNKNOWN_QUOTA_AND_RESOURCE",
            "observation_class": "OBSERVED_ARTIFACT",
            "evidence_ref": "probe_local_executor_availability() reports all 5 executors HOLD_* (UNKNOWN -> HOLD)",
            "layer": "gate",
        },
        {
            "id": "DEF-05",
            "severity": "P2",
            "title": "Headless browser runtime unavailable for automated visual verification",
            "status": "UNOBSERVED_PENDING_HUMAN",
            "observation_class": "MISSING_EVIDENCE",
            "evidence_ref": "chromium/google-chrome/playwright absent on host",
            "layer": "surface",
        },
        {
            "id": "DEF-06",
            "severity": "P2",
            "title": "Ghidra 12.2 headless binary absent and host RAM below MAXMEM_DEFAULT=2G",
            "status": "RESOURCE_HOLD_AND_DEPENDENCY_HOLD",
            "observation_class": "OBSERVED_ARTIFACT",
            "evidence_ref": "evidence/v7_ghidra_assimilation/GHIDRA_UPSTREAM_PROVENANCE.json (Java 25.0.5 OK; ~757 MiB avail vs 2048 MiB headless / 4096 MiB recommended)",
            "layer": "audit",
        },
    ]

    improvements: list[dict[str, Any]] = [
        {
            "id": "IMP-01",
            "title": "Restore excluded first-party packages and pyproject.toml venv deps in isolated integration checkout",
            "addresses": ["DEF-01"],
            "layer": "gate",
            "status": "ADVISORY_PROPOSED",
            "authority": "NONE",
            "risk": "MEDIUM",
            "reversibility": "HIGH_ISOLATED_CHECKOUT",
        },
        {
            "id": "IMP-02",
            "title": "Adopt resumable chunked Self-REA scanner for full-tree coverage and MSE exports",
            "addresses": ["DEF-02"],
            "layer": "audit",
            "status": "IMPLEMENTED_PENDING_INDEPENDENT_REVIEW",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "HIGH_ADDITIVE_MODULE",
        },
        {
            "id": "IMP-03",
            "title": "Bind AUESKLIS executor handoffs to ancestry, checkpoint hash, budget, privacy, and authority envelopes",
            "addresses": ["DEF-04"],
            "layer": "gate",
            "status": "IMPLEMENTED_PENDING_INDEPENDENT_REVIEW",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "HIGH_ADDITIVE_EXTENSION",
        },
        {
            "id": "IMP-04",
            "title": "Advance IMPERIUM MACRO/MESO/MICRO semantic scales on Canvas2D default with honest JS manifest matrix",
            "addresses": ["DEF-03"],
            "layer": "surface",
            "status": "IMPLEMENTED_PENDING_INDEPENDENT_REVIEW",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "HIGH_ADDITIVE_UI",
        },
        {
            "id": "IMP-05",
            "title": "Qualify pinned local Three.js/Cytoscape/D3/ELK bundles on host with official supply-chain provenance",
            "addresses": ["DEF-03"],
            "layer": "surface",
            "status": "HOLD_PENDING_OFFLINE_ARTIFACTS",
            "authority": "NONE",
            "risk": "MEDIUM",
            "reversibility": "HIGH_ALLOWLIST_GATED",
        },
        {
            "id": "IMP-06",
            "title": "Perform human/Chromium visual and accessibility verification across both HTML surfaces",
            "addresses": ["DEF-05"],
            "layer": "surface",
            "status": "HOLD_PENDING_HUMAN_OR_BROWSER",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "READ_ONLY",
        },
        {
            "id": "IMP-07",
            "title": "Assimilate Ghidra 12.2 analyzer lifecycle, reference graph, SourceType provenance, BasicBlock CFG, headless & P-Code contracts",
            "addresses": ["DEF-06"],
            "layer": "audit",
            "status": "IMPLEMENTED_PENDING_INDEPENDENT_REVIEW",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "HIGH_ADDITIVE_MODULE",
            "reuse_category": "GHIDRA_INSPIRED_IMPLEMENTATION_AND_INTERFACE_ONLY",
        },
        {
            "id": "IMP-08",
            "title": "Assimilate OSS-CRS guards, SARIF 2.1.0 OASIS-validated export, international assurance matrix, and Ed25519 receipt verification",
            "addresses": ["DEF-04"],
            "layer": "gate",
            "status": "IMPLEMENTED_PENDING_INDEPENDENT_REVIEW",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "HIGH_ADDITIVE_MODULE",
            "reuse_category": "INSPIRED_IMPLEMENTATION",
            "research_source": "ossf/oss-crs@39592dcb66b30df429c6446729f16a9def1fffc2; OASIS SARIF 2.1.0; MITRE ATLAS v2026.11; OWASP Agentic 2026; CSA MAESTRO; NIST SP 800-218A",
            "remaining_qualification": "Externally controlled production Ed25519 trust material required (INDEPENDENT_ACCEPTANCE=HOLD).",
        },
        {
            "id": "IMP-09",
            "title": "Acquire and verify opt-in local Cytoscape.js 3.35.1 and elkjs 0.12.2 with dual-environment graph engine and live SARIF/OTel projections",
            "addresses": ["DEF-03"],
            "layer": "surface",
            "status": "IMPLEMENTED_NODE_VERIFIED_BROWSER_UNOBSERVED",
            "authority": "NONE",
            "risk": "LOW",
            "reversibility": "HIGH_OPT_IN_VENDOR",
            "reuse_category": "DIRECT_UPSTREAM_REUSE",
            "research_source": "cytoscape/cytoscape.js@3.35.1 (MIT); kieler/elkjs@0.12.2 (EPL-2.0)",
            "remaining_qualification": "Authorized browser visual verification pending (BROWSER_UNOBSERVED); Three.js, D3.js, and Blender deferred to Wave II.",
        },
    ]

    dep_nodes = [i["id"] for i in improvements]
    dep_edges: list[tuple[str, str]] = [
        ("IMP-02", "IMP-04"),
        ("IMP-03", "IMP-04"),
        ("IMP-02", "IMP-07"),
        ("IMP-07", "IMP-04"),
        ("IMP-04", "IMP-05"),
        ("IMP-04", "IMP-06"),
        ("IMP-01", "IMP-06"),
        ("IMP-03", "IMP-08"),
        ("IMP-02", "IMP-08"),
        ("IMP-04", "IMP-09"),
        ("IMP-08", "IMP-09"),
        ("IMP-09", "IMP-06"),
    ]
    topo_order, has_cycle = topological_repair_order(dep_nodes, dep_edges)

    chart_core: dict[str, Any] = {
        "schema": AMELIORATION_CHART_SCHEMA,
        "required_dimensions": list(REQUIRED_CHART_DIMENSIONS),
        "mode": "ADVISORY_CONTINUOUS_IMPROVEMENT",
        "reused_capabilities": [
            "audit_self_rea_scanner",
            "audit_self_rea_diff",
            "audit_oss_capabilities",
            "audit_ghidra_assimilation",
            "gate_quota_continuity",
            "emet",
            "surface_visual_server",
        ],
        "kaizen_principles": {
            "small_reversible_batches": True,
            "evidence_before_edits": True,
            "mistake_proofing_poka_yoke": [
                "UNKNOWN_OR_UNAVAILABLE_MAPS_TO_HOLD",
                "UNSCANNED_NOT_REMOVED",
                "TAMPER_EVIDENT_SHA256_SEALS",
                "PAID_FALLBACK_OFF",
                "CANVAS2D_UNCONDITIONAL_DEFAULT",
                "SELF_APPROVAL_FORBIDDEN",
            ],
            "bounded_iteration": {
                "self_rea_chunk_size_cap": 48,
                "min_avail_ram_mib_floor": 128,
                "max_handoffs_per_task_default": 3,
            },
        },
        "nodes": {
            "current_state_architecture": {
                "umbrella": "VALEXII",
                "products": ["DISPATER", "MEDAURUS"],
                "layers": ["intake", "audit", "gate", "surface"],
                "pipeline_invariant": "Evidence -> Qualification -> Reality -> Authority -> Effect",
                "renderer_default": "CANVAS2D_ORTHOGRAPHIC",
                "optional_js_upstream_integrated": bool(js_manifest.get("upstream_integrated", False)) if js_manifest else False,
            },
            "verified_baseline": {
                "source_snapshot_commit": "af90d67abc01b72ae56230dae8d9a6837a563757",
                "protected_files_ok": 3,
                "capability_active_local": active_caps,
                "capability_hold": hold_caps,
                "capability_bundle_sha256": bundle_sha,
                "self_rea_modules_scanned": rea_scanned,
                "self_rea_modules_discovered": rea_total,
                "self_rea_coverage_complete": rea_complete,
            },
            "observed_deficiencies": deficiencies,
            "candidate_improvements": improvements,
            "dependencies": {
                "nodes": dep_nodes,
                "edges": [{"from": s, "to": d} for s, d in dep_edges],
                "topological_order": topo_order,
                "acyclic_verified": not has_cycle,
            },
            "expected_measurable_outcomes": [
                {"improvement_id": "IMP-01", "metric": "pytest_collection_errors", "target": "0 (from 77)"},
                {"improvement_id": "IMP-02", "metric": "self_rea_coverage_ratio", "target": "1.0 with chunk_size<=48"},
                {"improvement_id": "IMP-03", "metric": "unverified_handoff_acceptance", "target": "0 (fail-closed envelopes)"},
                {"improvement_id": "IMP-04", "metric": "semantic_scales_connected", "target": "3 (MACRO/MESO/MICRO)"},
                {"improvement_id": "IMP-05", "metric": "verified_local_vendor_assets", "target": ">=1 pinned non-CDN asset"},
                {"improvement_id": "IMP-06", "metric": "browser_verification_status", "target": "OBSERVED_PASS"},
                {"improvement_id": "IMP-07", "metric": "ghidra_pcode_opcode_parity", "target": "74/74 exact matches vs opcodes.hh; execution_engine_implemented=false"},
            ],
            "implementation_checkpoints": [
                {"checkpoint": "v2_phase0", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v3_track_a", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v4_track_b", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v5_amelioration", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v6_trident_convergence", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v7_ghidra_assimilation", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v8_decathlon_wave1", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v9_convergence_repair", "status": "PRESERVED_READ_ONLY"},
                {"checkpoint": "v10_veritas_imperium_wave1", "status": "ACTIVE_CANDIDATE"},
            ],
            "regression_evidence": dict(regression_summary) if isinstance(regression_summary, Mapping) else {
                "status": "PENDING_RUN",
                "reported_v4_checkpoint": "298 passed (16-module suite)",
            },
            "independent_acceptance": {
                "status": "HOLD",
                "self_witness_forbidden": True,
                "self_approval_granted": False,
                "rule": "THE SYSTEM MAY NEVER BE ITS OWN SOLE WITNESS.",
            },
            "retained_engineering_knowledge": {
                "executor_probe_summary": {
                    eid: info.get("availability_status")
                    for eid, info in sorted(exec_avail.get("executors", {}).items())
                    if isinstance(info, Mapping)
                },
                "model_training_performed": False,
                "autonomous_promotion_enabled": False,
            },
        },
        "deferred_commercial_workstreams": {
            "seo_and_advertising": {
                "status": "DEFERRED_OUT_OF_SCOPE",
                "initiated": False,
                "note": "Preserved strictly as a later commercial workstream; not started in ELITE_002.",
            }
        },
        "governance": {
            "status": "ADVISORY_ONLY",
            "PRODUCTION": "HOLD",
            "MERGE": "NONE",
            "GITHUB_PUSH": "NONE",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "PERMITTED_EFFECT": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
        },
    }
    chart_core["chart_sha256"] = _canonical_sha256(chart_core)
    return chart_core


# ---------------------------------------------------------------------------
# V33A: Closed-Loop Amelioration Playbook Engine
# ---------------------------------------------------------------------------

AMELIORATION_PLAYBOOK_SCHEMA = "valexii.audit.amelioration_playbook.v1"

PLAYBOOK_DOMAINS: tuple[str, ...] = (
    "FINANCIAL_RECON",
    "DOT_COMPLIANCE",
    "EQUIPMENT_DOCS",
)
PLAYBOOK_PRIORITIES: tuple[str, ...] = (
    "P0_BLOCKING_HOLD",
    "P1_HIGH",
    "P2_PREVENTIVE",
)
_PRIORITY_ORDER: dict[str, int] = {p: idx for idx, p in enumerate(PLAYBOOK_PRIORITIES)}


def _locked_action_governance() -> dict[str, Any]:
    return {
        "STATUS": "ADVISORY_ONLY",
        "AUTHORITY": "NONE",
        "AUTO_CLEAR_ALLOWED": False,
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "PRODUCTION": "HOLD",
    }


def _make_action(
    *,
    seq: int,
    domain: str,
    priority: str,
    blocking_hold_id: str,
    root_cause_summary: str,
    required_evidence_artifact: str,
    regulatory_or_accounting_basis: str,
    deterministic_clearance_rule: str,
    source_refs: Sequence[str] = (),
    exposure_usd: str = "0.00",
) -> dict[str, Any]:
    if domain not in PLAYBOOK_DOMAINS:
        raise ValueError(f"Unsupported playbook domain: {domain}")
    if priority not in PLAYBOOK_PRIORITIES:
        raise ValueError(f"Unsupported playbook priority: {priority}")
    return {
        "action_id": f"AML-PLAY-{seq:03d}",
        "domain": domain,
        "priority": priority,
        "blocking_hold_id": blocking_hold_id,
        "root_cause_summary": root_cause_summary,
        "required_evidence_artifact": required_evidence_artifact,
        "regulatory_or_accounting_basis": regulatory_or_accounting_basis,
        "deterministic_clearance_rule": deterministic_clearance_rule,
        "source_refs": list(source_refs),
        "exposure_usd": str(exposure_usd),
        "eligible_holds_unlocked": 1 if priority in ("P0_BLOCKING_HOLD", "P1_HIGH") else 0,
        "governance_lock": _locked_action_governance(),
    }


def build_closed_loop_amelioration_playbook(
    *,
    tie_out: Mapping[str, Any] | None = None,
    dot_readiness: Mapping[str, Any] | None = None,
    equipment_registry: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a closed-loop, prioritized Amelioration Playbook across all 3 Iron Ledger domains.

    Every financial variance/missing link, DOT deficiency/missing record, and missing
    equipment manual or certification emits one concrete action. No action may
    auto-clear any HOLD (`AUTO_CLEAR_ALLOWED=False`).
    """
    actions: list[dict[str, Any]] = []
    seq = 1

    # 1) Financial Reconstruction Tie-Out variances & missing links
    if isinstance(tie_out, Mapping):
        for link in tie_out.get("missing_link_ledger") or []:
            if not isinstance(link, Mapping):
                continue
            gap_kind = str(link.get("gap_kind") or "MISSING_SOURCE_LINK")
            src_id = str(link.get("source_record_id") or link.get("ticket_id") or link.get("invoice_id") or "UNKNOWN")
            exp_usd = str(link.get("exposure_usd") or "0.00")
            if gap_kind in ("UNMATCHED_INVOICE", "DISPUTED_RATE", "OVERBILLED_TICKET", "MISSING_LABOR_BACKUP", "MISSING_EQUIPMENT_BACKUP"):
                priority = "P0_BLOCKING_HOLD"
                basis = "GAAP ASC 606 / REA Source-to-Ledger Completeness & Accuracy"
                artifact = f"Executed contract/ticket/invoice pairing package for {src_id}"
                rule = f"Re-run Proof-of-Cash tie-out; clear hold only when {src_id} links cleanly with $0.00 unmatched variance and human sign-off."
            elif gap_kind in ("UNBILLED_WORK_EXPOSURE", "UNAPPLIED_PAYMENT", "ORPHAN_PAYMENT"):
                priority = "P1_HIGH"
                basis = "GAAP ASC 606 / Cash-to-AR Segregation (CONFIRMED_RECOVERY=$0.00)"
                artifact = f"Signed field ticket, approved invoice, or bank remittance advice for {src_id}"
                rule = f"Re-run Proof-of-Cash tie-out; verify {src_id} links from Field Ticket -> Invoice -> Payment with human acceptance."
            else:
                priority = "P2_PREVENTIVE"
                basis = "Internal Control — Complete REA Audit Trail"
                artifact = f"Supplemental linkage record referencing {src_id}"
                rule = f"Verify {src_id} carries complete upstream/downstream provenance IDs on next audit run."

            actions.append(
                _make_action(
                    seq=seq,
                    domain="FINANCIAL_RECON",
                    priority=priority,
                    blocking_hold_id=f"HOLD:FIN:{gap_kind}:{src_id}",
                    root_cause_summary=str(link.get("reason") or f"{gap_kind} detected on {src_id}"),
                    required_evidence_artifact=artifact,
                    regulatory_or_accounting_basis=basis,
                    deterministic_clearance_rule=rule,
                    source_refs=[src_id],
                    exposure_usd=exp_usd,
                )
            )
            seq += 1

    # 2) DOT 49 CFR Audit Readiness deficiencies & missing evidence
    if isinstance(dot_readiness, Mapping):
        pillars = dot_readiness.get("pillars") or []
        for pillar in pillars:
            if not isinstance(pillar, Mapping):
                continue
            pillar_id = str(pillar.get("pillar_id") or "DOT_UNKNOWN")
            cfr = str(pillar.get("cfr_citation") or "49 CFR")
            for finding in pillar.get("findings") or []:
                if not isinstance(finding, Mapping):
                    continue
                status = str(finding.get("status") or "UNKNOWN").upper()
                if status == "VERIFIED":
                    continue
                rec_id = str(finding.get("record_id") or finding.get("subject_id") or pillar_id)
                if status in ("EXPIRED", "FAILED", "VIOLATION", "CRITICAL", "DEFECT_OPEN", "MISSING", "UNKNOWN", "UNAVAILABLE"):
                    priority = "P0_BLOCKING_HOLD"
                    rule = f"Upload SHA-256-verified compliant {cfr} record for {rec_id}; re-run DOT readiness and require human safety officer sign-off."
                elif status in ("EXPIRING_SOON", "APPROACHING_OVERTIME"):
                    priority = "P2_PREVENTIVE"
                    rule = f"Renew or rebalance {cfr} item {rec_id} prior to expiry/threshold; re-run DOT readiness before dispatch."
                else:
                    priority = "P1_HIGH"
                    rule = f"Supply primary {cfr} evidence artifact for {rec_id} and confirm VERIFIED status under human review."

                actions.append(
                    _make_action(
                        seq=seq,
                        domain="DOT_COMPLIANCE",
                        priority=priority,
                        blocking_hold_id=f"HOLD:DOT:{pillar_id}:{rec_id}",
                        root_cause_summary=str(finding.get("summary") or f"{pillar_id} status={status} for {rec_id} (unknown != pass)"),
                        required_evidence_artifact=str(finding.get("required_artifact") or f"Verified {cfr} compliance document for {rec_id}"),
                        regulatory_or_accounting_basis=f"FMCSA {cfr}",
                        deterministic_clearance_rule=rule,
                        source_refs=[str(r) for r in (finding.get("evidence_refs") or [rec_id])],
                    )
                )
                seq += 1

    # 3) Equipment Make/Model Registry missing manuals, unmounted vault pointers & certs
    if isinstance(equipment_registry, Mapping):
        for asset in equipment_registry.get("assets") or []:
            if not isinstance(asset, Mapping):
                continue
            unit_id = str(asset.get("unit_id") or "UNIT_UNKNOWN")
            make = str(asset.get("make") or "UNKNOWN")
            model = str(asset.get("model") or "UNKNOWN")
            for doc in asset.get("missing_required_docs") or []:
                if not isinstance(doc, Mapping):
                    continue
                doc_type = str(doc.get("doc_type") or "UNKNOWN_DOC")
                severity = str(doc.get("severity") or "P0_BLOCKING_HOLD")
                if severity not in PLAYBOOK_PRIORITIES:
                    severity = "P0_BLOCKING_HOLD"
                reg_basis = str(doc.get("regulatory_basis") or f"OEM Documentation & Safety Baseline ({make} {model})")
                actions.append(
                    _make_action(
                        seq=seq,
                        domain="EQUIPMENT_DOCS",
                        priority=severity,
                        blocking_hold_id=f"HOLD:EQ:{unit_id}:{doc_type}",
                        root_cause_summary=str(doc.get("reason") or f"Missing/unverified {doc_type} for {unit_id} ({make} {model})"),
                        required_evidence_artifact=f"SHA-256-verified {doc_type} PDF/record mounted in local Obsidian vault for {make} {model} ({unit_id})",
                        regulatory_or_accounting_basis=reg_basis,
                        deterministic_clearance_rule=(
                            f"Ingest {doc_type} via gated OptiPlex OEM manifest, compute SHA-256 digest, "
                            f"mount in local vault path, re-run build_equipment_registry(), and obtain human QA approval."
                        ),
                        source_refs=[unit_id, str(doc.get("vault_rel_path") or doc_type)],
                    )
                )
                seq += 1

    actions.sort(key=lambda a: (_PRIORITY_ORDER[a["priority"]], a["domain"], a["blocking_hold_id"]))
    # Re-index action_id deterministically after sorting
    for idx, act in enumerate(actions, start=1):
        act["action_id"] = f"AML-PLAY-{idx:03d}"

    by_domain: dict[str, int] = {d: 0 for d in PLAYBOOK_DOMAINS}
    by_priority: dict[str, int] = {p: 0 for p in PLAYBOOK_PRIORITIES}
    for act in actions:
        by_domain[act["domain"]] += 1
        by_priority[act["priority"]] += 1

    current_blocking_holds = by_priority["P0_BLOCKING_HOLD"] + by_priority["P1_HIGH"]
    eligible_count = sum(int(a["eligible_holds_unlocked"]) for a in actions)
    per_action_preview = [
        {
            "action_id": a["action_id"],
            "blocking_hold_id": a["blocking_hold_id"],
            "priority": a["priority"],
            "holds_eligible_for_human_reverification": int(a["eligible_holds_unlocked"]),
            "auto_clear_allowed": False,
        }
        for a in actions
    ]

    playbook_core: dict[str, Any] = {
        "schema": AMELIORATION_PLAYBOOK_SCHEMA,
        "action_count": len(actions),
        "actions": actions,
        "amelioration_readiness_delta": {
            "current_blocking_holds": current_blocking_holds,
            "preventive_items_count": by_priority["P2_PREVENTIVE"],
            "eligible_for_human_reverification_count": eligible_count,
            "remaining_holds_pending_human_acceptance": current_blocking_holds,
            "auto_cleared_count": 0,
            "by_domain": by_domain,
            "by_priority": by_priority,
            "per_action_clearance_preview": per_action_preview,
        },
        "governance": {
            "STATUS": "ADVISORY_ONLY",
            "PRODUCTION": "HOLD",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "LIVE_INFERENCE": "HOLD",
            "MNEMOSYNE_TIER2": "LOCKED",
            "PERMITTED_EFFECT": "NONE",
            "AUTO_CLEAR_ALLOWED": False,
            "CONFIRMED_RECOVERY_USD": "0.00",
        },
    }
    playbook_core["playbook_sha256"] = _canonical_sha256(playbook_core)
    return playbook_core
