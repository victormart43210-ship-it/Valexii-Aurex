"""End-to-end SCRIPTOR -> AUESKLIS -> REA -> EMET persistence and replay tests."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aurex.ascension import (
    AscensionError,
    CandidateAnalysis,
    analyze_candidate_paths,
    replay_qualification_slice,
    run_qualification_slice,
)
from aurex.emet import (
    TestEvidence,
    VerifierRegistration,
    VerifierRegistry,
    qualify,
)
from aurex.emet_store import EmetStore, EmetStoreError
from aurex.evidence_kernel import digest

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
BASE_SHA = "a" * 40
CANDIDATE_SHA = "b" * 40
RESULTS_DIGEST = "d" * 64
ENV_FP = "env-test-1"


def _registry(*, revoked: bool = False) -> VerifierRegistry:
    return VerifierRegistry(
        (
            VerifierRegistration(
                "verifier-1", "local-tenant", trusted=True, revoked=revoked
            ),
        )
    )


def _test_evidence(**overrides: Any) -> TestEvidence:
    base = TestEvidence(
        required_suite=("tests/test_emet_integration.py",),
        status="PASSED",
        passed=9,
        failed=0,
        issued_by="verifier-1",
        environment_fingerprint=ENV_FP,
        results_digest=RESULTS_DIGEST,
        executed_at=NOW - timedelta(seconds=10),
    )
    return replace(base, **overrides)


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "task_id": "TASK-001",
        "writer_id": "writer-1",
        "base_sha": BASE_SHA,
        "generation": 1,
        "paths": ["aurex/emet.py"],
        "retry": {"max_attempts": 1, "backoff_ms": 0},
    }
    payload.update(overrides)
    return payload


def _analysis(*, complete: bool = True, ambiguous: tuple[str, ...] = ()) -> CandidateAnalysis:
    return CandidateAnalysis(
        complete=complete,
        digest=digest({"candidate_sha": CANDIDATE_SHA, "complete": complete}),
        ambiguous=ambiguous,
    )


def _run(
    db_path: Path,
    *,
    changed_paths: tuple[str, ...] = ("aurex/emet.py",),
    test_results: TestEvidence | None = None,
    candidate_analysis: CandidateAnalysis | None = None,
    repo_root: Path | None = None,
    registry: VerifierRegistry | None = None,
    verifier_id: str = "verifier-1",
    execution=None,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return run_qualification_slice(
        str(db_path),
        payload or _payload(),
        verifier_registry=registry or _registry(),
        verifier_id=verifier_id,
        candidate_sha=CANDIDATE_SHA,
        changed_paths=changed_paths,
        test_results=test_results or _test_evidence(),
        now=NOW,
        repo_root=repo_root,
        candidate_analysis=candidate_analysis,
        executor=execution,
    )


def test_end_to_end_qualified_persisted_and_replayable(tmp_path: Path) -> None:
    db_path = tmp_path / "slice.sqlite"
    outcome = _run(db_path, candidate_analysis=_analysis())
    assert outcome["decision"] == "QUALIFIED"
    assert outcome["authorization"] == "NONE"
    assert outcome["production"] == "HOLD"
    assert outcome["execution"]["status"] == "SUCCEEDED"
    assert outcome["replay_count"] == 1

    store = EmetStore(str(db_path))
    qualifications = store.find("local-tenant", "TASK-001", 1)
    assert len(qualifications) == 1
    assert qualifications[0].authorization == "NONE"
    assert qualifications[0].permitted_effect == "NONE"

    replayed = replay_qualification_slice(
        str(db_path),
        tenant_id="local-tenant",
        assignment_id="TASK-001",
        assignment_generation=1,
    )
    assert replayed["authorization"] == "NONE"
    assert replayed["production"] == "HOLD"
    assert len(replayed["qualifications"]) == 1
    events = replayed["qualifications"][0]["events"]
    assert len(events) == 1
    assert events[0]["qualification_state"] == "QUALIFIED"
    assert events[0]["authority_state"] == "NONE"
    assert events[0]["permitted_effect"] == "NONE"


def test_duplicate_submission_replays_without_duplicate_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "slice.sqlite"
    first = _run(db_path, candidate_analysis=_analysis())
    second = _run(db_path, candidate_analysis=_analysis())
    assert first["decision"] == "QUALIFIED"
    assert second["decision"] == "QUALIFIED"
    assert second["execution"]["replayed"] is True
    assert second["qualification_id"] == first["qualification_id"]
    assert second["replay_count"] == 1

    store = EmetStore(str(db_path))
    assert len(store.find("local-tenant", "TASK-001", 1)) == 1
    assert len(store.events(first["qualification_id"])) == 1
    assert len(store.replay()) == 1


def test_conflicting_assignment_holds_without_execution(tmp_path: Path) -> None:
    db_path = tmp_path / "slice.sqlite"
    _run(db_path, candidate_analysis=_analysis())
    conflicting = _run(
        db_path,
        candidate_analysis=_analysis(),
        payload=_payload(paths=["aurex/other.py"]),
        changed_paths=("aurex/other.py",),
    )
    assert conflicting["decision"] == "HOLD"
    assert conflicting["reasons"] == ["ASSIGNMENT_CONFLICT"]
    assert conflicting["execution"] is None
    assert conflicting["authorization"] == "NONE"


def test_failed_execution_holds_and_is_persisted(tmp_path: Path) -> None:
    db_path = tmp_path / "slice.sqlite"

    def failing_executor(params: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("synthetic failure")

    outcome = _run(
        db_path,
        candidate_analysis=_analysis(),
        execution=failing_executor,
    )
    assert outcome["decision"] == "HOLD"
    assert "EXECUTION_NOT_SUCCESSFUL" in outcome["reasons"]
    assert outcome["authorization"] == "NONE"
    store = EmetStore(str(db_path))
    assert len(store.find("local-tenant", "TASK-001", 1)) == 1


def test_untrusted_test_evidence_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(),
        test_results=_test_evidence(issued_by="writer-1"),
    )
    assert outcome["decision"] == "HOLD"
    assert "TEST_EVIDENCE_UNTRUSTED" in outcome["reasons"]


def test_failed_test_evidence_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(),
        test_results=_test_evidence(status="FAILED", failed=1),
    )
    assert outcome["decision"] == "HOLD"
    assert "TEST_EVIDENCE_FAILED" in outcome["reasons"]


def test_revoked_verifier_holds_even_with_good_execution(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(),
        registry=_registry(revoked=True),
    )
    assert outcome["decision"] == "HOLD"
    assert "REVOKED_VERIFIER" in outcome["reasons"]


def test_self_verification_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(),
        verifier_id="writer-1",
    )
    assert outcome["decision"] == "HOLD"
    assert "WRITER_VERIFIER_COLLISION" in outcome["reasons"]


def test_missing_rea_analysis_holds(tmp_path: Path) -> None:
    outcome = _run(tmp_path / "slice.sqlite")
    assert outcome["decision"] == "HOLD"
    assert "INCOMPLETE_DEPENDENCY_COVERAGE" in outcome["reasons"]


def test_ambiguous_rea_evidence_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(complete=False, ambiguous=("aurex/emet.py:x",)),
    )
    assert outcome["decision"] == "HOLD"
    assert "AMBIGUOUS_RECONSTRUCTION" in outcome["reasons"]


def test_unauthorized_changed_path_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(),
        changed_paths=("aurex/secret.py",),
    )
    assert outcome["decision"] == "HOLD"
    assert "UNAUTHORIZED_PATH" in outcome["reasons"]


def test_store_rejects_conflicting_replay(tmp_path: Path) -> None:
    from aurex.emet import QualificationRequest

    db_path = tmp_path / "store.sqlite"
    store = EmetStore(str(db_path))
    request = QualificationRequest(
        tenant_id="local-tenant",
        assignment_id="TASK-002",
        assignment_generation=1,
        evidence_generation=1,
        writer_id="writer-1",
        verifier_id="verifier-1",
        verification_issuer_id="verifier-1",
        base_sha=BASE_SHA,
        candidate_sha=CANDIDATE_SHA,
        evidence_candidate_sha=CANDIDATE_SHA,
        authorized_paths=("aurex/emet.py",),
        changed_paths=("aurex/emet.py",),
        evidence_digest="f" * 64,
        evidence_observed_at=NOW,
        test_environment_fingerprint=ENV_FP,
        test_results=_test_evidence(),
        lease=None,
        dependency_coverage=None,
    )
    held = qualify(request, _registry(), now=NOW)
    stored = store.record(request, held, recorded_at=NOW)
    assert stored.decision == "HOLD"
    changed = replace(request, worktree_dirty=True)
    with pytest.raises(EmetStoreError):
        store.record(changed, qualify(changed, _registry(), now=NOW), recorded_at=NOW)


def _git_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "aurex").mkdir()
    (repo / "aurex" / "emet.py").write_text(
        "import os\n\n\ndef f() -> int:\n    return 1\n", encoding="utf-8"
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo).decode().strip()
    return repo, sha


def test_analyze_candidate_paths_reads_exact_git_blob(tmp_path: Path) -> None:
    repo, sha = _git_repo(tmp_path)
    analysis = analyze_candidate_paths(repo, sha, ("aurex/emet.py",))
    assert analysis.complete is True
    assert analysis.missing == ()
    assert analysis.ambiguous == ()
    assert len(analysis.digest) == 64

    missing = analyze_candidate_paths(repo, sha, ("aurex/missing.py",))
    assert missing.complete is False
    assert "aurex/missing.py" in missing.missing
    assert missing.digest != analysis.digest


def test_analyze_candidate_paths_rejects_traversal(tmp_path: Path) -> None:
    repo, sha = _git_repo(tmp_path)
    for bad in ("../escape.py", "/etc/passwd", "aurex//emet.py", "aurex/./emet.py"):
        with pytest.raises(AscensionError):
            analyze_candidate_paths(repo, sha, (bad,))
    with pytest.raises(AscensionError):
        analyze_candidate_paths(repo, "not-a-sha", ("aurex/emet.py",))


def test_end_to_end_with_real_rea_git_evidence(tmp_path: Path) -> None:
    repo, sha = _git_repo(tmp_path)
    db_path = tmp_path / "real.sqlite"
    payload = _payload(base_sha=sha)
    outcome = run_qualification_slice(
        str(db_path),
        payload,
        verifier_registry=_registry(),
        verifier_id="verifier-1",
        candidate_sha=sha,
        changed_paths=("aurex/emet.py",),
        test_results=_test_evidence(),
        now=NOW,
        repo_root=repo,
    )
    assert outcome["decision"] == "QUALIFIED"
    assert outcome["reasons"] == []
    assert outcome["candidate_analysis"]["complete"] is True
    assert outcome["authorization"] == "NONE"
    assert outcome["production"] == "HOLD"
    assert outcome["event"]["authority_state"] == "NONE"


def test_invalid_or_unpersistable_assignment_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=_analysis(),
        payload=_payload(generation=2),
    )
    assert outcome["decision"] == "HOLD"
    assert outcome["reasons"] == ["PRIOR_GENERATION_REQUIRED"]
    assert outcome["authorization"] == "NONE"
    assert outcome["execution"] is None


def test_incomplete_rea_analysis_holds(tmp_path: Path) -> None:
    outcome = _run(
        tmp_path / "slice.sqlite",
        candidate_analysis=CandidateAnalysis(complete=False, digest="1" * 64),
    )
    assert outcome["decision"] == "HOLD"
    assert "INCOMPLETE_DEPENDENCY_COVERAGE" in outcome["reasons"]
