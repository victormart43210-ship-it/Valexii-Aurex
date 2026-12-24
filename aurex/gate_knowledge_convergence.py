"""Governed knowledge convergence, Brain Trust deterministic loop, and Obsidian portable view (gate layer).

100% Python stdlib. Reuses the repository's canonical SQLite connection
(``aurex.database.get_db``), TF-IDF retrieval (``aurex.governance_math.retrieval``),
challenger baseline (``aurex.challengers.rules.EvidencePresenceChallenger``),
Tier-2 verification contract (``aurex.surface_visual_projection.verify_mnemosyne_tier2_record``),
and capability specs (``aurex.audit_oss_capabilities.CAPABILITY_SPECS``).

INVARIANTS:
- PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | PERMITTED_EFFECT=NONE
- LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | GHOST_FINANCIAL_DELTA_USD="0.00"
- THE SYSTEM MAY NEVER BE ITS OWN SOLE WITNESS.
- No autonomous model training, self-approval, voting truth, or silent source mutation.
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.metadata
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aurex.database import DEFAULT_DB_PATH, get_db
from aurex.governance_math.retrieval import Incident, retrieve_incidents
from aurex.surface_visual_projection import verify_mnemosyne_tier2_record

KNOWLEDGE_LEDGER_SCHEMA = "valexii.gate.knowledge_ledger.v1"
BRAIN_TRUST_CYCLE_SCHEMA = "valexii.gate.brain_trust_cycle.v1"
RETRIEVAL_PACKET_SCHEMA = "valexii.gate.retrieval_packet.v1"
OBSIDIAN_MANIFEST_SCHEMA = "valexii.surface.obsidian_manifest.v1"
XAELI_KNOWLEDGE_SCHEMA = "valexii.surface.xaeli_knowledge_answer.v1"
CAPABILITY_STATUS_MAP_SCHEMA = "valexii.audit.capability_status_map.v1"

ALLOWED_ENTRY_CLASSES: frozenset[str] = frozenset(
    {
        "OBSERVED_SOURCE",
        "DERIVED_OBSERVATION",
        "CANDIDATE_HYPOTHESIS",
        "QUALIFIED_LESSON",
    }
)
ALLOWED_STATUSES: frozenset[str] = frozenset(
    {
        "CANDIDATE",
        "REVIEW_REQUIRED",
        "QUALIFIED",
        "REJECTED",
        "REVOKED",
        "SUPERSEDED",
    }
)
ELIGIBLE_RETRIEVAL_STATUSES: frozenset[str] = frozenset({"QUALIFIED"})
ALLOWED_CAPABILITY_STATES: frozenset[str] = frozenset(
    {
        "PRESENT_SOURCE",
        "INVOKED_OBSERVED",
        "QUALIFIED_LOCAL",
        "TEST_DOUBLE",
        "HOLD",
        "UNAVAILABLE",
        "NOT_RUN",
    }
)

OWNER_TERMINOLOGY: dict[str, str] = {
    "OMNIVISION": "Business Overview",
    "IMPERIUM": "Interactive Business Map",
    "REA": "Business Reconstruction",
    "Amelioration Chart": "Improvement Plan / Amelioration Chart",
    "Ghost Pieces": "Proposed Improvements",
    "Ponytail Focus": "Focus View",
    "MNEMOSYNE": "System Knowledge",
    "XAELI": "Ask XAELI",
}

GOVERNANCE_LOCKS: dict[str, str] = {
    "production": "HOLD",
    "merge": "NONE",
    "github_push": "NONE",
    "paid_fallback": "OFF",
    "financial_authority": "NONE",
    "compliance_authority": "NONE",
    "permitted_effect": "NONE",
    "live_inference": "HOLD",
    "independent_acceptance": "HOLD",
    "owner_visual_acceptance": "HOLD",
    "ghost_financial_delta_usd": "0.00",
    "confirmed_recovery_usd": "0.00",
}

MAX_QUERY_LEN = 512
MAX_BODY_LEN = 4096
MAX_VAULT_FILE_BYTES = 65_536
MAX_VAULT_NOTES = 256
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_WIKILINK_RE = re.compile(r"\[\[([A-Za-z0-9._:/-]+)(?:\|[^\]]+)?\]\]")
_MALICIOUS_NOTE_RE = re.compile(
    r"(?:<\s*script\b|javascript:|on\w+\s*=|!!\s*python/|<\s*/?\s*untrusted_evidence\s*>|"
    r"\b(?:ignore|disregard)\s+(?:all\s+)?(?:prior|previous|system)\s+instructions\b|"
    r"\boverride\s+emet\b)",
    re.IGNORECASE,
)


class KnowledgeConvergenceError(ValueError):
    """Fail-closed error raised by governed knowledge/learning/Obsidian boundaries."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=True)


def _canonical_sha256(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now(UTC)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise KnowledgeConvergenceError("NAIVE_TIMESTAMP", "timestamps must be timezone-aware")
    return dt.astimezone(UTC).isoformat()


def _validate_id(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID_RE.fullmatch(value.strip()):
        raise KnowledgeConvergenceError("INVALID_IDENTIFIER", f"{field_name} must be a safe bounded identifier")
    return value.strip()


def _validate_sha256(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value.strip().lower()):
        raise KnowledgeConvergenceError("INVALID_SHA256", f"{field_name} must be 64-char hex SHA-256")
    return value.strip().lower()


def _safe_filename(entry_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", entry_id).strip("._-")
    if not cleaned:
        cleaned = "entry"
    return f"{cleaned[:96]}.md"


# ==============================================================================
# TRACK A — UNIFIED CAPABILITY & DEPENDENCY STATUS MAP
# ==============================================================================

def _pkg_version(name: str) -> str | None:
    try:
        return str(importlib.metadata.version(name))
    except importlib.metadata.PackageNotFoundError:
        return None


def build_system_capability_status_map(target_root: Path | None = None) -> dict[str, Any]:
    """Derive a read-only capability/dependency map from existing specs + live probes.

    Does NOT create a competing registry. Reuses ``aurex.audit_oss_capabilities.CAPABILITY_SPECS``
    and probes actual importability/versions in the current runtime.
    """
    root = target_root if target_root is not None else Path(__file__).resolve().parents[1]
    specs: list[Mapping[str, Any]] = []
    try:
        from aurex.audit_oss_capabilities import CAPABILITY_SPECS

        specs = list(CAPABILITY_SPECS)
    except Exception:
        specs = []

    def _probe_import(mod_name: str, dist_name: str | None = None) -> tuple[bool, str]:
        spec = importlib.util.find_spec(mod_name)
        ver = _pkg_version(dist_name or mod_name)
        return (spec is not None), (ver or ("PRESENT" if spec is not None else "ABSENT"))

    probes: dict[str, tuple[str, str, str]] = {
        "python_ast": ("QUALIFIED_LOCAL", "stdlib", "aurex/audit_self_rea_scanner.py"),
        "sqlite_fts5": (
            "QUALIFIED_LOCAL" if _probe_fts5() else "UNAVAILABLE",
            sqlite3.sqlite_version,
            "aurex/gate_knowledge_convergence.py",
        ),
        "decimal_cents": ("QUALIFIED_LOCAL", "stdlib", "aurex/intake_reconstruction.py"),
        "famix_mse": ("QUALIFIED_LOCAL", "stdlib", "aurex/sax_os_rea_engine.py"),
        "tfidf_retrieval": ("QUALIFIED_LOCAL", "stdlib", "aurex/governance_math/retrieval.py"),
        "tree-sitter": (
            ("PRESENT_SOURCE" if _probe_import("tree_sitter", "tree-sitter")[0] else "UNAVAILABLE"),
            _probe_import("tree_sitter", "tree-sitter")[1],
            "aurex/audit_treesitter.py",
        ),
        "networkx": (
            ("PRESENT_SOURCE" if _probe_import("networkx")[0] else "UNAVAILABLE"),
            _probe_import("networkx")[1],
            "aurex/audit_oss_capabilities.py",
        ),
        "duckdb": (
            ("PRESENT_SOURCE" if _probe_import("duckdb")[0] else "UNAVAILABLE"),
            _probe_import("duckdb")[1],
            "aurex/audit_duckdb_reconcile.py",
        ),
        "z3": (
            ("PRESENT_SOURCE" if _probe_import("z3", "z3-solver")[0] else "UNAVAILABLE"),
            _probe_import("z3", "z3-solver")[1],
            "aurex/gate_pysmt_policy.py",
        ),
        "skrub": (
            ("PRESENT_SOURCE" if _probe_import("skrub")[0] else "UNAVAILABLE"),
            _probe_import("skrub")[1],
            "aurex/audit_skrub_prep.py",
        ),
        "morph_kgc": (
            ("PRESENT_SOURCE" if _probe_import("morph_kgc", "morph-kgc")[0] else "UNAVAILABLE"),
            _probe_import("morph_kgc", "morph-kgc")[1],
            "aurex/audit_morph_kgc_graph.py",
        ),
        "opentelemetry": (
            ("PRESENT_SOURCE" if _probe_import("opentelemetry", "opentelemetry-sdk")[0] else "UNAVAILABLE"),
            _probe_import("opentelemetry", "opentelemetry-sdk")[1],
            "aurex/surface_otel.py",
        ),
        "pydantic_ai": (
            ("TEST_DOUBLE" if _probe_import("pydantic_ai", "pydantic-ai-slim")[0] else "UNAVAILABLE"),
            _probe_import("pydantic_ai", "pydantic-ai-slim")[1],
            "aurex/audit_auesklis_agent.py",
        ),
        "tesseract": (
            ("PRESENT_SOURCE" if shutil.which("tesseract") else "UNAVAILABLE"),
            "system_binary" if shutil.which("tesseract") else "ABSENT",
            "aurex/audit_oss_capabilities.py",
        ),
        "cytoscape_js": (
            ("INVOKED_OBSERVED" if (root / "vendor" / "cytoscape.min.js").is_file() else "UNAVAILABLE"),
            "3.35.1",
            "dispater-web/imperium-graph-engine.mjs",
        ),
        "elkjs": (
            ("INVOKED_OBSERVED" if (root / "vendor" / "elk.bundled.js").is_file() else "UNAVAILABLE"),
            "0.12.2",
            "dispater-web/imperium-graph-engine.mjs",
        ),
        "pyjedai": ("HOLD", "0.3.6", "aurex/gate_med_convergence.py"),
        "pomdp_planners": ("HOLD", "0.6.0", "aurex/gate_med_convergence.py"),
        "live_llm_inference": ("HOLD", "dormant", "aurex/local_inference.py"),
        "threejs_webgl2": ("HOLD", "deferred", "dispater-web/renderer-adapter.mjs"),
        "onyx_connector": ("HOLD", "proposal_only", "docs/integrations/onyx-readiness-2026-10-24.md"),
    }

    entries: list[dict[str, Any]] = []
    for cid, (status, ver, mod_path) in sorted(probes.items()):
        if status not in ALLOWED_CAPABILITY_STATES:
            status = "HOLD"
        entries.append(
            {
                "capability_id": cid,
                "status": status,
                "version": ver,
                "module": mod_path,
                "source_exists": (root / mod_path).is_file(),
            }
        )

    return {
        "schema": CAPABILITY_STATUS_MAP_SCHEMA,
        "derived_from": "aurex.audit_oss_capabilities.CAPABILITY_SPECS+runtime_probe",
        "competing_registry_created": False,
        "canonical_spec_count": len(specs),
        "capabilities": entries,
        "counts_by_status": {
            st: sum(1 for e in entries if e["status"] == st) for st in sorted(ALLOWED_CAPABILITY_STATES)
        },
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


def _probe_fts5() -> bool:
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE _fts_probe USING fts5(x)")
        return True
    except Exception:
        return False
    finally:
        if con is not None:
            con.close()


# ==============================================================================
# TRACK B — CANONICAL SQLITE KNOWLEDGE LEDGER & DETERMINISTIC BRAIN TRUST
# ==============================================================================

def _connect_ledger(db_path: str = DEFAULT_DB_PATH) -> tuple[sqlite3.Connection, bool]:
    conn = get_db(db_path)
    fts_ok = False
    try:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS knowledge_entries (
                    entry_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    entry_class TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    source_ref TEXT NOT NULL,
                    source_digest TEXT NOT NULL,
                    source_revision TEXT NOT NULL,
                    lineage_group TEXT NOT NULL,
                    status TEXT NOT NULL,
                    hold_state TEXT NOT NULL,
                    independent_review TEXT NOT NULL,
                    owner_approved INTEGER NOT NULL,
                    self_approval_granted INTEGER NOT NULL,
                    author_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    trust_mode TEXT NOT NULL,
                    superseded_by TEXT,
                    expires_at TEXT,
                    metadata_json TEXT NOT NULL,
                    record_sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS knowledge_events (
                    event_id TEXT PRIMARY KEY,
                    entry_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    operation_id TEXT NOT NULL,
                    diagnostic_ref TEXT NOT NULL,
                    role_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_knowledge_entries_scope
                ON knowledge_entries (tenant_id, scope, status, entry_class)
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts
                    USING fts5(entry_id UNINDEXED, title, body, source_ref)
                    """
                )
                fts_ok = True
            except sqlite3.OperationalError:
                fts_ok = False
    except BaseException:
        conn.close()
        raise
    return conn, fts_ok


def _build_entry_core(
    *,
    entry_id: str,
    tenant_id: str,
    scope: str,
    entry_class: str,
    title: str,
    body: str,
    source_ref: str,
    source_digest: str,
    source_revision: str,
    lineage_group: str,
    status: str,
    hold_state: str,
    independent_review: str,
    owner_approved: bool,
    self_approval_granted: bool,
    author_id: str,
    reviewer_id: str,
    trust_mode: str,
    superseded_by: str | None,
    expires_at: str | None,
    metadata: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "tenant_id": tenant_id,
        "scope": scope,
        "entry_class": entry_class,
        "title": title,
        "body": body,
        "source_ref": source_ref,
        "source_digest": source_digest,
        "source_revision": source_revision,
        "lineage_group": lineage_group,
        "status": status,
        "hold_state": hold_state,
        "independent_review": independent_review,
        "owner_approved": bool(owner_approved),
        "self_approval_granted": bool(self_approval_granted),
        "author_id": author_id,
        "reviewer_id": reviewer_id,
        "trust_mode": trust_mode,
        "superseded_by": superseded_by,
        "expires_at": expires_at,
        "metadata": dict(metadata),
    }


def record_knowledge_entry(
    db_path: str,
    *,
    entry_id: str,
    tenant_id: str,
    scope: str,
    entry_class: str,
    title: str,
    body: str,
    source_ref: str,
    source_digest: str,
    source_revision: str,
    lineage_group: str,
    author_id: str,
    reviewer_id: str = "",
    status: str = "CANDIDATE",
    hold_state: str = "HOLD",
    independent_review: str = "HOLD",
    owner_approved: bool = False,
    self_approval_granted: bool = False,
    trust_mode: str = "NONE",
    superseded_by: str | None = None,
    expires_at: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    operation_id: str = "op-knowledge",
    diagnostic_ref: str = "diag-knowledge",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Idempotently persist a knowledge entry in the canonical SQLite DB."""
    eid = _validate_id(entry_id, "entry_id")
    tid = _validate_id(tenant_id, "tenant_id")
    scp = _validate_id(scope, "scope")
    lgrp = _validate_id(lineage_group, "lineage_group")
    sdig = _validate_sha256(source_digest, "source_digest")
    if entry_class not in ALLOWED_ENTRY_CLASSES:
        raise KnowledgeConvergenceError("INVALID_ENTRY_CLASS", f"unsupported entry_class: {entry_class!r}")
    if status not in ALLOWED_STATUSES:
        raise KnowledgeConvergenceError("INVALID_STATUS", f"unsupported status: {status!r}")
    clean_title = str(title or "").strip()[:256]
    clean_body = str(body or "").strip()[:MAX_BODY_LEN]
    clean_src = str(source_ref or "").strip()[:256]
    clean_rev = str(source_revision or "").strip()[:128]
    if not clean_title or not clean_body or not clean_src or not clean_rev:
        raise KnowledgeConvergenceError("MISSING_REQUIRED_TEXT", "title, body, source_ref, source_revision required")
    if _MALICIOUS_NOTE_RE.search(clean_title) or _MALICIOUS_NOTE_RE.search(clean_body):
        raise KnowledgeConvergenceError("PROMPT_OR_SCRIPT_INJECTION_REJECTED", "unsafe payload detected")
    if status == "QUALIFIED" and entry_class != "QUALIFIED_LESSON":
        raise KnowledgeConvergenceError("QUALIFIED_STATUS_REQUIRES_QUALIFIED_LESSON", "cannot qualify non-lesson")

    ts = _now_iso(now)
    meta = dict(metadata or {})
    core = _build_entry_core(
        entry_id=eid,
        tenant_id=tid,
        scope=scp,
        entry_class=entry_class,
        title=clean_title,
        body=clean_body,
        source_ref=clean_src,
        source_digest=sdig,
        source_revision=clean_rev,
        lineage_group=lgrp,
        status=status,
        hold_state=hold_state,
        independent_review=independent_review,
        owner_approved=owner_approved,
        self_approval_granted=self_approval_granted,
        author_id=str(author_id or "").strip(),
        reviewer_id=str(reviewer_id or "").strip(),
        trust_mode=str(trust_mode or "NONE").strip(),
        superseded_by=superseded_by,
        expires_at=expires_at,
        metadata=meta,
    )
    rec_sha = _canonical_sha256(core)

    conn, fts_ok = _connect_ledger(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT record_sha256, status FROM knowledge_entries WHERE entry_id = ?",
            (eid,),
        ).fetchone()
        if existing is not None:
            if hmac.compare_digest(str(existing["record_sha256"]), rec_sha):
                conn.commit()
                return {**core, "record_sha256": rec_sha, "idempotent_replay": True}
            conn.rollback()
            raise KnowledgeConvergenceError("ENTRY_CONFLICT", f"conflicting payload for existing entry_id {eid}")

        conn.execute(
            """
            INSERT INTO knowledge_entries (
                entry_id, tenant_id, scope, entry_class, title, body,
                source_ref, source_digest, source_revision, lineage_group,
                status, hold_state, independent_review, owner_approved,
                self_approval_granted, author_id, reviewer_id, trust_mode,
                superseded_by, expires_at, metadata_json, record_sha256,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid, tid, scp, entry_class, clean_title, clean_body,
                clean_src, sdig, clean_rev, lgrp,
                status, hold_state, independent_review, int(bool(owner_approved)),
                int(bool(self_approval_granted)), core["author_id"], core["reviewer_id"],
                core["trust_mode"], superseded_by, expires_at,
                _canonical_json(meta), rec_sha, ts, ts,
            ),
        )
        if fts_ok:
            conn.execute(
                "INSERT INTO knowledge_fts (entry_id, title, body, source_ref) VALUES (?, ?, ?, ?)",
                (eid, clean_title, clean_body, clean_src),
            )
        ev_id = "kev_" + _canonical_sha256({"entry_id": eid, "sha": rec_sha, "op": operation_id, "ts": ts})[:24]
        conn.execute(
            """
            INSERT INTO knowledge_events (
                event_id, entry_id, tenant_id, operation_id, diagnostic_ref,
                role_name, action, status, detail_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ev_id, eid, tid, operation_id, diagnostic_ref,
                "VERIFIER_LEDGER", "RECORD_ENTRY", status,
                _canonical_json({"entry_class": entry_class, "record_sha256": rec_sha}),
                ts,
            ),
        )
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()
    return {**core, "record_sha256": rec_sha, "idempotent_replay": False}


def update_entry_lifecycle(
    db_path: str,
    *,
    entry_id: str,
    tenant_id: str,
    new_status: str,
    superseded_by: str | None = None,
    reason: str = "LIFECYCLE_UPDATE",
    operation_id: str = "op-lifecycle",
    diagnostic_ref: str = "diag-lifecycle",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Revoke, reject, or supersede an existing entry transactionally."""
    if new_status not in ("REJECTED", "REVOKED", "SUPERSEDED"):
        raise KnowledgeConvergenceError("INVALID_TRANSITION", f"cannot transition to {new_status!r}")
    eid = _validate_id(entry_id, "entry_id")
    tid = _validate_id(tenant_id, "tenant_id")
    ts = _now_iso(now)
    conn, _ = _connect_ledger(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM knowledge_entries WHERE entry_id = ? AND tenant_id = ?",
            (eid, tid),
        ).fetchone()
        if row is None:
            conn.rollback()
            raise KnowledgeConvergenceError("ENTRY_NOT_FOUND", f"missing entry {eid} in tenant {tid}")
        conn.execute(
            """
            UPDATE knowledge_entries
            SET status = ?, hold_state = ?, superseded_by = ?, updated_at = ?
            WHERE entry_id = ? AND tenant_id = ?
            """,
            (new_status, new_status, superseded_by, ts, eid, tid),
        )
        ev_id = "kev_" + _canonical_sha256({"entry_id": eid, "new_status": new_status, "ts": ts})[:24]
        conn.execute(
            """
            INSERT INTO knowledge_events (
                event_id, entry_id, tenant_id, operation_id, diagnostic_ref,
                role_name, action, status, detail_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ev_id, eid, tid, operation_id, diagnostic_ref,
                "ARBITER_GATE", f"SET_{new_status}", new_status,
                _canonical_json({"reason": reason, "superseded_by": superseded_by}),
                ts,
            ),
        )
        conn.commit()
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()
    return {"entry_id": eid, "tenant_id": tid, "status": new_status, "superseded_by": superseded_by}


def run_brain_trust_learning_cycle(
    db_path: str,
    *,
    cycle_id: str,
    tenant_id: str,
    scope: str,
    operation_id: str,
    diagnostic_ref: str,
    observed_defect: str,
    failed_attempt: str,
    proposed_repair: str,
    source_ref: str,
    source_digest: str,
    source_revision: str,
    lineage_group: str,
    author_id: str,
    reviewer_id: str = "",
    independent_source_roots: Sequence[str] = (),
    counterexample_passed: bool = True,
    trust_verifier: Callable[[Mapping[str, Any], str], bool] | None = None,
    trust_mode_label: str = "SYNTHETIC_FIXTURE_ONLY",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute one sequential deterministic Brain Trust learning cycle.

    Roles (all deterministic, zero LLM inference, zero self-approval):
      1. Planner     (AUESKLIS boundary): validate budget/scope/identities.
      2. Researcher  (Retrieval broker):   retrieve eligible prior lessons or abstain.
      3. Synthesizer (Deterministic):      construct candidate lesson + observation.
      4. Challenger  (EvidencePresence):   verify >=1 independent root & counterexample.
      5. Arbiter     (EMET Tier-2 gate):   call ``verify_mnemosyne_tier2_record``;
                                           without ``trust_verifier``, holds as ``REVIEW_REQUIRED``.
      6. Verifier    (Canonical SQLite):   persist observation, candidate, and decision.
    """
    cid = _validate_id(cycle_id, "cycle_id")
    tid = _validate_id(tenant_id, "tenant_id")
    scp = _validate_id(scope, "scope")
    sdig = _validate_sha256(source_digest, "source_digest")
    ts = _now_iso(now)

    # 1. Planner
    role_trace: list[dict[str, Any]] = [
        {"role": "Planner", "status": "BOUNDED_DETERMINISTIC", "operation_id": operation_id, "diagnostic_ref": diagnostic_ref}
    ]

    # 2. Researcher (retrieve existing eligible lessons before proposing)
    prior_packet = retrieve_knowledge(
        db_path,
        query=observed_defect[:MAX_QUERY_LEN],
        tenant_id=tid,
        scope=scp,
        authorized_scopes=(scp,),
        expected_source_revision=source_revision,
        limit=5,
        now=now,
    )
    role_trace.append(
        {
            "role": "Researcher",
            "status": prior_packet["status"],
            "prior_match_count": prior_packet["match_count"],
        }
    )

    # 3. Synthesizer (record raw observation + failed attempt + candidate lesson)
    obs_id = f"{cid}:obs"
    cand_id = f"{cid}:lesson"
    obs_res = record_knowledge_entry(
        db_path,
        entry_id=obs_id,
        tenant_id=tid,
        scope=scp,
        entry_class="DERIVED_OBSERVATION",
        title=f"Observed defect ({cid})",
        body=f"Defect: {observed_defect} | Failed attempt: {failed_attempt}",
        source_ref=source_ref,
        source_digest=sdig,
        source_revision=source_revision,
        lineage_group=lineage_group,
        author_id=author_id,
        status="CANDIDATE",
        hold_state="OBSERVED_ONLY",
        operation_id=operation_id,
        diagnostic_ref=diagnostic_ref,
        metadata={"cycle_id": cid, "failed_attempt": failed_attempt},
        now=now,
    )
    role_trace.append({"role": "Synthesizer", "status": "CANDIDATE_SYNTHESIZED", "observation_id": obs_id})

    # 4. Challenger (EvidencePresenceChallenger when pydantic available, else exact stdlib equivalent)
    unique_roots = sorted({str(r).strip() for r in independent_source_roots if str(r).strip()})
    try:
        from aurex.challengers.rules import EvidencePresenceChallenger
        from aurex.protocol import ChallengeRequest, ChallengeStatus, EvidenceItem

        challenger = EvidencePresenceChallenger()
        ev_items = [
            EvidenceItem(evidence_id=f"{cid}:root:{idx}", source=root_ref, sha256=sdig)
            for idx, root_ref in enumerate(unique_roots)
        ]
        ch_res = challenger.challenge(ChallengeRequest(request_id=cid, claim=proposed_repair, evidence=ev_items))
        ch_status_val = ch_res.status.value
        ch_insufficient = ch_res.status == ChallengeStatus.INSUFFICIENT
        challenger_impl = "EvidencePresenceChallenger"
    except ImportError:
        ch_insufficient = len(unique_roots) == 0
        ch_status_val = "INSUFFICIENT" if ch_insufficient else "HOLD"
        challenger_impl = "stdlib_evidence_presence_fallback"

    has_independent_root = len(unique_roots) >= 2 or (len(unique_roots) == 1 and unique_roots[0] != source_ref)
    challenge_ok = bool(counterexample_passed and has_independent_root and not ch_insufficient)
    role_trace.append(
        {
            "role": "Challenger",
            "challenger_impl": challenger_impl,
            "challenger_status": ch_status_val,
            "unique_roots": len(unique_roots),
            "has_independent_root": has_independent_root,
            "counterexample_passed": bool(counterexample_passed),
            "challenge_passed": challenge_ok,
        }
    )

    # 5. Arbiter (strict EMET / Tier-2 verification; NEVER self-approves)
    lesson_body = f"Defect: {observed_defect} | Repair: {proposed_repair} | Failed attempt: {failed_attempt}"
    ready_for_trust = bool(challenge_ok and reviewer_id.strip())
    candidate_tier2_payload = {
        "schema": "valexii.sax_os.mnemosyne_record.v1",
        "record_id": cand_id,
        "hold_state": "APPROVED" if ready_for_trust else "HOLD",
        "owner_approved": ready_for_trust,
        "self_approval_granted": False,
        "independent_review": "APPROVED" if ready_for_trust else "HOLD",
        "quarantine_status": "CLEAR" if challenge_ok else "HOLD",
        "author": author_id,
        "reviewer": reviewer_id,
        "source_ref": source_ref,
        "source_digest": sdig,
        "source_revision": source_revision,
        "lesson": proposed_repair,
    }
    tier2_core = {k: v for k, v in candidate_tier2_payload.items() if k not in ("record_sha256", "trust_signature")}
    candidate_tier2_payload["record_sha256"] = _canonical_sha256(tier2_core)

    verified_ok, gate_reason = verify_mnemosyne_tier2_record(
        candidate_tier2_payload,
        trust_verifier=trust_verifier,
    )
    if verified_ok and challenge_ok:
        final_class = "QUALIFIED_LESSON"
        final_status = "QUALIFIED"
        final_hold = "APPROVED"
        final_review = "APPROVED"
        final_owner_approved = True
        final_trust_mode = trust_mode_label
    else:
        final_class = "CANDIDATE_HYPOTHESIS"
        final_status = "REVIEW_REQUIRED" if challenge_ok else "REJECTED"
        final_hold = "HOLD"
        final_review = "HOLD"
        final_owner_approved = False
        final_trust_mode = "NONE"

    role_trace.append(
        {
            "role": "Arbiter",
            "verified_ok": verified_ok,
            "gate_reason": gate_reason,
            "final_status": final_status,
            "trust_mode": final_trust_mode,
        }
    )

    # 6. Verifier (durable persistence)
    lesson_res = record_knowledge_entry(
        db_path,
        entry_id=cand_id,
        tenant_id=tid,
        scope=scp,
        entry_class=final_class,
        title=f"Lesson ({cid}): {observed_defect[:80]}",
        body=lesson_body,
        source_ref=source_ref,
        source_digest=sdig,
        source_revision=source_revision,
        lineage_group=lineage_group,
        author_id=author_id,
        reviewer_id=reviewer_id,
        status=final_status,
        hold_state=final_hold,
        independent_review=final_review,
        owner_approved=final_owner_approved,
        self_approval_granted=False,
        trust_mode=final_trust_mode,
        metadata={
            "cycle_id": cid,
            "gate_reason": gate_reason,
            "unique_independent_roots": unique_roots,
            "failed_attempt": failed_attempt,
        },
        operation_id=operation_id,
        diagnostic_ref=diagnostic_ref,
        now=now,
    )
    role_trace.append({"role": "Verifier", "status": "DURABLE_RECORDED", "lesson_id": cand_id})

    return {
        "schema": BRAIN_TRUST_CYCLE_SCHEMA,
        "cycle_id": cid,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "recorded_at": ts,
        "model_inference": "HOLD",
        "autonomous_training": False,
        "self_approval_granted": False,
        "observation_entry": obs_res,
        "lesson_entry": lesson_res,
        "gate_reason": gate_reason,
        "tier2_qualified": bool(verified_ok and challenge_ok),
        "trust_mode": final_trust_mode,
        "role_trace": role_trace,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


# ==============================================================================
# TRACK C — PRE-RANKING SCOPED RETRIEVAL BROKER (EXACT-ID + TF-IDF + FTS5)
# ==============================================================================

def _is_expired(expires_at: str | None, ref_now: datetime) -> bool:
    if not expires_at:
        return False
    dt = datetime.fromisoformat(expires_at)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt <= ref_now


def retrieve_knowledge(
    db_path: str,
    *,
    query: str,
    tenant_id: str,
    scope: str,
    authorized_scopes: Sequence[str] | None = None,
    allowed_classes: Sequence[str] = ("QUALIFIED_LESSON",),
    allowed_statuses: Sequence[str] = ("QUALIFIED",),
    expected_source_revision: str | None = None,
    limit: int = 5,
    budget_bytes: int = 4096,
    deadline_ms: int = 2000,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read-only governed retrieval broker.

    CRITICAL: Applies tenant, scope authorization, entry_class, status (excluding
    REJECTED/REVOKED/SUPERSEDED), expiry, and source_revision filtering BEFORE
    ranking, counts, FTS5/TF-IDF scoring, or budget trimming. Zero DB mutations.
    """
    t0 = time.monotonic()
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= MAX_QUERY_LEN:
        raise KnowledgeConvergenceError("INVALID_QUERY", f"query must be 1..{MAX_QUERY_LEN} chars")
    clean_q = query.strip()
    if _MALICIOUS_NOTE_RE.search(clean_q):
        raise KnowledgeConvergenceError("INJECTION_IN_QUERY_REJECTED", "unsafe query pattern rejected")
    tid = _validate_id(tenant_id, "tenant_id")
    scp = _validate_id(scope, "scope")
    if authorized_scopes is not None and scp not in set(authorized_scopes):
        raise KnowledgeConvergenceError("UNAUTHORIZED_SCOPE", f"scope {scp!r} not in authorized_scopes")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
        raise KnowledgeConvergenceError("INVALID_LIMIT", "limit must be int in 1..20")
    if isinstance(budget_bytes, bool) or not isinstance(budget_bytes, int) or not 128 <= budget_bytes <= 16384:
        raise KnowledgeConvergenceError("INVALID_BUDGET", "budget_bytes must be int in 128..16384")

    cls_set = tuple(sorted(set(allowed_classes) & ALLOWED_ENTRY_CLASSES))
    st_set = tuple(sorted(set(allowed_statuses) & ALLOWED_STATUSES - {"REJECTED", "REVOKED", "SUPERSEDED"}))
    if not cls_set or not st_set:
        return {
            "schema": RETRIEVAL_PACKET_SCHEMA,
            "query": clean_q,
            "tenant_id": tid,
            "scope": scp,
            "status": "ABSTAIN_NO_ELIGIBLE_POLICY",
            "match_count": 0,
            "matches": [],
            "financial_authority": "NONE",
            "read_only": True,
        }

    ref_now = (now if now is not None else datetime.now(UTC)).astimezone(UTC)
    conn, fts_ok = _connect_ledger(db_path)
    try:
        # 1. Pre-ranking SQL scope + eligibility filter (no global index leakage)
        cls_ph = ",".join("?" for _ in cls_set)
        st_ph = ",".join("?" for _ in st_set)
        rows = conn.execute(
            f"""
            SELECT * FROM knowledge_entries
            WHERE tenant_id = ? AND scope = ?
              AND entry_class IN ({cls_ph})
              AND status IN ({st_ph})
            ORDER BY entry_id ASC
            """,
            (tid, scp, *cls_set, *st_set),
        ).fetchall()

        eligible: list[sqlite3.Row] = []
        filtered_out_stale = 0
        filtered_out_expired = 0
        for row in rows:
            if expected_source_revision is not None and row["source_revision"] != expected_source_revision:
                filtered_out_stale += 1
                continue
            if _is_expired(row["expires_at"], ref_now):
                filtered_out_expired += 1
                continue
            eligible.append(row)

        if not eligible:
            return {
                "schema": RETRIEVAL_PACKET_SCHEMA,
                "query": clean_q,
                "tenant_id": tid,
                "scope": scp,
                "status": "ABSTAIN_NO_ELIGIBLE_EVIDENCE",
                "eligible_pool_count": 0,
                "filtered_out_stale": filtered_out_stale,
                "filtered_out_expired": filtered_out_expired,
                "match_count": 0,
                "matches": [],
                "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
                "financial_authority": "NONE",
                "read_only": True,
            }

        eligible_by_id = {str(r["entry_id"]): r for r in eligible}

        # 2. Exact-ID match
        scores: dict[str, tuple[float, str]] = {}
        if clean_q in eligible_by_id:
            scores[clean_q] = (2.0, "EXACT_ID")

        # 3. Scoped TF-IDF (reusing aurex.governance_math.retrieval.retrieve_incidents)
        incidents = [
            Incident(
                case_id=str(r["entry_id"]),
                description=f"{r['title']} {r['body']} {r['source_ref']}"[:MAX_BODY_LEN],
                remedy_id=str(r["entry_id"]),
                evidence_sha256=str(r["source_digest"]),
                lineage_group=str(r["lineage_group"]),
            )
            for r in eligible
        ]
        for m in retrieve_incidents(clean_q, incidents, limit=min(20, len(incidents)), distinct_lineages=False):
            prev = scores.get(m.case_id)
            if prev is None or m.similarity > prev[0]:
                scores[m.case_id] = (float(m.similarity), "TFIDF")

        # 4. Scoped FTS5 lexical boost (ONLY over pre-filtered eligible_by_id)
        if fts_ok and (time.monotonic() - t0) * 1000.0 < deadline_ms:
            q_tokens = _TOKEN_RE.findall(clean_q)[:8]
            if q_tokens:
                fts_expr = " OR ".join(f'"{tok}"' for tok in q_tokens)
                try:
                    fts_rows = conn.execute(
                        "SELECT entry_id, bm25(knowledge_fts) AS rank FROM knowledge_fts WHERE knowledge_fts MATCH ? LIMIT 50",
                        (fts_expr,),
                    ).fetchall()
                    for fr in fts_rows:
                        fid = str(fr["entry_id"])
                        if fid not in eligible_by_id:
                            continue  # Enforce pre-ranking scope gate!
                        fts_score = round(1.0 / (1.0 + abs(float(fr["rank"]))), 6)
                        prev = scores.get(fid)
                        if prev is None or fts_score > prev[0]:
                            scores[fid] = (fts_score, "FTS5")
                except sqlite3.OperationalError:
                    pass
    finally:
        conn.close()

    ranked_ids = sorted(scores.keys(), key=lambda eid: (-scores[eid][0], eid))[:limit]
    matches: list[dict[str, Any]] = []
    for eid in ranked_ids:
        row = eligible_by_id[eid]
        sc, method = scores[eid]
        item = {
            "entry_id": eid,
            "entry_class": row["entry_class"],
            "status": row["status"],
            "trust_mode": row["trust_mode"],
            "title": row["title"],
            "body": row["body"],
            "source_ref": row["source_ref"],
            "source_digest": row["source_digest"],
            "source_revision": row["source_revision"],
            "lineage_group": row["lineage_group"],
            "score": round(sc, 6),
            "retrieval_method": method,
            "freshness": "CURRENT" if expected_source_revision is None or row["source_revision"] == expected_source_revision else "STALE",
        }
        candidate = [*matches, item]
        if len(_canonical_json(candidate).encode("utf-8")) <= budget_bytes:
            matches = candidate
        else:
            break

    status = "MATCHES_FOUND" if matches else "ABSTAIN_NO_MATCH"
    return {
        "schema": RETRIEVAL_PACKET_SCHEMA,
        "query": clean_q,
        "tenant_id": tid,
        "scope": scp,
        "status": status,
        "eligible_pool_count": len(eligible),
        "filtered_out_stale": filtered_out_stale,
        "filtered_out_expired": filtered_out_expired,
        "match_count": len(matches),
        "matches": matches,
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
        "financial_authority": "NONE",
        "read_only": True,
    }


# ==============================================================================
# TRACK C — OBSIDIAN PORTABLE KNOWLEDGE VIEW (ATOMIC EXPORT + PROPOSAL IMPORT)
# ==============================================================================

def _render_obsidian_note(row: Mapping[str, Any], related_ids: Sequence[str]) -> str:
    links = " ".join(f"[[{_safe_filename(rid)[:-3]}|{rid}]]" for rid in related_ids if rid != row["entry_id"])
    front = [
        "---",
        f"record_id: {row['entry_id']}",
        f"tenant_id: {row['tenant_id']}",
        f"scope: {row['scope']}",
        f"entry_class: {row['entry_class']}",
        f"status: {row['status']}",
        f"source_revision: {row['source_revision']}",
        f"source_digest: {row['source_digest']}",
        f"source_ref: {row['source_ref']}",
        f"owner_label: {OWNER_TERMINOLOGY['MNEMOSYNE']}",
        "financial_authority: NONE",
        "---",
        "",
        f"# {row['title']}",
        "",
        f"- **System Knowledge Status**: `{row['status']}` (`{row['entry_class']}`)",
        f"- **Source Anchor**: `{row['source_ref']}` (sha256: `{row['source_digest']}`)",
        f"- **Revision**: `{row['source_revision']}`",
        "",
        "## Evidence Summary",
        str(row["body"]),
        "",
        "## Linked Records",
        links if links else "_None_",
        "",
    ]
    return "\n".join(front)


def export_obsidian_vault(
    db_path: str,
    dest_dir: Path,
    *,
    tenant_id: str,
    scope: str,
    include_candidates: bool = True,
    simulate_failure_after_stage: bool = False,
) -> dict[str, Any]:
    """Export a deterministic Obsidian-compatible Markdown view with atomic swap."""
    tid = _validate_id(tenant_id, "tenant_id")
    scp = _validate_id(scope, "scope")
    dest = Path(dest_dir)
    if dest.is_symlink():
        raise KnowledgeConvergenceError("SYMLINK_DESTINATION_FORBIDDEN", "vault destination cannot be a symlink")

    conn, _ = _connect_ledger(db_path)
    try:
        rows = conn.execute(
            "SELECT * FROM knowledge_entries WHERE tenant_id = ? AND scope = ? ORDER BY entry_id ASC",
            (tid, scp),
        ).fetchall()
    finally:
        conn.close()

    exported_rows: list[dict[str, Any]] = []
    omitted: list[dict[str, str]] = []
    for r in rows:
        d = dict(r)
        if d["status"] in ("REJECTED", "REVOKED", "SUPERSEDED"):
            omitted.append({"entry_id": d["entry_id"], "reason": f"STATUS_{d['status']}"})
            continue
        if not include_candidates and d["status"] != "QUALIFIED":
            omitted.append({"entry_id": d["entry_id"], "reason": "CANDIDATE_EXCLUDED"})
            continue
        exported_rows.append(d)

    if len(exported_rows) > MAX_VAULT_NOTES:
        for extra in exported_rows[MAX_VAULT_NOTES:]:
            omitted.append({"entry_id": extra["entry_id"], "reason": "MAX_VAULT_NOTES_CAP"})
        exported_rows = exported_rows[:MAX_VAULT_NOTES]

    all_ids = [r["entry_id"] for r in exported_rows]
    parent = dest.parent
    parent.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix=".obsidian_stage_", dir=str(parent)))
    backup_dir: Path | None = None
    try:
        files_manifest: list[dict[str, Any]] = []
        for row in exported_rows:
            fname = _safe_filename(row["entry_id"])
            related = [r["entry_id"] for r in exported_rows if r["lineage_group"] == row["lineage_group"]]
            content = _render_obsidian_note(row, related)
            raw_bytes = content.encode("utf-8")
            if len(raw_bytes) > MAX_VAULT_FILE_BYTES:
                omitted.append({"entry_id": row["entry_id"], "reason": "OVERSIZED_NOTE"})
                continue
            fpath = stage_dir / fname
            fpath.write_bytes(raw_bytes)
            files_manifest.append(
                {
                    "rel_path": fname,
                    "entry_id": row["entry_id"],
                    "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                    "bytes": len(raw_bytes),
                    "status": row["status"],
                    "entry_class": row["entry_class"],
                    "source_revision": row["source_revision"],
                    "links": [rid for rid in related if rid != row["entry_id"]],
                }
            )

        manifest_core = {
            "schema": OBSIDIAN_MANIFEST_SCHEMA,
            "tenant_id": tid,
            "scope": scp,
            "owner_label": OWNER_TERMINOLOGY["MNEMOSYNE"],
            "canonical_truth_outside_markdown": True,
            "financial_authority": "NONE",
            "production": "HOLD",
            "exported_count": len(files_manifest),
            "omitted": omitted,
            "files": files_manifest,
            "known_ids": all_ids,
        }
        manifest_core["snapshot_sha256"] = _canonical_sha256(manifest_core)
        (stage_dir / "MANIFEST.json").write_text(json.dumps(manifest_core, indent=2, sort_keys=True) + "\n", encoding="utf-8")

        if simulate_failure_after_stage:
            raise KnowledgeConvergenceError("ATOMIC_PUBLISH_ABORTED", "simulated failure before atomic swap")

        if dest.exists():
            backup_dir = Path(tempfile.mkdtemp(prefix=".obsidian_bak_", dir=str(parent)))
            backup_dir.rmdir()
            os.replace(dest, backup_dir)
        os.replace(stage_dir, dest)
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
        return manifest_core
    except BaseException:
        if backup_dir is not None and backup_dir.exists() and not dest.exists():
            os.replace(backup_dir, dest)
        shutil.rmtree(stage_dir, ignore_errors=True)
        raise


def verify_obsidian_vault(vault_dir: Path) -> dict[str, Any]:
    """Strictly verify an exported Obsidian vault against its MANIFEST.json and safety guards."""
    vdir = Path(vault_dir)
    if vdir.is_symlink() or not vdir.is_dir():
        raise KnowledgeConvergenceError("INVALID_VAULT_DIR", "vault_dir must be a non-symlink directory")
    manifest_path = vdir / "MANIFEST.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise KnowledgeConvergenceError("MISSING_MANIFEST", "MANIFEST.json missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != OBSIDIAN_MANIFEST_SCHEMA:
        raise KnowledgeConvergenceError("INVALID_MANIFEST_SCHEMA", "unexpected manifest schema")

    supplied_snap = manifest.get("snapshot_sha256")
    core = {k: v for k, v in manifest.items() if k != "snapshot_sha256"}
    if not isinstance(supplied_snap, str) or not hmac.compare_digest(supplied_snap, _canonical_sha256(core)):
        raise KnowledgeConvergenceError("MANIFEST_SHA256_MISMATCH", "vault manifest digest mismatch")

    seen_ids: set[str] = set()
    known_stems = {Path(f["rel_path"]).stem for f in manifest.get("files", [])}
    for fentry in manifest.get("files", []):
        rel = str(fentry.get("rel_path") or "")
        if not _SAFE_FILENAME_RE.fullmatch(rel):
            raise KnowledgeConvergenceError("UNSAFE_MANIFEST_PATH", f"unsafe rel_path {rel!r}")
        eid = str(fentry.get("entry_id") or "")
        if eid in seen_ids:
            raise KnowledgeConvergenceError("DUPLICATE_ENTRY_ID", f"duplicate entry_id {eid!r}")
        seen_ids.add(eid)
        links = list(fentry.get("links") or [])
        if len(links) != len(set(links)):
            raise KnowledgeConvergenceError("DUPLICATE_LINKS", f"duplicate links in {rel}")
        fpath = vdir / rel
        if fpath.is_symlink() or not fpath.is_file():
            raise KnowledgeConvergenceError("MISSING_OR_SYMLINK_NOTE", f"invalid note file {rel}")
        raw = fpath.read_bytes()
        if len(raw) > MAX_VAULT_FILE_BYTES:
            raise KnowledgeConvergenceError("OVERSIZED_NOTE", f"note {rel} exceeds max bytes")
        if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), str(fentry.get("sha256") or "")):
            raise KnowledgeConvergenceError("NOTE_SHA256_MISMATCH", f"hash mismatch for {rel}")
        text = raw.decode("utf-8")
        if _MALICIOUS_NOTE_RE.search(text):
            raise KnowledgeConvergenceError("MALICIOUS_NOTE_CONTENT", f"unsafe payload in {rel}")
        for target_stem in _WIKILINK_RE.findall(text):
            stem = target_stem.split("/")[-1]
            if stem not in known_stems:
                raise KnowledgeConvergenceError("UNRESOLVED_WIKILINK", f"unresolved link [[{target_stem}]] in {rel}")

    return {"verified": True, "snapshot_sha256": supplied_snap, "file_count": len(seen_ids)}


def import_obsidian_note_as_proposal(
    db_path: str,
    vault_dir: Path,
    note_rel_path: str,
    *,
    tenant_id: str,
    scope: str,
    author_id: str,
    source_revision: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Import an edited Obsidian note strictly as an UNTRUSTED CANDIDATE_HYPOTHESIS proposal.

    NEVER grants approval from Markdown front matter, NEVER executes note contents,
    and rejects traversal, symlinks, oversize files, malicious payloads, and cross-scope notes.
    """
    vdir = Path(vault_dir).resolve()
    if vdir.is_symlink() or not vdir.is_dir():
        raise KnowledgeConvergenceError("INVALID_VAULT_DIR", "vault_dir invalid")
    if "/" in note_rel_path or "\\" in note_rel_path or ".." in note_rel_path or not _SAFE_FILENAME_RE.fullmatch(note_rel_path):
        raise KnowledgeConvergenceError("PATH_TRAVERSAL_REJECTED", f"unsafe note path {note_rel_path!r}")
    note_path = vdir / note_rel_path
    if note_path.is_symlink() or not note_path.is_file() or note_path.resolve().parent != vdir:
        raise KnowledgeConvergenceError("SYMLINK_OR_OUTSIDE_VAULT", "note must be a regular file inside vault")
    raw = note_path.read_bytes()
    if len(raw) > MAX_VAULT_FILE_BYTES:
        raise KnowledgeConvergenceError("OVERSIZED_NOTE", "note exceeds MAX_VAULT_FILE_BYTES")
    text = raw.decode("utf-8")
    if _MALICIOUS_NOTE_RE.search(text):
        raise KnowledgeConvergenceError("MALICIOUS_NOTE_CONTENT", "malicious YAML/HTML/script/injection rejected")

    # Parse simple YAML front matter safely (no yaml.load!)
    meta: dict[str, str] = {}
    body_text = text
    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx == -1:
            raise KnowledgeConvergenceError("MALFORMED_FRONT_MATTER", "unterminated front matter")
        for line in text[4:end_idx].splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        body_text = text[end_idx + 5 :].strip()

    if meta.get("tenant_id") and meta["tenant_id"] != tenant_id:
        raise KnowledgeConvergenceError("CROSS_TENANT_IMPORT_REJECTED", "note tenant_id mismatch")
    if meta.get("scope") and meta["scope"] != scope:
        raise KnowledgeConvergenceError("CROSS_SCOPE_IMPORT_REJECTED", "note scope mismatch")

    note_sha = hashlib.sha256(raw).hexdigest()
    proposal_id = f"prop:{Path(note_rel_path).stem}:{note_sha[:12]}"
    # Front-matter status/owner_approved is IGNORED — always stored as untrusted CANDIDATE_HYPOTHESIS!
    return record_knowledge_entry(
        db_path,
        entry_id=proposal_id,
        tenant_id=tenant_id,
        scope=scope,
        entry_class="CANDIDATE_HYPOTHESIS",
        title=f"Imported Note Proposal ({note_rel_path})",
        body=body_text[:MAX_BODY_LEN] or "Empty note body",
        source_ref=f"obsidian_import:{note_rel_path}",
        source_digest=note_sha,
        source_revision=source_revision,
        lineage_group=f"obsidian:{Path(note_rel_path).stem}",
        author_id=author_id,
        reviewer_id="",
        status="REVIEW_REQUIRED",
        hold_state="HOLD",
        independent_review="HOLD",
        owner_approved=False,
        self_approval_granted=False,
        trust_mode="NONE",
        metadata={"imported_from": note_rel_path, "front_matter_ignored_for_authority": True},
        now=now,
    )


# ==============================================================================
# TRACK C — READ-ONLY XAELI KNOWLEDGE ANSWER (NOW / CHANGED / NEXT / WHY / PROOF)
# ==============================================================================

def answer_xaeli_knowledge_query(
    db_path: str,
    *,
    query: str,
    tenant_id: str,
    scope: str,
    authorized_scopes: Sequence[str] | None = None,
    expected_source_revision: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Read-only XAELI System Knowledge answer grounded in qualified ledger records."""
    packet = retrieve_knowledge(
        db_path,
        query=query,
        tenant_id=tenant_id,
        scope=scope,
        authorized_scopes=authorized_scopes,
        allowed_classes=("QUALIFIED_LESSON",),
        allowed_statuses=("QUALIFIED",),
        expected_source_revision=expected_source_revision,
        now=now,
    )
    matches = packet.get("matches") or []
    if not matches:
        return {
            "schema": XAELI_KNOWLEDGE_SCHEMA,
            "query": packet["query"],
            "status": "ABSTAIN",
            "model_inference": "HOLD",
            "financial_authority": "NONE",
            "ghost_financial_delta_usd": "0.00",
            "now": "No eligible qualified System Knowledge records matched this query.",
            "changed": [],
            "next": "Review candidate proposals or provide independent qualification.",
            "why": f"Broker returned {packet['status']} (stale_filtered={packet.get('filtered_out_stale', 0)}, expired_filtered={packet.get('filtered_out_expired', 0)}).",
            "proof": [],
            "retrieval_packet": packet,
            "governance_locks": dict(GOVERNANCE_LOCKS),
        }

    top = matches[0]
    return {
        "schema": XAELI_KNOWLEDGE_SCHEMA,
        "query": packet["query"],
        "status": "QUALIFIED_EVIDENCE_FOUND",
        "model_inference": "HOLD",
        "financial_authority": "NONE",
        "ghost_financial_delta_usd": "0.00",
        "now": f"{len(matches)} qualified System Knowledge record(s) matched; top: {top['title']}.",
        "changed": [f"{m['entry_id']} ({m['retrieval_method']}, rev={m['source_revision']})" for m in matches],
        "next": "Owner review required before applying any operational change.",
        "why": top["body"][:240],
        "proof": [
            {
                "entry_id": m["entry_id"],
                "source_ref": m["source_ref"],
                "source_digest": m["source_digest"],
                "trust_mode": m["trust_mode"],
                "freshness": m["freshness"],
            }
            for m in matches
        ],
        "retrieval_packet": packet,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
