"""International AI/agentic assurance control registry & OSS-CRS assimilation matrix (audit layer).

Maps actual VALEXII / DISPATER controls across the 4 layers (intake, audit, gate, surface)
to public framework identifiers:
- MITRE ATLAS (v2026.11)
- OWASP Top 10 for Agentic Applications (2026)
- CSA MAESTRO (7 Layers)
- NIST AI RMF 1.0 & SP 800-218A (Final)

Also records the honest OSS-CRS (commit 39592dcb66b30df429c6446729f16a9def1fffc2, MIT)
architectural assimilation classification.

NEVER claims compliance, certification, or government endorsement.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

ASSURANCE_REGISTRY_SCHEMA = "valexii.audit.assurance_control_matrix.v1"
OSS_CRS_PINNED_COMMIT = "39592dcb66b30df429c6446729f16a9def1fffc2"
OSS_CRS_LICENSE = "MIT"

# Honest reuse classification taxonomy (never treated as interchangeable)
REUSE_CATEGORIES: frozenset[str] = frozenset(
    {
        "DIRECT_UPSTREAM_REUSE",
        "INSPIRED_IMPLEMENTATION",
        "FUNCTIONAL_UPSTREAM_EXECUTION",
        "INTERFACE_ONLY",
        "HOLD",
    }
)

FRAMEWORKS_METADATA: dict[str, dict[str, str]] = {
    "MITRE_ATLAS": {
        "name": "MITRE ATLAS",
        "version": "v2026.11",
        "url": "https://github.com/mitre-atlas/atlas-data",
        "note": "Public threat technique reference; no certification claimed.",
    },
    "OWASP_AGENTIC_2026": {
        "name": "OWASP Top 10 for Agentic Applications",
        "version": "2026",
        "url": "https://genai.owasp.org/top-10-for-agentic-applications-2026/",
        "note": "Public agentic risk taxonomy; no compliance claimed.",
    },
    "CSA_MAESTRO": {
        "name": "CSA MAESTRO 7-Layer Agentic Threat Modeling",
        "version": "1.0",
        "url": "https://labs.cloudsecurityalliance.org/maestro/",
        "note": "Public 7-layer threat modeling framework; no endorsement claimed.",
    },
    "NIST_AI_RMF_SSDF": {
        "name": "NIST AI RMF 1.0 & SP 800-218A (Final)",
        "version": "1.0 / SP 800-218A Final",
        "url": "https://csrc.nist.gov/pubs/sp/800/218/a/final",
        "note": "Public risk/SSDF reference; no government endorsement or compliance claimed.",
    },
}

ASSURANCE_CONTROLS: tuple[dict[str, Any], ...] = (
    {
        "control_id": "VAL-CTRL-01",
        "title": "Prompt, memory, and context poisoning guards",
        "layer": "surface",
        "modules": ["aurex/surface_visual_server.py", "aurex/surface_otel.py", "aurex/gate_quota_continuity.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0051", "AML.T0051.001", "AML.T0020"],
            "OWASP_AGENTIC_2026": ["ASI01", "ASI06"],
            "CSA_MAESTRO": ["L2_DATA_OPS", "L3_AGENT_FRAMEWORKS"],
            "NIST_AI_RMF_SSDF": ["PW.3", "PO.5.3", "MANAGE-2.2"],
        },
        "tests": ["tests/test_surface_xaeli.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "No live LLM runtime red-teaming on Chromebook (LIVE_INFERENCE=HOLD).",
    },
    {
        "control_id": "VAL-CTRL-02",
        "title": "Unauthorized agent delegation and self-review prohibition",
        "layer": "gate",
        "modules": ["aurex/gate_quota_continuity.py", "aurex/auesklis.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0048"],
            "OWASP_AGENTIC_2026": ["ASI03", "ASI07", "ASI10"],
            "CSA_MAESTRO": ["L6_ORCHESTRATION"],
            "NIST_AI_RMF_SSDF": ["GOVERN-1.2", "MANAGE-2.4"],
        },
        "tests": ["tests/test_gate_executor_continuity.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "Multi-agent cryptographic mTLS/identity federation absent locally.",
    },
    {
        "control_id": "VAL-CTRL-03",
        "title": "Unauthorized tool invocation and SQL/OCR/path allowlisting",
        "layer": "audit",
        "modules": ["aurex/audit_oss_capabilities.py", "aurex/audit_duckdb_reconcile.py", "aurex/audit_rea_registry.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0054", "AML.T0043"],
            "OWASP_AGENTIC_2026": ["ASI02", "ASI05"],
            "CSA_MAESTRO": ["L7_ECOSYSTEM_INTEGRATION", "L4_DEPLOYMENT_INFRA"],
            "NIST_AI_RMF_SSDF": ["PW.1", "RV.1"],
        },
        "tests": ["tests/test_audit_oss_capabilities.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "No OS-level seccomp/cgroups container sandbox enforced inside Chromebook candidate.",
    },
    {
        "control_id": "VAL-CTRL-04",
        "title": "Altered checkpoint, manifest, and signed receipt rejection",
        "layer": "gate",
        "modules": ["aurex/audit_oss_capabilities.py", "aurex/audit_self_rea_scanner.py", "aurex/surface_otel.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0010"],
            "OWASP_AGENTIC_2026": ["ASI04", "ASI06"],
            "CSA_MAESTRO": ["L2_DATA_OPS", "L5_EVALUATION"],
            "NIST_AI_RMF_SSDF": ["PS.1.2", "PS.1.3", "MEASURE-2.7"],
        },
        "tests": ["tests/test_audit_self_rea_resumable.py", "tests/test_gate_assurance_wave1.py"],
        "status": "PARTIAL_LOCAL_SYNTHETIC_KEYS_ONLY",
        "coverage_gap": "External independently controlled production Ed25519 trust material absent (INDEPENDENT_ACCEPTANCE=HOLD).",
    },
    {
        "control_id": "VAL-CTRL-05",
        "title": "Authority escalation prevention and human approval gates",
        "layer": "gate",
        "modules": ["aurex/gate_quota_continuity.py", "aurex/auesklis.py", "aurex/audit_sarif.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0048"],
            "OWASP_AGENTIC_2026": ["ASI03", "ASI09", "ASI10"],
            "CSA_MAESTRO": ["L6_ORCHESTRATION", "L7_ECOSYSTEM_INTEGRATION"],
            "NIST_AI_RMF_SSDF": ["GOVERN-1.4", "MANAGE-1.3"],
        },
        "tests": ["tests/test_gate_executor_continuity.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "Hardware-backed operator MFA/signing token not integrated.",
    },
    {
        "control_id": "VAL-CTRL-06",
        "title": "Cascading execution failure containment and lease fencing",
        "layer": "gate",
        "modules": ["aurex/auesklis.py", "aurex/gate_quota_continuity.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0040"],
            "OWASP_AGENTIC_2026": ["ASI08"],
            "CSA_MAESTRO": ["L3_AGENT_FRAMEWORKS", "L6_ORCHESTRATION"],
            "NIST_AI_RMF_SSDF": ["MANAGE-3.2", "MEASURE-2.6"],
        },
        "tests": ["tests/test_gate_quota_continuity.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "Cross-host distributed consensus/leader election out of scope on single node.",
    },
    {
        "control_id": "VAL-CTRL-07",
        "title": "Resource exhaustion, memory floors, and budget ceilings (PAID_FALLBACK=OFF)",
        "layer": "gate",
        "modules": ["aurex/audit_self_rea_scanner.py", "aurex/gate_quota_continuity.py", "aurex/surface_otel.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0040"],
            "OWASP_AGENTIC_2026": ["ASI08"],
            "CSA_MAESTRO": ["L4_DEPLOYMENT_INFRA"],
            "NIST_AI_RMF_SSDF": ["MANAGE-2.3", "MAP-4.2"],
        },
        "tests": ["tests/test_workflow_budget.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "Host cgroup v2 CPU/RAM hard enforcement unavailable without container daemon (Docker excluded).",
    },
    {
        "control_id": "VAL-CTRL-08",
        "title": "Untrusted model, adapter, and optional vendor asset manifests",
        "layer": "surface",
        "modules": ["aurex/surface_visual_server.py", "aurex/audit_oss_capabilities.py"],
        "mappings": {
            "MITRE_ATLAS": ["AML.T0010"],
            "OWASP_AGENTIC_2026": ["ASI04"],
            "CSA_MAESTRO": ["L1_FOUNDATION_MODELS", "L4_DEPLOYMENT_INFRA"],
            "NIST_AI_RMF_SSDF": ["PS.1.2", "PS.1.3", "PW.4"],
        },
        "tests": ["tests/test_surface_offline_visual_upgrades.py", "tests/test_gate_assurance_wave1.py"],
        "status": "IMPLEMENTED_LOCAL_TESTED",
        "coverage_gap": "Portable GGUF weights unmounted/inaccessible in Chromebook run (MODEL_QUALIFICATION=RESOURCE_HOLD).",
    },
)

OSS_CRS_ASSIMILATION_MATRIX: tuple[dict[str, Any], ...] = (
    {
        "component": "Standardized executor interfaces",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:libCRS/libCRS/base.py",
        "existing_valexii": "aurex/gate_quota_continuity.py (ExecutorCapabilityContract) + aurex/audit_rea_registry.py",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Reuses typed ExecutorCapabilityContract and DataType exchange discipline; no Docker sidecar runtime deployed.",
    },
    {
        "component": "Task and capability registries",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:docs/registry.md",
        "existing_valexii": "aurex/audit_rea_registry.py + aurex/audit_oss_capabilities.py + aurex/audit_assurance_registry.py",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Deterministic registries with SHA-256 sealing and honest ACTIVE_LOCAL/HOLD states.",
    },
    {
        "component": "Resource-aware scheduling & cgroup caps",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:oss_crs/src/cgroup.py",
        "existing_valexii": "aurex/audit_self_rea_scanner.py (SelfREAResourceBudget) + RAM/disk governor",
        "classification": "INTERFACE_ONLY",
        "status": "HOLD_NO_DOCKER_CGROUPV2",
        "notes": "Python RAM/byte/time budgets enforced in-process; Docker/cgroup v2 host delegation intentionally excluded.",
    },
    {
        "component": "Shared inference budget accounting",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:oss_crs/src/llm.py",
        "existing_valexii": "aurex/gate_quota_continuity.py (SharedBudgetSummary over BudgetGuard)",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Tracks per-executor reservations/spend in Decimal cents with PAID_FALLBACK=OFF; no LiteLLM/PostgreSQL sidecar.",
    },
    {
        "component": "Duplicate-work prevention",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:docs/design/architecture.md",
        "existing_valexii": "aurex/gate_quota_continuity.py (TaskContinuationLedger idempotency + ArtifactDedupIndex)",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "SHA-256 content-keyed dedup prevents redundant work across tasks and replays.",
    },
    {
        "component": "Isolated execution & env policy boundaries",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:oss_crs/src/env_policy.py",
        "existing_valexii": "aurex/gate_quota_continuity.py (enforce_reserved_env_policy) + surface_visual_server.py CSP",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Implements ENV001/ENV002 reserved-key override detection so system locks cannot be shadowed by untrusted layers.",
    },
    {
        "component": "Interrupted-task recovery",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:docs/design/architecture.md",
        "existing_valexii": "aurex/auesklis.py + aurex/gate_quota_continuity.py (TaskContinuationLedger)",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Existing SQLite lease-fenced checkpoints and generation tracking reused without duplicating orchestrator.",
    },
    {
        "component": "Deterministic patch qualification",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:libCRS/libCRS/base.py (apply_patch_build)",
        "existing_valexii": "Git archive af90d67 + binary-capable patch replay proof + SHA-256 verification",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Temp-dir snapshot reconstruction verifies every changed file hash without touching .git index.",
    },
    {
        "component": "Evidence-producing SARIF verification harness",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}:libCRS/libCRS/sarif.py",
        "existing_valexii": "aurex/audit_sarif.py + docs/audit/sarif-schema-2.1.0.json",
        "classification": "INSPIRED_IMPLEMENTATION",
        "status": "INTEGRATED_LOCAL",
        "notes": "Exports/validates SARIF 2.1.0 against authentic pinned OASIS schema via jsonschema 4.26.0; no hypothesis promotion.",
    },
    {
        "component": "Full Cyber Reasoning System container execution",
        "oss_crs_ref": f"ossf/oss-crs@{OSS_CRS_PINNED_COMMIT}",
        "existing_valexii": "N/A (out of scope on Chromebook)",
        "classification": "HOLD",
        "status": "HOLD_NOT_DEPLOYED",
        "notes": "Explicitly excluded: no Docker, no offensive exploits, no complete CRS clone/build.",
    },
)


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_assurance_control_matrix() -> dict[str, Any]:
    """Build deterministic versioned assurance control matrix and OSS-CRS assimilation report."""
    core: dict[str, Any] = {
        "schema": ASSURANCE_REGISTRY_SCHEMA,
        "frameworks": FRAMEWORKS_METADATA,
        "compliance_claimed": False,
        "certification_claimed": False,
        "government_endorsement_claimed": False,
        "disclaimer": (
            "Control mapping only. Mapping controls to public frameworks does NOT constitute "
            "compliance, certification, accreditation, or government endorsement."
        ),
        "controls": list(ASSURANCE_CONTROLS),
        "control_count": len(ASSURANCE_CONTROLS),
        "oss_crs_upstream": {
            "repository": "https://github.com/ossf/oss-crs",
            "commit_sha": OSS_CRS_PINNED_COMMIT,
            "license": OSS_CRS_LICENSE,
            "darpa_archive_ref": "https://archive.aicyberchallenge.com/",
            "full_crs_deployed": False,
            "offensive_workloads_run": False,
            "assimilation_matrix": list(OSS_CRS_ASSIMILATION_MATRIX),
            "classification_counts": {
                cat: sum(1 for item in OSS_CRS_ASSIMILATION_MATRIX if item["classification"] == cat)
                for cat in sorted(REUSE_CATEGORIES)
            },
        },
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "PAID_FALLBACK": "OFF",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "LIVE_INFERENCE": "HOLD",
        },
    }
    return {**core, "matrix_sha256": _canonical_sha256(core)}
