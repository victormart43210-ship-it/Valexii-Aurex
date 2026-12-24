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


# ---------------------------------------------------------------------------
# Operation Enterprise Shield (V35):
# - Restic-style Encrypted Backup & Restore-Drill Gate (BSD-2-Clause)
# - TUF-style Signed Update & Rollback-Protection Gate (MIT OR Apache-2.0)
# ---------------------------------------------------------------------------

import re as _re
from collections.abc import Mapping as _Mapping
from datetime import datetime as _datetime, timedelta as _timedelta, timezone as _timezone

RESTIC_BACKUP_SCHEMA = "valexii.audit.restic_backup_manifest.v1"
TUF_UPDATE_SCHEMA = "valexii.audit.tuf_update_metadata.v1"
RESILIENCE_ADAPTERS_SCHEMA = "valexii.audit.resilience_adapter_hooks.v1"

_ASSURANCE_SHA256_RE = _re.compile(r"^[0-9a-fA-F]{64}$")
_TUF_ROLE_CHAIN: tuple[str, ...] = ("root", "targets", "snapshot", "timestamp")


def build_resilience_adapter_hooks() -> dict[str, Any]:
    """Return OptiPlex-only adapter hooks for Restic (BSD-2-Clause) and TUF (MIT OR Apache-2.0)."""
    return {
        "schema": RESILIENCE_ADAPTERS_SCHEMA,
        "status": "ABSENT_HOOK_ONLY",
        "agpl_rejected": True,
        "hooks": [
            {
                "id": "restic",
                "label": "Restic Encrypted Backup CLI",
                "license": "BSD-2-Clause",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
            {
                "id": "tuf",
                "package": "tuf",
                "label": "python-tuf (The Update Framework)",
                "license": "MIT OR Apache-2.0",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
        ],
    }


def _resilience_governance_locks() -> dict[str, str]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "PERMITTED_EFFECT": "NONE",
        "STATUS": "ADVISORY_ONLY",
        "CONFIRMED_RECOVERY_USD": "0.00",
        "INDEPENDENT_ACCEPTANCE": "HOLD",
    }


def _parse_iso_utc(raw: Any) -> _datetime | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = _datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(_timezone.utc)


def compute_tuf_role_signature_sha256(key_id: str, payload_sha256: str) -> str:
    """Deterministic stdlib signature digest used for offline TUF metadata verification."""
    return hashlib.sha256(f"{key_id}:{payload_sha256.lower()}".encode("utf-8")).hexdigest()


def verify_restic_backup_manifest(
    manifest: _Mapping[str, Any],
    *,
    as_of_timestamp: str = "2026-10-15T12:00:00Z",
    max_restore_age_days: int = 30,
) -> dict[str, Any]:
    """Verify Restic-style backup snapshot manifest fail-closed.

    Requires ``repository_id``, valid 64-hex ``snapshot_sha256``, ``encrypted=True``,
    and a recent passing ``restore_drill_timestamp`` (``restore_drill_status == "PASS"``)
    before reporting ``BACKUP_VERIFIED_CANDIDATE``; otherwise ``BACKUP_UNVERIFIED_HOLD``.
    """
    reasons: list[str] = []
    as_of_dt = _parse_iso_utc(as_of_timestamp)
    if as_of_dt is None:
        reasons.append("INVALID_AS_OF_TIMESTAMP")

    repo_id = str(manifest.get("repository_id") or "").strip()
    if not repo_id:
        reasons.append("MISSING_REPOSITORY_ID")

    snap_sha = str(manifest.get("snapshot_sha256") or "").strip().lower()
    if not _ASSURANCE_SHA256_RE.fullmatch(snap_sha):
        reasons.append("INVALID_SNAPSHOT_SHA256")

    encrypted = manifest.get("encrypted") is True
    if not encrypted:
        reasons.append("BACKUP_NOT_ENCRYPTED")

    drill_status = str(manifest.get("restore_drill_status") or "").strip().upper()
    if drill_status != "PASS":
        reasons.append(f"RESTORE_DRILL_NOT_PASSING:{drill_status or 'MISSING'}")

    drill_ts_raw = manifest.get("restore_drill_timestamp")
    drill_dt = _parse_iso_utc(drill_ts_raw)
    restore_age_hours: int | None = None
    if drill_dt is None:
        reasons.append("MISSING_OR_INVALID_RESTORE_DRILL_TIMESTAMP")
    elif as_of_dt is not None:
        if drill_dt > as_of_dt:
            reasons.append("RESTORE_DRILL_TIMESTAMP_IN_FUTURE")
        elif (as_of_dt - drill_dt) > _timedelta(days=max_restore_age_days):
            reasons.append(f"RESTORE_DRILL_EXPIRED_OLDER_THAN_{max_restore_age_days}D")
        else:
            restore_age_hours = int((as_of_dt - drill_dt).total_seconds() // 3600)

    verified = len(reasons) == 0
    status = "BACKUP_VERIFIED_CANDIDATE" if verified else "BACKUP_UNVERIFIED_HOLD"
    core: dict[str, Any] = {
        "schema": RESTIC_BACKUP_SCHEMA,
        "repository_id": repo_id,
        "snapshot_sha256": snap_sha,
        "encrypted": encrypted,
        "restore_drill_status": drill_status or "MISSING",
        "restore_drill_timestamp": str(drill_ts_raw or ""),
        "restore_age_hours": restore_age_hours,
        "max_restore_age_days": int(max_restore_age_days),
        "as_of_timestamp": str(as_of_timestamp),
        "verified": verified,
        "status": status,
        "reasons": reasons,
        "unknown_equals_pass": False,
        "adapter_hooks": build_resilience_adapter_hooks(),
        "governance_locks": _resilience_governance_locks(),
    }
    core["manifest_sha256"] = _canonical_sha256(core)
    return core


def verify_tuf_update_metadata(
    metadata: _Mapping[str, Any],
    *,
    current_version: int = 1,
    as_of_timestamp: str = "2026-10-15T12:00:00Z",
    trusted_key_sha256: str | None = None,
) -> dict[str, Any]:
    """Verify TUF-style ``root -> targets -> snapshot -> timestamp`` metadata fail-closed.

    Rejects version rollback (``new_version <= current_version``), expired timestamps,
    cross-role hash/version breaks, and SHA-256 or signature mismatches.
    """
    if isinstance(current_version, bool) or not isinstance(current_version, int) or current_version < 0:
        raise ValueError("current_version must be a non-negative integer")

    reasons: list[str] = []
    as_of_dt = _parse_iso_utc(as_of_timestamp)
    if as_of_dt is None:
        reasons.append("INVALID_AS_OF_TIMESTAMP")

    role_checks: list[dict[str, Any]] = []
    parsed_roles: dict[str, _Mapping[str, Any]] = {}
    role_versions: dict[str, int] = {}
    role_payload_shas: dict[str, str] = {}

    for role_name in _TUF_ROLE_CHAIN:
        role_obj = metadata.get(role_name)
        if not isinstance(role_obj, _Mapping):
            reasons.append(f"MISSING_ROLE_METADATA:{role_name}")
            role_checks.append({"role": role_name, "verified": False, "reasons": ["MISSING_ROLE_METADATA"]})
            continue

        parsed_roles[role_name] = role_obj
        r_reasons: list[str] = []

        raw_ver = role_obj.get("version")
        if isinstance(raw_ver, bool) or not isinstance(raw_ver, int) or raw_ver < 1:
            r_reasons.append(f"INVALID_VERSION:{role_name}")
        else:
            role_versions[role_name] = raw_ver
            if raw_ver <= current_version:
                r_reasons.append(f"ROLLBACK_REJECTED:{role_name}:{raw_ver}<={current_version}")

        exp_dt = _parse_iso_utc(role_obj.get("expires_at"))
        if exp_dt is None:
            r_reasons.append(f"INVALID_EXPIRES_AT:{role_name}")
        elif as_of_dt is not None and exp_dt <= as_of_dt:
            r_reasons.append(f"EXPIRED_TIMESTAMP:{role_name}")

        payload_obj = role_obj.get("payload")
        declared_sha = str(role_obj.get("payload_sha256") or "").strip().lower()
        if not _ASSURANCE_SHA256_RE.fullmatch(declared_sha):
            r_reasons.append(f"INVALID_PAYLOAD_SHA256:{role_name}")
        elif payload_obj is not None:
            actual_sha = _canonical_sha256(payload_obj)
            if actual_sha != declared_sha:
                r_reasons.append(f"SHA256_MISMATCH:{role_name}")
            else:
                role_payload_shas[role_name] = declared_sha
        else:
            r_reasons.append(f"MISSING_PAYLOAD:{role_name}")

        key_id = str(role_obj.get("key_id") or "").strip()
        sig_sha = str(role_obj.get("signature_sha256") or "").strip().lower()
        if not key_id:
            r_reasons.append(f"MISSING_KEY_ID:{role_name}")
        if not _ASSURANCE_SHA256_RE.fullmatch(sig_sha):
            r_reasons.append(f"INVALID_SIGNATURE:{role_name}")
        elif key_id and _ASSURANCE_SHA256_RE.fullmatch(declared_sha):
            expected_sig = compute_tuf_role_signature_sha256(key_id, declared_sha)
            if sig_sha != expected_sig:
                r_reasons.append(f"SIGNATURE_MISMATCH:{role_name}")

        if role_name == "root" and trusted_key_sha256 is not None:
            expected_fp = trusted_key_sha256.strip().lower()
            actual_fp = hashlib.sha256(key_id.encode("utf-8")).hexdigest() if key_id else ""
            if actual_fp != expected_fp:
                r_reasons.append("UNTRUSTED_ROOT_KEY_FINGERPRINT")

        reasons.extend(r_reasons)
        role_checks.append(
            {
                "role": role_name,
                "version": role_versions.get(role_name),
                "expires_at": str(role_obj.get("expires_at") or ""),
                "payload_sha256": declared_sha,
                "verified": len(r_reasons) == 0,
                "reasons": r_reasons,
            }
        )

    # Cross-role delegation binding (root -> targets -> snapshot -> timestamp)
    targets_payload = parsed_roles.get("targets", {}).get("payload")
    snapshot_payload = parsed_roles.get("snapshot", {}).get("payload")
    timestamp_payload = parsed_roles.get("timestamp", {}).get("payload")

    if isinstance(targets_payload, _Mapping) and "root" in role_versions:
        if targets_payload.get("root_version") != role_versions["root"]:
            reasons.append("CHAIN_BINDING_MISMATCH:targets.root_version")
    if isinstance(snapshot_payload, _Mapping):
        if "targets" in role_versions and snapshot_payload.get("targets_version") != role_versions["targets"]:
            reasons.append("CHAIN_BINDING_MISMATCH:snapshot.targets_version")
        if "targets" in role_payload_shas and str(snapshot_payload.get("targets_sha256") or "").lower() != role_payload_shas["targets"]:
            reasons.append("CHAIN_BINDING_MISMATCH:snapshot.targets_sha256")
    if isinstance(timestamp_payload, _Mapping):
        if "snapshot" in role_versions and timestamp_payload.get("snapshot_version") != role_versions["snapshot"]:
            reasons.append("CHAIN_BINDING_MISMATCH:timestamp.snapshot_version")
        if "snapshot" in role_payload_shas and str(timestamp_payload.get("snapshot_sha256") or "").lower() != role_payload_shas["snapshot"]:
            reasons.append("CHAIN_BINDING_MISMATCH:timestamp.snapshot_sha256")

    verified = len(reasons) == 0
    status = "UPDATE_VERIFIED_CANDIDATE" if verified else "UPDATE_REJECTED_HOLD"
    core: dict[str, Any] = {
        "schema": TUF_UPDATE_SCHEMA,
        "chain": list(_TUF_ROLE_CHAIN),
        "current_version": current_version,
        "as_of_timestamp": str(as_of_timestamp),
        "verified": verified,
        "status": status,
        "reasons": reasons,
        "role_checks": role_checks,
        "unknown_equals_pass": False,
        "signature_mode": "LOCAL_DETERMINISTIC_SHA256_DIGEST_ONLY",
        "adapter_hooks": build_resilience_adapter_hooks(),
        "governance_locks": _resilience_governance_locks(),
    }
    core["verification_sha256"] = _canonical_sha256(core)
    return core
