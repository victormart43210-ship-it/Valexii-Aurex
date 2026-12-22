"""Typed, deterministic EMET qualification contract.

The contract separates five things that must never be conflated:

* evidence observed by a producer;
* candidate validity against an exact assignment;
* the qualification decision;
* authorization;
* the permitted effect.

A successful execution is evidence, not authority. Even a ``QUALIFIED`` result
carries ``authorization=NONE`` and ``permitted_effect=NONE``. The qualification function is pure.
It performs no I/O, contacts no network, executes no analyzed source and does not
manufacture an independent witness. Independence is bound to a trusted verifier
registration supplied by the caller, not to a different identity string.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from aurex.evidence_kernel import (
    ActorKind,
    ClaimState,
    EvidenceGraph,
    EvidenceRecord,
    Freshness,
    canonical_json,
    challenge_finding,
    digest,
    freshness_of,
)
from aurex.evidence_kernel import qualify as corroborate

CONTRACT_VERSION = "aurex.emet.qualification.v1"
EVENT_CONTRACT_VERSION = "aurex.emet.event.v1"
ADVISORY_CONTRACT_VERSION = "aurex.emet.advisory.v1"
QUALIFICATION_EVENT_TYPE = "EMET_QUALIFICATION_DECIDED"
ADVISORY_EVENT_TYPE = "EMET_FINDING_CORROBORATED"

MAX_IDENTIFIER_LENGTH = 128
MAX_PATH_LENGTH = 256
MAX_PATHS = 256
MAX_AGE_SECONDS = 3_600
MAX_CLOCK_SKEW_SECONDS = 300
MAX_REASONS = 64

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*\Z")
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_DRIVE_PATH = re.compile(r"[A-Za-z]:")

_CANDIDATE_REASONS = frozenset(
    {
        "INVALID_REQUEST",
        "INVALID_PATH",
        "UNAUTHORIZED_PATH",
        "CANDIDATE_SHA_MISMATCH",
        "ASSIGNMENT_GENERATION_MISMATCH",
        "EXECUTION_NOT_SUCCESSFUL",
        "DIRTY_WORKTREE",
        "SOURCE_CHANGED_AFTER_VERIFICATION",
        "MISSING_TEST_EVIDENCE",
        "TEST_EVIDENCE_FAILED",
        "TEST_EVIDENCE_UNTRUSTED",
        "TEST_ENVIRONMENT_MISMATCH",
        "INCOMPLETE_DEPENDENCY_COVERAGE",
        "AMBIGUOUS_RECONSTRUCTION",
        "INVALID_OR_EXPIRED_LEASE",
        "SPECIALIST_GATE_UNSATISFIED",
    }
)


class EvidenceState(StrEnum):
    OBSERVED = "OBSERVED"
    MISSING = "MISSING"
    STALE = "STALE"
    REVOKED = "REVOKED"
    CONFLICTED = "CONFLICTED"
    UNKNOWN = "UNKNOWN"


class CandidateState(StrEnum):
    VALID = "VALID"
    INVALID = "INVALID"
    UNKNOWN = "UNKNOWN"


class DecisionState(StrEnum):
    QUALIFIED = "QUALIFIED"
    HOLD = "HOLD"


class SpecialistExecutionState(StrEnum):
    EXECUTED = "EXECUTED"
    OUTPUT_VERIFIED = "OUTPUT_VERIFIED"
    NOT_RUN = "NOT_RUN"
    UNAVAILABLE = "UNAVAILABLE"
    HOLD = "HOLD"


@dataclass(frozen=True, slots=True)
class VerifierRegistration:
    """A verifier registered at an existing trust boundary.

    ``trusted`` is deliberately explicit. A verifier identity that merely differs
    from the writer is not independent until this registration says so.
    """

    verifier_id: str
    tenant_id: str
    trusted: bool = True
    revoked: bool = False
    registered_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class VerifierRegistry:
    registrations: tuple[VerifierRegistration, ...] = ()

    def get(self, verifier_id: str) -> VerifierRegistration | None:
        matches = [r for r in self.registrations if r.verifier_id == verifier_id]
        return matches[0] if len(matches) == 1 else None

    def check(self, verifier_id: str, tenant_id: str, writer_id: str, now: datetime) -> str | None:
        if not _identifier(verifier_id) or not _identifier(writer_id):
            return "UNTRUSTED_VERIFIER"
        if verifier_id.casefold() == writer_id.casefold():
            return "WRITER_VERIFIER_COLLISION"
        registration = self.get(verifier_id)
        if registration is None:
            return "MISSING_INDEPENDENT_VERIFIER"
        if registration.trusted is not True:
            return "UNTRUSTED_VERIFIER"
        if registration.revoked is not False:
            return "REVOKED_VERIFIER"
        if registration.tenant_id != tenant_id or not _identifier(tenant_id):
            return "VERIFIER_SCOPE_MISMATCH"
        start = registration.registered_at
        if start is not None and (not _aware(start) or start > now):
            return "UNTRUSTED_VERIFIER"
        return None


@dataclass(frozen=True, slots=True)
class LeaseFence:
    job_id: str
    worker_id: str
    lease_generation: int
    valid: bool
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TestEvidence:
    __test__ = False

    required_suite: tuple[str, ...]
    status: str
    passed: int
    failed: int
    issued_by: str
    environment_fingerprint: str
    results_digest: str
    executed_at: datetime


@dataclass(frozen=True, slots=True)
class DependencyCoverage:
    complete: bool
    missing: tuple[str, ...] = ()
    ambiguous: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class SpecialistEvidence:
    capability: str
    execution_status: str
    input_digest: str | None = None
    output_digest: str | None = None


@dataclass(frozen=True, slots=True)
class QualificationRequest:
    tenant_id: str
    assignment_id: str
    assignment_generation: int
    evidence_generation: int
    writer_id: str
    verifier_id: str
    verification_issuer_id: str
    base_sha: str
    candidate_sha: str
    evidence_candidate_sha: str
    authorized_paths: tuple[str, ...]
    changed_paths: tuple[str, ...]
    evidence_digest: str
    evidence_observed_at: datetime
    test_environment_fingerprint: str
    test_results: TestEvidence | None
    lease: LeaseFence | None
    dependency_coverage: DependencyCoverage | None = None
    worktree_dirty: bool = False
    evidence_revoked: bool = False
    source_changed_after_verification: bool = False
    conflicting_evidence: bool = False
    required_specialists: tuple[str, ...] = ()
    specialist_executions: tuple[SpecialistEvidence, ...] = ()
    execution_succeeded: bool = True
    contract: str = CONTRACT_VERSION


@dataclass(frozen=True, slots=True)
class QualificationResult:
    contract: str
    decision: str
    evidence_state: str
    candidate_state: str
    authorization: str
    permitted_effect: str
    reasons: tuple[str, ...]
    digest: str

    def to_dict(self) -> dict[str, object]:
        return {
            "contract": self.contract,
            "decision": self.decision,
            "evidence_state": self.evidence_state,
            "candidate_state": self.candidate_state,
            "authorization": self.authorization,
            "permitted_effect": self.permitted_effect,
            "reasons": list(self.reasons),
            "digest": self.digest,
        }


def _identifier(value: object) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_IDENTIFIER_LENGTH
        and _IDENTIFIER.fullmatch(value) is not None
    )


def _sha(value: object) -> bool:
    return isinstance(value, str) and _COMMIT_SHA.fullmatch(value) is not None


def _sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _aware(value: object) -> bool:
    return (
        isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None
    )


def _path(value: object) -> bool:
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_PATH_LENGTH:
        return False
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        return False
    if value.startswith("/") or value.startswith("\\") or _DRIVE_PATH.match(value):
        return False
    if "\\" in value or value.startswith("~"):
        return False
    segments = value.split("/")
    if any(segment in ("", ".", "..") for segment in segments):
        return False
    return posixpath.normpath(value) == value


def _add(reasons: list[str], code: str) -> None:
    if code not in reasons and len(reasons) < MAX_REASONS:
        reasons.append(code)


def _make_result(
    decision: DecisionState,
    evidence_state: EvidenceState,
    candidate_state: CandidateState,
    reasons: list[str],
) -> QualificationResult:
    payload = {
        "contract": CONTRACT_VERSION,
        "decision": decision.value,
        "evidence_state": evidence_state.value,
        "candidate_state": candidate_state.value,
        "authorization": "NONE",
        "permitted_effect": "NONE",
        "reasons": list(reasons),
    }
    return QualificationResult(
        contract=CONTRACT_VERSION,
        decision=decision.value,
        evidence_state=evidence_state.value,
        candidate_state=candidate_state.value,
        authorization="NONE",
        permitted_effect="NONE",
        reasons=tuple(reasons),
        digest=digest(payload),
    )


def _valid_request_shape(request: QualificationRequest) -> bool:
    if (
        type(request.assignment_generation) is not int
        or type(request.evidence_generation) is not int
        or not isinstance(request.authorized_paths, tuple)
        or not isinstance(request.changed_paths, tuple)
        or not isinstance(request.required_specialists, tuple)
        or not isinstance(request.specialist_executions, tuple)
        or len(request.required_specialists) > MAX_PATHS
        or len(request.specialist_executions) > MAX_PATHS
        or len(request.authorized_paths) > MAX_PATHS
        or len(request.changed_paths) > MAX_PATHS
        or any(
            not isinstance(path, str) for path in request.authorized_paths + request.changed_paths
        )
        or any(not _identifier(name) for name in request.required_specialists)
        or any(
            not isinstance(item, SpecialistEvidence) or not _identifier(item.capability)
            for item in request.specialist_executions
        )
        or any(
            type(flag) is not bool
            for flag in (
                request.evidence_revoked,
                request.worktree_dirty,
                request.source_changed_after_verification,
                request.conflicting_evidence,
            )
        )
    ):
        return False
    return all(
        (
            _identifier(request.tenant_id),
            _identifier(request.assignment_id),
            _identifier(request.writer_id),
            _identifier(request.verifier_id),
            _identifier(request.verification_issuer_id),
            _sha(request.base_sha),
            _sha(request.candidate_sha),
            _sha(request.evidence_candidate_sha),
            request.assignment_generation >= 1,
            request.evidence_generation >= 1,
            1 <= len(request.authorized_paths) <= MAX_PATHS,
            _identifier(request.test_environment_fingerprint),
        )
    )


def qualify(
    request: QualificationRequest,
    registry: VerifierRegistry,
    *,
    now: datetime,
    max_age_seconds: int = MAX_AGE_SECONDS,
) -> QualificationResult:
    """Return a fail-closed qualification result; never authorize an effect."""
    if not isinstance(request, QualificationRequest):
        raise TypeError("request must be a QualificationRequest")
    if not isinstance(registry, VerifierRegistry):
        raise TypeError("registry must be a VerifierRegistry")
    if not _aware(now):
        raise ValueError("now must be a timezone-aware datetime")
    if (
        isinstance(max_age_seconds, bool)
        or not isinstance(max_age_seconds, int)
        or max_age_seconds < 0
    ):
        raise ValueError("max_age_seconds must be a non-negative integer")

    reference = now.astimezone(UTC)

    if request.contract != CONTRACT_VERSION:
        return _make_result(
            DecisionState.HOLD,
            EvidenceState.UNKNOWN,
            CandidateState.UNKNOWN,
            ["UNKNOWN_CONTRACT_VERSION"],
        )

    reasons: list[str] = []
    if not _valid_request_shape(request):
        return _make_result(
            DecisionState.HOLD, EvidenceState.UNKNOWN, CandidateState.INVALID, ["INVALID_REQUEST"]
        )

    # Evidence observed, not authority.
    if not _sha256(request.evidence_digest):
        _add(reasons, "MISSING_EVIDENCE_DIGEST")
    if request.evidence_revoked:
        _add(reasons, "EVIDENCE_REVOKED")
    if not _aware(request.evidence_observed_at):
        _add(reasons, "INVALID_CLOCK")
    else:
        observed = request.evidence_observed_at.astimezone(UTC)
        if observed > reference + timedelta(seconds=MAX_CLOCK_SKEW_SECONDS):
            _add(reasons, "INVALID_CLOCK")
        elif reference - observed > timedelta(seconds=max_age_seconds):
            _add(reasons, "STALE_EVIDENCE")
    if request.conflicting_evidence:
        _add(reasons, "CONFLICTING_EVIDENCE")

    # Independent witness bound to a trusted registration.
    refusal = registry.check(request.verifier_id, request.tenant_id, request.writer_id, reference)
    if refusal:
        _add(reasons, refusal)
    issuer = registry.get(request.verification_issuer_id)
    if (
        request.verification_issuer_id != request.verifier_id
        or request.verification_issuer_id.casefold() == request.writer_id.casefold()
    ):
        _add(reasons, "SELF_ISSUED_VERIFICATION")
    if issuer is None or issuer.trusted is not True or issuer.revoked is not False:
        _add(reasons, "UNTRUSTED_VERIFICATION_ISSUER")
    elif issuer.tenant_id != request.tenant_id:
        _add(reasons, "VERIFIER_SCOPE_MISMATCH")

    # Candidate binding.
    if request.candidate_sha != request.evidence_candidate_sha:
        _add(reasons, "CANDIDATE_SHA_MISMATCH")
    if request.assignment_generation != request.evidence_generation:
        _add(reasons, "ASSIGNMENT_GENERATION_MISMATCH")
    if request.execution_succeeded is not True:
        _add(reasons, "EXECUTION_NOT_SUCCESSFUL")
    if request.worktree_dirty:
        _add(reasons, "DIRTY_WORKTREE")
    if request.source_changed_after_verification:
        _add(reasons, "SOURCE_CHANGED_AFTER_VERIFICATION")

    if not all(_path(path) for path in request.authorized_paths):
        _add(reasons, "INVALID_PATH")
    if not all(_path(path) for path in request.changed_paths):
        _add(reasons, "INVALID_PATH")
    if not set(request.changed_paths).issubset(set(request.authorized_paths)):
        _add(reasons, "UNAUTHORIZED_PATH")

    # Required test evidence.
    tests = request.test_results
    if tests is None:
        _add(reasons, "MISSING_TEST_EVIDENCE")
    else:
        if (
            not isinstance(tests.required_suite, tuple)
            or not 1 <= len(tests.required_suite) <= MAX_PATHS
            or not all(_path(name) for name in tests.required_suite)
        ):
            _add(reasons, "MISSING_TEST_EVIDENCE")
        if (
            tests.status != "PASSED"
            or type(tests.failed) is not int
            or type(tests.passed) is not int
            or tests.failed != 0
            or tests.passed <= 0
        ):
            _add(reasons, "TEST_EVIDENCE_FAILED")
        if tests.issued_by != request.verifier_id:
            _add(reasons, "TEST_EVIDENCE_UNTRUSTED")
        if tests.environment_fingerprint != request.test_environment_fingerprint:
            _add(reasons, "TEST_ENVIRONMENT_MISMATCH")
        if not _sha256(tests.results_digest):
            _add(reasons, "MISSING_TEST_EVIDENCE")
        if not _aware(tests.executed_at):
            _add(reasons, "INVALID_CLOCK")
        else:
            executed = tests.executed_at.astimezone(UTC)
            if executed > reference + timedelta(seconds=MAX_CLOCK_SKEW_SECONDS):
                _add(reasons, "INVALID_CLOCK")
            elif reference - executed > timedelta(seconds=max_age_seconds):
                _add(reasons, "STALE_TEST_EVIDENCE")

    # Dependency and reconstruction completeness.
    coverage = request.dependency_coverage
    if coverage is None or coverage.complete is not True or coverage.missing:
        _add(reasons, "INCOMPLETE_DEPENDENCY_COVERAGE")
    if coverage is not None and coverage.ambiguous:
        _add(reasons, "AMBIGUOUS_RECONSTRUCTION")

    # Lease or fencing identity must still be valid at qualification time.
    lease = request.lease
    if lease is None or lease.valid is not True:
        _add(reasons, "INVALID_OR_EXPIRED_LEASE")
    elif not _aware(lease.expires_at):
        _add(reasons, "INVALID_OR_EXPIRED_LEASE")
    elif lease.expires_at.astimezone(UTC) <= reference:
        _add(reasons, "INVALID_OR_EXPIRED_LEASE")
    elif not _identifier(lease.job_id) or not _identifier(lease.worker_id):
        _add(reasons, "INVALID_OR_EXPIRED_LEASE")
    elif type(lease.lease_generation) is not int or lease.lease_generation < 1:
        _add(reasons, "INVALID_OR_EXPIRED_LEASE")

    # A specialist that did not run cannot satisfy an execution gate.
    executions = {item.capability: item for item in request.specialist_executions}
    for capability in request.required_specialists:
        item = executions.get(capability)
        if (
            item is None
            or len(executions) != len(request.specialist_executions)
            or item.execution_status != SpecialistExecutionState.OUTPUT_VERIFIED.value
            or item.input_digest != request.evidence_digest
            or not _sha256(item.output_digest)
        ):
            _add(reasons, "SPECIALIST_GATE_UNSATISFIED")
            break

    evidence_state = EvidenceState.OBSERVED
    if "MISSING_EVIDENCE_DIGEST" in reasons:
        evidence_state = EvidenceState.MISSING
    elif "EVIDENCE_REVOKED" in reasons:
        evidence_state = EvidenceState.REVOKED
    elif "CONFLICTING_EVIDENCE" in reasons:
        evidence_state = EvidenceState.CONFLICTED
    elif "STALE_EVIDENCE" in reasons or "STALE_TEST_EVIDENCE" in reasons:
        evidence_state = EvidenceState.STALE
    elif "INVALID_CLOCK" in reasons:
        evidence_state = EvidenceState.UNKNOWN

    if any(reason in _CANDIDATE_REASONS for reason in reasons):
        candidate_state = CandidateState.INVALID
    elif evidence_state is not EvidenceState.OBSERVED:
        candidate_state = CandidateState.UNKNOWN
    else:
        candidate_state = CandidateState.VALID

    decision = DecisionState.HOLD if reasons else DecisionState.QUALIFIED
    return _make_result(decision, evidence_state, candidate_state, reasons)


QUALIFICATION_ID_FIELDS = (
    "contract", "tenant_id", "assignment_id", "assignment_generation", "evidence_generation",
    "writer_id", "verifier_id", "base_sha", "candidate_sha", "evidence_digest",
)


def qualification_identity(request: QualificationRequest) -> str:
    """Deterministic identity for one assignment/evidence/verifier binding."""
    seed = {name: getattr(request, name) for name in QUALIFICATION_ID_FIELDS}
    return "emet_q_" + digest(seed)[:32]


def request_payload(request: QualificationRequest) -> dict[str, Any]:
    """JSON-safe canonical view of a request for persistence and replay."""
    return {
        "contract": request.contract,
        "tenant_id": request.tenant_id,
        "assignment_id": request.assignment_id,
        "assignment_generation": request.assignment_generation,
        "evidence_generation": request.evidence_generation,
        "writer_id": request.writer_id,
        "verifier_id": request.verifier_id,
        "verification_issuer_id": request.verification_issuer_id,
        "base_sha": request.base_sha,
        "candidate_sha": request.candidate_sha,
        "evidence_candidate_sha": request.evidence_candidate_sha,
        "authorized_paths": list(request.authorized_paths),
        "changed_paths": list(request.changed_paths),
        "evidence_digest": request.evidence_digest,
        "evidence_observed_at": request.evidence_observed_at.isoformat(),
        "test_environment_fingerprint": request.test_environment_fingerprint,
        "test_results": (
            {
                "required_suite": list(request.test_results.required_suite),
                "status": request.test_results.status,
                "passed": request.test_results.passed,
                "failed": request.test_results.failed,
                "issued_by": request.test_results.issued_by,
                "environment_fingerprint": request.test_results.environment_fingerprint,
                "results_digest": request.test_results.results_digest,
                "executed_at": request.test_results.executed_at.isoformat(),
            }
            if request.test_results is not None
            else None
        ),
        "lease": (
            {
                "job_id": request.lease.job_id,
                "worker_id": request.lease.worker_id,
                "lease_generation": request.lease.lease_generation,
                "valid": request.lease.valid,
                "expires_at": request.lease.expires_at.isoformat(),
            }
            if request.lease is not None
            else None
        ),
        "dependency_coverage": (
            {
                "complete": request.dependency_coverage.complete,
                "missing": list(request.dependency_coverage.missing),
                "ambiguous": list(request.dependency_coverage.ambiguous),
            }
            if request.dependency_coverage is not None
            else None
        ),
        "worktree_dirty": request.worktree_dirty,
        "evidence_revoked": request.evidence_revoked,
        "source_changed_after_verification": request.source_changed_after_verification,
        "conflicting_evidence": request.conflicting_evidence,
        "required_specialists": list(request.required_specialists),
        "specialist_executions": [
            {
                "capability": item.capability,
                "execution_status": item.execution_status,
                "input_digest": item.input_digest,
                "output_digest": item.output_digest,
            }
            for item in request.specialist_executions
        ],
        "execution_succeeded": request.execution_succeeded,
    }


def imperium_event_id(qualification_id: str, *, contract: str, event_type: str) -> str:
    """Recover the only event identity a stored qualification can legitimately have.

    The binding is a pure function of the frozen contract, event type and the
    committed qualification identity. A caller cannot supply an unrelated id.
    """
    if not isinstance(qualification_id, str) or not qualification_id:
        raise ValueError("INVALID_EVENT_IDENTITY")
    if contract == EVENT_CONTRACT_VERSION and event_type == QUALIFICATION_EVENT_TYPE:
        return (
            "emet_ev_"
            + digest({"qualification_id": qualification_id, "event_type": QUALIFICATION_EVENT_TYPE})[:32]
        )
    if contract == ADVISORY_CONTRACT_VERSION and event_type == ADVISORY_EVENT_TYPE:
        return "emet_ev_" + digest(qualification_id)
    raise ValueError("UNKNOWN_EVENT_IDENTITY")


def event_payload(
    request: QualificationRequest,
    result: QualificationResult,
    *,
    qualification_id: str,
    occurred_at: datetime,
    sequence: int | None = None,
) -> dict[str, Any]:
    """Versioned event suitable for a future IMPERIUM projection.

    The event id is deterministic on the committed qualification identity, so a
    duplicate submission cannot create a second logical event.
    """
    if not _aware(occurred_at):
        raise ValueError("occurred_at must be a timezone-aware datetime")
    if qualification_id != qualification_identity(request):
        raise ValueError("qualification_id does not match request identity")
    event_id = imperium_event_id(
        qualification_id,
        contract=EVENT_CONTRACT_VERSION,
        event_type=QUALIFICATION_EVENT_TYPE,
    )
    return {
        "contract": EVENT_CONTRACT_VERSION,
        "event_id": event_id,
        "event_type": QUALIFICATION_EVENT_TYPE,
        "tenant_id": request.tenant_id,
        "assignment_id": request.assignment_id,
        "assignment_generation": request.assignment_generation,
        "source_identity": {
            "base_sha": request.base_sha,
            "writer_id": request.writer_id,
            "verifier_id": request.verifier_id,
        },
        "candidate_sha": request.candidate_sha,
        "evidence_digest": request.evidence_digest,
        "qualification_state": result.decision,
        "authority_state": result.authorization,
        "permitted_effect": result.permitted_effect,
        "qualification_id": qualification_id,
        "qualification_digest": result.digest,
        "sequence": sequence,
        "occurred_at": occurred_at.astimezone(UTC).isoformat(),
    }


def canonical_request_json(request: QualificationRequest) -> str:
    return canonical_json(request_payload(request)).decode("utf-8")


def canonical_result_json(result: QualificationResult) -> str:
    return canonical_json(result.to_dict()).decode("utf-8")


def require_synthetic_access(
    grant: Mapping[str, Any], registry: VerifierRegistry, tenant: str, scope: str, writer: str
) -> None:
    """Recheck the host's read grant before access and publication. No new rights."""
    from aurex.ascendancy.historical_audit import require_authorization

    now = datetime.now(UTC)
    if not isinstance(grant, Mapping) or not isinstance(registry, VerifierRegistry):
        raise PermissionError("MISSING_AUTHORITY")
    require_authorization(grant, now)
    if (
        grant.get("revoked") is not False
        or grant["tenant_id"] != tenant
        or grant["purpose"] != "SYNTHETIC_VALIDATION"
        or grant["scope"] != scope
        or registry.check(grant["reviewer_id"], tenant, writer, now)
    ):
        raise PermissionError("SOURCE_ACCESS_DENIED")


def qualify_workbook_source(
    graph: EvidenceGraph, evidence_id: str, received_sha256: str, *, now: datetime
) -> EvidenceState:
    """Admit current, byte-bound evidence for analysis. This grants no execution rights."""
    try:
        record = graph.get(evidence_id)
    except KeyError as error:
        raise ValueError("MISSING_WORKBOOK_EVIDENCE") from error
    if (
        not isinstance(record, EvidenceRecord)
        or not _sha256(received_sha256)
        or record.content_sha256 != received_sha256
        or record.tenant_id != graph.tenant_id
        or record.parents
        or freshness_of(record, now, timedelta(seconds=MAX_AGE_SECONDS)) != Freshness.CURRENT
    ):
        raise ValueError("INVALID_WORKBOOK_EVIDENCE")
    return EvidenceState.OBSERVED


def qualify_workbook_finding(
    graph: EvidenceGraph, finding: dict[str, Any], *, now: datetime
) -> ClaimState:
    """One workbook can support a suspicion, never independent corroboration."""
    if (
        challenge_finding(finding, graph.tenant_id, set())
        or finding.get("authority") != "HUMAN_REVIEW_REQUIRED"
        or finding.get("confirmed_recovery_usd", "0.00") != "0.00"
        or finding.get("recovered_usd", "0.00") != "0.00"
    ):
        raise ValueError("DISPUTED_FINDING")
    ids = []
    try:
        for ref in finding["evidence"]:
            key = ref["kind"] + ":" + ref["record_sha256"]
            row = graph.get(key)
            if (
                row.content_sha256 != ref["record_sha256"]
                or row.parents != ("workbook",)
                or freshness_of(row, now, timedelta(seconds=MAX_AGE_SECONDS)) != Freshness.CURRENT
            ):
                raise ValueError("INVALID_RECORD_BINDING")
            ids.append(key)
        if graph.independent_root_count(ids) != 1:
            raise ValueError("INVALID_WORKBOOK_ROOT")
    except (KeyError, TypeError) as error:
        raise ValueError("MISSING_RECORD_EVIDENCE") from error
    if (
        finding["qualification"] == "INSUFFICIENT_EVIDENCE"
        or finding.get("event_relation") == "WITHHELD_AMBIGUOUS"
    ):
        return ClaimState.DETECTED
    return corroborate(
        ClaimState.DETECTED, ClaimState.SUSPECTED, actor=ActorKind.SYSTEM,
        graph=graph, evidence_ids=ids, now=now,
    )


def qualify_advisory(
    graph: EvidenceGraph,
    evidence_ids: tuple[str, ...],
    *,
    now: datetime,
    writer_id: str,
    reviewer_id: str,
    registry: VerifierRegistry,
    finding: dict[str, Any],
    recalculated_exposure: str,
) -> ClaimState:
    """Corroborate an advisory claim only. No human acceptance or effect."""
    if not isinstance(graph, EvidenceGraph):
        raise TypeError("graph must be an EvidenceGraph")
    if not isinstance(registry, VerifierRegistry):
        raise TypeError("registry must be a VerifierRegistry")
    if not _aware(now):
        raise ValueError("now must be a timezone-aware datetime")
    refusal = registry.check(reviewer_id, graph.tenant_id, writer_id, now)
    if refusal:
        raise PermissionError(refusal)
    if (
        not isinstance(finding, dict)
        or not isinstance(recalculated_exposure, str)
        or not re.fullmatch(r"[0-9]{1,9}\.[0-9]{2}", recalculated_exposure)
        or challenge_finding(finding, graph.tenant_id, set())
        or finding.get("exposure_usd") != recalculated_exposure
        or finding.get("confirmed_recovery_usd", "0.00") != "0.00"
        or str(finding.get("recovered_usd", "0.00")) not in ("0", "0.00")
        or finding.get("authority") != "HUMAN_REVIEW_REQUIRED"
    ):
        raise ValueError("DISPUTED_FINDING")
    return corroborate(
        ClaimState.SUSPECTED,
        ClaimState.CORROBORATED,
        actor=ActorKind.SYSTEM,
        graph=graph,
        evidence_ids=evidence_ids,
        now=now,
    )
