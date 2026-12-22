"""Fail-closed regression tests for the EMET qualification contract."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from aurex.emet import (
    CONTRACT_VERSION,
    CandidateState,
    DependencyCoverage,
    EvidenceState,
    LeaseFence,
    QualificationRequest,
    SpecialistEvidence,
    TestEvidence,
    VerifierRegistration,
    VerifierRegistry,
    canonical_result_json,
    event_payload,
    qualify,
    qualification_identity,
    request_payload,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
BASE_SHA = "a" * 40
CANDIDATE_SHA = "b" * 40
EVIDENCE_DIGEST = "c" * 64
RESULTS_DIGEST = "d" * 64
OUTPUT_DIGEST = "e" * 64
ENV_FP = "env-test-1"


def _registry(*, verifier_id: str = "verifier-1", tenant_id: str = "tenant-1") -> VerifierRegistry:
    return VerifierRegistry(
        (
            VerifierRegistration(
                verifier_id=verifier_id,
                tenant_id=tenant_id,
                trusted=True,
                revoked=False,
            ),
        )
    )


def _request(**overrides: Any) -> QualificationRequest:
    request = QualificationRequest(
        tenant_id="tenant-1",
        assignment_id="TASK-001",
        assignment_generation=2,
        evidence_generation=2,
        writer_id="writer-1",
        verifier_id="verifier-1",
        verification_issuer_id="verifier-1",
        base_sha=BASE_SHA,
        candidate_sha=CANDIDATE_SHA,
        evidence_candidate_sha=CANDIDATE_SHA,
        authorized_paths=("aurex/emet.py", "tests/test_emet_qualification.py"),
        changed_paths=("aurex/emet.py",),
        evidence_digest=EVIDENCE_DIGEST,
        evidence_observed_at=NOW - timedelta(seconds=30),
        test_environment_fingerprint=ENV_FP,
        test_results=TestEvidence(
            required_suite=("tests/test_emet_qualification.py",),
            status="PASSED",
            passed=12,
            failed=0,
            issued_by="verifier-1",
            environment_fingerprint=ENV_FP,
            results_digest=RESULTS_DIGEST,
            executed_at=NOW - timedelta(seconds=20),
        ),
        lease=LeaseFence(
            job_id="job-1",
            worker_id="worker-1",
            lease_generation=3,
            valid=True,
            expires_at=NOW + timedelta(minutes=5),
        ),
        dependency_coverage=DependencyCoverage(complete=True),
    )
    return replace(request, **overrides)


def _decide(request: QualificationRequest, registry: VerifierRegistry | None = None):
    return qualify(request, registry or _registry(), now=NOW)


def test_valid_request_is_qualified_but_never_authorized() -> None:
    result = _decide(_request())
    assert result.contract == CONTRACT_VERSION
    assert result.decision == "QUALIFIED"
    assert result.evidence_state == EvidenceState.OBSERVED.value
    assert result.candidate_state == CandidateState.VALID.value
    assert result.reasons == ()
    assert result.authorization == "NONE"
    assert result.permitted_effect == "NONE"


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"verifier_id": "writer-1"}, "WRITER_VERIFIER_COLLISION"),
        ({"verification_issuer_id": "other-issuer"}, "SELF_ISSUED_VERIFICATION"),
        ({"candidate_sha": "f" * 40}, "CANDIDATE_SHA_MISMATCH"),
        ({"evidence_generation": 1}, "ASSIGNMENT_GENERATION_MISMATCH"),
        ({"execution_succeeded": False}, "EXECUTION_NOT_SUCCESSFUL"),
        ({"worktree_dirty": True}, "DIRTY_WORKTREE"),
        ({"source_changed_after_verification": True}, "SOURCE_CHANGED_AFTER_VERIFICATION"),
        ({"evidence_digest": "not-a-digest"}, "MISSING_EVIDENCE_DIGEST"),
        ({"evidence_revoked": True}, "EVIDENCE_REVOKED"),
        ({"conflicting_evidence": True}, "CONFLICTING_EVIDENCE"),
        ({"changed_paths": ("aurex/other.py",)}, "UNAUTHORIZED_PATH"),
        ({"changed_paths": ("../escape.py",)}, "INVALID_PATH"),
        ({"authorized_paths": ("/etc/passwd",)}, "INVALID_PATH"),
        ({"test_results": None}, "MISSING_TEST_EVIDENCE"),
        ({"dependency_coverage": None}, "INCOMPLETE_DEPENDENCY_COVERAGE"),
        ({"lease": None}, "INVALID_OR_EXPIRED_LEASE"),
        (
            {"lease": LeaseFence("job-1", "worker-1", 3, True, NOW - timedelta(seconds=1))},
            "INVALID_OR_EXPIRED_LEASE",
        ),
        (
            {"lease": LeaseFence("job-1", "worker-1", 3, False, NOW + timedelta(minutes=5))},
            "INVALID_OR_EXPIRED_LEASE",
        ),
        ({"contract": "aurex.emet.qualification.v0"}, "UNKNOWN_CONTRACT_VERSION"),
    ],
)
def test_forged_or_invalid_requests_hold(overrides: dict[str, Any], reason: str) -> None:
    result = _decide(_request(**overrides))
    assert result.decision == "HOLD"
    assert reason in result.reasons
    assert result.authorization == "NONE"
    assert result.permitted_effect == "NONE"


def test_unknown_contract_is_unknown_state() -> None:
    result = _decide(_request(contract="aurex.emet.qualification.v0"))
    assert result.evidence_state == EvidenceState.UNKNOWN.value
    assert result.candidate_state == CandidateState.UNKNOWN.value


def test_untrusted_verifier_holds() -> None:
    registry = VerifierRegistry(
        (VerifierRegistration("verifier-1", "tenant-1", trusted=False),)
    )
    result = _decide(_request(), registry)
    assert result.decision == "HOLD"
    assert "UNTRUSTED_VERIFIER" in result.reasons


def test_revoked_verifier_holds() -> None:
    registry = VerifierRegistry(
        (VerifierRegistration("verifier-1", "tenant-1", trusted=True, revoked=True),)
    )
    result = _decide(_request(), registry)
    assert result.decision == "HOLD"
    assert "REVOKED_VERIFIER" in result.reasons


def test_tenant_scope_mismatch_holds() -> None:
    result = _decide(_request(), _registry(tenant_id="tenant-2"))
    assert result.decision == "HOLD"
    assert "VERIFIER_SCOPE_MISMATCH" in result.reasons


def test_missing_registration_holds() -> None:
    result = _decide(_request(verifier_id="verifier-unknown"), VerifierRegistry())
    assert result.decision == "HOLD"
    assert "MISSING_INDEPENDENT_VERIFIER" in result.reasons


def test_stale_evidence_holds() -> None:
    result = _decide(_request(evidence_observed_at=NOW - timedelta(hours=2)))
    assert result.decision == "HOLD"
    assert result.evidence_state == EvidenceState.STALE.value
    assert "STALE_EVIDENCE" in result.reasons


def test_future_clock_skew_holds() -> None:
    result = _decide(_request(evidence_observed_at=NOW + timedelta(minutes=10)))
    assert result.decision == "HOLD"
    assert "INVALID_CLOCK" in result.reasons


def test_test_evidence_must_pass() -> None:
    failed = replace(
        _request().test_results,
        status="FAILED",
        failed=1,
    )
    result = _decide(_request(test_results=failed))
    assert result.decision == "HOLD"
    assert "TEST_EVIDENCE_FAILED" in result.reasons


def test_test_evidence_must_be_issued_by_verifier() -> None:
    forged = replace(_request().test_results, issued_by="writer-1")
    result = _decide(_request(test_results=forged))
    assert result.decision == "HOLD"
    assert "TEST_EVIDENCE_UNTRUSTED" in result.reasons


def test_test_environment_mismatch_holds() -> None:
    forged = replace(_request().test_results, environment_fingerprint="env-other")
    result = _decide(_request(test_results=forged))
    assert result.decision == "HOLD"
    assert "TEST_ENVIRONMENT_MISMATCH" in result.reasons


def test_stale_test_evidence_holds() -> None:
    stale = replace(_request().test_results, executed_at=NOW - timedelta(hours=3))
    result = _decide(_request(test_results=stale))
    assert result.decision == "HOLD"
    assert "STALE_TEST_EVIDENCE" in result.reasons


def test_incomplete_dependency_coverage_holds() -> None:
    coverage = DependencyCoverage(complete=False, missing=("aurex/secret.py",))
    result = _decide(_request(dependency_coverage=coverage))
    assert result.decision == "HOLD"
    assert "INCOMPLETE_DEPENDENCY_COVERAGE" in result.reasons


def test_ambiguous_reconstruction_holds() -> None:
    coverage = DependencyCoverage(complete=True, ambiguous=("aurex/emet.py",))
    result = _decide(_request(dependency_coverage=coverage))
    assert result.decision == "HOLD"
    assert "AMBIGUOUS_RECONSTRUCTION" in result.reasons


@pytest.mark.parametrize("status", ["NOT_RUN", "UNAVAILABLE", "HOLD"])
def test_unexecuted_specialist_gate_holds(status: str) -> None:
    request = _request(
        required_specialists=("ghidra",),
        specialist_executions=(
            SpecialistEvidence("ghidra", status, input_digest=EVIDENCE_DIGEST),
        ),
    )
    result = _decide(request)
    assert result.decision == "HOLD"
    assert "SPECIALIST_GATE_UNSATISFIED" in result.reasons


def test_verified_specialist_gate_can_qualify() -> None:
    request = _request(
        required_specialists=("ghidra",),
        specialist_executions=(
            SpecialistEvidence(
                "ghidra", "OUTPUT_VERIFIED", EVIDENCE_DIGEST, OUTPUT_DIGEST
            ),
        ),
    )
    result = _decide(request)
    assert result.decision == "QUALIFIED"
    assert result.authorization == "NONE"


def test_result_digest_is_deterministic() -> None:
    first = _decide(_request())
    second = _decide(_request())
    assert first.digest == second.digest
    assert canonical_result_json(first) == canonical_result_json(second)


def test_identity_is_deterministic_and_distinguishes_candidates() -> None:
    assert qualification_identity(_request()) == qualification_identity(_request())
    assert qualification_identity(_request()) != qualification_identity(
        _request(candidate_sha="f" * 40)
    )


def test_request_payload_is_json_safe_and_complete() -> None:
    payload = request_payload(_request())
    assert payload["authorized_paths"] == [
        "aurex/emet.py",
        "tests/test_emet_qualification.py",
    ]
    assert payload["test_results"]["status"] == "PASSED"
    assert payload["lease"]["job_id"] == "job-1"


def test_event_payload_is_deterministic_and_never_authorizes() -> None:
    request = _request()
    result = _decide(request)
    qid = qualification_identity(request)
    first = event_payload(request, result, qualification_id=qid, occurred_at=NOW)
    second = event_payload(request, result, qualification_id=qid, occurred_at=NOW)
    assert first == second
    assert first["qualification_state"] == "QUALIFIED"
    assert first["authority_state"] == "NONE"
    assert first["permitted_effect"] == "NONE"
    assert first["qualification_id"] == qid


def test_invalid_inputs_raise() -> None:
    with pytest.raises(ValueError):
        qualify(_request(), _registry(), now=datetime(2026, 12, 18, 12, 0))
    with pytest.raises(ValueError):
        qualify(_request(), _registry(), now=NOW, max_age_seconds=-1)
    with pytest.raises(TypeError):
        qualify({"tenant_id": "tenant-1"}, _registry(), now=NOW)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        qualify(_request(), {}, now=NOW)  # type: ignore[arg-type]
