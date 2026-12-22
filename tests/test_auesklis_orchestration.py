"""Executable tests for AUESKLIS persistent orchestration.

All fixtures are synthetic, local and deterministic. Temporary SQLite databases
are used; there are no network calls, credentials, paid inference or sleeps.
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from aurex.auesklis import (
    AuesklisOrchestrator,
    BOUNDARY_NAME,
    JOB_KIND,
    PROBE_PARAMS,
    RETRY_ELIGIBLE_BOUNDARIES,
    OrchestrationError,
)
from aurex.database import get_job, list_evidence, list_jobs
from aurex.provider_recovery import (
    CircuitBreakerPolicy,
    CostModel,
    ProviderDescriptor,
    ProviderRecoveryManager,
    ProviderRecoveryPolicy,
)
from aurex.scriptor import AssignmentError

VALID_SHA = "a" * 40


class FakeDateTimeClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: int) -> None:
        self.now = self.now + timedelta(seconds=seconds)


class FakeMsClock:
    def __init__(self, now_ms: int = 0) -> None:
        self.now_ms = now_ms

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta_ms: int) -> None:
        self.now_ms += delta_ms


def _clock(seconds: int = 0) -> FakeDateTimeClock:
    base = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    return FakeDateTimeClock(base + timedelta(seconds=seconds))


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "task_id": "TASK-001",
        "writer_id": "writer-agent-7",
        "base_sha": VALID_SHA,
        "generation": 1,
        "paths": ["aurex/auesklis.py", "tests/test_auesklis_orchestration.py"],
        "retry": {"max_attempts": 2, "backoff_ms": 100},
    }
    payload.update(overrides)
    return payload


def _manager(
    *,
    providers: tuple[str, ...] = ("local-free",),
    policy_max_attempts: int = 2,
    descriptors: tuple[ProviderDescriptor, ...] = (),
    allow_paid: bool = False,
    circuit_policy: CircuitBreakerPolicy | None = None,
) -> ProviderRecoveryManager:
    return ProviderRecoveryManager(
        providers,
        providers=descriptors,
        policy=ProviderRecoveryPolicy(
            max_attempts=policy_max_attempts,
            base_delay_ms=100,
            max_delay_ms=1_000,
        ),
        circuit_policy=circuit_policy
        or CircuitBreakerPolicy(failure_threshold=10, recovery_timeout_ms=500),
        clock_ms=FakeMsClock(),
        allow_paid=allow_paid,
    )


def _orchestrator(tmp_path: Path, clock: FakeDateTimeClock) -> AuesklisOrchestrator:
    return AuesklisOrchestrator(str(tmp_path / "auesklis.sqlite"), clock=clock)


def _steps(orchestrator: AuesklisOrchestrator, task_id: str, generation: int) -> list[str]:
    return [item["step"] for item in orchestrator.list_checkpoints(task_id, generation)]


def test_persist_assignment_is_idempotent_conflict_safe_and_fixed_boundary(
    tmp_path: Path,
) -> None:
    clock = _clock()
    orchestrator = _orchestrator(tmp_path, clock)
    payload = _payload()

    first = orchestrator.persist_assignment(payload, provider="local-free")
    assert first["created"] is True
    assert first["assignment"]["base_sha"] == VALID_SHA
    assert first["assignment"]["generation"] == 1
    assert first["assignment"]["provider"] == "local-free"
    assert first["assignment"]["authority"] == "NONE"
    assert first["assignment"]["production"] == "HOLD"
    job = first["job"]
    assert job["state"] == "queued"
    assert job["kind"] == JOB_KIND
    assert job["params"] == {"probe": "sqlite_roundtrip_v1"}
    assert job["reservation_usd"] == 0.0

    second = orchestrator.persist_assignment(payload, provider="local-free")
    assert second["created"] is False
    assert second["job"]["id"] == job["id"]
    assert len(list_jobs(str(tmp_path / "auesklis.sqlite"))) == 1

    with pytest.raises(OrchestrationError) as conflict:
        orchestrator.persist_assignment(
            _payload(base_sha="b" * 40), provider="local-free"
        )
    assert conflict.value.code == "ASSIGNMENT_CONFLICT"
    with pytest.raises(OrchestrationError) as provider_conflict:
        orchestrator.persist_assignment(payload, provider="local-other")
    assert provider_conflict.value.code == "ASSIGNMENT_CONFLICT"
    assert len(list_jobs(str(tmp_path / "auesklis.sqlite"))) == 1

    with pytest.raises(AssignmentError) as command:
        orchestrator.persist_assignment(
            _payload(command="rm -rf /"), provider="local-free"
        )
    assert command.value.code == "UNKNOWN_FIELD"


def test_generation_lineage_binds_exact_base_sha_and_shrinking_paths(
    tmp_path: Path,
) -> None:
    clock = _clock()
    orchestrator = _orchestrator(tmp_path, clock)
    orchestrator.persist_assignment(_payload(), provider="local-free")

    next_generation = orchestrator.persist_assignment(
        _payload(generation=2, paths=["aurex/auesklis.py"]),
        provider="local-free",
    )
    assert next_generation["created"] is True
    assert next_generation["assignment"]["paths"] == ["aurex/auesklis.py"]

    with pytest.raises(OrchestrationError) as mismatch:
        orchestrator.persist_assignment(
            _payload(generation=2, base_sha="b" * 40, task_id="TASK-002"),
            provider="local-free",
        )
    assert mismatch.value.code == "PRIOR_GENERATION_REQUIRED"
    orchestrator.persist_assignment(
        _payload(task_id="TASK-002"), provider="local-free"
    )
    with pytest.raises(AssignmentError) as lineage:
        orchestrator.persist_assignment(
            _payload(generation=2, base_sha="b" * 40, task_id="TASK-002"),
            provider="local-free",
        )
    assert lineage.value.code == "ASSIGNMENT_LINEAGE_MISMATCH"
    with pytest.raises(OrchestrationError) as skipped:
        orchestrator.persist_assignment(
            _payload(generation=3, task_id="TASK-002"),
            provider="local-free",
        )
    assert skipped.value.code == "PRIOR_GENERATION_REQUIRED"
    with pytest.raises(AssignmentError) as expansion:
        orchestrator.persist_assignment(
            _payload(
                generation=2,
                paths=["aurex/auesklis.py", "aurex/provider_recovery.py"],
                task_id="TASK-002",
            ),
            provider="local-free",
        )
    assert expansion.value.code == "SCOPE_EXPANSION"


def test_concurrent_acquisition_has_one_winner_and_rejects_duplicates(
    tmp_path: Path,
) -> None:
    clock = _clock()
    orchestrator = _orchestrator(tmp_path, clock)
    orchestrator.persist_assignment(_payload(), provider="local-free")

    def attempt(index: int) -> tuple[str, str | None]:
        try:
            lease = orchestrator.acquire(
                "TASK-001", 1, f"worker-{index}", ttl_seconds=60
            )
            return "winner", str(lease["lease_token"])
        except OrchestrationError as error:
            return "rejected", error.code

    with ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(attempt, range(32)))

    winners = [value for kind, value in results if kind == "winner"]
    rejected = [value for kind, value in results if kind == "rejected"]
    assert len(winners) == 1
    assert len(rejected) == 31
    assert set(rejected) == {"DUPLICATE_ACQUISITION"}

    with pytest.raises(OrchestrationError) as duplicate:
        orchestrator.acquire("TASK-001", 1, "worker-late")
    assert duplicate.value.code == "DUPLICATE_ACQUISITION"
    assert _steps(orchestrator, "TASK-001", 1) == ["ACQUIRED"]


def test_checkpoints_are_durable_idempotent_and_conflict_safe(tmp_path: Path) -> None:
    clock = _clock()
    orchestrator = _orchestrator(tmp_path, clock)
    job_id = orchestrator.persist_assignment(
        _payload(), provider="local-free"
    )["job"]["id"]
    lease = orchestrator.acquire("TASK-001", 1, "worker-1")

    first = orchestrator.checkpoint(
        "TASK-001", 1, lease, "CUSTOM_STEP", {"value": 1}
    )
    again = orchestrator.checkpoint(
        "TASK-001", 1, lease, "CUSTOM_STEP", {"value": 1}
    )
    assert first["id"] == again["id"]
    assert first["job_id"] == job_id
    assert first["lease_generation"] == 1
    assert first["payload"] == {"value": 1}
    assert first["sha256"] == again["sha256"]

    with pytest.raises(OrchestrationError) as conflict:
        orchestrator.checkpoint(
            "TASK-001", 1, lease, "CUSTOM_STEP", {"value": 2}
        )
    assert conflict.value.code == "CHECKPOINT_CONFLICT"
    with pytest.raises(OrchestrationError) as invalid:
        orchestrator.checkpoint("TASK-001", 1, lease, "bad step", {})
    assert invalid.value.code == "INVALID_CHECKPOINT"


def test_real_sqlite_roundtrip_end_to_end_restart_replays_without_duplicate_effect(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    persisted = orchestrator.persist_assignment(
        _payload(task_id="TASK-E2E"), provider="local-free"
    )
    job_id = persisted["job"]["id"]
    lease = orchestrator.acquire(
        "TASK-E2E", 1, "worker-1", ttl_seconds=60
    )
    assert lease["lease_generation"] == 1

    executed = orchestrator.execute_claimed(
        "TASK-E2E", 1, lease, _manager()
    )
    assert executed["status"] == "SUCCEEDED"
    assert executed["executed"] is True
    observation = executed["observation"]
    assert observation["base_sha"] == VALID_SHA
    assert observation["task_id"] == "TASK-E2E"
    assert observation["generation"] == 1
    assert observation["boundary"] == "offline_probe_sqlite_roundtrip_v1"
    assert observation["probe"]["executed"] is True
    assert observation["probe"]["passed"] is True
    assert observation["probe"]["verification"] == "NOT VERIFIED"
    assert observation["verification"] == "NOT VERIFIED"
    assert observation["authority"] == "NONE"
    assert observation["production"] == "HOLD"
    assert observation["provider_decision"]["action"] == "ALLOW"

    finalized = orchestrator.finalize_claimed("TASK-E2E", 1, lease, executed)
    evidence_id = finalized["evidence_id"]
    assert finalized["status"] == "SUCCEEDED"
    assert finalized["verification"] == "UNVERIFIED"
    assert finalized["authority"] == "NONE"
    assert finalized["production"] == "HOLD"

    evidence = list_evidence(str(db))
    assert len(evidence) == 1
    assert evidence[0]["id"] == evidence_id
    assert evidence[0]["sha256"] == finalized["observation_sha256"]
    assert evidence[0]["verification_status"] == "UNVERIFIED"
    assert evidence[0]["integrity_status"] == "RECORDED"
    assert evidence[0]["capability_id"] == "regression_scan"
    assert evidence[0]["kind"] == "offline_probe"
    stored = get_job(str(db), job_id)
    assert stored is not None
    assert stored["state"] == "succeeded"
    assert stored["evidence_id"] == evidence_id
    assert stored["result"]["observation"] == observation

    steps = _steps(orchestrator, "TASK-E2E", 1)
    assert steps == [
        "ACQUIRED",
        "PROVIDER_PREFLIGHT",
        "EXECUTION_STARTED",
        "ATTEMPT_1_EXECUTION_COMPLETED",
        "ATTEMPT_1_PROVIDER_DECISION",
    ]

    clock.advance(3_600)
    restarted = AuesklisOrchestrator(str(db), clock=clock)
    called = False

    def must_not_execute(_params: dict[str, object]) -> dict[str, object]:
        nonlocal called
        called = True
        raise AssertionError("completed assignment must not execute again")

    replay = restarted.run_assignment(
        "TASK-E2E",
        1,
        "worker-2",
        _manager(),
        ttl_seconds=60,
        executor=must_not_execute,
    )
    assert called is False
    assert replay["replayed"] is True
    assert replay["executed"] is False
    assert replay["status"] == "SUCCEEDED"
    assert replay["evidence_id"] == evidence_id
    assert len(list_evidence(str(db))) == 1
    assert _steps(restarted, "TASK-E2E", 1) == steps

    with pytest.raises(OrchestrationError) as stale:
        restarted.finalize_claimed("TASK-E2E", 1, lease, executed)
    assert stale.value.code == "STALE_WORKER"
    assert len(list_evidence(str(db))) == 1

    status = restarted.status("TASK-E2E", 1)
    assert status["state"] == "succeeded"
    assert status["execution"] == "confirmed"
    assert status["outcome"] == "CONFIRMED"
    assert status["verification"] == "UNVERIFIED"
    assert status["authority"] == "NONE"
    assert status["production"] == "HOLD"
    assert status["evidence"]["id"] == evidence_id


def test_provider_hold_is_preserved_without_execution_or_evidence(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    orchestrator.persist_assignment(
        _payload(task_id="TASK-HOLD"), provider="paid-provider"
    )
    lease = orchestrator.acquire("TASK-HOLD", 1, "worker-1")
    manager = _manager(
        providers=("paid-provider",),
        descriptors=(
            ProviderDescriptor(provider_id="paid-provider", cost_model=CostModel.PAID),
        ),
        allow_paid=False,
    )
    called: list[dict[str, object]] = []

    def must_not_run(params: dict[str, object]) -> dict[str, object]:
        called.append(params)
        raise AssertionError("provider HOLD must not execute")

    result = orchestrator.execute_claimed(
        "TASK-HOLD", 1, lease, manager, executor=must_not_run
    )
    assert called == []
    assert result["status"] == "HOLD"
    assert result["executed"] is False
    assert result["observation"] is None
    assert result["error_kind"] == "PROVIDER_HOLD"
    assert result["provider_decision"]["action"] == "HOLD"
    assert result["provider_decision"]["reason"] == "PAID_PROVIDER_NOT_AUTHORIZED"
    assert result["provider_decision"]["authority"] == "NONE"
    assert result["provider_decision"]["production"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"

    job = get_job(str(db), lease["id"])
    assert job is not None
    assert job["state"] == "failed"
    assert json.loads(job["error_json"]) == {"kind": "PROVIDER_HOLD"}
    assert list_evidence(str(db)) == []
    steps = _steps(orchestrator, "TASK-HOLD", 1)
    assert "EXECUTION_STARTED" not in steps
    assert steps[-1] == "PROVIDER_HOLD"

    status = orchestrator.status("TASK-HOLD", 1)
    assert status["state"] == "failed"
    assert status["execution"] == "hold"
    assert status["outcome"] == "PROVIDER_HOLD"
    assert status["provider_decision"]["action"] == "HOLD"
    assert status["verification"] == "UNVERIFIED"
    assert status["authority"] == "NONE"
    assert status["production"] == "HOLD"


def test_provider_failure_keeps_bounded_retry_decisions_and_ends_in_hold(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    orchestrator.persist_assignment(
        _payload(task_id="TASK-PROVIDER-FAIL"), provider="local-free"
    )
    lease = orchestrator.acquire("TASK-PROVIDER-FAIL", 1, "worker-1")
    calls = 0

    def failing(_params: dict[str, object]) -> dict[str, object]:
        nonlocal calls
        calls += 1
        raise ConnectionError("synthetic-transport-failure")

    result = orchestrator.execute_claimed(
        "TASK-PROVIDER-FAIL", 1, lease, _manager(policy_max_attempts=2), executor=failing
    )
    assert calls == 2
    assert result["status"] == "HOLD"
    assert result["executed"] is False
    assert result["observation"] is None
    assert result["attempts"] == 2
    assert result["error_kind"] == "RETRY_BUDGET_EXHAUSTED"
    assert len(result["retry_decisions"]) == 1
    first_retry = result["retry_decisions"][0]
    assert first_retry["action"] == "RETRY"
    assert first_retry["failure"] == "TRANSPORT_UNAVAILABLE"
    assert first_retry["retry_attempt"] == 1
    assert first_retry["delay_ms"] == 100
    assert result["provider_decision"]["action"] == "HOLD"
    assert result["provider_decision"]["reason"] == "RETRY_BUDGET_EXHAUSTED"
    assert result["provider_decision"]["retry_attempt"] == 2
    assert list_evidence(str(db)) == []

    job = get_job(str(db), lease["id"])
    assert job is not None
    assert job["state"] == "failed"
    assert json.loads(job["error_json"]) == {"kind": "RETRY_BUDGET_EXHAUSTED"}
    steps = _steps(orchestrator, "TASK-PROVIDER-FAIL", 1)
    assert "ATTEMPT_1_FAILED" in steps
    assert "ATTEMPT_1_PROVIDER_DECISION" in steps
    assert "ATTEMPT_2_FAILED" in steps
    assert "ATTEMPT_2_PROVIDER_DECISION" in steps
    assert steps[-1] == "PROVIDER_HOLD"


def test_stale_worker_is_rejected_after_expired_lease_takeover(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    orchestrator.persist_assignment(
        _payload(task_id="TASK-TAKEOVER"), provider="local-free"
    )
    old_lease = orchestrator.acquire(
        "TASK-TAKEOVER", 1, "worker-old", ttl_seconds=10
    )
    old_execution = orchestrator.execute_claimed(
        "TASK-TAKEOVER", 1, old_lease, _manager()
    )
    assert old_execution["status"] == "SUCCEEDED"

    clock.advance(11)
    new_lease = orchestrator.acquire(
        "TASK-TAKEOVER", 1, "worker-new", ttl_seconds=10
    )
    assert new_lease["lease_generation"] == old_lease["lease_generation"] + 1
    assert new_lease["lease_token"] != old_lease["lease_token"]

    with pytest.raises(OrchestrationError) as stale_checkpoint:
        orchestrator.checkpoint(
            "TASK-TAKEOVER", 1, old_lease, "STALE_STEP", {"attempt": 1}
        )
    assert stale_checkpoint.value.code == "STALE_WORKER"
    with pytest.raises(OrchestrationError) as stale_finalize:
        orchestrator.finalize_claimed(
            "TASK-TAKEOVER", 1, old_lease, old_execution
        )
    assert stale_finalize.value.code == "STALE_WORKER"
    assert list_evidence(str(db)) == []

    new_execution = orchestrator.execute_claimed(
        "TASK-TAKEOVER", 1, new_lease, _manager()
    )
    finalized = orchestrator.finalize_claimed(
        "TASK-TAKEOVER", 1, new_lease, new_execution
    )
    assert finalized["status"] == "SUCCEEDED"
    evidence = list_evidence(str(db))
    assert len(evidence) == 1
    assert evidence[0]["id"] == finalized["evidence_id"]
    assert get_job(str(db), old_lease["id"])["state"] == "succeeded"


def test_cancellation_fences_running_worker_and_records_no_evidence(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    orchestrator.persist_assignment(
        _payload(task_id="TASK-CANCEL"), provider="local-free"
    )
    lease = orchestrator.acquire("TASK-CANCEL", 1, "worker-1")
    execution = orchestrator.execute_claimed(
        "TASK-CANCEL", 1, lease, _manager()
    )

    cancelled = orchestrator.cancel_assignment("TASK-CANCEL", 1)
    assert cancelled["state"] == "cancelled"
    assert cancelled["lease_token"] is None
    assert cancelled["lease_expires_at"] is None
    assert cancelled["lease_generation"] == lease["lease_generation"] + 1

    with pytest.raises(OrchestrationError) as stale_checkpoint:
        orchestrator.checkpoint("TASK-CANCEL", 1, lease, "AFTER_CANCEL", {})
    assert stale_checkpoint.value.code == "STALE_WORKER"
    with pytest.raises(OrchestrationError) as stale_finalize:
        orchestrator.finalize_claimed("TASK-CANCEL", 1, lease, execution)
    assert stale_finalize.value.code == "STALE_WORKER"
    assert list_evidence(str(db)) == []
    assert get_job(str(db), lease["id"])["state"] == "cancelled"
    with pytest.raises(OrchestrationError) as not_acquirable:
        orchestrator.acquire("TASK-CANCEL", 1, "worker-2")
    assert not_acquirable.value.code == "ASSIGNMENT_NOT_ACQUIRABLE"
    status = orchestrator.status("TASK-CANCEL", 1)
    assert status["execution"] == "cancelled"
    assert status["outcome"] == "CANCELLED"
    assert status["verification"] == "UNVERIFIED"


def test_expired_lease_is_explicitly_stale_then_recovered_failed_without_evidence(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    orchestrator.persist_assignment(
        _payload(task_id="TASK-EXPIRY"), provider="local-free"
    )
    lease = orchestrator.acquire("TASK-EXPIRY", 1, "worker-1", ttl_seconds=10)
    execution = orchestrator.execute_claimed(
        "TASK-EXPIRY", 1, lease, _manager()
    )
    clock.advance(11)

    before = orchestrator.status("TASK-EXPIRY", 1)
    assert before["state"] == "running"
    assert before["execution"] == "stale"
    assert before["outcome"] == "UNKNOWN"
    assert before["verification"] == "UNVERIFIED"
    assert before["authority"] == "NONE"
    assert before["production"] == "HOLD"

    assert orchestrator.recover_expired() >= 1
    job = get_job(str(db), lease["id"])
    assert job is not None
    assert job["state"] == "failed"
    assert json.loads(job["error_json"]) == {"kind": "LEASE_EXPIRED"}
    assert job["lease_token"] is None
    assert job["lease_expires_at"] is None
    assert list_evidence(str(db)) == []

    with pytest.raises(OrchestrationError) as stale_finalize:
        orchestrator.finalize_claimed("TASK-EXPIRY", 1, lease, execution)
    assert stale_finalize.value.code == "STALE_WORKER"
    after = orchestrator.status("TASK-EXPIRY", 1)
    assert after["state"] == "failed"
    assert after["execution"] == "failed"
    assert after["outcome"] == "LEASE_EXPIRED"
    assert after["verification"] == "UNVERIFIED"


def test_interrupted_execution_preserves_checkpoints_and_never_becomes_success(
    tmp_path: Path,
) -> None:
    db = tmp_path / "auesklis.sqlite"
    clock = _clock()
    orchestrator = AuesklisOrchestrator(str(db), clock=clock)
    orchestrator.persist_assignment(
        _payload(task_id="TASK-INTERRUPTED"), provider="local-free"
    )
    lease = orchestrator.acquire(
        "TASK-INTERRUPTED", 1, "worker-crash", ttl_seconds=10
    )

    def interrupted(_params: dict[str, object]) -> dict[str, object]:
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        orchestrator.execute_claimed(
            "TASK-INTERRUPTED", 1, lease, _manager(), executor=interrupted
        )
    assert get_job(str(db), lease["id"])["state"] == "running"
    assert list_evidence(str(db)) == []
    durable_steps = _steps(orchestrator, "TASK-INTERRUPTED", 1)
    assert durable_steps == ["ACQUIRED", "PROVIDER_PREFLIGHT", "EXECUTION_STARTED"]

    clock.advance(11)
    restarted = AuesklisOrchestrator(str(db), clock=clock)
    assert restarted.status("TASK-INTERRUPTED", 1)["execution"] == "stale"
    assert restarted.recover_expired() >= 1
    recovered = restarted.status("TASK-INTERRUPTED", 1)
    assert recovered["state"] == "failed"
    assert recovered["outcome"] == "LEASE_EXPIRED"
    assert recovered["verification"] == "UNVERIFIED"
    assert _steps(restarted, "TASK-INTERRUPTED", 1) == durable_steps
    assert list_evidence(str(db)) == []

    called = False

    def must_not_retry(_params: dict[str, object]) -> dict[str, object]:
        nonlocal called
        called = True
        raise AssertionError("interrupted assignment must not auto-retry")

    with pytest.raises(OrchestrationError) as not_acquirable:
        restarted.run_assignment(
            "TASK-INTERRUPTED",
            1,
            "worker-new",
            _manager(),
            executor=must_not_retry,
        )
    assert not_acquirable.value.code == "ASSIGNMENT_NOT_ACQUIRABLE"
    assert called is False
    assert list_evidence(str(db)) == []


def test_unknown_assignment_status_is_explicit(tmp_path: Path) -> None:
    clock = _clock()
    orchestrator = _orchestrator(tmp_path, clock)
    status = orchestrator.status("MISSING", 1)
    assert status["state"] == "UNKNOWN"
    assert status["execution"] == "unknown"
    assert status["outcome"] == "UNKNOWN"
    assert status["verification"] == "UNVERIFIED"
    assert status["authority"] == "NONE"
    assert status["production"] == "HOLD"
    assert status["assignment"] is None
    assert status["job"] is None


def test_only_fixed_nonfinancial_offline_boundary_is_retry_eligible() -> None:
    assert BOUNDARY_NAME == "offline_probe_sqlite_roundtrip_v1"
    assert dict(PROBE_PARAMS) == {"probe": "sqlite_roundtrip_v1"}
    assert RETRY_ELIGIBLE_BOUNDARIES == frozenset({BOUNDARY_NAME})
    assert "financial" not in BOUNDARY_NAME
