"""Executable regression tests for AUESKLIS provider recovery.

All provider outcomes are synthetic and structured. No network, credentials,
sleeps, or live providers are used.
"""

from __future__ import annotations

from typing import cast

import pytest

from aurex.provider_recovery import (
    CandidateProgress,
    CircuitBreaker,
    CircuitBreakerPolicy,
    CircuitState,
    ConnectivityState,
    CostModel,
    ExecutionStatus,
    FailureKind,
    FailureLayer,
    ProviderDescriptor,
    ProviderErrorEvent,
    ProviderRecoveryError,
    ProviderRecoveryManager,
    ProviderRecoveryPolicy,
    ProviderStatus,
    RecoveryAction,
    StructuredExecutionOutcome,
    WorkloadState,
    classify_error_code,
    classify_exception,
    classify_failure,
    classify_http_status,
    classify_outcome,
    deterministic_backoff_delay_ms,
    status_from_failure,
)
from aurex.scriptor import RetryPolicy, validate_assignment


class FakeClock:
    def __init__(self, now_ms: int = 0) -> None:
        self.now_ms = now_ms

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta_ms: int) -> None:
        self.now_ms += delta_ms


def _manager(
    *,
    providers: tuple[str, ...] = ("local-free", "local-other"),
    clock: FakeClock | None = None,
    policy: ProviderRecoveryPolicy | None = None,
    circuit_policy: CircuitBreakerPolicy | None = None,
    descriptors: tuple[ProviderDescriptor, ...] = (),
    allow_paid: bool = False,
) -> ProviderRecoveryManager:
    return ProviderRecoveryManager(
        providers,
        providers=descriptors,
        policy=policy or ProviderRecoveryPolicy(max_attempts=3, base_delay_ms=100, max_delay_ms=1000),
        circuit_policy=circuit_policy or CircuitBreakerPolicy(failure_threshold=3, recovery_timeout_ms=500),
        clock_ms=clock or FakeClock(),
        allow_paid=allow_paid,
    )


def _assert_rejected(callable_, code: str) -> None:
    with pytest.raises(ProviderRecoveryError) as excinfo:
        callable_()
    assert excinfo.value.code == code


# --- Typed classification -------------------------------------------------


@pytest.mark.parametrize(
    "status,kind,layer,retryable",
    [
        (401, FailureKind.AUTHENTICATION_FAILURE, FailureLayer.AUTHENTICATION, False),
        (403, FailureKind.AUTHENTICATION_FAILURE, FailureLayer.AUTHENTICATION, False),
        (408, FailureKind.TIMEOUT, FailureLayer.TRANSPORT, True),
        (429, FailureKind.RATE_LIMITED, FailureLayer.WORKLOAD, True),
        (503, FailureKind.SERVICE_UNAVAILABLE, FailureLayer.WORKLOAD, True),
        (404, FailureKind.WORKLOAD_NOT_READY, FailureLayer.WORKLOAD, False),
        (500, FailureKind.UNKNOWN, FailureLayer.UNKNOWN, False),
    ],
)
def test_http_status_classification_is_typed(
    status: int, kind: FailureKind, layer: FailureLayer, retryable: bool
) -> None:
    classification = classify_http_status(status)
    assert classification.kind is kind
    assert classification.layer is layer
    assert classification.retryable is retryable
    assert classification.qualified is (kind is not FailureKind.UNKNOWN)


def test_unknown_status_remains_unqualified() -> None:
    classification = classify_http_status(599)
    assert classification.kind is FailureKind.UNKNOWN
    assert classification.qualified is False
    assert classification.retryable is False


@pytest.mark.parametrize(
    "code,kind",
    [
        ("AUTHENTICATION_FAILURE", FailureKind.AUTHENTICATION_FAILURE),
        ("invalid_credential", FailureKind.AUTHENTICATION_FAILURE),
        ("RATE_LIMITED", FailureKind.RATE_LIMITED),
        ("SERVICE_UNAVAILABLE", FailureKind.SERVICE_UNAVAILABLE),
        ("TIMEOUT", FailureKind.TIMEOUT),
        ("CONNECTION_REFUSED", FailureKind.TRANSPORT_UNAVAILABLE),
        ("MODEL_UNAVAILABLE", FailureKind.WORKLOAD_NOT_READY),
        ("RESOURCE_EXHAUSTED", FailureKind.RESOURCE_EXHAUSTED),
        ("SOMETHING_NEW", FailureKind.UNKNOWN),
    ],
)
def test_error_code_classification_is_structured(code: str, kind: FailureKind) -> None:
    assert classify_error_code(code).kind is kind


def test_conflicting_status_and_code_are_rejected() -> None:
    _assert_rejected(
        lambda: classify_failure(http_status=401, error_code="TIMEOUT"),
        "CONFLICTING_ERROR_SIGNAL",
    )


def test_unknown_status_with_known_code_uses_known_code() -> None:
    assert classify_failure(http_status=500, error_code="TIMEOUT").kind is FailureKind.TIMEOUT
    assert classify_failure(http_status=500, error_code="UNKNOWN").kind is FailureKind.UNKNOWN


def test_timeout_preserves_candidate_progress_flag() -> None:
    classification = classify_failure(http_status=408)
    assert classification.kind is FailureKind.TIMEOUT
    assert classification.preserve_candidate_progress is True


def test_transport_connectivity_is_separate_from_workload_readiness() -> None:
    connected_not_ready = ProviderStatus(
        provider="local-free",
        connectivity=ConnectivityState.CONNECTED,
        readiness=WorkloadState.NOT_READY,
    )
    unreachable = ProviderStatus(
        provider="local-free",
        connectivity=ConnectivityState.UNREACHABLE,
        readiness=WorkloadState.UNKNOWN,
    )
    assert connected_not_ready.connectivity is ConnectivityState.CONNECTED
    assert connected_not_ready.readiness is WorkloadState.NOT_READY
    assert connected_not_ready.available is False
    assert unreachable.available is False
    _assert_rejected(
        lambda: ProviderStatus(
            provider="local-free",
            connectivity=ConnectivityState.UNREACHABLE,
            readiness=WorkloadState.READY,
        ),
        "INVALID_PROVIDER_STATUS",
    )


def test_status_from_failure_keeps_transport_and_workload_distinct() -> None:
    transport = status_from_failure("local-free", classify_http_status(503))
    assert transport.connectivity is ConnectivityState.CONNECTED
    assert transport.readiness is WorkloadState.NOT_READY

    offline = status_from_failure("local-free", classify_error_code("CONNECTION_REFUSED"))
    assert offline.connectivity is ConnectivityState.UNREACHABLE
    assert offline.readiness is WorkloadState.UNKNOWN


def test_structured_exception_classification_ignores_exception_text() -> None:
    assert classify_exception(TimeoutError("unauthorized")).kind is FailureKind.TIMEOUT
    assert classify_exception(ConnectionRefusedError("authentication failed")).kind is (
        FailureKind.TRANSPORT_UNAVAILABLE
    )
    assert classify_exception(MemoryError()).kind is FailureKind.RESOURCE_EXHAUSTED
    assert classify_exception(RuntimeError("unauthorized")).kind is FailureKind.UNKNOWN

    class ProviderCodeError(RuntimeError):
        def __init__(self, code: str) -> None:
            super().__init__(code)
            self.code = code

    assert classify_exception(ProviderCodeError("AUTHENTICATION_FAILURE")).kind is (
        FailureKind.AUTHENTICATION_FAILURE
    )
    assert classify_exception(ProviderCodeError("NOT_A_REAL_CODE")).kind is FailureKind.UNKNOWN


# --- CRITICAL regression: logs are not error classification ----------------


@pytest.mark.parametrize(
    "log_line",
    [
        "unauthorized",
        "invalid credential",
        "authentication failed",
        "ERROR: invalid credential for provider",
    ],
)
def test_successful_execution_with_security_log_text_is_not_authentication_failure(
    log_line: str,
) -> None:
    manager = _manager()
    outcome = StructuredExecutionOutcome(
        provider="local-free",
        exit_code=0,
        logs=(f"SCRIPTOR assignment completed: {log_line}", "tests passed"),
    )
    disposition = manager.observe_outcome(outcome)
    assert disposition.status is ExecutionStatus.SUCCESS
    assert disposition.failure is None
    assert disposition.decision.action is RecoveryAction.ALLOW
    snapshot = manager.snapshot("local-free")
    assert snapshot.suspended is False
    assert snapshot.circuit is CircuitState.CLOSED
    assert snapshot.last_failure is None


def test_genuine_structured_auth_error_suspends_provider() -> None:
    manager = _manager()
    outcome = StructuredExecutionOutcome(
        provider="local-free",
        exit_code=1,
        error=ProviderErrorEvent(http_status=401),
        logs=("provider rejected request",),
    )
    disposition = manager.observe_outcome(outcome)
    assert disposition.status is ExecutionStatus.FAILURE
    assert disposition.failure is not None
    assert disposition.failure.kind is FailureKind.AUTHENTICATION_FAILURE
    assert disposition.decision.action is RecoveryAction.SUSPEND
    assert manager.snapshot("local-free").suspended is True
    assert manager.preflight("local-free").action is RecoveryAction.HOLD
    assert manager.preflight("local-other").action is RecoveryAction.ALLOW


def test_nonzero_exit_with_log_text_remains_unknown_not_authentication_failure() -> None:
    manager = _manager()
    outcome = StructuredExecutionOutcome(
        provider="local-free",
        exit_code=2,
        logs=("unauthorized", "invalid credential", "authentication failed"),
    )
    disposition = manager.observe_outcome(outcome)
    assert disposition.status is ExecutionStatus.FAILURE
    assert disposition.failure is not None
    assert disposition.failure.kind is FailureKind.UNKNOWN
    assert disposition.failure.qualified is False
    assert disposition.decision.action is RecoveryAction.HOLD
    assert disposition.decision.reason == "UNQUALIFIED_FAILURE"
    assert manager.snapshot("local-free").suspended is False


def test_successful_scriptor_outcome_with_security_terms_does_not_suspend() -> None:
    assignment = validate_assignment(
        {
            "task_id": "TASK-PROVIDER-1",
            "writer_id": "scriptor-writer",
            "base_sha": "a" * 40,
            "generation": 1,
            "paths": ["aurex/provider_recovery.py"],
            "retry": {"max_attempts": 3, "backoff_ms": 100},
        }
    )
    policy = ProviderRecoveryPolicy.from_scriptor_retry(
        assignment.retry, max_delay_ms=1000
    )
    manager = _manager(policy=policy)
    outcome = StructuredExecutionOutcome(
        provider="local-free",
        exit_code=0,
        logs=("unauthorized", "invalid credential", "authentication failed"),
    )
    disposition = manager.observe_outcome(outcome)
    assert disposition.status is ExecutionStatus.SUCCESS
    assert manager.snapshot("local-free").suspended is False


# --- Retry, backoff and timeout progress -----------------------------------


@pytest.mark.parametrize(
    "attempt,expected",
    [(1, 100), (2, 200), (3, 400), (4, 800), (5, 1000), (6, 1000)],
)
def test_deterministic_exponential_backoff_is_capped(attempt: int, expected: int) -> None:
    assert (
        deterministic_backoff_delay_ms(attempt, base_delay_ms=100, max_delay_ms=1000)
        == expected
    )


def test_deterministic_backoff_is_repeatable() -> None:
    values = [
        deterministic_backoff_delay_ms(3, base_delay_ms=250, max_delay_ms=5000)
        for _ in range(5)
    ]
    assert values == [1000] * 5


@pytest.mark.parametrize(
    "attempt,base,maximum,code",
    [
        (0, 100, 1000, "INVALID_BACKOFF"),
        (True, 100, 1000, "INVALID_BACKOFF"),
        (1, -1, 1000, "INVALID_BACKOFF"),
        (1, 100, 50, "INVALID_BACKOFF"),
        (1, 100, -1, "INVALID_BACKOFF"),
    ],
)
def test_invalid_backoff_inputs_are_rejected(
    attempt: object, base: object, maximum: object, code: str
) -> None:
    _assert_rejected(
        lambda: deterministic_backoff_delay_ms(
            cast(int, attempt), base_delay_ms=cast(int, base), max_delay_ms=cast(int, maximum)
        ),
        code,
    )


def test_429_and_503_permit_bounded_retries_then_hold() -> None:
    for status in (429, 503):
        manager = _manager(
            policy=ProviderRecoveryPolicy(max_attempts=3, base_delay_ms=100, max_delay_ms=1000),
            circuit_policy=CircuitBreakerPolicy(failure_threshold=10, recovery_timeout_ms=500),
        )
        classification = classify_http_status(status)
        decisions = [manager.record_failure("local-free", classification) for _ in range(3)]
        assert [decision.action for decision in decisions[:2]] == [
            RecoveryAction.RETRY,
            RecoveryAction.RETRY,
        ]
        assert [decision.delay_ms for decision in decisions[:2]] == [100, 200]
        assert [decision.retry_attempt for decision in decisions[:2]] == [1, 2]
        assert decisions[2].action is RecoveryAction.HOLD
        assert decisions[2].reason == "RETRY_BUDGET_EXHAUSTED"
        assert decisions[2].delay_ms is None
        assert all(decision.fallback_provider is None for decision in decisions)


def test_timeout_preserves_candidate_progress_across_retry() -> None:
    manager = _manager()
    manager.checkpoint_progress(
        "local-free",
        CandidateProgress(task_id="TASK-7", generation=2, completed_steps=("parse", "diff")),
    )
    decision = manager.record_failure("local-free", classify_http_status(408))
    assert decision.action is RecoveryAction.RETRY
    assert decision.preserve_progress is True
    assert decision.progress is not None
    assert decision.progress.completed_steps == ("parse", "diff")
    assert manager.progress("local-free") == decision.progress

    # A later timeout also preserves the stored candidate progress.
    second = manager.record_failure("local-free", classify_http_status(408))
    assert second.preserve_progress is True
    assert second.progress == decision.progress


def test_timeout_progress_can_be_supplied_with_failure() -> None:
    manager = _manager()
    progress = CandidateProgress(task_id="TASK-8", generation=1, completed_steps=("step-a",))
    decision = manager.record_failure(
        "local-free", ProviderErrorEvent(error_code="TIMEOUT"), progress=progress
    )
    assert decision.progress == progress
    assert manager.progress("local-free") == progress


def test_success_resets_applicable_failure_state() -> None:
    manager = _manager(
        policy=ProviderRecoveryPolicy(max_attempts=5, base_delay_ms=100, max_delay_ms=1000),
        circuit_policy=CircuitBreakerPolicy(failure_threshold=3, recovery_timeout_ms=500),
    )
    manager.record_failure("local-free", classify_http_status(429))
    manager.record_failure("local-free", classify_http_status(429))
    assert manager.snapshot("local-free").retry_attempts == 2
    assert manager.snapshot("local-free").consecutive_failures == 2

    decision = manager.record_success("local-free")
    assert decision.action is RecoveryAction.ALLOW
    snapshot = manager.snapshot("local-free")
    assert snapshot.retry_attempts == 0
    assert snapshot.consecutive_failures == 0
    assert snapshot.last_failure is None
    assert snapshot.circuit is CircuitState.CLOSED
    assert snapshot.progress is None


def test_authentication_suspension_requires_explicit_resume() -> None:
    manager = _manager()
    suspended = manager.record_failure(
        "local-free", classify_http_status(401)
    )
    assert suspended.action is RecoveryAction.SUSPEND
    assert suspended.suspended is True
    assert manager.snapshot("local-free").suspended is True
    assert manager.preflight("local-free").action is RecoveryAction.HOLD
    assert manager.preflight("local-free").reason == "PROVIDER_SUSPENDED"
    assert manager.preflight("local-other").action is RecoveryAction.ALLOW

    # A success while suspended does not silently lift the suspension.
    manager.record_success("local-free")
    assert manager.snapshot("local-free").suspended is True

    resumed = manager.resume_provider("local-free")
    assert resumed.action is RecoveryAction.ALLOW
    assert resumed.reason == "PROVIDER_RESUMED"
    assert manager.snapshot("local-free").suspended is False
    assert manager.preflight("local-free").action is RecoveryAction.ALLOW


def test_resource_exhaustion_produces_hold_without_retry() -> None:
    manager = _manager()
    storage = manager.record_failure("local-free", classify_http_status(507))
    assert storage.action is RecoveryAction.HOLD
    assert storage.reason == "RESOURCE_EXHAUSTED"

    quota = manager.record_failure("local-free", classify_error_code("RESOURCE_EXHAUSTED"))
    assert quota.action is RecoveryAction.HOLD
    assert quota.reason == "RESOURCE_EXHAUSTED"
    assert quota.delay_ms is None
    assert quota.retry_attempt is None


def test_unknown_failure_remains_unqualified_and_held() -> None:
    manager = _manager()
    classification = classify_failure()
    assert classification.kind is FailureKind.UNKNOWN
    assert classification.qualified is False
    decision = manager.record_failure("local-free", classification)
    assert decision.action is RecoveryAction.HOLD
    assert decision.reason == "UNQUALIFIED_FAILURE"
    assert decision.failure is FailureKind.UNKNOWN
    assert decision.delay_ms is None


# --- Circuit breaker --------------------------------------------------------


def test_circuit_breaker_closed_open_half_open_closed() -> None:
    clock = FakeClock(1000)
    breaker = CircuitBreaker(
        CircuitBreakerPolicy(failure_threshold=2, recovery_timeout_ms=500), clock_ms=clock
    )
    assert breaker.state is CircuitState.CLOSED
    assert breaker.allow_request() is True

    breaker.record_failure()
    assert breaker.state is CircuitState.CLOSED
    breaker.record_failure()
    assert breaker.state is CircuitState.OPEN
    assert breaker.allow_request() is False

    clock.advance(499)
    assert breaker.state is CircuitState.OPEN
    assert breaker.allow_request() is False

    clock.advance(1)
    assert breaker.state is CircuitState.HALF_OPEN
    assert breaker.allow_request() is True
    assert breaker.allow_request() is False

    breaker.record_success()
    assert breaker.state is CircuitState.CLOSED
    assert breaker.allow_request() is True


def test_circuit_breaker_half_open_failure_reopens() -> None:
    clock = FakeClock(0)
    breaker = CircuitBreaker(
        CircuitBreakerPolicy(failure_threshold=1, recovery_timeout_ms=100), clock_ms=clock
    )
    breaker.record_failure()
    assert breaker.state is CircuitState.OPEN
    clock.advance(100)
    assert breaker.state is CircuitState.HALF_OPEN
    assert breaker.allow_request() is True
    breaker.record_failure()
    assert breaker.state is CircuitState.OPEN
    assert breaker.allow_request() is False


def test_circuit_breaker_rejects_invalid_success_transition() -> None:
    breaker = CircuitBreaker(
        CircuitBreakerPolicy(failure_threshold=1, recovery_timeout_ms=100), clock_ms=FakeClock()
    )
    breaker.record_failure()
    _assert_rejected(
        lambda: breaker.record_success(),
        "INVALID_STATE_TRANSITION",
    )


def test_manager_circuit_opens_and_holds_retryable_failure() -> None:
    manager = _manager(
        policy=ProviderRecoveryPolicy(max_attempts=5, base_delay_ms=100, max_delay_ms=1000),
        circuit_policy=CircuitBreakerPolicy(failure_threshold=2, recovery_timeout_ms=500),
    )
    first = manager.record_failure("local-free", classify_http_status(503))
    second = manager.record_failure("local-free", classify_http_status(503))
    assert first.action is RecoveryAction.RETRY
    assert second.action is RecoveryAction.HOLD
    assert second.reason == "CIRCUIT_OPEN"
    assert manager.preflight("local-free").action is RecoveryAction.HOLD
    assert manager.preflight("local-free").reason == "CIRCUIT_OPEN"


def test_bad_clock_is_rejected() -> None:
    _assert_rejected(lambda: CircuitBreaker(clock_ms=lambda: -1), "INVALID_CLOCK")
    _assert_rejected(
        lambda: CircuitBreaker(clock_ms=lambda: True),  # type: ignore[return-value, arg-type]
        "INVALID_CLOCK",
    )


# --- Allowlist, paid fallback and malformed input --------------------------


def test_explicit_allowlist_denies_unknown_provider() -> None:
    manager = _manager()
    decision = manager.preflight("unknown-provider")
    assert decision.action is RecoveryAction.DENY
    assert decision.reason == "PROVIDER_NOT_AUTHORIZED"
    assert decision.fallback_provider is None
    _assert_rejected(
        lambda: manager.record_failure("unknown-provider", classify_http_status(429)),
        "PROVIDER_NOT_AUTHORIZED",
    )
    _assert_rejected(
        lambda: manager.record_success("unknown-provider"),
        "PROVIDER_NOT_AUTHORIZED",
    )


def test_empty_allowlist_denies_every_provider() -> None:
    manager = ProviderRecoveryManager(())
    assert manager.preflight("local-free").action is RecoveryAction.DENY


def test_malformed_allowlist_and_descriptors_rejected() -> None:
    _assert_rejected(
        lambda: ProviderRecoveryManager("local-free"),  # type: ignore[arg-type]
        "INVALID_ALLOWLIST",
    )
    _assert_rejected(
        lambda: ProviderRecoveryManager(["local-free", "local-free"]),
        "DUPLICATE_PROVIDER",
    )
    _assert_rejected(lambda: ProviderRecoveryManager(["bad provider"]), "INVALID_PROVIDER_ID")
    _assert_rejected(
        lambda: ProviderRecoveryManager(
            ["local-free"],
            providers=(
                ProviderDescriptor("local-free"),
                ProviderDescriptor("local-free"),
            ),
        ),
        "DUPLICATE_PROVIDER",
    )


def test_no_automatic_paid_provider_fallback() -> None:
    managers = _manager(
        providers=("local-free", "paid-provider"),
        descriptors=(
            ProviderDescriptor("local-free", CostModel.FREE),
            ProviderDescriptor("paid-provider", CostModel.PAID),
        ),
    )
    decision = managers.record_failure("local-free", classify_http_status(429))
    assert decision.action is RecoveryAction.RETRY
    assert decision.provider == "local-free"
    assert decision.fallback_provider is None
    assert managers.snapshot("paid-provider").suspended is False

    paid = managers.preflight("paid-provider")
    assert paid.action is RecoveryAction.HOLD
    assert paid.reason == "PAID_PROVIDER_NOT_AUTHORIZED"
    assert paid.provider == "paid-provider"
    assert paid.fallback_provider is None


def test_paid_provider_requires_explicit_authorization() -> None:
    manager = _manager(
        providers=("paid-provider",),
        descriptors=(ProviderDescriptor("paid-provider", CostModel.PAID),),
        allow_paid=True,
    )
    assert manager.preflight("paid-provider").action is RecoveryAction.ALLOW


def _outcome(**overrides: object) -> StructuredExecutionOutcome:
    return StructuredExecutionOutcome(
        **{  # type: ignore[arg-type]
            "provider": "local-free",
            "exit_code": 0,
            "logs": (),
            **overrides,
        }
    )


@pytest.mark.parametrize(
    "factory,code",
    [
        (lambda: ProviderErrorEvent(), "INVALID_ERROR_EVENT"),
        (lambda: ProviderErrorEvent(http_status=True), "INVALID_ERROR_EVENT"),  # type: ignore[arg-type]
        (lambda: ProviderErrorEvent(http_status=700), "INVALID_ERROR_EVENT"),
        (lambda: ProviderErrorEvent(error_code=""), "INVALID_ERROR_EVENT"),
        (lambda: _outcome(exit_code=True), "INVALID_EXECUTION_OUTCOME"),
        (lambda: _outcome(logs="unauthorized"), "INVALID_EXECUTION_OUTCOME"),
        (lambda: _outcome(logs=("ok", 1)), "INVALID_EXECUTION_OUTCOME"),
        (lambda: classify_http_status(True), "INVALID_HTTP_STATUS"),  # type: ignore[arg-type]
        (lambda: classify_http_status(600), "INVALID_HTTP_STATUS"),
        (lambda: classify_error_code(""), "INVALID_ERROR_CODE"),
        (lambda: ProviderRecoveryPolicy(max_attempts=0), "INVALID_RECOVERY_POLICY"),
        (lambda: ProviderRecoveryPolicy(base_delay_ms=200, max_delay_ms=100), "INVALID_RECOVERY_POLICY"),
        (lambda: CircuitBreakerPolicy(failure_threshold=0), "INVALID_CIRCUIT_POLICY"),
        (lambda: ProviderDescriptor(""), "INVALID_PROVIDER_ID"),
        (lambda: classify_outcome("not-an-outcome"), "INVALID_EXECUTION_OUTCOME"),  # type: ignore[arg-type]
    ],
)
def test_malformed_inputs_rejected(factory, code: str) -> None:
    _assert_rejected(factory, code)


def test_policy_reuses_scriptor_retry_contract() -> None:
    policy = ProviderRecoveryPolicy.from_scriptor_retry(
        RetryPolicy(max_attempts=4, backoff_ms=125), max_delay_ms=500
    )
    assert policy.max_attempts == 4
    assert policy.base_delay_ms == 125
    assert policy.max_delay_ms == 500
    assert policy.delay_ms(1) == 125
    assert policy.delay_ms(2) == 250
    assert policy.delay_ms(3) == 500
    assert policy.delay_ms(4) == 500
    _assert_rejected(
        lambda: ProviderRecoveryPolicy.from_scriptor_retry(
            RetryPolicy(max_attempts=2, backoff_ms=100), max_delay_ms=50
        ),
        "INVALID_RECOVERY_POLICY",
    )
    _assert_rejected(
        lambda: ProviderRecoveryPolicy.from_scriptor_retry("bad"),  # type: ignore[arg-type]
        "INVALID_RECOVERY_POLICY",
    )


def test_disposition_never_claims_authority() -> None:
    manager = _manager()
    disposition = manager.observe_outcome(
        StructuredExecutionOutcome(provider="local-free", exit_code=0)
    )
    assert disposition.decision.authority == "NONE"
    assert disposition.decision.production == "HOLD"
