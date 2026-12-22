"""End-to-end qualification slice: SCRIPTOR -> AUESKLIS -> REA -> EMET.

This composition reuses the existing assignment contract, the persistent
orchestrator, the canonical SQLite store and the REA source analyzer. It adds no
second scheduler, database or governance kernel. Qualification is persisted with
its IMPERIUM event so a restarted process can replay the decision; replay never
upgrades evidence into authorization.
"""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from aurex.auesklis import AuesklisOrchestrator, OrchestrationError
from aurex.emet import (
    DependencyCoverage,
    LeaseFence,
    QualificationRequest,
    SpecialistEvidence,
    TestEvidence,
    VerifierRegistry,
    _path,
    qualification_identity,
    qualify,
)
from aurex.emet_store import EmetStore, EmetStoreError
from aurex.evidence_kernel import digest
from aurex.fenced_worker import observation_digest
from aurex.provider_recovery import (
    CircuitBreakerPolicy,
    ProviderRecoveryManager,
    ProviderRecoveryPolicy,
)
from aurex.real_offline_probe import execute_sqlite_roundtrip
from aurex.scriptor import AssignmentError, EngineeringAssignment, validate_assignment

CONTRACT_VERSION = "aurex.ascension.qualification_slice.v1"
MAX_CHANGED_PATHS = 64
MAX_CANDIDATE_BYTES = 262_144
DEFAULT_TENANT_ID = "local-tenant"
DEFAULT_PROVIDER = "local-free"
DEFAULT_WORKER_ID = "worker-1"
DEFAULT_LEASE_TTL_SECONDS = 300

_COMMIT_SHA = re.compile(r"[0-9a-f]{40}\Z")


class AscensionError(ValueError):
    """Raised for invalid qualification-slice input, never for HOLD decisions."""


@dataclass(frozen=True, slots=True)
class CandidateAnalysis:
    complete: bool
    digest: str
    ambiguous: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    analysis_status: str = "ANALYZED"

    def to_dict(self) -> dict[str, object]:
        return {
            "complete": self.complete,
            "digest": self.digest,
            "ambiguous": list(self.ambiguous),
            "missing": list(self.missing),
            "analysis_status": self.analysis_status,
            "qualification": "HOLD",
            "authority": "NONE",
            "production": "HOLD",
        }


def _validate_relative_path(value: object) -> str:
    if not isinstance(value, str) or not _path(value):
        raise AscensionError("INVALID_PATH")
    return value


def _tree_metadata(metadata: str) -> tuple[str, str, str]:
    parts = metadata.split()
    if len(parts) != 3:
        raise AscensionError("INVALID_TREE_ENTRY")
    return parts[0], parts[1], parts[2]


def analyze_candidate_paths(
    repo_root: str | Path,
    candidate_sha: str,
    paths: tuple[str, ...],
) -> CandidateAnalysis:
    """Analyze candidate blobs read from the exact Git commit, boundedly.

    Only regular Git blobs from the candidate commit are read. Working-tree
    content is never consulted, and paths must be bounded normalized relative
    paths.
    """
    if not _COMMIT_SHA.fullmatch(candidate_sha or ""):
        raise AscensionError("INVALID_CANDIDATE_SHA")
    if not isinstance(paths, tuple) or not 1 <= len(paths) <= MAX_CHANGED_PATHS:
        raise AscensionError("INVALID_PATHS")
    selected = tuple(sorted({_validate_relative_path(path) for path in paths}))

    from tools import rea_capability_router as router
    from tools import rea_tree_compare as tree_compare

    repo = Path(repo_root)
    if not repo.exists() or not repo.is_dir():
        raise AscensionError("INVALID_REPO_ROOT")
    try:
        entries = {}
        for path in selected:
            raw_entry = tree_compare.git(
                repo, "--literal-pathspecs", "ls-tree", "-z", candidate_sha, "--", path
            )
            if raw_entry:
                header, name = raw_entry.removesuffix(b"\0").split(b"\t", 1)
                if name != path.encode():
                    raise AscensionError("INVALID_TREE_ENTRY")
                entries[path] = header.decode("ascii")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise AscensionError("SOURCE_TREE_UNAVAILABLE") from error

    summaries: list[dict[str, object]] = []
    missing: list[str] = []
    ambiguous: list[str] = []
    all_analyzed = True
    for path in selected:
        metadata = entries.get(path)
        if metadata is None:
            missing.append(path)
            all_analyzed = False
            continue
        mode, object_type, blob_sha = _tree_metadata(metadata)
        if object_type != "blob" or mode not in ("100644", "100755"):
            missing.append(path)
            all_analyzed = False
            continue
        try:
            size_raw = tree_compare.git(repo, "cat-file", "-s", blob_sha)
            size = int(size_raw.decode("ascii").strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            missing.append(path)
            all_analyzed = False
            continue
        if size > MAX_CANDIDATE_BYTES:
            missing.append(path)
            all_analyzed = False
            continue
        try:
            raw = tree_compare.git(repo, "cat-file", "blob", blob_sha)
        except (OSError, ValueError, subprocess.SubprocessError):
            missing.append(path)
            all_analyzed = False
            continue
        if len(raw) > MAX_CANDIDATE_BYTES:
            missing.append(path)
            all_analyzed = False
            continue
        try:
            analysis = router.analyze_python_bytes(
                raw,
                source_provenance={
                    "kind": "git_blob",
                    "repository": str(repo),
                    "commit": candidate_sha,
                    "path": path,
                    "blob_sha": blob_sha,
                    "size_bytes": len(raw),
                },
                suffix=Path(path).suffix.lower(),
            )
        except router.SourceAnalysisError as error:
            raise AscensionError(error.code) from error
        status = str(analysis.get("analysis_status", "ANALYSIS_FAILED"))
        if status != "ANALYZED":
            all_analyzed = False
        dependencies = analysis.get("dependencies")
        if isinstance(dependencies, dict):
            for category in ("unresolved", "ambiguous"):
                items = dependencies.get(category)
                if isinstance(items, list) and items:
                    ambiguous.append(f"{path}:{category}:{len(items)}")
        intelligence = analysis.get("symbol_intelligence")
        if isinstance(intelligence, dict):
            for category in ("unresolved_references", "ambiguous_references"):
                items = intelligence.get(category)
                if isinstance(items, list) and items:
                    ambiguous.append(f"{path}:{category}:{len(items)}")
        summaries.append(
            {
                "path": path,
                "blob_sha": blob_sha,
                "size_bytes": len(raw),
                "analysis_status": status,
                "raw_sha256": analysis.get("raw_sha256"),
                "structural_sha256": analysis.get("structural_sha256"),
                "fingerprint_schema_version": analysis.get("fingerprint_schema_version"),
            }
        )

    evidence_digest = digest(
        {
            "contract": CONTRACT_VERSION,
            "candidate_sha": candidate_sha,
            "paths": list(selected),
            "files": summaries,
            "missing": missing,
            "ambiguous": ambiguous,
        }
    )
    return CandidateAnalysis(
        complete=all_analyzed and not missing and not ambiguous,
        digest=evidence_digest,
        ambiguous=tuple(ambiguous),
        missing=tuple(missing),
        analysis_status="ANALYZED" if all_analyzed else "INCOMPLETE",
    )


def _default_provider_manager(provider: str) -> ProviderRecoveryManager:
    return ProviderRecoveryManager(
        (provider,),
        policy=ProviderRecoveryPolicy(max_attempts=1, base_delay_ms=0, max_delay_ms=0),
        circuit_policy=CircuitBreakerPolicy(failure_threshold=10, recovery_timeout_ms=500),
        clock_ms=lambda: 0,
    )


def _lease_from_checkpoints(
    checkpoints: list[dict[str, Any]],
    job: dict[str, Any],
    now: datetime,
) -> LeaseFence | None:
    for checkpoint in checkpoints:
        if checkpoint.get("step") != "ACQUIRED":
            continue
        if checkpoint.get("job_id") != job["id"]:
            continue
        payload = checkpoint.get("payload")
        if not isinstance(payload, dict):
            continue
        expires_raw = payload.get("lease_expires_at")
        worker_id = payload.get("worker_id")
        lease_generation = payload.get("lease_generation")
        if (
            not isinstance(expires_raw, str)
            or not isinstance(worker_id, str)
            or type(lease_generation) is not int
            or lease_generation != job["lease_generation"]
            or worker_id != job["worker_id"]
        ):
            continue
        try:
            expires_at = datetime.fromisoformat(expires_raw)
        except ValueError:
            continue
        if expires_at.tzinfo is None or expires_at.utcoffset() is None:
            continue
        return LeaseFence(
            job_id=job["id"],
            worker_id=worker_id,
            lease_generation=lease_generation,
            valid=expires_at.astimezone(UTC) > now,
            expires_at=expires_at.astimezone(UTC),
        )
    return None


def _hold(reason: str) -> dict[str, Any]:
    return {
        "contract": CONTRACT_VERSION,
        "decision": "HOLD",
        "authorization": "NONE",
        "production": "HOLD",
        "reasons": [reason],
        "qualification_id": None,
        "execution": None,
        "result": None,
    }


def run_qualification_slice(
    db_path: str,
    assignment: EngineeringAssignment | dict[str, Any],
    *,
    verifier_registry: VerifierRegistry,
    verifier_id: str,
    candidate_sha: str,
    changed_paths: tuple[str, ...],
    test_results: TestEvidence,
    now: datetime,
    repo_root: str | Path | None = None,
    candidate_analysis: CandidateAnalysis | None = None,
    provider: str = DEFAULT_PROVIDER,
    worker_id: str = DEFAULT_WORKER_ID,
    tenant_id: str = DEFAULT_TENANT_ID,
    provider_manager: ProviderRecoveryManager | None = None,
    executor: Callable[[dict[str, object]], Mapping[str, object]] | None = None,
    required_specialists: tuple[str, ...] = (),
    specialist_executions: tuple[SpecialistEvidence, ...] = (),
) -> dict[str, Any]:
    """Run one persistent qualification slice and return its decision.

    The local host supplies the verifier registry and test evidence. Supplying
    candidate_analysis without a repo is an offline test seam only. Arbitrary
    executors are refused and a real repo always overrides supplied analysis.

    Every return path carries ``authorization=NONE`` and ``production=HOLD``.
    ``execution.succeeded`` is evidence only; only EMET can set ``QUALIFIED``,
    and even then no effect is authorized.
    """
    if not isinstance(verifier_registry, VerifierRegistry):
        raise TypeError("verifier_registry must be a VerifierRegistry")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise AscensionError("INVALID_CLOCK")
    reference = now.astimezone(UTC)
    if not _COMMIT_SHA.fullmatch(candidate_sha or ""):
        raise AscensionError("INVALID_CANDIDATE_SHA")
    if not isinstance(changed_paths, tuple) or not 1 <= len(changed_paths) <= MAX_CHANGED_PATHS:
        raise AscensionError("INVALID_PATHS")

    started = time.monotonic()

    def clock() -> datetime:
        return reference + timedelta(seconds=time.monotonic() - started)

    try:
        validated = validate_assignment(assignment)
        if any(not _path(path) for path in changed_paths):
            return _hold("INVALID_PATH")
        if not set(changed_paths).issubset(validated.paths):
            return _hold("UNAUTHORIZED_PATH")
        refusal = verifier_registry.check(verifier_id, tenant_id, validated.writer_id, reference)
        if refusal:
            return _hold(refusal)
        if not isinstance(test_results, TestEvidence) or test_results.issued_by != verifier_id:
            return _hold("TEST_EVIDENCE_UNTRUSTED")
        analysis = candidate_analysis
        if repo_root is not None:
            try:
                analysis = analyze_candidate_paths(repo_root, candidate_sha, changed_paths)
            except AscensionError:
                return _hold("INCOMPLETE_DEPENDENCY_COVERAGE")
        if analysis and analysis.ambiguous:
            return _hold("AMBIGUOUS_RECONSTRUCTION")
        if (
            not analysis
            or analysis.complete is not True
            or analysis.missing
            or not isinstance(analysis.digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", analysis.digest)
            or analysis.analysis_status != "ANALYZED"
        ):
            return _hold("INCOMPLETE_DEPENDENCY_COVERAGE")
        orchestrator = AuesklisOrchestrator(db_path, clock=clock)
        persisted = orchestrator.persist_assignment(validated, provider=provider)
    except (OrchestrationError, AssignmentError) as error:
        return _hold(error.code)

    assignment_row = persisted["assignment"]
    task_id = str(assignment_row["task_id"])
    generation = int(assignment_row["generation"])
    base_sha = str(assignment_row["base_sha"])
    writer_id = str(assignment_row["writer_id"])
    authorized_paths = tuple(str(path) for path in assignment_row["paths"])

    binding = {
        "tenant": tenant_id,
        "candidate": candidate_sha,
        "paths": list(changed_paths),
        "analysis": analysis.digest,
        "verifier": verifier_id,
        "tests": test_results.results_digest,
    }

    def bound_probe(params: dict[str, object]) -> Mapping[str, object]:
        if executor is not None:
            raise ValueError("External executors are not authorized by this slice")
        return {**execute_sqlite_roundtrip(params), "source_binding": binding}

    manager = provider_manager or _default_provider_manager(provider)
    try:
        execution = orchestrator.run_assignment(
            task_id,
            generation,
            worker_id,
            manager,
            ttl_seconds=DEFAULT_LEASE_TTL_SECONDS,
            executor=bound_probe,
        )
    except OrchestrationError as error:
        return _hold(error.code)
    succeeded = execution.get("status") == "SUCCEEDED"
    observed_at = clock()
    observation = execution.get("observation")
    observation_sha256 = execution.get("observation_sha256")
    evidence_id = execution.get("evidence_id")
    lease: LeaseFence | None = None
    if succeeded:
        job = execution["job"]
        if (
            not isinstance(observation, dict)
            or not evidence_id
            or observation_digest(observation) != observation_sha256
            or observation.get("job_id") != job["id"]
            or observation.get("lease_generation") != job["lease_generation"]
            or not isinstance(observation.get("probe"), dict)
            or observation["probe"].get("source_binding") != binding
            or observation["probe"].get("passed") is not True
        ):
            return _hold("OBSERVATION_BINDING_MISMATCH")
        try:
            observed_at = datetime.fromisoformat(str(job["updated_at"]))
        except ValueError:
            return _hold("OBSERVATION_BINDING_MISMATCH")
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            return _hold("OBSERVATION_BINDING_MISMATCH")
        lease = _lease_from_checkpoints(
            orchestrator.list_checkpoints(task_id, generation), job, clock()
        )

    # The stored observation now includes the assignment, candidate and source binding.
    evidence_digest = str(observation_sha256 or "")

    request = QualificationRequest(
        tenant_id=tenant_id,
        assignment_id=task_id,
        assignment_generation=generation,
        evidence_generation=generation,
        writer_id=writer_id,
        verifier_id=verifier_id,
        verification_issuer_id=verifier_id,
        base_sha=base_sha,
        candidate_sha=candidate_sha,
        evidence_candidate_sha=candidate_sha,
        authorized_paths=authorized_paths,
        changed_paths=changed_paths,
        evidence_digest=evidence_digest,
        evidence_observed_at=observed_at,
        test_environment_fingerprint=test_results.environment_fingerprint,
        test_results=test_results,
        lease=lease,
        dependency_coverage=DependencyCoverage(
            complete=analysis.complete,
            missing=analysis.missing,
            ambiguous=analysis.ambiguous,
        ),
        execution_succeeded=succeeded,
        required_specialists=required_specialists,
        specialist_executions=specialist_executions,
    )

    decided_at = clock()
    result = qualify(request, verifier_registry, now=decided_at)
    store = EmetStore(db_path)
    try:
        stored = store.record(request, result, recorded_at=decided_at, registry=verifier_registry)
        event = store.events(stored.qualification_id)[0]
    except EmetStoreError as error:
        return {
            "contract": CONTRACT_VERSION,
            "decision": "HOLD",
            "authorization": "NONE",
            "production": "HOLD",
            "reasons": [str(error)],
            "qualification_id": qualification_identity(request),
            "execution": {
                "status": execution.get("status"),
                "executed": execution.get("executed"),
                "replayed": execution.get("replayed", False),
            },
            "result": None,
        }

    replay = store.find(tenant_id, task_id, generation)
    return {
        "contract": CONTRACT_VERSION,
        "decision": result.decision,
        "authorization": "NONE",
        "production": "HOLD",
        "reasons": list(result.reasons),
        "qualification_id": stored.qualification_id,
        "qualification": result.to_dict(),
        "execution": {
            "status": execution.get("status"),
            "executed": execution.get("executed"),
            "replayed": execution.get("replayed", False),
            "evidence_id": evidence_id,
        },
        "candidate_analysis": analysis.to_dict(),
        "stored": stored.to_dict(),
        "event": event,
        "replay_count": len(replay),
        "assignment": assignment_row,
    }


def replay_qualification_slice(
    db_path: str,
    *,
    tenant_id: str,
    assignment_id: str,
    assignment_generation: int,
) -> dict[str, Any]:
    """Read persisted qualifications and events after a restart."""
    store = EmetStore(db_path)
    qualifications = store.find(tenant_id, assignment_id, assignment_generation)
    items = [
        {
            "qualification_id": item.qualification_id,
            "decision": item.decision,
            "authorization": item.authorization,
            "permitted_effect": item.permitted_effect,
            "result_digest": item.result_digest,
            "recorded_at": item.recorded_at,
            "events": store.events(item.qualification_id),
        }
        for item in qualifications
    ]
    return {
        "contract": CONTRACT_VERSION,
        "authorization": "NONE",
        "production": "HOLD",
        "qualifications": items,
        "full_replay": store.replay(scope=(tenant_id, assignment_id, assignment_generation)),
    }
