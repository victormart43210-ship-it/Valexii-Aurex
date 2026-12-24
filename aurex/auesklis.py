"""Persistent AUESKLIS orchestration over SCRIPTOR and canonical SQLite worker state.

This module connects validated SCRIPTOR engineering assignments, deterministic
provider recovery decisions and the canonical fenced SQLite worker mechanism. It
is a local library only: no network, no paid inference, no arbitrary assignment
commands, and no authority grants. Every observation remains UNVERIFIED.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from aurex.database import get_db, get_job
from aurex.fenced_worker import (
    cancel_job,
    claim_job,
    classify_job,
    fail_job,
    finalize_job,
    recover_expired_leases,
)
from aurex.provider_recovery import (
    CandidateProgress,
    ProviderErrorEvent,
    ProviderRecoveryManager,
    RecoveryAction,
    RecoveryDecision,
    StructuredExecutionOutcome,
    classify_exception,
)
from aurex.real_offline_probe import execute_sqlite_roundtrip
from aurex.scriptor import (
    EngineeringAssignment,
    RetryPolicy,
    validate_assignment,
)

CONTRACT_VERSION = "aurex.auesklis.orchestration.v1"
BOUNDARY_NAME = "offline_probe_sqlite_roundtrip_v1"
PROBE_PARAMS: Mapping[str, str] = {"probe": "sqlite_roundtrip_v1"}
RETRY_ELIGIBLE_BOUNDARIES = frozenset({BOUNDARY_NAME})
JOB_KIND = "regression_scan"

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*\Z")
_STEP = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
_MAX_IDENTIFIER_LENGTH = 128

_ASSIGNMENTS_SQL = """
CREATE TABLE IF NOT EXISTS auesklis_assignments (
    task_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    writer_id TEXT NOT NULL,
    base_sha TEXT NOT NULL,
    paths_json TEXT NOT NULL,
    max_attempts INTEGER NOT NULL,
    backoff_ms INTEGER NOT NULL,
    contract TEXT NOT NULL,
    authority TEXT NOT NULL,
    production TEXT NOT NULL,
    provider TEXT NOT NULL,
    job_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (task_id, generation),
    UNIQUE (job_id)
)
"""

_CHECKPOINTS_SQL = """
CREATE TABLE IF NOT EXISTS auesklis_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    lease_generation INTEGER NOT NULL,
    worker_id TEXT NOT NULL,
    step TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE (job_id, lease_generation, step)
)
"""


class OrchestrationError(ValueError):
    """A stable, machine-readable rejection in the orchestration boundary."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def _default_clock() -> datetime:
    return datetime.now(UTC)


def _validate_provider(provider: object) -> str:
    if (
        not isinstance(provider, str)
        or not 1 <= len(provider) <= _MAX_IDENTIFIER_LENGTH
        or _IDENTIFIER.fullmatch(provider) is None
    ):
        raise OrchestrationError(
            "INVALID_PROVIDER_ID", "provider must be a bounded identifier"
        )
    return provider


def _assignment_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "task_id": row["task_id"],
        "generation": row["generation"],
        "writer_id": row["writer_id"],
        "base_sha": row["base_sha"],
        "paths": json.loads(row["paths_json"]),
        "retry": {
            "max_attempts": row["max_attempts"],
            "backoff_ms": row["backoff_ms"],
        },
        "contract": row["contract"],
        "authority": row["authority"],
        "production": row["production"],
        "provider": row["provider"],
        "job_id": row["job_id"],
        "created_at": row["created_at"],
    }


def _typed_assignment_from_row(row: sqlite3.Row) -> EngineeringAssignment:
    return EngineeringAssignment(
        task_id=row["task_id"],
        writer_id=row["writer_id"],
        base_sha=row["base_sha"],
        generation=row["generation"],
        paths=tuple(json.loads(row["paths_json"])),
        retry=RetryPolicy(
            max_attempts=row["max_attempts"],
            backoff_ms=row["backoff_ms"],
        ),
        contract=row["contract"],
        authority=row["authority"],
        production=row["production"],
    )


def _checkpoint_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "job_id": row["job_id"],
        "task_id": row["task_id"],
        "generation": row["generation"],
        "lease_generation": row["lease_generation"],
        "worker_id": row["worker_id"],
        "step": row["step"],
        "payload": json.loads(row["payload_json"]),
        "sha256": row["sha256"],
        "recorded_at": row["recorded_at"],
    }


def _decision_dict(decision: RecoveryDecision) -> dict[str, Any]:
    progress = decision.progress
    return {
        "provider": decision.provider,
        "action": decision.action.value,
        "reason": decision.reason,
        "failure": decision.failure.value if decision.failure is not None else None,
        "retry_attempt": decision.retry_attempt,
        "delay_ms": decision.delay_ms,
        "preserve_progress": decision.preserve_progress,
        "suspended": decision.suspended,
        "circuit": decision.circuit.value,
        "progress": (
            {
                "task_id": progress.task_id,
                "generation": progress.generation,
                "completed_steps": list(progress.completed_steps),
            }
            if progress is not None
            else None
        ),
        "fallback_provider": decision.fallback_provider,
        "authority": decision.authority,
        "production": decision.production,
    }


def _failure_kind_for_decision(decision: RecoveryDecision) -> str:
    if decision.action is RecoveryAction.SUSPEND:
        return "PROVIDER_SUSPEND"
    if decision.action is RecoveryAction.DENY:
        return "PROVIDER_DENIED"
    if decision.reason == "RETRY_BUDGET_EXHAUSTED":
        return "RETRY_BUDGET_EXHAUSTED"
    if decision.action is RecoveryAction.HOLD:
        return "PROVIDER_HOLD"
    if decision.action is RecoveryAction.RETRY:
        return "RETRY_BUDGET_EXHAUSTED"
    return "EXECUTION_FAILURE"


def _evidence_id(
    task_id: str, generation: int, base_sha: str, writer_id: str, job_id: str
) -> str:
    seed = (
        f"{task_id}\x00{generation}\x00{base_sha}\x00{writer_id}\x00{job_id}"
    ).encode()
    return "auesklis_ev_" + hashlib.sha256(seed).hexdigest()[:32]


def _job_id(task_id: str, generation: int, base_sha: str, writer_id: str) -> str:
    seed = f"{task_id}\x00{generation}\x00{base_sha}\x00{writer_id}".encode()
    return "asg_" + hashlib.sha256(seed).hexdigest()[:32]


def _assignment_row_matches(
    row: sqlite3.Row,
    assignment: EngineeringAssignment,
    paths_json: str,
    provider: str,
) -> bool:
    return bool(
        row["writer_id"] == assignment.writer_id
        and row["base_sha"] == assignment.base_sha
        and row["paths_json"] == paths_json
        and row["max_attempts"] == assignment.retry.max_attempts
        and row["backoff_ms"] == assignment.retry.backoff_ms
        and row["contract"] == assignment.contract
        and row["authority"] == assignment.authority
        and row["production"] == assignment.production
        and row["provider"] == provider
    )


class AuesklisOrchestrator:
    """Persistent, local, fail-closed assignment orchestration."""

    def __init__(
        self, db_path: str, *, clock: Callable[[], datetime] | None = None
    ) -> None:
        if not isinstance(db_path, str) or not db_path:
            raise OrchestrationError("INVALID_DB_PATH", "db_path must be a non-empty string")
        if clock is not None and not callable(clock):
            raise OrchestrationError("INVALID_CLOCK", "clock must be callable")
        self.db_path = db_path
        self._clock: Callable[[], datetime] = clock or _default_clock

    def _now(self) -> datetime:
        value = self._clock()
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise OrchestrationError(
                "INVALID_CLOCK", "clock must return a timezone-aware datetime"
            )
        return value.astimezone(UTC)

    def _now_iso(self) -> str:
        return self._now().isoformat()

    def _open(self) -> sqlite3.Connection:
        conn = get_db(self.db_path)
        try:
            with conn:
                conn.execute(_ASSIGNMENTS_SQL)
                conn.execute(_CHECKPOINTS_SQL)
        except BaseException:
            conn.close()
            raise
        return conn

    def persist_assignment(
        self,
        payload: Mapping[str, object] | EngineeringAssignment,
        *,
        provider: str,
    ) -> dict[str, Any]:
        """Persist one validated assignment identity and its canonical queued job."""
        provider_id = _validate_provider(provider)
        assignment = validate_assignment(payload)
        paths_json = json.dumps(list(assignment.paths), separators=(",", ":"))
        job_id = _job_id(
            assignment.task_id,
            assignment.generation,
            assignment.base_sha,
            assignment.writer_id,
        )
        created = False

        conn = self._open()
        try:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT * FROM auesklis_assignments WHERE task_id=? AND generation=?",
                (assignment.task_id, assignment.generation),
            ).fetchone()
            if existing is not None:
                if not _assignment_row_matches(
                    existing, assignment, paths_json, provider_id
                ):
                    raise OrchestrationError(
                        "ASSIGNMENT_CONFLICT",
                        "assignment identity already exists with different content",
                    )
                job_id = str(existing["job_id"])
                conn.commit()
            else:
                if assignment.generation > 1:
                    prior = conn.execute(
                        "SELECT * FROM auesklis_assignments WHERE task_id=? AND generation=?",
                        (assignment.task_id, assignment.generation - 1),
                    ).fetchone()
                    if prior is None:
                        raise OrchestrationError(
                            "PRIOR_GENERATION_REQUIRED",
                            "retry generation requires the immediately prior generation",
                        )
                    validate_assignment(
                        assignment, prior=_typed_assignment_from_row(prior)
                    )

                created_at = self._now_iso()
                params_json = json.dumps(dict(PROBE_PARAMS), sort_keys=True)
                try:
                    conn.execute(
                        """INSERT INTO jobs (
                           id, kind, state, idempotency_key, params_json, reservation_usd,
                           created_at, updated_at
                           ) VALUES (?, ?, 'queued', ?, ?, 0.0, ?, ?)""",
                        (
                            job_id,
                            JOB_KIND,
                            f"auesklis:{assignment.task_id}:{assignment.generation}",
                            params_json,
                            created_at,
                            created_at,
                        ),
                    )
                except sqlite3.IntegrityError as error:
                    raise OrchestrationError(
                        "IDEMPOTENCY_CONFLICT",
                        "canonical job identity conflicts with an existing job",
                    ) from error
                conn.execute(
                    """INSERT INTO auesklis_assignments (
                       task_id, generation, writer_id, base_sha, paths_json,
                       max_attempts, backoff_ms, contract, authority, production,
                       provider, job_id, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        assignment.task_id,
                        assignment.generation,
                        assignment.writer_id,
                        assignment.base_sha,
                        paths_json,
                        assignment.retry.max_attempts,
                        assignment.retry.backoff_ms,
                        assignment.contract,
                        assignment.authority,
                        assignment.production,
                        provider_id,
                        job_id,
                        created_at,
                    ),
                )
                conn.commit()
                created = True
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return self._persisted_result(job_id, assignment, created=created)

    def _persisted_result(
        self,
        job_id: str,
        assignment: EngineeringAssignment,
        *,
        created: bool,
    ) -> dict[str, Any]:
        stored = self.get_assignment(assignment.task_id, assignment.generation)
        job = get_job(self.db_path, job_id)
        if stored is None or job is None:
            raise OrchestrationError(
                "ASSIGNMENT_PERSISTENCE_FAILED", "persisted assignment or job missing"
            )
        return {
            "created": created,
            "assignment": stored,
            "job": job,
            "authority": "NONE",
            "production": "HOLD",
        }

    def get_assignment(
        self, task_id: str, generation: int
    ) -> dict[str, Any] | None:
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM auesklis_assignments WHERE task_id=? AND generation=?",
                (task_id, generation),
            ).fetchone()
        finally:
            conn.close()
        return _assignment_from_row(row) if row is not None else None

    def list_checkpoints(self, task_id: str, generation: int) -> list[dict[str, Any]]:
        assignment = self.get_assignment(task_id, generation)
        if assignment is None:
            return []
        conn = self._open()
        try:
            rows = conn.execute(
                "SELECT * FROM auesklis_checkpoints WHERE job_id=? ORDER BY id",
                (assignment["job_id"],),
            ).fetchall()
        finally:
            conn.close()
        return [_checkpoint_from_row(row) for row in rows]

    def _require_assignment(self, task_id: str, generation: int) -> dict[str, Any]:
        assignment = self.get_assignment(task_id, generation)
        if assignment is None:
            raise OrchestrationError(
                "ASSIGNMENT_NOT_FOUND",
                f"no persisted assignment for {task_id!r} generation {generation}",
            )
        return assignment

    def _lease_details(
        self,
        task_id: str,
        generation: int,
        lease: Mapping[str, Any],
    ) -> tuple[dict[str, Any], str, str, str, int]:
        assignment = self._require_assignment(task_id, generation)
        job_id = assignment["job_id"]
        if not isinstance(lease, Mapping):
            raise OrchestrationError("INVALID_LEASE", "lease must be a mapping")
        lease_job_id = lease.get("id")
        worker_id = lease.get("worker_id")
        token = lease.get("lease_token")
        lease_generation = lease.get("lease_generation")
        if (
            not isinstance(lease_job_id, str)
            or not isinstance(worker_id, str)
            or not worker_id
            or not isinstance(token, str)
            or not token
            or type(lease_generation) is not int
            or lease_generation < 1
        ):
            raise OrchestrationError("INVALID_LEASE", "lease ownership fields are invalid")
        if lease_job_id != job_id:
            raise OrchestrationError(
                "LEASE_MISMATCH", "lease does not belong to this assignment job"
            )
        return assignment, job_id, worker_id, token, lease_generation

    def acquire(
        self,
        task_id: str,
        generation: int,
        worker_id: str,
        *,
        ttl_seconds: int = 60,
    ) -> dict[str, Any]:
        assignment = self._require_assignment(task_id, generation)
        job_id = assignment["job_id"]
        now = self._now()
        claimed = claim_job(
            self.db_path, job_id, worker_id, ttl_seconds, now=now
        )
        if claimed is None:
            current = get_job(self.db_path, job_id)
            if current is not None and current["state"] == "running":
                raise OrchestrationError(
                    "DUPLICATE_ACQUISITION",
                    "assignment already has a live worker lease",
                )
            raise OrchestrationError(
                "ASSIGNMENT_NOT_ACQUIRABLE",
                f"assignment job is not acquirable (state={current['state'] if current else 'UNKNOWN'})",
            )
        self.checkpoint(
            task_id,
            generation,
            claimed,
            "ACQUIRED",
            {
                "worker_id": claimed["worker_id"],
                "lease_generation": claimed["lease_generation"],
                "lease_expires_at": claimed["lease_expires_at"],
                "base_sha": assignment["base_sha"],
            },
        )
        return claimed

    def checkpoint(
        self,
        task_id: str,
        generation: int,
        lease: Mapping[str, Any],
        step: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        assignment, job_id, worker_id, token, lease_generation = self._lease_details(
            task_id, generation, lease
        )
        if not isinstance(step, str) or _STEP.fullmatch(step) is None:
            raise OrchestrationError(
                "INVALID_CHECKPOINT", "checkpoint step must be a bounded identifier"
            )
        if not isinstance(payload, Mapping):
            raise OrchestrationError("INVALID_CHECKPOINT", "checkpoint payload must be a mapping")
        try:
            payload_json = json.dumps(
                dict(payload), sort_keys=True, allow_nan=False
            )
        except (TypeError, ValueError) as error:
            raise OrchestrationError(
                "INVALID_CHECKPOINT", "checkpoint payload must be JSON serializable"
            ) from error

        now_iso = self._now_iso()
        conn = self._open()
        try:
            conn.execute("BEGIN IMMEDIATE")
            job = conn.execute(
                """SELECT state, worker_id, lease_token, lease_generation, lease_expires_at
                   FROM jobs WHERE id=?""",
                (job_id,),
            ).fetchone()
            if (
                job is None
                or job["state"] != "running"
                or job["worker_id"] != worker_id
                or job["lease_token"] != token
                or job["lease_generation"] != lease_generation
                or not job["lease_expires_at"]
                or job["lease_expires_at"] <= now_iso
            ):
                raise OrchestrationError(
                    "STALE_WORKER",
                    "worker lease invalid, expired, cancelled, or superseded",
                )
            existing = conn.execute(
                """SELECT * FROM auesklis_checkpoints
                   WHERE job_id=? AND lease_generation=? AND step=?""",
                (job_id, lease_generation, step),
            ).fetchone()
            if existing is not None:
                if (
                    existing["payload_json"] != payload_json
                    or existing["worker_id"] != worker_id
                    or existing["task_id"] != task_id
                    or existing["generation"] != generation
                ):
                    raise OrchestrationError(
                        "CHECKPOINT_CONFLICT",
                        f"checkpoint {step!r} already exists with different content",
                    )
                conn.commit()
                return _checkpoint_from_row(existing)
            digest = hashlib.sha256(payload_json.encode()).hexdigest()
            cur = conn.execute(
                """INSERT INTO auesklis_checkpoints (
                   job_id, task_id, generation, lease_generation, worker_id,
                   step, payload_json, sha256, recorded_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    job_id,
                    task_id,
                    generation,
                    lease_generation,
                    worker_id,
                    step,
                    payload_json,
                    digest,
                    now_iso,
                ),
            )
            row = conn.execute(
                "SELECT * FROM auesklis_checkpoints WHERE id=?",
                (cur.lastrowid,),
            ).fetchone()
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        if row is None:
            raise OrchestrationError(
                "CHECKPOINT_PERSISTENCE_FAILED", "checkpoint row was not persisted"
            )
        return _checkpoint_from_row(row)

    def _fail_claimed(
        self, job_id: str, lease: Mapping[str, Any], error_kind: str
    ) -> None:
        written = fail_job(
            self.db_path,
            job_id,
            str(lease["worker_id"]),
            str(lease["lease_token"]),
            int(lease["lease_generation"]),
            error_kind=error_kind,
            now=self._now(),
        )
        if not written:
            raise OrchestrationError(
                "STALE_WORKER",
                "worker lease invalid, expired, cancelled, or superseded",
            )

    def execute_claimed(
        self,
        task_id: str,
        generation: int,
        lease: Mapping[str, Any],
        provider_manager: ProviderRecoveryManager,
        *,
        executor: Callable[[dict[str, object]], Mapping[str, object]] | None = None,
    ) -> dict[str, Any]:
        """Run the fixed offline boundary under provider recovery and lease fencing."""
        if not isinstance(provider_manager, ProviderRecoveryManager):
            raise OrchestrationError(
                "INVALID_PROVIDER_MANAGER",
                "provider_manager must be a ProviderRecoveryManager",
            )
        if executor is not None and not callable(executor):
            raise OrchestrationError("INVALID_EXECUTOR", "executor must be callable")
        assignment, job_id, worker_id, token, lease_generation = self._lease_details(
            task_id, generation, lease
        )
        provider = str(assignment["provider"])
        preflight = provider_manager.preflight(provider)
        preflight_dict = _decision_dict(preflight)
        self.checkpoint(
            task_id,
            generation,
            lease,
            "PROVIDER_PREFLIGHT",
            {"provider": provider, "decision": preflight_dict},
        )
        if preflight.action is not RecoveryAction.ALLOW:
            is_hold = preflight.action in (
                RecoveryAction.HOLD,
                RecoveryAction.SUSPEND,
            )
            step = "PROVIDER_HOLD" if is_hold else "PROVIDER_DENIED"
            self.checkpoint(
                task_id,
                generation,
                lease,
                step,
                {"provider": provider, "decision": preflight_dict},
            )
            kind = _failure_kind_for_decision(preflight)
            self._fail_claimed(job_id, lease, kind)
            return {
                "status": "HOLD" if is_hold else "DENIED",
                "executed": False,
                "observation": None,
                "provider": provider,
                "provider_decision": preflight_dict,
                "provider_decisions": [preflight_dict],
                "retry_decisions": [],
                "error_kind": kind,
                "verification": "UNVERIFIED",
                "authority": "NONE",
                "production": "HOLD",
            }

        self.checkpoint(
            task_id,
            generation,
            lease,
            "EXECUTION_STARTED",
            {
                "boundary": BOUNDARY_NAME,
                "params": dict(PROBE_PARAMS),
                "provider": provider,
            },
        )
        max_attempts = int(assignment["retry"]["max_attempts"])
        decisions: list[dict[str, Any]] = [preflight_dict]
        retry_decisions: list[dict[str, Any]] = []
        last_decision = preflight
        attempt = 0
        while attempt < max_attempts:
            attempt += 1
            probe_result: dict[str, object] | None = None
            failure: Exception | None = None
            try:
                if executor is None:
                    raw: Mapping[str, object] = execute_sqlite_roundtrip(
                        dict(PROBE_PARAMS)
                    )
                else:
                    raw = executor(dict(PROBE_PARAMS))
                if not isinstance(raw, Mapping):
                    raise TypeError("executor must return a mapping")
                candidate = dict(raw)
                json.dumps(candidate, sort_keys=True, allow_nan=False)
                probe_result = candidate
            except Exception as exc:
                failure = exc

            if failure is None and probe_result is not None:
                outcome = StructuredExecutionOutcome(provider=provider, exit_code=0)
                disposition = provider_manager.observe_outcome(outcome)
                decision = disposition.decision
                decision_dict = _decision_dict(decision)
                decisions.append(decision_dict)
                probe_canonical = json.dumps(probe_result, sort_keys=True).encode()
                probe_digest = hashlib.sha256(probe_canonical).hexdigest()
                self.checkpoint(
                    task_id,
                    generation,
                    lease,
                    f"ATTEMPT_{attempt}_EXECUTION_COMPLETED",
                    {"attempt": attempt, "probe_sha256": probe_digest},
                )
                self.checkpoint(
                    task_id,
                    generation,
                    lease,
                    f"ATTEMPT_{attempt}_PROVIDER_DECISION",
                    {"attempt": attempt, "decision": decision_dict},
                )
                last_decision = decision
                if decision.action is not RecoveryAction.ALLOW:
                    break
                observation = {
                    "schema": CONTRACT_VERSION,
                    "boundary": BOUNDARY_NAME,
                    "task_id": task_id,
                    "writer_id": assignment["writer_id"],
                    "base_sha": assignment["base_sha"],
                    "generation": generation,
                    "job_id": job_id,
                    "lease_generation": lease_generation,
                    "provider": provider,
                    "probe": probe_result,
                    "provider_decision": decision_dict,
                    "verification": "NOT VERIFIED",
                    "authority": "NONE",
                    "production": "HOLD",
                }
                return {
                    "status": "SUCCEEDED",
                    "executed": True,
                    "observation": observation,
                    "provider": provider,
                    "provider_decision": decision_dict,
                    "provider_decisions": decisions,
                    "retry_decisions": retry_decisions,
                    "error_kind": None,
                    "verification": "UNVERIFIED",
                    "authority": "NONE",
                    "production": "HOLD",
                }

            if failure is None:
                raise OrchestrationError(
                    "INVALID_EXECUTION_STATE",
                    "execution produced neither an observation nor a failure",
                )
            classification = classify_exception(failure)
            event = ProviderErrorEvent(error_code=classification.kind.value)
            outcome = StructuredExecutionOutcome(
                provider=provider, exit_code=1, error=event
            )
            progress = CandidateProgress(
                task_id=task_id,
                generation=generation,
                completed_steps=("PROVIDER_PREFLIGHT", "EXECUTION_STARTED"),
            )
            disposition = provider_manager.observe_outcome(
                outcome, progress=progress
            )
            decision = disposition.decision
            decision_dict = _decision_dict(decision)
            decisions.append(decision_dict)
            if decision.action is RecoveryAction.RETRY:
                retry_decisions.append(decision_dict)
            self.checkpoint(
                task_id,
                generation,
                lease,
                f"ATTEMPT_{attempt}_FAILED",
                {
                    "attempt": attempt,
                    "failure_kind": classification.kind.value,
                    "failure_layer": classification.layer.value,
                    "error_type": type(failure).__name__,
                },
            )
            self.checkpoint(
                task_id,
                generation,
                lease,
                f"ATTEMPT_{attempt}_PROVIDER_DECISION",
                {"attempt": attempt, "decision": decision_dict},
            )
            last_decision = decision
            if decision.action is RecoveryAction.RETRY:
                if BOUNDARY_NAME not in RETRY_ELIGIBLE_BOUNDARIES:
                    break
                continue
            break

        kind = _failure_kind_for_decision(last_decision)
        is_hold = last_decision.action in (
            RecoveryAction.HOLD,
            RecoveryAction.SUSPEND,
        )
        if is_hold:
            final_step = "PROVIDER_HOLD"
            status = "HOLD"
        elif last_decision.action is RecoveryAction.DENY:
            final_step = "PROVIDER_DENIED"
            status = "DENIED"
        else:
            final_step = "EXECUTION_FAILED"
            status = "FAILED"
        final_decision_dict = _decision_dict(last_decision)
        self.checkpoint(
            task_id,
            generation,
            lease,
            final_step,
            {
                "provider": provider,
                "error_kind": kind,
                "attempts": attempt,
                "decision": final_decision_dict,
                "retry_decisions": retry_decisions,
            },
        )
        self._fail_claimed(job_id, lease, kind)
        return {
            "status": status,
            "executed": False,
            "observation": None,
            "provider": provider,
            "provider_decision": final_decision_dict,
            "provider_decisions": decisions,
            "retry_decisions": retry_decisions,
            "attempts": attempt,
            "error_kind": kind,
            "verification": "UNVERIFIED",
            "authority": "NONE",
            "production": "HOLD",
        }

    def finalize_claimed(
        self,
        task_id: str,
        generation: int,
        lease: Mapping[str, Any],
        execution_result: Mapping[str, Any],
    ) -> dict[str, Any]:
        assignment, job_id, worker_id, token, lease_generation = self._lease_details(
            task_id, generation, lease
        )
        if execution_result.get("status") != "SUCCEEDED":
            raise OrchestrationError(
                "EXECUTION_NOT_SUCCESSFUL",
                "only successful observations can be finalized",
            )
        observation = execution_result.get("observation")
        if not isinstance(observation, Mapping):
            raise OrchestrationError(
                "INVALID_OBSERVATION", "observation must be a mapping"
            )
        observation_dict = dict(observation)
        if (
            observation_dict.get("task_id") != task_id
            or observation_dict.get("writer_id") != assignment["writer_id"]
            or observation_dict.get("base_sha") != assignment["base_sha"]
            or observation_dict.get("generation") != generation
            or observation_dict.get("job_id") != job_id
            or observation_dict.get("lease_generation") != lease_generation
        ):
            raise OrchestrationError(
                "OBSERVATION_BINDING_MISMATCH",
                "observation does not match assignment identity and lease fence",
            )
        canonical = json.dumps(observation_dict, sort_keys=True).encode()
        digest = hashlib.sha256(canonical).hexdigest()
        evidence_id = _evidence_id(
            task_id,
            generation,
            str(assignment["base_sha"]),
            str(assignment["writer_id"]),
            job_id,
        )
        try:
            job = finalize_job(
                self.db_path,
                job_id,
                worker_id,
                token,
                lease_generation,
                observation_dict,
                digest,
                evidence_id,
                now=self._now(),
            )
        except ValueError as error:
            if "lease" in str(error).lower():
                raise OrchestrationError("STALE_WORKER", str(error)) from error
            raise
        return {
            "status": "SUCCEEDED",
            "executed": True,
            "replayed": False,
            "job": job,
            "evidence_id": evidence_id,
            "observation_sha256": digest,
            "observation": observation_dict,
            "provider_decision": execution_result.get("provider_decision"),
            "provider_decisions": execution_result.get("provider_decisions", []),
            "retry_decisions": execution_result.get("retry_decisions", []),
            "verification": "UNVERIFIED",
            "authority": "NONE",
            "production": "HOLD",
        }

    def run_assignment(
        self,
        task_id: str,
        generation: int,
        worker_id: str,
        provider_manager: ProviderRecoveryManager,
        *,
        ttl_seconds: int = 60,
        executor: Callable[[dict[str, object]], Mapping[str, object]] | None = None,
    ) -> dict[str, Any]:
        """Acquire, execute and finalize once; a completed assignment replays no effect."""
        assignment = self._require_assignment(task_id, generation)
        existing = get_job(self.db_path, assignment["job_id"])
        if existing is not None and existing["state"] == "succeeded":
            return self._replayed_result(assignment, existing)
        lease = self.acquire(task_id, generation, worker_id, ttl_seconds=ttl_seconds)
        executed = self.execute_claimed(
            task_id, generation, lease, provider_manager, executor=executor
        )
        if executed["status"] != "SUCCEEDED":
            result = dict(executed)
            result["job"] = get_job(self.db_path, assignment["job_id"])
            result["replayed"] = False
            return result
        return self.finalize_claimed(task_id, generation, lease, executed)

    def _replayed_result(
        self, assignment: dict[str, Any], job: dict[str, Any]
    ) -> dict[str, Any]:
        evidence_id = job.get("evidence_id")
        evidence = self._get_evidence(str(evidence_id)) if evidence_id else None
        result = job.get("result")
        observation = (
            result.get("observation")
            if isinstance(result, dict) and isinstance(result.get("observation"), Mapping)
            else None
        )
        provider_decision = (
            observation.get("provider_decision")
            if isinstance(observation, Mapping)
            else None
        )
        return {
            "status": "SUCCEEDED",
            "executed": False,
            "replayed": True,
            "job": job,
            "evidence_id": evidence_id,
            "observation_sha256": evidence["sha256"] if evidence else None,
            "observation": observation,
            "provider_decision": provider_decision,
            "provider_decisions": [],
            "retry_decisions": [],
            "verification": "UNVERIFIED" if evidence else "UNKNOWN",
            "authority": "NONE",
            "production": "HOLD",
        }

    def _get_evidence(self, evidence_id: str) -> dict[str, Any] | None:
        conn = self._open()
        try:
            row = conn.execute(
                "SELECT * FROM evidence_records WHERE id=?", (evidence_id,)
            ).fetchone()
        finally:
            conn.close()
        return dict(row) if row is not None else None

    def status(self, task_id: str, generation: int) -> dict[str, Any]:
        assignment = self.get_assignment(task_id, generation)
        base: dict[str, Any] = {
            "task_id": task_id,
            "generation": generation,
            "state": "UNKNOWN",
            "execution": "unknown",
            "outcome": "UNKNOWN",
            "verification": "UNVERIFIED",
            "authority": "NONE",
            "production": "HOLD",
            "assignment": assignment,
            "job": None,
            "checkpoints": [],
            "provider_decision": None,
            "evidence": None,
        }
        if assignment is None:
            return base
        job = get_job(self.db_path, assignment["job_id"])
        if job is None:
            return base
        checkpoints = self.list_checkpoints(task_id, generation)
        provider_decision: dict[str, Any] | None = None
        for item in checkpoints:
            candidate = item["payload"].get("decision")
            if isinstance(candidate, dict):
                provider_decision = candidate
        evidence = (
            self._get_evidence(str(job["evidence_id"]))
            if job.get("evidence_id")
            else None
        )
        execution, outcome = classify_job(job, now=self._now_iso())
        if job["state"] == "succeeded" and evidence is None:
            execution, outcome = "unknown", "UNKNOWN"
        return {
            **base,
            "state": job["state"],
            "execution": execution,
            "outcome": outcome,
            "assignment": assignment,
            "job": job,
            "checkpoints": checkpoints,
            "provider_decision": provider_decision,
            "evidence": evidence,
        }

    def cancel_assignment(self, task_id: str, generation: int) -> dict[str, Any]:
        assignment = self._require_assignment(task_id, generation)
        updated = cancel_job(
            self.db_path, assignment["job_id"], now=self._now()
        )
        if updated is None:
            raise OrchestrationError(
                "ASSIGNMENT_NOT_CANCELLABLE",
                "assignment job is already terminal or missing",
            )
        return updated

    def recover_expired(self) -> int:
        return recover_expired_leases(self.db_path, now=self._now())

    def export_handoff_receipt(self, task_id: str, generation: int) -> dict[str, Any]:
        """Read-only continuity receipt binding latest checkpoint SHA-256 without mutating state."""
        assignment = self._require_assignment(task_id, generation)
        job = get_job(self.db_path, assignment["job_id"])
        checkpoints = self.list_checkpoints(task_id, generation)
        latest_sha = str(checkpoints[-1]["sha256"]) if checkpoints else None
        completed_steps = [str(item["step"]) for item in checkpoints]
        return {
            "schema": CONTRACT_VERSION,
            "task_id": assignment["task_id"],
            "generation": assignment["generation"],
            "base_sha": assignment["base_sha"],
            "writer_id": assignment["writer_id"],
            "provider": assignment["provider"],
            "job_id": assignment["job_id"],
            "job_state": job["state"] if job is not None else "UNKNOWN",
            "checkpoint_count": len(checkpoints),
            "latest_checkpoint_sha256": latest_sha,
            "completed_steps": completed_steps,
            "authority": "NONE",
            "production": "HOLD",
        }
