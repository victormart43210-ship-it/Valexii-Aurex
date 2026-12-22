"""Typed AUESKLIS provider recovery: classification, retry, circuit, allowlist.

This module is a deterministic, standard-library-only governance primitive. It
never performs network I/O, sleeps, reads credentials, selects an alternate
paid provider, or grants production authority. Callers supply explicit provider
allowlists, structured execution outcomes and a clock.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import Enum

from aurex.scriptor import (
    MAX_BACKOFF_MS,
    MAX_GENERATION,
    MAX_RETRY_ATTEMPTS,
    RetryPolicy,
)

CONTRACT_VERSION = "aurex.provider_recovery.v1"
MAX_IDENTIFIER_LENGTH = 128
MAX_LOG_LINES = 10_000
MAX_LOG_LENGTH = 8_192
MAX_PROGRESS_STEPS = 1_000
MAX_CIRCUIT_TIMEOUT_MS = 3_600_000

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*\Z")


class ProviderRecoveryError(ValueError):
    """A stable, machine-readable rejection of malformed recovery input."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


class FailureKind(str, Enum):
    AUTHENTICATION_FAILURE = "AUTHENTICATION_FAILURE"
    RATE_LIMITED = "RATE_LIMITED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    TIMEOUT = "TIMEOUT"
    TRANSPORT_UNAVAILABLE = "TRANSPORT_UNAVAILABLE"
    WORKLOAD_NOT_READY = "WORKLOAD_NOT_READY"
    RESOURCE_EXHAUSTED = "RESOURCE_EXHAUSTED"
    UNKNOWN = "UNKNOWN"


class FailureLayer(str, Enum):
    AUTHENTICATION = "AUTHENTICATION"
    TRANSPORT = "TRANSPORT"
    WORKLOAD = "WORKLOAD"
    RESOURCE = "RESOURCE"
    UNKNOWN = "UNKNOWN"


class ConnectivityState(str, Enum):
    CONNECTED = "CONNECTED"
    UNREACHABLE = "UNREACHABLE"
    TIMEOUT = "TIMEOUT"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    UNKNOWN = "UNKNOWN"


class WorkloadState(str, Enum):
    READY = "READY"
    NOT_READY = "NOT_READY"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class CircuitState(str, Enum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class RecoveryAction(str, Enum):
    ALLOW = "ALLOW"
    RETRY = "RETRY"
    SUSPEND = "SUSPEND"
    HOLD = "HOLD"
    DENY = "DENY"


class ExecutionStatus(str, Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


class CostModel(str, Enum):
    FREE = "FREE"
    PAID = "PAID"


@dataclass(frozen=True, slots=True)
class FailureClassification:
    kind: FailureKind
    layer: FailureLayer
    retryable: bool
    preserve_candidate_progress: bool
    qualified: bool


_KIND_DETAILS: dict[FailureKind, tuple[FailureLayer, bool, bool, bool]] = {
    FailureKind.AUTHENTICATION_FAILURE: (FailureLayer.AUTHENTICATION, False, False, True),
    FailureKind.RATE_LIMITED: (FailureLayer.WORKLOAD, True, False, True),
    FailureKind.SERVICE_UNAVAILABLE: (FailureLayer.WORKLOAD, True, False, True),
    FailureKind.TIMEOUT: (FailureLayer.TRANSPORT, True, True, True),
    FailureKind.TRANSPORT_UNAVAILABLE: (FailureLayer.TRANSPORT, True, False, True),
    FailureKind.WORKLOAD_NOT_READY: (FailureLayer.WORKLOAD, False, False, True),
    FailureKind.RESOURCE_EXHAUSTED: (FailureLayer.RESOURCE, False, False, True),
    FailureKind.UNKNOWN: (FailureLayer.UNKNOWN, False, False, False),
}

_HTTP_KINDS: dict[int, FailureKind] = {
    401: FailureKind.AUTHENTICATION_FAILURE,
    403: FailureKind.AUTHENTICATION_FAILURE,
    404: FailureKind.WORKLOAD_NOT_READY,
    408: FailureKind.TIMEOUT,
    429: FailureKind.RATE_LIMITED,
    503: FailureKind.SERVICE_UNAVAILABLE,
    504: FailureKind.TIMEOUT,
    507: FailureKind.RESOURCE_EXHAUSTED,
}

_CODE_KINDS: dict[str, FailureKind] = {
    "AUTHENTICATION_FAILURE": FailureKind.AUTHENTICATION_FAILURE,
    "AUTHENTICATION_FAILED": FailureKind.AUTHENTICATION_FAILURE,
    "UNAUTHORIZED": FailureKind.AUTHENTICATION_FAILURE,
    "INVALID_CREDENTIAL": FailureKind.AUTHENTICATION_FAILURE,
    "INVALID_CREDENTIALS": FailureKind.AUTHENTICATION_FAILURE,
    "RATE_LIMITED": FailureKind.RATE_LIMITED,
    "TOO_MANY_REQUESTS": FailureKind.RATE_LIMITED,
    "HTTP_429": FailureKind.RATE_LIMITED,
    "SERVICE_UNAVAILABLE": FailureKind.SERVICE_UNAVAILABLE,
    "HTTP_503": FailureKind.SERVICE_UNAVAILABLE,
    "TIMEOUT": FailureKind.TIMEOUT,
    "DEADLINE_EXCEEDED": FailureKind.TIMEOUT,
    "HTTP_408": FailureKind.TIMEOUT,
    "HTTP_504": FailureKind.TIMEOUT,
    "TRANSPORT_UNAVAILABLE": FailureKind.TRANSPORT_UNAVAILABLE,
    "CONNECTION_REFUSED": FailureKind.TRANSPORT_UNAVAILABLE,
    "DNS_FAILURE": FailureKind.TRANSPORT_UNAVAILABLE,
    "NETWORK_UNREACHABLE": FailureKind.TRANSPORT_UNAVAILABLE,
    "WORKLOAD_NOT_READY": FailureKind.WORKLOAD_NOT_READY,
    "MODEL_UNAVAILABLE": FailureKind.WORKLOAD_NOT_READY,
    "RESOURCE_EXHAUSTED": FailureKind.RESOURCE_EXHAUSTED,
    "QUOTA_EXHAUSTED": FailureKind.RESOURCE_EXHAUSTED,
    "QUOTA_EXCEEDED": FailureKind.RESOURCE_EXHAUSTED,
    "INSUFFICIENT_RESOURCES": FailureKind.RESOURCE_EXHAUSTED,
    "OUT_OF_MEMORY": FailureKind.RESOURCE_EXHAUSTED,
}


def _identifier(value: object, code: str, label: str = "provider") -> str:
    if not isinstance(value, str):
        raise ProviderRecoveryError(
            code,
            f"{label} must be 1..{MAX_IDENTIFIER_LENGTH} printable identifier characters",
        )
    if not 1 <= len(value) <= MAX_IDENTIFIER_LENGTH or _IDENTIFIER.fullmatch(value) is None:
        raise ProviderRecoveryError(
            code,
            f"{label} must be 1..{MAX_IDENTIFIER_LENGTH} printable identifier characters",
        )
    return value


def _validate_http_status(value: object, code: str = "INVALID_HTTP_STATUS") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProviderRecoveryError(code, "http_status must be an integer in 100..599")
    if not 100 <= value <= 599:
        raise ProviderRecoveryError(code, "http_status must be an integer in 100..599")
    return value


def _validate_error_code(value: object, code: str = "INVALID_ERROR_CODE") -> str:
    return _identifier(value, code, "error code")


def classification_for_kind(kind: FailureKind) -> FailureClassification:
    if not isinstance(kind, FailureKind):
        raise ProviderRecoveryError("INVALID_FAILURE", "failure kind must be typed")
    layer, retryable, preserves, qualified = _KIND_DETAILS[kind]
    return FailureClassification(
        kind=kind,
        layer=layer,
        retryable=retryable,
        preserve_candidate_progress=preserves,
        qualified=qualified,
    )


def _http_kind(status: int) -> FailureKind | None:
    return _HTTP_KINDS.get(status)


def _code_kind(code: str) -> FailureKind | None:
    return _CODE_KINDS.get(code.upper())


def classify_http_status(status: int) -> FailureClassification:
    validated = _validate_http_status(status)
    return classification_for_kind(_http_kind(validated) or FailureKind.UNKNOWN)


def classify_error_code(code: str | None) -> FailureClassification:
    if code is None:
        return classification_for_kind(FailureKind.UNKNOWN)
    validated = _validate_error_code(code)
    return classification_for_kind(_code_kind(validated) or FailureKind.UNKNOWN)


def classify_failure(
    *, http_status: int | None = None, error_code: str | None = None
) -> FailureClassification:
    """Classify only explicit structured signals; never inspect log or prose text."""
    status_kind: FailureKind | None = None
    code_kind: FailureKind | None = None
    if http_status is not None:
        status_kind = _http_kind(_validate_http_status(http_status))
    if error_code is not None:
        code_kind = _code_kind(_validate_error_code(error_code))
    if status_kind is not None and code_kind is not None and status_kind is not code_kind:
        raise ProviderRecoveryError(
            "CONFLICTING_ERROR_SIGNAL",
            "structured HTTP status and error code disagree",
        )
    return classification_for_kind(status_kind or code_kind or FailureKind.UNKNOWN)


def classify_exception(exc: BaseException) -> FailureClassification:
    """Classify by exception type or structured ``code`` attribute, never message."""
    if not isinstance(exc, BaseException):
        raise ProviderRecoveryError("INVALID_ERROR_EVENT", "expected an exception instance")
    if isinstance(exc, TimeoutError):
        return classification_for_kind(FailureKind.TIMEOUT)
    if isinstance(exc, ConnectionError):
        return classification_for_kind(FailureKind.TRANSPORT_UNAVAILABLE)
    if isinstance(exc, MemoryError):
        return classification_for_kind(FailureKind.RESOURCE_EXHAUSTED)
    code = getattr(exc, "code", None)
    if isinstance(code, str):
        return classify_error_code(code)
    return classification_for_kind(FailureKind.UNKNOWN)


@dataclass(frozen=True, slots=True)
class ProviderErrorEvent:
    """Explicit structured provider error. At least one signal is required."""

    http_status: int | None = None
    error_code: str | None = None

    def __post_init__(self) -> None:
        if self.http_status is None and self.error_code is None:
            raise ProviderRecoveryError(
                "INVALID_ERROR_EVENT", "an error event requires http_status or error_code"
            )
        if self.http_status is not None:
            _validate_http_status(self.http_status, "INVALID_ERROR_EVENT")
        if self.error_code is not None:
            _validate_error_code(self.error_code, "INVALID_ERROR_EVENT")


def classify_error_event(event: ProviderErrorEvent) -> FailureClassification:
    if not isinstance(event, ProviderErrorEvent):
        raise ProviderRecoveryError("INVALID_ERROR_EVENT", "expected a ProviderErrorEvent")
    return classify_failure(http_status=event.http_status, error_code=event.error_code)


@dataclass(frozen=True, slots=True)
class StructuredExecutionOutcome:
    """Execution result where only ``exit_code`` and ``error`` can signal failure.

    ``logs`` are retained for audit context but are never searched for failure
    vocabulary. Successful output may legitimately mention authentication terms.
    """

    provider: str
    exit_code: int
    error: ProviderErrorEvent | None = None
    logs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _identifier(self.provider, "INVALID_PROVIDER_ID")
        if isinstance(self.exit_code, bool) or not isinstance(self.exit_code, int):
            raise ProviderRecoveryError(
                "INVALID_EXECUTION_OUTCOME", "exit_code must be an integer"
            )
        if not -1_000_000_000 <= self.exit_code <= 1_000_000_000:
            raise ProviderRecoveryError(
                "INVALID_EXECUTION_OUTCOME", "exit_code is outside the bounded range"
            )
        if self.error is not None and not isinstance(self.error, ProviderErrorEvent):
            raise ProviderRecoveryError(
                "INVALID_EXECUTION_OUTCOME", "error must be a ProviderErrorEvent or None"
            )
        if isinstance(self.logs, (str, bytes)):
            raise ProviderRecoveryError(
                "INVALID_EXECUTION_OUTCOME", "logs must be a sequence of strings"
            )
        try:
            lines = tuple(self.logs)
        except TypeError as error:
            raise ProviderRecoveryError(
                "INVALID_EXECUTION_OUTCOME", "logs must be a sequence of strings"
            ) from error
        if len(lines) > MAX_LOG_LINES:
            raise ProviderRecoveryError("INVALID_EXECUTION_OUTCOME", "too many log lines")
        if any(
            not isinstance(line, str) or len(line) > MAX_LOG_LENGTH for line in lines
        ):
            raise ProviderRecoveryError(
                "INVALID_EXECUTION_OUTCOME", "every log line must be a bounded string"
            )
        object.__setattr__(self, "logs", lines)


@dataclass(frozen=True, slots=True)
class ExecutionClassification:
    provider: str
    status: ExecutionStatus
    exit_code: int
    failure: FailureClassification | None

    @property
    def succeeded(self) -> bool:
        return self.status is ExecutionStatus.SUCCESS


def classify_outcome(outcome: StructuredExecutionOutcome) -> ExecutionClassification:
    """Classify a structured outcome. Raw log text is never consulted."""
    if not isinstance(outcome, StructuredExecutionOutcome):
        raise ProviderRecoveryError(
            "INVALID_EXECUTION_OUTCOME", "expected a StructuredExecutionOutcome"
        )
    if outcome.error is not None:
        return ExecutionClassification(
            provider=outcome.provider,
            status=ExecutionStatus.FAILURE,
            exit_code=outcome.exit_code,
            failure=classify_error_event(outcome.error),
        )
    if outcome.exit_code == 0:
        return ExecutionClassification(
            provider=outcome.provider,
            status=ExecutionStatus.SUCCESS,
            exit_code=outcome.exit_code,
            failure=None,
        )
    return ExecutionClassification(
        provider=outcome.provider,
        status=ExecutionStatus.FAILURE,
        exit_code=outcome.exit_code,
        failure=classification_for_kind(FailureKind.UNKNOWN),
    )


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    """Transport connectivity and workload readiness are independent fields."""

    provider: str
    connectivity: ConnectivityState
    readiness: WorkloadState

    def __post_init__(self) -> None:
        _identifier(self.provider, "INVALID_PROVIDER_ID")
        if not isinstance(self.connectivity, ConnectivityState):
            raise ProviderRecoveryError(
                "INVALID_PROVIDER_STATUS", "connectivity must be a ConnectivityState"
            )
        if not isinstance(self.readiness, WorkloadState):
            raise ProviderRecoveryError(
                "INVALID_PROVIDER_STATUS", "readiness must be a WorkloadState"
            )
        if (
            self.readiness is WorkloadState.READY
            and self.connectivity is not ConnectivityState.CONNECTED
        ):
            raise ProviderRecoveryError(
                "INVALID_PROVIDER_STATUS",
                "workload cannot be READY without CONNECTED transport",
            )

    @property
    def transport_connected(self) -> bool:
        return self.connectivity is ConnectivityState.CONNECTED

    @property
    def workload_ready(self) -> bool:
        return self.readiness is WorkloadState.READY

    @property
    def available(self) -> bool:
        return self.transport_connected and self.workload_ready


def status_from_failure(
    provider: str, classification: FailureClassification
) -> ProviderStatus:
    if not isinstance(classification, FailureClassification):
        raise ProviderRecoveryError("INVALID_FAILURE", "expected a FailureClassification")
    kind = classification.kind
    if kind is FailureKind.AUTHENTICATION_FAILURE:
        connectivity, readiness = ConnectivityState.AUTHENTICATION_FAILED, WorkloadState.UNKNOWN
    elif kind is FailureKind.TIMEOUT:
        connectivity, readiness = ConnectivityState.TIMEOUT, WorkloadState.UNKNOWN
    elif kind is FailureKind.TRANSPORT_UNAVAILABLE:
        connectivity, readiness = ConnectivityState.UNREACHABLE, WorkloadState.UNKNOWN
    elif kind in {
        FailureKind.RATE_LIMITED,
        FailureKind.SERVICE_UNAVAILABLE,
        FailureKind.WORKLOAD_NOT_READY,
    }:
        connectivity, readiness = ConnectivityState.CONNECTED, WorkloadState.NOT_READY
    elif kind is FailureKind.RESOURCE_EXHAUSTED:
        connectivity, readiness = ConnectivityState.CONNECTED, WorkloadState.UNAVAILABLE
    else:
        connectivity, readiness = ConnectivityState.UNKNOWN, WorkloadState.UNKNOWN
    return ProviderStatus(provider=provider, connectivity=connectivity, readiness=readiness)


def deterministic_backoff_delay_ms(
    attempt: int, *, base_delay_ms: int, max_delay_ms: int
) -> int:
    """Deterministic exponential delay with a hard ceiling and no jitter."""
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise ProviderRecoveryError("INVALID_BACKOFF", "attempt must be a positive integer")
    if (
        isinstance(base_delay_ms, bool)
        or not isinstance(base_delay_ms, int)
        or isinstance(max_delay_ms, bool)
        or not isinstance(max_delay_ms, int)
    ):
        raise ProviderRecoveryError("INVALID_BACKOFF", "delays must be integers")
    if base_delay_ms < 0 or max_delay_ms < 0:
        raise ProviderRecoveryError("INVALID_BACKOFF", "delays must be nonnegative")
    if base_delay_ms > max_delay_ms:
        raise ProviderRecoveryError("INVALID_BACKOFF", "base delay cannot exceed maximum delay")
    if base_delay_ms == 0:
        return 0
    delay = base_delay_ms
    for _ in range(attempt - 1):
        if delay >= max_delay_ms:
            return max_delay_ms
        delay *= 2
    return min(delay, max_delay_ms)


@dataclass(frozen=True, slots=True)
class ProviderRecoveryPolicy:
    max_attempts: int = 3
    base_delay_ms: int = 250
    max_delay_ms: int = 30_000

    def __post_init__(self) -> None:
        if (
            isinstance(self.max_attempts, bool)
            or not isinstance(self.max_attempts, int)
            or not 1 <= self.max_attempts <= MAX_RETRY_ATTEMPTS
        ):
            raise ProviderRecoveryError(
                "INVALID_RECOVERY_POLICY",
                f"max_attempts must be an integer in 1..{MAX_RETRY_ATTEMPTS}",
            )
        if (
            isinstance(self.base_delay_ms, bool)
            or not isinstance(self.base_delay_ms, int)
            or isinstance(self.max_delay_ms, bool)
            or not isinstance(self.max_delay_ms, int)
            or not 0 <= self.base_delay_ms <= self.max_delay_ms <= MAX_BACKOFF_MS
        ):
            raise ProviderRecoveryError(
                "INVALID_RECOVERY_POLICY",
                f"delays must satisfy 0 <= base <= max <= {MAX_BACKOFF_MS}",
            )

    def delay_ms(self, attempt: int) -> int:
        return deterministic_backoff_delay_ms(
            attempt, base_delay_ms=self.base_delay_ms, max_delay_ms=self.max_delay_ms
        )

    @classmethod
    def from_scriptor_retry(
        cls, retry: RetryPolicy, *, max_delay_ms: int = MAX_BACKOFF_MS
    ) -> ProviderRecoveryPolicy:
        if not isinstance(retry, RetryPolicy):
            raise ProviderRecoveryError(
                "INVALID_RECOVERY_POLICY", "expected a SCRIPTOR RetryPolicy"
            )
        return cls(
            max_attempts=retry.max_attempts,
            base_delay_ms=retry.backoff_ms,
            max_delay_ms=max_delay_ms,
        )


@dataclass(frozen=True, slots=True)
class CircuitBreakerPolicy:
    failure_threshold: int = 3
    recovery_timeout_ms: int = 30_000
    half_open_max_calls: int = 1

    def __post_init__(self) -> None:
        if (
            isinstance(self.failure_threshold, bool)
            or not isinstance(self.failure_threshold, int)
            or not 1 <= self.failure_threshold <= 100
        ):
            raise ProviderRecoveryError(
                "INVALID_CIRCUIT_POLICY", "failure_threshold must be an integer in 1..100"
            )
        if (
            isinstance(self.recovery_timeout_ms, bool)
            or not isinstance(self.recovery_timeout_ms, int)
            or not 0 <= self.recovery_timeout_ms <= MAX_CIRCUIT_TIMEOUT_MS
        ):
            raise ProviderRecoveryError(
                "INVALID_CIRCUIT_POLICY",
                f"recovery_timeout_ms must be an integer in 0..{MAX_CIRCUIT_TIMEOUT_MS}",
            )
        if (
            isinstance(self.half_open_max_calls, bool)
            or not isinstance(self.half_open_max_calls, int)
            or not 1 <= self.half_open_max_calls <= 100
        ):
            raise ProviderRecoveryError(
                "INVALID_CIRCUIT_POLICY", "half_open_max_calls must be an integer in 1..100"
            )


def _monotonic_ms() -> int:
    return int(time.monotonic() * 1000)


class CircuitBreaker:
    """Three-state circuit breaker driven by an injected deterministic clock."""

    def __init__(
        self,
        policy: CircuitBreakerPolicy | None = None,
        *,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        selected = policy if policy is not None else CircuitBreakerPolicy()
        if not isinstance(selected, CircuitBreakerPolicy):
            raise ProviderRecoveryError(
                "INVALID_CIRCUIT_POLICY", "expected a CircuitBreakerPolicy"
            )
        if clock_ms is not None and not callable(clock_ms):
            raise ProviderRecoveryError("INVALID_CLOCK", "clock_ms must be callable")
        self._policy = selected
        self._clock_ms: Callable[[], int] = clock_ms or _monotonic_ms
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._opened_at_ms: int | None = None
        self._half_open_calls = 0
        self._now_ms()

    def _now_ms(self) -> int:
        value = self._clock_ms()
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ProviderRecoveryError(
                "INVALID_CLOCK", "clock_ms must return a nonnegative integer"
            )
        return value

    def _refresh(self) -> None:
        if self._state is CircuitState.OPEN and self._opened_at_ms is not None:
            if self._now_ms() - self._opened_at_ms >= self._policy.recovery_timeout_ms:
                self._state = CircuitState.HALF_OPEN
                self._half_open_calls = 0

    @property
    def state(self) -> CircuitState:
        self._refresh()
        return self._state

    @property
    def failure_count(self) -> int:
        return self._failure_count

    @property
    def opened_at_ms(self) -> int | None:
        return self._opened_at_ms

    def allow_request(self) -> bool:
        self._refresh()
        if self._state is CircuitState.CLOSED:
            return True
        if self._state is CircuitState.OPEN:
            return False
        if self._half_open_calls >= self._policy.half_open_max_calls:
            return False
        self._half_open_calls += 1
        return True

    def record_success(self) -> None:
        self._refresh()
        if self._state is CircuitState.OPEN:
            raise ProviderRecoveryError(
                "INVALID_STATE_TRANSITION",
                "cannot record success while the circuit is open",
            )
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._opened_at_ms = None
        self._half_open_calls = 0

    def record_failure(self) -> None:
        self._refresh()
        if self._state is CircuitState.OPEN:
            return
        if self._state is CircuitState.HALF_OPEN:
            self._state = CircuitState.OPEN
            self._opened_at_ms = self._now_ms()
            self._failure_count += 1
            self._half_open_calls = 0
            return
        self._failure_count += 1
        if self._failure_count >= self._policy.failure_threshold:
            self._state = CircuitState.OPEN
            self._opened_at_ms = self._now_ms()
            self._half_open_calls = 0

    def reset(self) -> None:
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._opened_at_ms = None
        self._half_open_calls = 0


@dataclass(frozen=True, slots=True)
class ProviderDescriptor:
    provider_id: str
    cost_model: CostModel = CostModel.FREE

    def __post_init__(self) -> None:
        _identifier(self.provider_id, "INVALID_PROVIDER_ID")
        if not isinstance(self.cost_model, CostModel):
            raise ProviderRecoveryError(
                "INVALID_PROVIDER_DESCRIPTOR", "cost_model must be a CostModel"
            )


@dataclass(frozen=True, slots=True)
class CandidateProgress:
    task_id: str
    generation: int
    completed_steps: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _identifier(self.task_id, "INVALID_PROGRESS", "task id")
        if (
            isinstance(self.generation, bool)
            or not isinstance(self.generation, int)
            or not 1 <= self.generation <= MAX_GENERATION
        ):
            raise ProviderRecoveryError(
                "INVALID_PROGRESS", f"generation must be an integer in 1..{MAX_GENERATION}"
            )
        if isinstance(self.completed_steps, (str, bytes)):
            raise ProviderRecoveryError(
                "INVALID_PROGRESS", "completed_steps must be a sequence of strings"
            )
        try:
            steps = tuple(self.completed_steps)
        except TypeError as error:
            raise ProviderRecoveryError(
                "INVALID_PROGRESS", "completed_steps must be a sequence of strings"
            ) from error
        if len(steps) > MAX_PROGRESS_STEPS:
            raise ProviderRecoveryError("INVALID_PROGRESS", "too many completed steps")
        if any(
            not isinstance(step, str)
            or not 1 <= len(step) <= MAX_IDENTIFIER_LENGTH
            or _IDENTIFIER.fullmatch(step) is None
            for step in steps
        ):
            raise ProviderRecoveryError(
                "INVALID_PROGRESS", "every completed step must be a bounded identifier"
            )
        if len(set(steps)) != len(steps):
            raise ProviderRecoveryError("INVALID_PROGRESS", "duplicate completed step")
        object.__setattr__(self, "completed_steps", steps)


@dataclass(frozen=True, slots=True)
class RecoveryDecision:
    provider: str | None
    action: RecoveryAction
    reason: str
    failure: FailureKind | None = None
    retry_attempt: int | None = None
    delay_ms: int | None = None
    preserve_progress: bool = False
    suspended: bool = False
    circuit: CircuitState = CircuitState.CLOSED
    progress: CandidateProgress | None = None
    fallback_provider: str | None = None
    authority: str = "NONE"
    production: str = "HOLD"

    def __post_init__(self) -> None:
        if self.authority != "NONE" or self.production != "HOLD":
            raise ProviderRecoveryError(
                "AUTHORITY_REFUSED", "recovery decisions cannot grant authority or leave HOLD"
            )
        if self.fallback_provider is not None:
            raise ProviderRecoveryError(
                "FALLBACK_FORBIDDEN", "automatic provider fallback is not permitted"
            )


@dataclass(frozen=True, slots=True)
class ProviderSnapshot:
    provider: str
    authorized: bool
    suspended: bool
    suspension_reason: FailureKind | None
    circuit: CircuitState
    consecutive_failures: int
    retry_attempts: int
    last_failure: FailureKind | None
    progress: CandidateProgress | None


@dataclass(frozen=True, slots=True)
class ExecutionDisposition:
    provider: str
    status: ExecutionStatus
    exit_code: int
    failure: FailureClassification | None
    decision: RecoveryDecision


@dataclass
class _ProviderRuntime:
    circuit: CircuitBreaker
    suspended: bool = False
    suspension_reason: FailureKind | None = None
    consecutive_failures: int = 0
    retry_attempts: int = 0
    last_failure: FailureKind | None = None
    progress: CandidateProgress | None = None


def _coerce_failure(value: object) -> FailureClassification:
    if isinstance(value, FailureClassification):
        return value
    if isinstance(value, ProviderErrorEvent):
        return classify_error_event(value)
    if isinstance(value, FailureKind):
        return classification_for_kind(value)
    raise ProviderRecoveryError("INVALID_FAILURE", "failure must be typed")


class ProviderRecoveryManager:
    """Deterministic per-provider recovery state machine.

    No method selects an alternate provider. Paid providers are denied unless
    both explicitly allowlisted and explicitly enabled with ``allow_paid=True``.
    """

    def __init__(
        self,
        authorized_providers: Iterable[str],
        *,
        providers: Iterable[ProviderDescriptor] = (),
        policy: ProviderRecoveryPolicy | None = None,
        circuit_policy: CircuitBreakerPolicy | None = None,
        clock_ms: Callable[[], int] | None = None,
        allow_paid: bool = False,
    ) -> None:
        if isinstance(authorized_providers, (str, bytes)):
            raise ProviderRecoveryError(
                "INVALID_ALLOWLIST", "authorized_providers must be a collection of provider ids"
            )
        try:
            entries = list(authorized_providers)
        except TypeError as error:
            raise ProviderRecoveryError(
                "INVALID_ALLOWLIST", "authorized_providers must be iterable"
            ) from error
        validated: list[str] = []
        seen: set[str] = set()
        for entry in entries:
            provider_id = _identifier(entry, "INVALID_PROVIDER_ID")
            if provider_id in seen:
                raise ProviderRecoveryError(
                    "DUPLICATE_PROVIDER", f"duplicate provider: {provider_id!r}"
                )
            seen.add(provider_id)
            validated.append(provider_id)

        selected_policy = policy if policy is not None else ProviderRecoveryPolicy()
        if not isinstance(selected_policy, ProviderRecoveryPolicy):
            raise ProviderRecoveryError(
                "INVALID_RECOVERY_POLICY", "expected a ProviderRecoveryPolicy"
            )
        selected_circuit = (
            circuit_policy if circuit_policy is not None else CircuitBreakerPolicy()
        )
        if not isinstance(selected_circuit, CircuitBreakerPolicy):
            raise ProviderRecoveryError(
                "INVALID_CIRCUIT_POLICY", "expected a CircuitBreakerPolicy"
            )
        if clock_ms is not None and not callable(clock_ms):
            raise ProviderRecoveryError("INVALID_CLOCK", "clock_ms must be callable")
        if not isinstance(allow_paid, bool):
            raise ProviderRecoveryError(
                "INVALID_PAID_POLICY", "allow_paid must be an explicit boolean"
            )

        descriptors: dict[str, ProviderDescriptor] = {}
        if isinstance(providers, (str, bytes)):
            raise ProviderRecoveryError(
                "INVALID_PROVIDER_DESCRIPTOR", "providers must describe provider ids"
            )
        for descriptor in providers:
            if not isinstance(descriptor, ProviderDescriptor):
                raise ProviderRecoveryError(
                    "INVALID_PROVIDER_DESCRIPTOR", "expected ProviderDescriptor entries"
                )
            if descriptor.provider_id in descriptors:
                raise ProviderRecoveryError(
                    "DUPLICATE_PROVIDER",
                    f"duplicate provider descriptor: {descriptor.provider_id!r}",
                )
            descriptors[descriptor.provider_id] = descriptor

        self._authorized = frozenset(validated)
        self._policy = selected_policy
        self._descriptors = descriptors
        self._allow_paid = allow_paid
        self._clock_ms: Callable[[], int] = clock_ms or _monotonic_ms
        self._runtimes: dict[str, _ProviderRuntime] = {
            provider: _ProviderRuntime(
                circuit=CircuitBreaker(selected_circuit, clock_ms=self._clock_ms)
            )
            for provider in validated
        }

    @property
    def authorized_providers(self) -> frozenset[str]:
        return self._authorized

    def _require_authorized(self, provider: str) -> _ProviderRuntime:
        validated = _identifier(provider, "INVALID_PROVIDER_ID")
        if validated not in self._authorized:
            raise ProviderRecoveryError(
                "PROVIDER_NOT_AUTHORIZED", f"provider is not allowlisted: {validated!r}"
            )
        return self._runtimes[validated]

    def _descriptor_for(self, provider: str) -> ProviderDescriptor | None:
        return self._descriptors.get(provider)

    def preflight(self, provider: str) -> RecoveryDecision:
        validated = _identifier(provider, "INVALID_PROVIDER_ID")
        runtime = self._runtimes.get(validated)
        if runtime is None:
            return RecoveryDecision(
                provider=validated,
                action=RecoveryAction.DENY,
                reason="PROVIDER_NOT_AUTHORIZED",
            )
        circuit = runtime.circuit.state
        if runtime.suspended:
            return RecoveryDecision(
                provider=validated,
                action=RecoveryAction.HOLD,
                reason="PROVIDER_SUSPENDED",
                suspended=True,
                circuit=circuit,
            )
        descriptor = self._descriptor_for(validated)
        if (
            descriptor is not None
            and descriptor.cost_model is CostModel.PAID
            and not self._allow_paid
        ):
            return RecoveryDecision(
                provider=validated,
                action=RecoveryAction.HOLD,
                reason="PAID_PROVIDER_NOT_AUTHORIZED",
                circuit=circuit,
            )
        if not runtime.circuit.allow_request():
            current = runtime.circuit.state
            reason = "CIRCUIT_OPEN" if current is CircuitState.OPEN else "HALF_OPEN_LIMIT"
            return RecoveryDecision(
                provider=validated,
                action=RecoveryAction.HOLD,
                reason=reason,
                circuit=current,
            )
        return RecoveryDecision(
            provider=validated,
            action=RecoveryAction.ALLOW,
            reason="PROVIDER_AUTHORIZED",
            circuit=runtime.circuit.state,
        )

    def record_failure(
        self,
        provider: str,
        failure: FailureClassification | ProviderErrorEvent | FailureKind,
        *,
        progress: CandidateProgress | None = None,
    ) -> RecoveryDecision:
        runtime = self._require_authorized(provider)
        classification = _coerce_failure(failure)
        if progress is not None and not isinstance(progress, CandidateProgress):
            raise ProviderRecoveryError(
                "INVALID_PROGRESS", "progress must be a CandidateProgress"
            )
        if progress is not None:
            runtime.progress = progress

        if runtime.suspended:
            return RecoveryDecision(
                provider=provider,
                action=RecoveryAction.HOLD,
                reason="PROVIDER_SUSPENDED",
                failure=classification.kind,
                preserve_progress=classification.preserve_candidate_progress,
                suspended=True,
                circuit=runtime.circuit.state,
                progress=runtime.progress,
            )

        runtime.last_failure = classification.kind
        runtime.consecutive_failures += 1

        if classification.kind is FailureKind.AUTHENTICATION_FAILURE:
            runtime.suspended = True
            runtime.suspension_reason = classification.kind
            runtime.retry_attempts = 0
            runtime.circuit.record_failure()
            return RecoveryDecision(
                provider=provider,
                action=RecoveryAction.SUSPEND,
                reason="AUTHENTICATION_FAILURE_SUSPENDS_PROVIDER",
                failure=classification.kind,
                suspended=True,
                circuit=runtime.circuit.state,
                progress=runtime.progress,
            )

        if classification.kind is FailureKind.RESOURCE_EXHAUSTED:
            runtime.retry_attempts = 0
            runtime.circuit.record_failure()
            return RecoveryDecision(
                provider=provider,
                action=RecoveryAction.HOLD,
                reason="RESOURCE_EXHAUSTED",
                failure=classification.kind,
                circuit=runtime.circuit.state,
                progress=runtime.progress,
            )

        if classification.qualified and classification.retryable:
            runtime.retry_attempts += 1
            runtime.circuit.record_failure()
            circuit = runtime.circuit.state
            if circuit is CircuitState.OPEN:
                return RecoveryDecision(
                    provider=provider,
                    action=RecoveryAction.HOLD,
                    reason="CIRCUIT_OPEN",
                    failure=classification.kind,
                    retry_attempt=runtime.retry_attempts,
                    preserve_progress=classification.preserve_candidate_progress,
                    circuit=circuit,
                    progress=runtime.progress,
                )
            if runtime.retry_attempts >= self._policy.max_attempts:
                return RecoveryDecision(
                    provider=provider,
                    action=RecoveryAction.HOLD,
                    reason="RETRY_BUDGET_EXHAUSTED",
                    failure=classification.kind,
                    retry_attempt=runtime.retry_attempts,
                    preserve_progress=classification.preserve_candidate_progress,
                    circuit=circuit,
                    progress=runtime.progress,
                )
            delay = self._policy.delay_ms(runtime.retry_attempts)
            return RecoveryDecision(
                provider=provider,
                action=RecoveryAction.RETRY,
                reason="BOUNDED_RETRY",
                failure=classification.kind,
                retry_attempt=runtime.retry_attempts,
                delay_ms=delay,
                preserve_progress=classification.preserve_candidate_progress,
                circuit=circuit,
                progress=runtime.progress,
            )

        runtime.retry_attempts = 0
        runtime.circuit.record_failure()
        if classification.kind is FailureKind.UNKNOWN:
            reason = "UNQUALIFIED_FAILURE"
        else:
            reason = classification.kind.value
        return RecoveryDecision(
            provider=provider,
            action=RecoveryAction.HOLD,
            reason=reason,
            failure=classification.kind,
            circuit=runtime.circuit.state,
            progress=runtime.progress,
        )

    def record_success(self, provider: str) -> RecoveryDecision:
        runtime = self._require_authorized(provider)
        runtime.circuit.record_success()
        runtime.consecutive_failures = 0
        runtime.retry_attempts = 0
        runtime.last_failure = None
        runtime.progress = None
        if runtime.suspended:
            return RecoveryDecision(
                provider=provider,
                action=RecoveryAction.HOLD,
                reason="PROVIDER_SUSPENDED",
                suspended=True,
                circuit=runtime.circuit.state,
            )
        return RecoveryDecision(
            provider=provider,
            action=RecoveryAction.ALLOW,
            reason="EXECUTION_SUCCEEDED",
            circuit=runtime.circuit.state,
        )

    def resume_provider(self, provider: str) -> RecoveryDecision:
        runtime = self._require_authorized(provider)
        runtime.suspended = False
        runtime.suspension_reason = None
        runtime.consecutive_failures = 0
        runtime.retry_attempts = 0
        runtime.last_failure = None
        runtime.circuit.reset()
        return RecoveryDecision(
            provider=provider,
            action=RecoveryAction.ALLOW,
            reason="PROVIDER_RESUMED",
            circuit=runtime.circuit.state,
            progress=runtime.progress,
        )

    def checkpoint_progress(self, provider: str, progress: CandidateProgress) -> None:
        runtime = self._require_authorized(provider)
        if not isinstance(progress, CandidateProgress):
            raise ProviderRecoveryError(
                "INVALID_PROGRESS", "progress must be a CandidateProgress"
            )
        runtime.progress = progress

    def progress(self, provider: str) -> CandidateProgress | None:
        return self._require_authorized(provider).progress

    def snapshot(self, provider: str) -> ProviderSnapshot:
        validated = _identifier(provider, "INVALID_PROVIDER_ID")
        runtime = self._runtimes.get(validated)
        if runtime is None:
            return ProviderSnapshot(
                provider=validated,
                authorized=False,
                suspended=False,
                suspension_reason=None,
                circuit=CircuitState.CLOSED,
                consecutive_failures=0,
                retry_attempts=0,
                last_failure=None,
                progress=None,
            )
        return ProviderSnapshot(
            provider=validated,
            authorized=True,
            suspended=runtime.suspended,
            suspension_reason=runtime.suspension_reason,
            circuit=runtime.circuit.state,
            consecutive_failures=runtime.consecutive_failures,
            retry_attempts=runtime.retry_attempts,
            last_failure=runtime.last_failure,
            progress=runtime.progress,
        )

    def observe_outcome(
        self,
        outcome: StructuredExecutionOutcome,
        *,
        progress: CandidateProgress | None = None,
    ) -> ExecutionDisposition:
        classified = classify_outcome(outcome)
        provider = classified.provider
        if provider not in self._authorized:
            decision = RecoveryDecision(
                provider=provider,
                action=RecoveryAction.DENY,
                reason="PROVIDER_NOT_AUTHORIZED",
                failure=classified.failure.kind if classified.failure is not None else None,
            )
            return ExecutionDisposition(
                provider=provider,
                status=classified.status,
                exit_code=classified.exit_code,
                failure=classified.failure,
                decision=decision,
            )
        if classified.status is ExecutionStatus.SUCCESS:
            decision = self.record_success(provider)
        else:
            if classified.failure is None:
                raise ProviderRecoveryError(
                    "INVALID_EXECUTION_OUTCOME", "failed outcome requires a classification"
                )
            decision = self.record_failure(provider, classified.failure, progress=progress)
        return ExecutionDisposition(
            provider=provider,
            status=classified.status,
            exit_code=classified.exit_code,
            failure=classified.failure,
            decision=decision,
        )
