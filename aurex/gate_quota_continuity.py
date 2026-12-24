"""AUESKLIS quota-aware multi-model continuity layer (gate / audit).

Reuses the verified stdlib foundation (`auesklis.py`, `provider_recovery.py`,
`workflows/budget.py`, `llm_telemetry.py`) without renaming existing modules.

NON-DELEGABLE INVARIANTS:
- ProviderRecoveryManager's FALLBACK_FORBIDDEN rule stays intact: automatic
  silent provider fallback is NEVER performed.
- QuotaState.UNKNOWN and stale/missing quota observations ALWAYS map to HOLD.
- PAID_FALLBACK=OFF by default (CostModel.PAID candidates are hard-denied
  unless explicitly authorized via allow_paid=True).
- Cross-model handoff defaults to require_human_approval=True. Pre-authorized
  continuity is permitted ONLY when explicitly opted in AND bounded by quota,
  privacy, resource (RAM), cost, and provider-preflight limits.
- Zero network I/O, zero credential reads, zero prompt text in telemetry.
- authority="NONE", production="HOLD", financial_authority="NONE".
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from aurex.auesklis import AuesklisOrchestrator
from aurex.llm_telemetry import ObservedEvent
from aurex.provider_recovery import (
    CostModel,
    ProviderRecoveryManager,
    RecoveryAction,
)
from aurex.workflows.budget import BudgetGuard

CONTRACT_VERSION = "valexii.gate.quota_continuity.v1"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_DEFAULT_MAX_OBSERVATION_AGE = timedelta(minutes=5)


class ContinuityError(ValueError):
    """Stable machine-readable rejection in the quota continuity gate."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


class QuotaState(str, Enum):
    AVAILABLE = "AVAILABLE"
    LOW = "LOW"
    EXHAUSTED = "EXHAUSTED"
    UNKNOWN = "UNKNOWN"


class ContinuityAction(str, Enum):
    STAY = "STAY"
    PROPOSE_HANDOFF = "PROPOSE_HANDOFF"
    HOLD = "HOLD"
    DENY = "DENY"


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _check_id(value: object, label: str) -> str:
    if not isinstance(value, str) or _ID_RE.fullmatch(value) is None:
        raise ContinuityError("INVALID_IDENTIFIER", f"{label} must be a bounded identifier")
    return value


def _check_utc(dt: object, label: str) -> datetime:
    if not isinstance(dt, datetime) or dt.tzinfo is None or dt.utcoffset() is None:
        raise ContinuityError("INVALID_TIMESTAMP", f"{label} must be timezone-aware")
    return dt.astimezone(UTC)


def _check_sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise ContinuityError("INVALID_SHA256", f"{label} must be 64 lowercase hex chars")
    return value


@dataclass(frozen=True, slots=True)
class ProviderQualification:
    """Explicit qualification metadata bounding cost, privacy, and host resources."""

    provider_id: str
    cost_model: CostModel = CostModel.FREE
    is_local_loopback: bool = False
    privacy_approved: bool = False
    min_avail_ram_mib: int = 0
    max_requests_per_handoff: int = 1

    def __post_init__(self) -> None:
        _check_id(self.provider_id, "provider_id")
        if not isinstance(self.cost_model, CostModel):
            raise ContinuityError("INVALID_COST_MODEL", "cost_model must be a CostModel")
        if not isinstance(self.is_local_loopback, bool) or not isinstance(self.privacy_approved, bool):
            raise ContinuityError("INVALID_QUALIFICATION", "boolean flags required")
        if isinstance(self.min_avail_ram_mib, bool) or not isinstance(self.min_avail_ram_mib, int) or self.min_avail_ram_mib < 0:
            raise ContinuityError("INVALID_RESOURCE_BOUND", "min_avail_ram_mib must be >= 0")
        if isinstance(self.max_requests_per_handoff, bool) or not isinstance(self.max_requests_per_handoff, int) or self.max_requests_per_handoff < 1:
            raise ContinuityError("INVALID_QUOTA_BOUND", "max_requests_per_handoff must be >= 1")


@dataclass(frozen=True, slots=True)
class QuotaObservation:
    """Observed provider quota state (missing/stale observations downgrade to UNKNOWN -> HOLD)."""

    provider_id: str
    state: QuotaState
    observed_at_utc: datetime
    source_sha256: str
    remaining_requests: int | None = None
    remaining_tokens: int | None = None
    reset_at_utc: datetime | None = None

    def __post_init__(self) -> None:
        _check_id(self.provider_id, "provider_id")
        if not isinstance(self.state, QuotaState):
            raise ContinuityError("INVALID_QUOTA_STATE", "state must be a QuotaState")
        object.__setattr__(self, "observed_at_utc", _check_utc(self.observed_at_utc, "observed_at_utc"))
        _check_sha256(self.source_sha256, "source_sha256")
        for fld, val in (("remaining_requests", self.remaining_requests), ("remaining_tokens", self.remaining_tokens)):
            if val is not None and (isinstance(val, bool) or not isinstance(val, int) or val < 0):
                raise ContinuityError("INVALID_QUOTA_VALUE", f"{fld} must be None or nonnegative int")
        if self.reset_at_utc is not None:
            object.__setattr__(self, "reset_at_utc", _check_utc(self.reset_at_utc, "reset_at_utc"))

    def effective_state(self, *, now_utc: datetime, max_age: timedelta) -> QuotaState:
        now = _check_utc(now_utc, "now_utc")
        if self.observed_at_utc > now + timedelta(seconds=5):
            return QuotaState.UNKNOWN
        if now - self.observed_at_utc > max_age:
            return QuotaState.UNKNOWN
        if self.remaining_requests is not None and self.remaining_requests == 0:
            return QuotaState.EXHAUSTED
        if self.remaining_tokens is not None and self.remaining_tokens == 0:
            return QuotaState.EXHAUSTED
        return self.state


@dataclass(frozen=True, slots=True)
class AuthorizedHandoffPolicy:
    """Explicit continuity policy; defaults to human approval and PAID_FALLBACK=OFF."""

    primary_provider: str
    candidate_providers: tuple[str, ...]
    provider_qualifications: Mapping[str, ProviderQualification]
    allow_paid: bool = False
    require_human_approval: bool = True
    allow_preauthorized_local_continuity: bool = False
    allow_preauthorized_provider_continuity: bool = False
    max_handoffs_per_task: int = 3
    max_observation_age: timedelta = _DEFAULT_MAX_OBSERVATION_AGE

    def __post_init__(self) -> None:
        _check_id(self.primary_provider, "primary_provider")
        cands = tuple(self.candidate_providers)
        for cid in cands:
            _check_id(cid, "candidate_provider")
        if len(set(cands)) != len(cands):
            raise ContinuityError("DUPLICATE_CANDIDATE", "candidate_providers must be unique")
        if self.primary_provider in cands:
            raise ContinuityError("SELF_HANDOFF_FORBIDDEN", "primary_provider cannot also be a candidate")
        object.__setattr__(self, "candidate_providers", cands)
        if not all(isinstance(v, bool) for v in (
            self.allow_paid,
            self.require_human_approval,
            self.allow_preauthorized_local_continuity,
            self.allow_preauthorized_provider_continuity,
        )):
            raise ContinuityError("INVALID_POLICY_FLAG", "policy flags must be explicit booleans")
        if isinstance(self.max_handoffs_per_task, bool) or not isinstance(self.max_handoffs_per_task, int) or self.max_handoffs_per_task < 0:
            raise ContinuityError("INVALID_POLICY_BOUND", "max_handoffs_per_task must be >= 0")
        if not isinstance(self.max_observation_age, timedelta) or self.max_observation_age <= timedelta(0):
            raise ContinuityError("INVALID_POLICY_BOUND", "max_observation_age must be positive")
        if self.allow_preauthorized_provider_continuity and self.allow_paid:
            raise ContinuityError(
                "PREAUTHORIZED_PAID_HANDOFF_FORBIDDEN",
                "paid providers always require explicit per-handoff human approval",
            )


@dataclass(frozen=True, slots=True)
class HandoffProposal:
    """Immutable SHA-256-sealed proposal to advance generation onto an approved executor."""

    schema: str
    task_id: str
    generation: int
    next_generation: int
    base_sha: str
    from_provider: str
    to_provider: str
    trigger_reason: str
    cost_model: str
    is_local_loopback: bool
    checkpoint_sha256: str | None
    completed_steps: tuple[str, ...]
    requires_human_approval: bool
    preauthorized_by_policy: bool
    proposal_sha256: str
    authority: str = "NONE"
    production: str = "HOLD"
    paid_fallback: str = "OFF"


@dataclass(frozen=True, slots=True)
class ContinuityDecision:
    """Deterministic outcome of evaluating quota, recovery, privacy, cost, and resources."""

    action: ContinuityAction
    reason: str
    active_provider: str
    primary_quota_state: QuotaState
    proposal: HandoffProposal | None = None
    rejected_candidates: tuple[dict[str, str], ...] = ()
    authority: str = "NONE"
    production: str = "HOLD"
    paid_fallback: str = "OFF"


def _budget_exhausted(guard: BudgetGuard | None) -> bool:
    if guard is None:
        return False
    return bool(guard.quota_exhausted or (guard.limit_usd > Decimal(0) and guard.spent_usd + guard.reserved_usd >= guard.limit_usd))


class QuotaContinuityCoordinator:
    """Evaluate bounded continuity proposals without overriding FALLBACK_FORBIDDEN."""

    def __init__(self, policy: AuthorizedHandoffPolicy) -> None:
        if not isinstance(policy, AuthorizedHandoffPolicy):
            raise ContinuityError("INVALID_POLICY", "policy must be an AuthorizedHandoffPolicy")
        self._policy = policy

    @property
    def policy(self) -> AuthorizedHandoffPolicy:
        return self._policy

    def _check_candidate(
        self,
        candidate_id: str,
        *,
        provider_manager: ProviderRecoveryManager,
        quota_observations: Mapping[str, QuotaObservation],
        now_utc: datetime,
        avail_ram_mib: int | None,
    ) -> tuple[ProviderQualification | None, str | None]:
        qual = self._policy.provider_qualifications.get(candidate_id)
        if qual is None:
            return None, "UNQUALIFIED_CANDIDATE"
        if qual.cost_model is CostModel.PAID and not self._policy.allow_paid:
            return None, "PAID_FALLBACK_OFF"
        if not qual.privacy_approved:
            return None, "PRIVACY_NOT_APPROVED"
        if qual.min_avail_ram_mib > 0:
            if avail_ram_mib is None:
                return None, "RESOURCE_UNKNOWN_HOLD"
            if avail_ram_mib < qual.min_avail_ram_mib:
                return None, "INSUFFICIENT_RAM_RESOURCE_HOLD"

        obs = quota_observations.get(candidate_id)
        if obs is None:
            return None, "QUOTA_UNKNOWN_HOLD"
        eff_state = obs.effective_state(now_utc=now_utc, max_age=self._policy.max_observation_age)
        if eff_state is QuotaState.UNKNOWN:
            return None, "QUOTA_UNKNOWN_OR_STALE_HOLD"
        if eff_state is QuotaState.EXHAUSTED:
            return None, "QUOTA_EXHAUSTED"

        preflight = provider_manager.preflight(candidate_id)
        if preflight.action is not RecoveryAction.ALLOW:
            return None, f"PROVIDER_PREFLIGHT_{preflight.action.value}:{preflight.reason}"
        return qual, None

    def _requires_approval(self, qual: ProviderQualification) -> tuple[bool, bool]:
        """Return (requires_human_approval, preauthorized_by_policy)."""
        if self._policy.require_human_approval:
            return True, False
        if qual.cost_model is CostModel.PAID:
            return True, False
        if qual.is_local_loopback and self._policy.allow_preauthorized_local_continuity:
            return False, True
        if (not qual.is_local_loopback) and self._policy.allow_preauthorized_provider_continuity:
            return False, True
        return True, False

    def evaluate(
        self,
        *,
        task_id: str,
        generation: int,
        base_sha: str,
        provider_manager: ProviderRecoveryManager,
        quota_observations: Mapping[str, QuotaObservation],
        now_utc: datetime,
        checkpoint_sha256: str | None = None,
        completed_steps: Sequence[str] = (),
        handoffs_used: int = 0,
        avail_ram_mib: int | None = None,
        budget_guard: BudgetGuard | None = None,
    ) -> ContinuityDecision:
        _check_id(task_id, "task_id")
        if isinstance(generation, bool) or not isinstance(generation, int) or generation < 1:
            raise ContinuityError("INVALID_GENERATION", "generation must be int >= 1")
        if checkpoint_sha256 is not None:
            _check_sha256(checkpoint_sha256, "checkpoint_sha256")
        if isinstance(handoffs_used, bool) or not isinstance(handoffs_used, int) or handoffs_used < 0:
            raise ContinuityError("INVALID_HANDOFF_COUNT", "handoffs_used must be int >= 0")
        now = _check_utc(now_utc, "now_utc")
        if not isinstance(provider_manager, ProviderRecoveryManager):
            raise ContinuityError("INVALID_PROVIDER_MANAGER", "expected ProviderRecoveryManager")

        primary = self._policy.primary_provider
        paid_flag = "ON_EXPLICIT" if self._policy.allow_paid else "OFF"

        # 1. Primary quota check: UNKNOWN or stale NEVER defaults to AVAILABLE.
        primary_obs = quota_observations.get(primary)
        primary_state = (
            primary_obs.effective_state(now_utc=now, max_age=self._policy.max_observation_age)
            if primary_obs is not None
            else QuotaState.UNKNOWN
        )
        primary_preflight = provider_manager.preflight(primary)
        budget_hit = _budget_exhausted(budget_guard)

        if primary_state is QuotaState.UNKNOWN and primary_preflight.action is RecoveryAction.ALLOW and not budget_hit:
            return ContinuityDecision(
                action=ContinuityAction.HOLD,
                reason="PRIMARY_QUOTA_UNKNOWN_HOLD",
                active_provider=primary,
                primary_quota_state=QuotaState.UNKNOWN,
                paid_fallback=paid_flag,
            )

        primary_qual = self._policy.provider_qualifications.get(primary)
        if primary_qual is not None and primary_qual.cost_model is CostModel.PAID and not self._policy.allow_paid:
            trigger_reason: str | None = "PAID_FALLBACK_OFF"
        elif budget_hit:
            trigger_reason = "BUDGET_EXHAUSTED"
        elif primary_state is QuotaState.EXHAUSTED:
            trigger_reason = "QUOTA_EXHAUSTED"
        elif primary_preflight.action is not RecoveryAction.ALLOW:
            trigger_reason = f"PRIMARY_{primary_preflight.action.value}:{primary_preflight.reason}"
        else:
            trigger_reason = None

        if trigger_reason is None:
            stay_reason = "PRIMARY_AVAILABLE_LOW_QUOTA" if primary_state is QuotaState.LOW else "PRIMARY_AVAILABLE"
            return ContinuityDecision(
                action=ContinuityAction.STAY,
                reason=stay_reason,
                active_provider=primary,
                primary_quota_state=primary_state,
                paid_fallback=paid_flag,
            )

        # 2. Primary cannot run — never circumvent provider limits or exceed handoff budget.
        if handoffs_used >= self._policy.max_handoffs_per_task:
            return ContinuityDecision(
                action=ContinuityAction.HOLD,
                reason="HANDOFF_BUDGET_EXHAUSTED",
                active_provider=primary,
                primary_quota_state=primary_state,
                paid_fallback=paid_flag,
            )

        rejected: list[dict[str, str]] = []
        for cand_id in self._policy.candidate_providers:
            qual, reject_reason = self._check_candidate(
                cand_id,
                provider_manager=provider_manager,
                quota_observations=quota_observations,
                now_utc=now,
                avail_ram_mib=avail_ram_mib,
            )
            if qual is None:
                rejected.append({"provider_id": cand_id, "reason": reject_reason or "REJECTED"})
                continue

            req_approval, preauth = self._requires_approval(qual)
            steps_tuple = tuple(str(s) for s in completed_steps)
            core = {
                "schema": CONTRACT_VERSION,
                "task_id": task_id,
                "generation": generation,
                "next_generation": generation + 1,
                "base_sha": base_sha,
                "from_provider": primary,
                "to_provider": cand_id,
                "trigger_reason": trigger_reason,
                "cost_model": qual.cost_model.value,
                "is_local_loopback": qual.is_local_loopback,
                "checkpoint_sha256": checkpoint_sha256,
                "completed_steps": list(steps_tuple),
                "requires_human_approval": req_approval,
                "preauthorized_by_policy": preauth,
                "authority": "NONE",
                "production": "HOLD",
                "paid_fallback": paid_flag,
            }
            proposal = HandoffProposal(
                schema=CONTRACT_VERSION,
                task_id=task_id,
                generation=generation,
                next_generation=generation + 1,
                base_sha=base_sha,
                from_provider=primary,
                to_provider=cand_id,
                trigger_reason=trigger_reason,
                cost_model=qual.cost_model.value,
                is_local_loopback=qual.is_local_loopback,
                checkpoint_sha256=checkpoint_sha256,
                completed_steps=steps_tuple,
                requires_human_approval=req_approval,
                preauthorized_by_policy=preauth,
                proposal_sha256=_canonical_sha256(core),
                authority="NONE",
                production="HOLD",
                paid_fallback=paid_flag,
            )
            return ContinuityDecision(
                action=ContinuityAction.PROPOSE_HANDOFF,
                reason="EXPLICIT_HANDOFF_PROPOSAL_ISSUED",
                active_provider=primary,
                primary_quota_state=primary_state,
                proposal=proposal,
                rejected_candidates=tuple(rejected),
                paid_fallback=paid_flag,
            )

        return ContinuityDecision(
            action=ContinuityAction.HOLD,
            reason="NO_ELIGIBLE_CONTINUITY_CANDIDATE",
            active_provider=primary,
            primary_quota_state=primary_state,
            rejected_candidates=tuple(rejected),
            paid_fallback=paid_flag,
        )

    def evaluate_for_orchestrator(
        self,
        orchestrator: AuesklisOrchestrator,
        *,
        task_id: str,
        generation: int,
        provider_manager: ProviderRecoveryManager,
        quota_observations: Mapping[str, QuotaObservation],
        now_utc: datetime,
        handoffs_used: int = 0,
        avail_ram_mib: int | None = None,
        budget_guard: BudgetGuard | None = None,
    ) -> ContinuityDecision:
        """Bind continuity evaluation directly to a persisted AUESKLIS handoff receipt."""
        receipt = orchestrator.export_handoff_receipt(task_id, generation)
        return self.evaluate(
            task_id=str(receipt["task_id"]),
            generation=int(receipt["generation"]),
            base_sha=str(receipt["base_sha"]),
            provider_manager=provider_manager,
            quota_observations=quota_observations,
            now_utc=now_utc,
            checkpoint_sha256=receipt["latest_checkpoint_sha256"],
            completed_steps=receipt["completed_steps"],
            handoffs_used=handoffs_used,
            avail_ram_mib=avail_ram_mib,
            budget_guard=budget_guard,
        )


def accept_handoff_proposal(
    proposal: HandoffProposal,
    *,
    operator_approval_id: str | None = None,
) -> dict[str, Any]:
    """Validate proposal authorization before caller persists generation+1 in AUESKLIS."""
    if not isinstance(proposal, HandoffProposal):
        raise ContinuityError("INVALID_PROPOSAL", "expected a HandoffProposal")
    if proposal.authority != "NONE" or proposal.production != "HOLD":
        raise ContinuityError("AUTHORITY_REFUSED", "handoff cannot grant authority or leave HOLD")
    if proposal.requires_human_approval:
        if not operator_approval_id or _ID_RE.fullmatch(operator_approval_id) is None:
            raise ContinuityError(
                "HUMAN_APPROVAL_REQUIRED",
                "explicit operator_approval_id is required to accept this handoff proposal",
            )
    elif not proposal.preauthorized_by_policy:
        raise ContinuityError(
            "UNAUTHORIZED_HANDOFF",
            "proposal lacks both human approval and explicit pre-authorization",
        )
    approval_mode = "HUMAN_APPROVED" if proposal.requires_human_approval else "PREAUTHORIZED_POLICY"
    return {
        "accepted": True,
        "approval_mode": approval_mode,
        "operator_approval_id": operator_approval_id,
        "task_id": proposal.task_id,
        "prior_generation": proposal.generation,
        "next_generation": proposal.next_generation,
        "base_sha": proposal.base_sha,
        "from_provider": proposal.from_provider,
        "to_provider": proposal.to_provider,
        "checkpoint_sha256": proposal.checkpoint_sha256,
        "proposal_sha256": proposal.proposal_sha256,
        "authority": "NONE",
        "production": "HOLD",
        "paid_fallback": proposal.paid_fallback,
    }


def build_continuity_telemetry_event(
    *,
    run_id: str,
    event_index: int,
    decision: ContinuityDecision,
    observed_at_utc: datetime,
) -> ObservedEvent:
    """Emit a privacy-bounded numeric-only ObservedEvent (zero prompts/secrets)."""
    now = _check_utc(observed_at_utc, "observed_at_utc")
    phase = (
        "COMPLETED"
        if decision.action is ContinuityAction.STAY
        else "HOLD"
        if decision.action in (ContinuityAction.HOLD, ContinuityAction.DENY)
        else "PROGRESS"
    )
    evidence_sha = _canonical_sha256(
        {
            "action": decision.action.value,
            "reason": decision.reason,
            "active_provider": decision.active_provider,
            "primary_quota_state": decision.primary_quota_state.value,
            "proposal_sha256": decision.proposal.proposal_sha256 if decision.proposal else None,
        }
    )
    return ObservedEvent(
        run_id=run_id,
        event_index=event_index,
        kind="backend",
        phase=phase,
        observed_at=now,
        evidence_sha256=evidence_sha,
        metrics={},
    )


# ---------------------------------------------------------------------------
# Evidence-bound multi-executor continuity handoffs (ELITE_002 Workstream 03)
# ---------------------------------------------------------------------------

EXECUTOR_HANDOFF_SCHEMA = "valexii.gate.executor_handoff.v1"
EXECUTOR_AVAILABILITY_SCHEMA = "valexii.gate.executor_availability.v2"
EXECUTOR_COMBINATION_SCHEMA = "valexii.gate.executor_combination.v1"
CONTINUITY_PROJECTION_SCHEMA = "valexii.imperium.continuity_summary.v2"


class ProbeStatus(str, Enum):
    """Distinct executor probe states; BINARY_PRESENT alone never qualifies execution."""

    BINARY_PRESENT = "BINARY_PRESENT"
    RUNTIME_AVAILABLE = "RUNTIME_AVAILABLE"
    QUOTA_UNKNOWN = "QUOTA_UNKNOWN"
    AUTHORIZATION_HOLD = "AUTHORIZATION_HOLD"
    RESOURCE_HOLD = "RESOURCE_HOLD"
    REAL_EXECUTION_VERIFIED = "REAL_EXECUTION_VERIFIED"


class EngineeringCombinationMode(str, Enum):
    """Configurable multi-executor engineering modes (Track III)."""

    A_ARCH_PLUS_IMPL = "A_ARCH_PLUS_IMPL"
    B_IMPL_PLUS_ADVERSARIAL_REVIEW = "B_IMPL_PLUS_ADVERSARIAL_REVIEW"
    C_DETERMINISTIC_PLUS_SELECTIVE_AI = "C_DETERMINISTIC_PLUS_SELECTIVE_AI"
    D_QUOTA_EXHAUSTION_HANDOFF = "D_QUOTA_EXHAUSTION_HANDOFF"
    E_LOCAL_CONTINUATION = "E_LOCAL_CONTINUATION"


@dataclass(frozen=True, slots=True)
class ExecutorCapabilityContract:
    """Unified capability contract across cloud CLIs and local inference runtimes."""

    executor_id: str
    provider: str
    cli: str
    model: str
    context_limit_tokens: int
    privacy_class: str
    task_capabilities: tuple[str, ...]
    min_avail_ram_mib: int
    requires_gpu_runtime: bool
    cost_authority: str
    adapter_ref: str
    is_local_loopback: bool
    default_cost_model: CostModel

    def to_dict(self, *, quota_state: QuotaState = QuotaState.UNKNOWN) -> dict[str, Any]:
        return {
            "executor_id": self.executor_id,
            "provider": self.provider,
            "cli": self.cli,
            "model": self.model,
            "context_limit_tokens": self.context_limit_tokens,
            "quota_state": quota_state.value,
            "privacy_class": self.privacy_class,
            "task_capabilities": list(self.task_capabilities),
            "resource_requirements": {
                "min_avail_ram_mib": self.min_avail_ram_mib,
                "requires_gpu_runtime": self.requires_gpu_runtime,
                "is_local_loopback": self.is_local_loopback,
            },
            "cost_authority": self.cost_authority,
            "default_cost_model": self.default_cost_model.value,
            "adapter_ref": self.adapter_ref,
        }


@dataclass(frozen=True, slots=True)
class ExecutorSpec:
    """Static descriptor for an authorized executor family (reuses existing adapters)."""

    executor_id: str
    binary_candidates: tuple[str, ...]
    adapter_ref: str
    is_local_loopback: bool
    min_avail_ram_mib: int
    requires_gpu_runtime: bool = False
    default_cost_model: CostModel = CostModel.PAID


AUTHORIZED_EXECUTORS: Mapping[str, ExecutorSpec] = {
    "gemini": ExecutorSpec(
        executor_id="gemini",
        binary_candidates=("gemini", "agy"),
        adapter_ref="aurex.adapters.base.ModelAdapter",
        is_local_loopback=False,
        min_avail_ram_mib=256,
        default_cost_model=CostModel.FREE,
    ),
    "claude": ExecutorSpec(
        executor_id="claude",
        binary_candidates=("claude",),
        adapter_ref="aurex.adapters.base.ModelAdapter",
        is_local_loopback=False,
        min_avail_ram_mib=256,
        default_cost_model=CostModel.PAID,
    ),
    "codex": ExecutorSpec(
        executor_id="codex",
        binary_candidates=("codex",),
        adapter_ref="aurex.adapters.base.ModelAdapter",
        is_local_loopback=False,
        min_avail_ram_mib=256,
        default_cost_model=CostModel.PAID,
    ),
    "opencode": ExecutorSpec(
        executor_id="opencode",
        binary_candidates=("opencode",),
        adapter_ref="aurex.adapters.openai_compatible.OpenAICompatibleAdapter",
        is_local_loopback=False,
        min_avail_ram_mib=384,
        default_cost_model=CostModel.FREE,
    ),
    "nvidia_local": ExecutorSpec(
        executor_id="nvidia_local",
        binary_candidates=("llama-server", "ollama"),
        adapter_ref="aurex.adapters.llama_cpp.LlamaCppAdapter",
        is_local_loopback=True,
        min_avail_ram_mib=2048,
        requires_gpu_runtime=True,
        default_cost_model=CostModel.FREE,
    ),
    "local_inference": ExecutorSpec(
        executor_id="local_inference",
        binary_candidates=("llama-server", "ollama"),
        adapter_ref="aurex.adapters.llama_cpp.LlamaCppAdapter",
        is_local_loopback=True,
        min_avail_ram_mib=1024,
        requires_gpu_runtime=False,
        default_cost_model=CostModel.FREE,
    ),
}

AUTHORIZED_EXECUTOR_CONTRACTS: Mapping[str, ExecutorCapabilityContract] = {
    "gemini": ExecutorCapabilityContract(
        executor_id="gemini",
        provider="google",
        cli="gemini/agy",
        model="configured-gemini-tier",
        context_limit_tokens=1_000_000,
        privacy_class="EXTERNAL_CLOUD_NON_CUSTOMER_ONLY",
        task_capabilities=("architecture", "implementation", "analysis", "review"),
        min_avail_ram_mib=256,
        requires_gpu_runtime=False,
        cost_authority="FREE_TIER_OR_HOLD",
        adapter_ref="aurex.adapters.base.ModelAdapter",
        is_local_loopback=False,
        default_cost_model=CostModel.FREE,
    ),
    "claude": ExecutorCapabilityContract(
        executor_id="claude",
        provider="anthropic",
        cli="claude",
        model="configured-claude-tier",
        context_limit_tokens=200_000,
        privacy_class="EXTERNAL_CLOUD_NON_CUSTOMER_ONLY",
        task_capabilities=("architecture", "adversarial_review", "implementation"),
        min_avail_ram_mib=256,
        requires_gpu_runtime=False,
        cost_authority="PAID_FALLBACK_OFF",
        adapter_ref="aurex.adapters.base.ModelAdapter",
        is_local_loopback=False,
        default_cost_model=CostModel.PAID,
    ),
    "codex": ExecutorCapabilityContract(
        executor_id="codex",
        provider="openai",
        cli="codex",
        model="configured-codex-tier",
        context_limit_tokens=128_000,
        privacy_class="EXTERNAL_CLOUD_NON_CUSTOMER_ONLY",
        task_capabilities=("implementation", "testing", "review"),
        min_avail_ram_mib=256,
        requires_gpu_runtime=False,
        cost_authority="PAID_FALLBACK_OFF",
        adapter_ref="aurex.adapters.base.ModelAdapter",
        is_local_loopback=False,
        default_cost_model=CostModel.PAID,
    ),
    "opencode": ExecutorCapabilityContract(
        executor_id="opencode",
        provider="opencode_compatible",
        cli="opencode",
        model="configured-opencode-model",
        context_limit_tokens=128_000,
        privacy_class="CONFIGURABLE_ENDPOINT_HOLD",
        task_capabilities=("implementation", "refactoring"),
        min_avail_ram_mib=384,
        requires_gpu_runtime=False,
        cost_authority="FREE_OR_LOCAL_ONLY",
        adapter_ref="aurex.adapters.openai_compatible.OpenAICompatibleAdapter",
        is_local_loopback=False,
        default_cost_model=CostModel.FREE,
    ),
    "nvidia_local": ExecutorCapabilityContract(
        executor_id="nvidia_local",
        provider="nvidia_local_runtime",
        cli="llama-server/ollama",
        model="qualified-local-weights-required",
        context_limit_tokens=32_768,
        privacy_class="LOCAL_LOOPBACK_ONLY",
        task_capabilities=("bounded_implementation", "bounded_analysis", "local_continuation"),
        min_avail_ram_mib=2048,
        requires_gpu_runtime=True,
        cost_authority="LOCAL_ZERO_API_COST",
        adapter_ref="aurex.adapters.llama_cpp.LlamaCppAdapter",
        is_local_loopback=True,
        default_cost_model=CostModel.FREE,
    ),
    "local_inference": ExecutorCapabilityContract(
        executor_id="local_inference",
        provider="approved_local_adapter",
        cli="llama-server/ollama",
        model="existing-approved-local-model",
        context_limit_tokens=16_384,
        privacy_class="LOCAL_LOOPBACK_ONLY",
        task_capabilities=("bounded_implementation", "local_continuation", "triage_draft"),
        min_avail_ram_mib=1024,
        requires_gpu_runtime=False,
        cost_authority="LOCAL_ZERO_API_COST",
        adapter_ref="aurex.adapters.llama_cpp.LlamaCppAdapter",
        is_local_loopback=True,
        default_cost_model=CostModel.FREE,
    ),
}


def _read_host_avail_ram_mib() -> int | None:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) // 1024
    except OSError:
        return None
    return None


def _probe_binary_candidate(name: str, extra_bin_dirs: Sequence[Path]) -> tuple[str | None, str]:
    """Read-only presence check for a CLI binary without executing or authenticating."""
    found = shutil.which(name)
    if found:
        p = Path(found)
        if p.is_symlink() and not p.exists():
            return str(p), "BROKEN_SYMLINK_UNAVAILABLE"
        return str(p), "PRESENT_FILE"
    for bdir in extra_bin_dirs:
        cand = bdir / name
        if cand.is_symlink() and not cand.exists():
            return str(cand), "BROKEN_SYMLINK_UNAVAILABLE"
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand), "PRESENT_FILE"
    return None, "ABSENT"


def probe_local_executor_availability(
    *,
    extra_bin_dirs: Sequence[Path] | None = None,
    avail_ram_mib_override: int | None = None,
) -> dict[str, Any]:
    """Probe authorized executor availability strictly read-only.

    Never performs network calls, credential reads, paid inference, or
    simulated execution. Unknown quota ALWAYS maps to ``HOLD``.
    """
    search_dirs = tuple(extra_bin_dirs) if extra_bin_dirs is not None else (Path.home() / ".local" / "bin",)
    avail_ram = avail_ram_mib_override if avail_ram_mib_override is not None else _read_host_avail_ram_mib()
    nvidia_smi_path, nvidia_smi_state = _probe_binary_candidate("nvidia-smi", search_dirs)
    gpu_present = nvidia_smi_state == "PRESENT_FILE"

    executors: dict[str, dict[str, Any]] = {}
    for exec_id, spec in AUTHORIZED_EXECUTORS.items():
        matched_path: str | None = None
        matched_state = "ABSENT"
        for cand in spec.binary_candidates:
            c_path, c_state = _probe_binary_candidate(cand, search_dirs)
            if c_state == "PRESENT_FILE":
                matched_path, matched_state = c_path, c_state
                break
            if c_state == "BROKEN_SYMLINK_UNAVAILABLE" and matched_state == "ABSENT":
                matched_path, matched_state = c_path, c_state

        ram_ok = avail_ram is not None and avail_ram >= spec.min_avail_ram_mib
        gpu_ok = (not spec.requires_gpu_runtime) or gpu_present

        if matched_state == "BROKEN_SYMLINK_UNAVAILABLE":
            status = "HOLD_BROKEN_SYMLINK_UNAVAILABLE"
            reason = "Configured executor symlink target is unavailable on this host"
        elif matched_state != "PRESENT_FILE":
            status = "HOLD_BINARY_ABSENT"
            reason = "Authorized executor runtime binary not found locally"
        elif not gpu_ok:
            status = "HOLD_NVIDIA_RUNTIME_ABSENT"
            reason = "NVIDIA-compatible GPU runtime (nvidia-smi) not detected on this host"
        elif not ram_ok:
            status = "HOLD_INSUFFICIENT_RAM"
            reason = f"Available RAM ({avail_ram} MiB) below required minimum ({spec.min_avail_ram_mib} MiB)"
        else:
            status = "HOLD_BINARY_PRESENT_QUOTA_UNKNOWN"
            reason = "Binary present locally; live quota and provider authorization unverified (UNKNOWN -> HOLD)"

        probe_statuses: list[str] = []
        if matched_state == "PRESENT_FILE":
            probe_statuses.append(ProbeStatus.BINARY_PRESENT.value)
        if gpu_ok and ram_ok and matched_state == "PRESENT_FILE":
            probe_statuses.append(ProbeStatus.RUNTIME_AVAILABLE.value)
        if not ram_ok or not gpu_ok:
            probe_statuses.append(ProbeStatus.RESOURCE_HOLD.value)
        probe_statuses.append(ProbeStatus.QUOTA_UNKNOWN.value)
        probe_statuses.append(ProbeStatus.AUTHORIZATION_HOLD.value)

        contract = AUTHORIZED_EXECUTOR_CONTRACTS[exec_id]
        executors[exec_id] = {
            "executor_id": exec_id,
            "adapter_ref": spec.adapter_ref,
            "binary_candidates": list(spec.binary_candidates),
            "detected_binary_state": matched_state,
            "detected_binary_name": Path(matched_path).name if matched_path else None,
            "is_local_loopback": spec.is_local_loopback,
            "default_cost_model": spec.default_cost_model.value,
            "min_avail_ram_mib": spec.min_avail_ram_mib,
            "ram_check_passed": ram_ok,
            "requires_gpu_runtime": spec.requires_gpu_runtime,
            "gpu_runtime_detected": gpu_present if spec.requires_gpu_runtime else None,
            "quota_state": QuotaState.UNKNOWN.value,
            "availability_status": status,
            "probe_statuses": probe_statuses,
            "qualified_for_execution": False,
            "capability_contract": contract.to_dict(quota_state=QuotaState.UNKNOWN),
            "reason": reason,
            "real_execution_verified": False,
            "simulated_execution_claimed": False,
        }

    return {
        "schema": EXECUTOR_AVAILABILITY_SCHEMA,
        "avail_ram_mib_observed": avail_ram,
        "nvidia_smi_state": nvidia_smi_state,
        "nvidia_smi_detected": gpu_present,
        "executors": executors,
        "real_execution_performed": False,
        "network_calls_performed": 0,
        "credential_reads_performed": 0,
        "authority": "NONE",
        "production": "HOLD",
        "paid_fallback": "OFF",
    }


@dataclass(frozen=True, slots=True)
class ExecutorHandoffEnvelope:
    """Tamper-evident envelope binding an authorized executor handoff to ancestry, budget, and privacy."""

    schema: str
    task_id: str
    generation: int
    next_generation: int
    from_provider: str
    to_provider: str
    checkpoint_sha256: str | None
    completed_steps: tuple[str, ...]
    proposal_sha256: str
    approval_mode: str
    operator_approval_id: str | None
    source_ancestry: Mapping[str, Any]
    budget_limits: Mapping[str, Any]
    privacy_restrictions: Mapping[str, Any]
    execution_authority: Mapping[str, Any]
    real_execution_verified: bool
    envelope_sha256: str


def _parse_nonneg_decimal_str(value: object, label: str) -> Decimal:
    if not isinstance(value, str):
        raise ContinuityError("INVALID_BUDGET_VALUE", f"{label} must be a decimal string")
    try:
        dec = Decimal(value)
    except Exception as exc:  # pragma: no cover
        raise ContinuityError("INVALID_BUDGET_VALUE", f"{label} must be a valid decimal") from exc
    if not dec.is_finite() or dec < Decimal(0):
        raise ContinuityError("INVALID_BUDGET_VALUE", f"{label} must be finite and >= 0")
    return dec


def build_executor_handoff_envelope(
    proposal: HandoffProposal,
    *,
    repo_name: str,
    branch_or_snapshot: str,
    budget_guard: BudgetGuard | None = None,
    handoffs_used: int = 0,
    max_handoffs_per_task: int = 3,
    privacy_approved: bool = True,
    local_loopback_only: bool = False,
    operator_approval_id: str | None = None,
) -> ExecutorHandoffEnvelope:
    """Build a SHA-256-sealed handoff envelope from a policy/human-authorized proposal."""
    acceptance = accept_handoff_proposal(proposal, operator_approval_id=operator_approval_id)
    if not isinstance(repo_name, str) or not repo_name.strip():
        raise ContinuityError("INVALID_ANCESTRY", "repo_name must be non-empty")
    if not isinstance(branch_or_snapshot, str) or not branch_or_snapshot.strip():
        raise ContinuityError("INVALID_ANCESTRY", "branch_or_snapshot must be non-empty")
    if not privacy_approved:
        raise ContinuityError("PRIVACY_NOT_APPROVED", "cannot issue handoff envelope without privacy approval")
    if isinstance(handoffs_used, bool) or not isinstance(handoffs_used, int) or handoffs_used < 0:
        raise ContinuityError("INVALID_HANDOFF_COUNT", "handoffs_used must be int >= 0")
    if isinstance(max_handoffs_per_task, bool) or not isinstance(max_handoffs_per_task, int) or max_handoffs_per_task < 0:
        raise ContinuityError("INVALID_POLICY_BOUND", "max_handoffs_per_task must be int >= 0")
    if handoffs_used >= max_handoffs_per_task:
        raise ContinuityError("HANDOFF_BUDGET_EXHAUSTED", "handoffs_used has reached max_handoffs_per_task")

    ancestry_core = {
        "repo_name": repo_name.strip(),
        "base_sha": proposal.base_sha,
        "branch_or_snapshot": branch_or_snapshot.strip(),
    }
    source_ancestry = {
        **ancestry_core,
        "ancestry_sha256": _canonical_sha256(ancestry_core),
    }

    limit_usd = budget_guard.limit_usd if budget_guard is not None else Decimal("0.00")
    spent_usd = budget_guard.spent_usd if budget_guard is not None else Decimal("0.00")
    reserved_usd = budget_guard.reserved_usd if budget_guard is not None else Decimal("0.00")
    budget_limits = {
        "limit_usd": f"{limit_usd:.2f}",
        "spent_usd": f"{spent_usd:.2f}",
        "reserved_usd": f"{reserved_usd:.2f}",
        "handoffs_used": handoffs_used,
        "max_handoffs_per_task": max_handoffs_per_task,
        "paid_fallback": proposal.paid_fallback,
    }
    privacy_restrictions = {
        "customer_data_allowed": False,
        "secret_redaction_required": True,
        "local_loopback_only": bool(local_loopback_only or proposal.is_local_loopback),
        "privacy_approved": True,
        "model_training_allowed": False,
    }
    execution_authority = {
        "authority": "NONE",
        "production": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
        "independent_acceptance": "HOLD",
        "paid_fallback": proposal.paid_fallback,
    }
    core = {
        "schema": EXECUTOR_HANDOFF_SCHEMA,
        "task_id": proposal.task_id,
        "generation": proposal.generation,
        "next_generation": proposal.next_generation,
        "from_provider": proposal.from_provider,
        "to_provider": proposal.to_provider,
        "checkpoint_sha256": proposal.checkpoint_sha256,
        "completed_steps": list(proposal.completed_steps),
        "proposal_sha256": proposal.proposal_sha256,
        "approval_mode": acceptance["approval_mode"],
        "operator_approval_id": acceptance["operator_approval_id"],
        "source_ancestry": source_ancestry,
        "budget_limits": budget_limits,
        "privacy_restrictions": privacy_restrictions,
        "execution_authority": execution_authority,
        "real_execution_verified": False,
    }
    return ExecutorHandoffEnvelope(
        schema=EXECUTOR_HANDOFF_SCHEMA,
        task_id=proposal.task_id,
        generation=proposal.generation,
        next_generation=proposal.next_generation,
        from_provider=proposal.from_provider,
        to_provider=proposal.to_provider,
        checkpoint_sha256=proposal.checkpoint_sha256,
        completed_steps=proposal.completed_steps,
        proposal_sha256=proposal.proposal_sha256,
        approval_mode=str(acceptance["approval_mode"]),
        operator_approval_id=acceptance["operator_approval_id"],
        source_ancestry=source_ancestry,
        budget_limits=budget_limits,
        privacy_restrictions=privacy_restrictions,
        execution_authority=execution_authority,
        real_execution_verified=False,
        envelope_sha256=_canonical_sha256(core),
    )


def verify_executor_handoff_envelope(
    envelope: ExecutorHandoffEnvelope,
    *,
    expected_task_id: str,
    expected_base_sha: str,
    expected_checkpoint_sha256: str | None,
) -> dict[str, Any]:
    """Fail-closed integrity check for an ExecutorHandoffEnvelope before execution."""
    if not isinstance(envelope, ExecutorHandoffEnvelope):
        raise ContinuityError("INVALID_ENVELOPE", "expected an ExecutorHandoffEnvelope")
    if envelope.schema != EXECUTOR_HANDOFF_SCHEMA:
        raise ContinuityError("INVALID_ENVELOPE_SCHEMA", f"unexpected schema: {envelope.schema!r}")

    core = {
        "schema": envelope.schema,
        "task_id": envelope.task_id,
        "generation": envelope.generation,
        "next_generation": envelope.next_generation,
        "from_provider": envelope.from_provider,
        "to_provider": envelope.to_provider,
        "checkpoint_sha256": envelope.checkpoint_sha256,
        "completed_steps": list(envelope.completed_steps),
        "proposal_sha256": envelope.proposal_sha256,
        "approval_mode": envelope.approval_mode,
        "operator_approval_id": envelope.operator_approval_id,
        "source_ancestry": dict(envelope.source_ancestry),
        "budget_limits": dict(envelope.budget_limits),
        "privacy_restrictions": dict(envelope.privacy_restrictions),
        "execution_authority": dict(envelope.execution_authority),
        "real_execution_verified": envelope.real_execution_verified,
    }
    if _canonical_sha256(core) != envelope.envelope_sha256:
        raise ContinuityError("ENVELOPE_TAMPER_DETECTED", "envelope_sha256 mismatch")
    if envelope.task_id != expected_task_id:
        raise ContinuityError("TASK_ID_DRIFT", "envelope task_id does not match expected task")
    if envelope.source_ancestry.get("base_sha") != expected_base_sha:
        raise ContinuityError("ANCESTRY_DRIFT", "envelope base_sha does not match expected ancestry")
    if envelope.checkpoint_sha256 != expected_checkpoint_sha256:
        raise ContinuityError("CHECKPOINT_HASH_DRIFT", "envelope checkpoint_sha256 mismatch")

    limit_usd = _parse_nonneg_decimal_str(envelope.budget_limits.get("limit_usd"), "limit_usd")
    spent_usd = _parse_nonneg_decimal_str(envelope.budget_limits.get("spent_usd"), "spent_usd")
    reserved_usd = _parse_nonneg_decimal_str(envelope.budget_limits.get("reserved_usd"), "reserved_usd")
    if limit_usd > Decimal(0) and spent_usd + reserved_usd > limit_usd:
        raise ContinuityError("BUDGET_EXCEEDED", "envelope budget exceeds authorized limit_usd")

    priv = envelope.privacy_restrictions
    if priv.get("customer_data_allowed") is not False or priv.get("privacy_approved") is not True:
        raise ContinuityError("PRIVACY_CONTRACT_VIOLATION", "envelope violates customer-data/privacy lock")

    auth = envelope.execution_authority
    if (
        auth.get("authority") != "NONE"
        or auth.get("production") != "HOLD"
        or auth.get("financial_authority") != "NONE"
        or auth.get("permitted_effect") != "NONE"
    ):
        raise ContinuityError("AUTHORITY_ESCALATION_REFUSED", "envelope cannot escalate execution authority")

    return {
        "verified": True,
        "envelope_sha256": envelope.envelope_sha256,
        "task_id": envelope.task_id,
        "to_provider": envelope.to_provider,
        "real_execution_verified": False,
        "authority": "NONE",
        "production": "HOLD",
    }


def plan_engineering_combination(
    mode: EngineeringCombinationMode,
    *,
    role_executors: Mapping[str, str],
    probe_report: Mapping[str, Any],
    allow_paid: bool = False,
    authorized_executors: Sequence[str] = (),
    simulated_mode: bool = False,
) -> dict[str, Any]:
    """Build a fail-closed multi-executor plan for Modes A-E.

    Binary presence alone NEVER qualifies an executor. Real execution requires
    ``REAL_EXECUTION_VERIFIED``, known non-exhausted quota, explicit authorization,
    and PAID_FALLBACK=OFF compliance. Mode B forbids self-review.
    """
    if not isinstance(mode, EngineeringCombinationMode):
        raise ContinuityError("INVALID_COMBINATION_MODE", f"unexpected mode: {mode!r}")

    required_roles_by_mode: dict[EngineeringCombinationMode, tuple[str, ...]] = {
        EngineeringCombinationMode.A_ARCH_PLUS_IMPL: ("architect", "implementer"),
        EngineeringCombinationMode.B_IMPL_PLUS_ADVERSARIAL_REVIEW: ("implementer", "adversarial_reviewer"),
        EngineeringCombinationMode.C_DETERMINISTIC_PLUS_SELECTIVE_AI: ("deterministic_tools", "selective_ai"),
        EngineeringCombinationMode.D_QUOTA_EXHAUSTION_HANDOFF: ("primary", "handoff_target"),
        EngineeringCombinationMode.E_LOCAL_CONTINUATION: ("local_executor",),
    }
    required_roles = required_roles_by_mode[mode]
    executors_map = probe_report.get("executors", {}) if isinstance(probe_report, Mapping) else {}
    auth_set = set(authorized_executors)
    holds: list[dict[str, str]] = []
    bindings: dict[str, dict[str, Any]] = {}

    for role in required_roles:
        exec_id = role_executors.get(role)
        if not exec_id:
            holds.append({"role": role, "reason": "ROLE_UNASSIGNED"})
            continue
        if role == "deterministic_tools" and exec_id == "stdlib_local":
            bindings[role] = {
                "executor_id": "stdlib_local",
                "qualified": True,
                "probe_statuses": [ProbeStatus.RUNTIME_AVAILABLE.value, ProbeStatus.REAL_EXECUTION_VERIFIED.value],
            }
            continue
        if exec_id not in AUTHORIZED_EXECUTOR_CONTRACTS:
            holds.append({"role": role, "executor_id": exec_id, "reason": "UNKNOWN_EXECUTOR"})
            continue
        contract = AUTHORIZED_EXECUTOR_CONTRACTS[exec_id]
        probe = executors_map.get(exec_id, {})
        statuses = list(probe.get("probe_statuses", []))
        if not probe.get("real_execution_verified") and ProbeStatus.REAL_EXECUTION_VERIFIED.value not in statuses:
            holds.append({"role": role, "executor_id": exec_id, "reason": "NOT_REAL_EXECUTION_VERIFIED"})
        if probe.get("quota_state", QuotaState.UNKNOWN.value) == QuotaState.UNKNOWN.value:
            holds.append({"role": role, "executor_id": exec_id, "reason": "QUOTA_UNKNOWN_HOLD"})
        if contract.default_cost_model is CostModel.PAID and not allow_paid:
            holds.append({"role": role, "executor_id": exec_id, "reason": "PAID_FALLBACK_OFF"})
        if auth_set and exec_id not in auth_set:
            holds.append({"role": role, "executor_id": exec_id, "reason": "AUTHORIZATION_HOLD"})
        if mode is EngineeringCombinationMode.E_LOCAL_CONTINUATION and not contract.is_local_loopback:
            holds.append({"role": role, "executor_id": exec_id, "reason": "NON_LOCAL_EXECUTOR_FORBIDDEN_IN_MODE_E"})
        if ProbeStatus.RESOURCE_HOLD.value in statuses:
            holds.append({"role": role, "executor_id": exec_id, "reason": "RESOURCE_HOLD"})
        bindings[role] = {
            "executor_id": exec_id,
            "provider": contract.provider,
            "cost_model": contract.default_cost_model.value,
            "is_local_loopback": contract.is_local_loopback,
            "probe_statuses": statuses,
            "qualified": False if not probe.get("real_execution_verified") else True,
        }

    # Witness rule: implementer cannot act as its own adversarial reviewer.
    if mode is EngineeringCombinationMode.B_IMPL_PLUS_ADVERSARIAL_REVIEW:
        impl_id = role_executors.get("implementer")
        rev_id = role_executors.get("adversarial_reviewer")
        if impl_id and rev_id and impl_id == rev_id:
            holds.append({"role": "adversarial_reviewer", "executor_id": rev_id, "reason": "SELF_REVIEW_FORBIDDEN"})

    plan_status = "HOLD" if holds else "READY_VERIFIED"
    core = {
        "schema": EXECUTOR_COMBINATION_SCHEMA,
        "mode": mode.value,
        "execution_mode": "SIMULATED_DETERMINISTIC" if simulated_mode else "LIVE_PROBE_EVALUATION",
        "real_execution_performed": False,
        "status": plan_status,
        "bindings": bindings,
        "holds": holds,
        "paid_fallback": "ON_EXPLICIT" if allow_paid else "OFF",
        "authority": "NONE",
        "production": "HOLD",
    }
    return {**core, "plan_sha256": _canonical_sha256(core)}


class TaskContinuationLedger:
    """SQLite-backed lease-fenced handoff ledger preventing duplicates, drift, and loops."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(db_path))
        try:
            self._conn.row_factory = sqlite3.Row
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    source_ancestry_sha256 TEXT NOT NULL,
                    base_sha TEXT NOT NULL,
                    generation INTEGER NOT NULL,
                    lease_id TEXT NOT NULL,
                    owner_executor TEXT NOT NULL,
                    checkpoint_digest TEXT NOT NULL,
                    remaining_work_json TEXT NOT NULL,
                    acceptance_requirements_json TEXT NOT NULL,
                    handoff_depth INTEGER NOT NULL,
                    max_handoff_depth INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    execution_mode TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS handoff_receipts (
                    receipt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    from_executor TEXT NOT NULL,
                    to_executor TEXT NOT NULL,
                    prior_generation INTEGER NOT NULL,
                    next_generation INTEGER NOT NULL,
                    checkpoint_digest TEXT NOT NULL,
                    execution_mode TEXT NOT NULL,
                    receipt_sha256 TEXT NOT NULL
                );
                """
            )
            self._conn.commit()
        except BaseException:
            self._conn.close()
            raise

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> TaskContinuationLedger:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def register_task(
        self,
        *,
        task_id: str,
        base_sha: str,
        owner_executor: str,
        lease_id: str,
        checkpoint_digest: str,
        remaining_work: Sequence[str],
        acceptance_requirements: Sequence[str],
        max_handoff_depth: int = 3,
        execution_mode: str = "SIMULATED_DETERMINISTIC",
    ) -> dict[str, Any]:
        _check_id(task_id, "task_id")
        _check_id(lease_id, "lease_id")
        _check_sha256(checkpoint_digest, "checkpoint_digest")
        ancestry_sha = _canonical_sha256({"task_id": task_id, "base_sha": base_sha})
        self._conn.execute(
            "INSERT INTO tasks VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, 0, ?, 'ACTIVE', ?)",
            (
                task_id,
                ancestry_sha,
                base_sha,
                lease_id,
                owner_executor,
                checkpoint_digest,
                json.dumps(list(remaining_work)),
                json.dumps(list(acceptance_requirements)),
                max_handoff_depth,
                execution_mode,
            ),
        )
        self._conn.commit()
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> dict[str, Any]:
        row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if row is None:
            raise ContinuityError("TASK_NOT_FOUND", f"unknown task: {task_id}")
        return {
            "task_id": str(row["task_id"]),
            "source_ancestry_sha256": str(row["source_ancestry_sha256"]),
            "base_sha": str(row["base_sha"]),
            "generation": int(row["generation"]),
            "lease_id": str(row["lease_id"]),
            "owner_executor": str(row["owner_executor"]),
            "checkpoint_digest": str(row["checkpoint_digest"]),
            "remaining_work": json.loads(str(row["remaining_work_json"])),
            "acceptance_requirements": json.loads(str(row["acceptance_requirements_json"])),
            "handoff_depth": int(row["handoff_depth"]),
            "max_handoff_depth": int(row["max_handoff_depth"]),
            "status": str(row["status"]),
            "execution_mode": str(row["execution_mode"]),
        }

    def execute_handoff(
        self,
        *,
        task_id: str,
        expected_generation: int,
        lease_id: str,
        expected_checkpoint_digest: str,
        expected_base_sha: str,
        to_executor: str,
        new_lease_id: str,
        idempotency_key: str,
        policy_approved: bool,
        remaining_work: Sequence[str] | None = None,
        execution_mode: str = "SIMULATED_DETERMINISTIC",
    ) -> dict[str, Any]:
        if not policy_approved:
            raise ContinuityError("FALLBACK_FORBIDDEN", "explicit approved handoff policy required to switch executor")
        dup = self._conn.execute(
            "SELECT receipt_sha256 FROM handoff_receipts WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if dup is not None:
            raise ContinuityError("DUPLICATE_IDEMPOTENCY_KEY", f"duplicate handoff key rejected: {idempotency_key}")

        task = self.get_task(task_id)
        if task["generation"] != expected_generation:
            raise ContinuityError("STALE_GENERATION", f"expected gen {task['generation']}, got {expected_generation}")
        if task["lease_id"] != lease_id:
            raise ContinuityError("WRONG_LEASE_FENCE", "lease_id mismatch; stale worker fenced out")
        if task["checkpoint_digest"] != expected_checkpoint_digest:
            raise ContinuityError("CHECKPOINT_DIGEST_MISMATCH", "checkpoint digest drift rejected")
        if task["base_sha"] != expected_base_sha:
            raise ContinuityError("ANCESTRY_DRIFT", "base_sha ancestry mismatch rejected")
        if task["handoff_depth"] >= task["max_handoff_depth"]:
            raise ContinuityError("MAX_HANDOFF_DEPTH_EXCEEDED", "bounded handoff depth reached; HOLD")

        next_gen = task["generation"] + 1
        new_depth = task["handoff_depth"] + 1
        next_remaining = list(remaining_work) if remaining_work is not None else task["remaining_work"]
        receipt_core = {
            "task_id": task_id,
            "idempotency_key": idempotency_key,
            "from_executor": task["owner_executor"],
            "to_executor": to_executor,
            "prior_generation": task["generation"],
            "next_generation": next_gen,
            "checkpoint_digest": expected_checkpoint_digest,
            "remaining_work": next_remaining,
            "execution_mode": execution_mode,
            "real_execution_verified": False,
        }
        receipt_sha = _canonical_sha256(receipt_core)
        self._conn.execute(
            "UPDATE tasks SET generation=?, lease_id=?, owner_executor=?, remaining_work_json=?, handoff_depth=?, status='HANDED_OFF' WHERE task_id=?",
            (next_gen, new_lease_id, to_executor, json.dumps(next_remaining), new_depth, task_id),
        )
        self._conn.execute(
            "INSERT INTO handoff_receipts(task_id, idempotency_key, from_executor, to_executor, "
            "prior_generation, next_generation, checkpoint_digest, execution_mode, receipt_sha256) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id,
                idempotency_key,
                task["owner_executor"],
                to_executor,
                task["generation"],
                next_gen,
                expected_checkpoint_digest,
                execution_mode,
                receipt_sha,
            ),
        )
        self._conn.commit()
        return {**receipt_core, "receipt_sha256": receipt_sha}

    def list_receipts(self, task_id: str | None = None) -> list[dict[str, Any]]:
        if task_id is None:
            rows = self._conn.execute("SELECT * FROM handoff_receipts ORDER BY receipt_id").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM handoff_receipts WHERE task_id = ? ORDER BY receipt_id", (task_id,)
            ).fetchall()
        return [
            {
                "task_id": str(r["task_id"]),
                "idempotency_key": str(r["idempotency_key"]),
                "from_executor": str(r["from_executor"]),
                "to_executor": str(r["to_executor"]),
                "prior_generation": int(r["prior_generation"]),
                "next_generation": int(r["next_generation"]),
                "checkpoint_digest": str(r["checkpoint_digest"]),
                "execution_mode": str(r["execution_mode"]),
                "receipt_sha256": str(r["receipt_sha256"]),
            }
            for r in rows
        ]


def build_imperium_continuity_projection(
    *,
    probe_report: Mapping[str, Any] | None = None,
    handoff_receipts: Sequence[Mapping[str, Any]] = (),
    combination_plans: Sequence[Mapping[str, Any]] = (),
    csp_profile: str = "DEFAULT_INLINE_ONLY",
    optional_vendor_status: str = "ABSENT_HOOK_ONLY",
) -> dict[str, Any]:
    """Read-only IMPERIUM continuity projection distinguishing live vs simulated evidence."""
    probe = dict(probe_report) if probe_report is not None else probe_local_executor_availability()
    receipts_list = [dict(r) for r in handoff_receipts]
    simulated_count = sum(1 for r in receipts_list if r.get("execution_mode") == "SIMULATED_DETERMINISTIC")
    real_count = sum(1 for r in receipts_list if r.get("real_execution_verified") is True)
    core = {
        "schema": CONTINUITY_PROJECTION_SCHEMA,
        "status": "READ_ONLY_PROJECTION",
        "quota_state": "UNKNOWN",
        "handoff_policy": "HUMAN_APPROVAL_REQUIRED",
        "paid_fallback": "OFF",
        "production": "HOLD",
        "independent_acceptance": "HOLD",
        "financial_authority": "NONE",
        "authority": "NONE",
        "renderer_default": "CANVAS2D_ORTHOGRAPHIC",
        "threejs_webgl_implemented": False,
        "optional_vendor_status": optional_vendor_status,
        "csp_profile": csp_profile,
        "executors": probe.get("executors", {}),
        "combination_plans": [dict(p) for p in combination_plans],
        "handoff_receipts": receipts_list,
        "execution_mode_counts": {
            "real_executions_verified": real_count,
            "simulated_deterministic_receipts": simulated_count,
        },
        "real_execution_performed": False,
        "network_calls_performed": 0,
        "credential_reads_performed": 0,
    }
    return {**core, "projection_sha256": _canonical_sha256(core)}


# --- OSS-CRS-inspired orchestration guards (commit 39592dcb66b30df429c6446729f16a9def1fffc2, MIT) ---

RESERVED_SYSTEM_ENV_EXACT: frozenset[str] = frozenset(
    {
        "PRODUCTION",
        "FINANCIAL_AUTHORITY",
        "COMPLIANCE_AUTHORITY",
        "PERMITTED_EFFECT",
        "PAID_FALLBACK",
        "INDEPENDENT_ACCEPTANCE",
        "LIVE_INFERENCE",
    }
)
RESERVED_SYSTEM_ENV_PREFIXES: tuple[str, ...] = ("VALEXII_", "DISPATER_", "AUESKLIS_", "OSS_CRS_")


def enforce_reserved_env_policy(
    *,
    phase: str,
    scope: str,
    base_env: Mapping[str, str] | None = None,
    user_env: Mapping[str, str] | None = None,
    system_env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Inspired by OSS-CRS env_policy.py (ENV001/ENV002): prevent untrusted layers overriding locks."""
    base = {str(k): str(v) for k, v in (base_env or {}).items()}
    user = {str(k): str(v) for k, v in (user_env or {}).items()}
    system = {str(k): str(v) for k, v in (system_env or {}).items()}

    def _is_reserved(key: str) -> bool:
        return key in RESERVED_SYSTEM_ENV_EXACT or any(key.startswith(p) for p in RESERVED_SYSTEM_ENV_PREFIXES)

    warnings: list[str] = []
    attempted_overrides = sorted(k for k in user if _is_reserved(k))
    if attempted_overrides:
        warnings.append(
            f"ENV001 [{phase}/{scope}] Reserved keys provided by untrusted layer; system values preserved: "
            + ", ".join(attempted_overrides)
        )
    unknown_reserved = sorted(
        k
        for k in user
        if any(k.startswith(p) for p in RESERVED_SYSTEM_ENV_PREFIXES) and k not in system and k not in base
    )
    if unknown_reserved:
        warnings.append(
            f"ENV002 [{phase}/{scope}] Unknown reserved namespace keys ignored: "
            + ", ".join(unknown_reserved)
        )

    effective = dict(base)
    for k, v in user.items():
        if not _is_reserved(k):
            effective[k] = v
    for k in RESERVED_SYSTEM_ENV_EXACT:
        if k in base:
            effective[k] = base[k]
    effective.update(system)
    return {
        "effective_env": effective,
        "warnings": warnings,
        "attempted_reserved_overrides": attempted_overrides,
        "unknown_reserved_keys": unknown_reserved,
    }


class ArtifactDedupIndex:
    """Deterministic SHA-256 content-keyed duplicate-work prevention index (OSS-CRS inspired)."""

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, Any]] = {}

    def register(
        self,
        *,
        kind: str,
        payload_sha256: str,
        source_executor: str,
        artifact_ref: str,
    ) -> dict[str, Any]:
        _check_sha256(payload_sha256, "payload_sha256")
        key = f"{kind}:{payload_sha256.lower()}"
        existing = self._seen.get(key)
        if existing is not None:
            return {
                "duplicate": True,
                "dedup_key": key,
                "original_executor": existing["source_executor"],
                "original_ref": existing["artifact_ref"],
            }
        rec = {
            "kind": kind,
            "payload_sha256": payload_sha256.lower(),
            "source_executor": source_executor,
            "artifact_ref": artifact_ref,
        }
        self._seen[key] = rec
        return {
            "duplicate": False,
            "dedup_key": key,
            "original_executor": source_executor,
            "original_ref": artifact_ref,
        }

    def stats(self) -> dict[str, int]:
        by_kind: dict[str, int] = {}
        for rec in self._seen.values():
            k = str(rec["kind"])
            by_kind[k] = by_kind.get(k, 0) + 1
        return {"unique_artifacts": len(self._seen), **by_kind}


def summarize_shared_inference_budget(
    per_executor_guards: Mapping[str, BudgetGuard],
    *,
    paid_fallback: str = "OFF",
) -> dict[str, Any]:
    """Aggregate shared per-executor Decimal budget tracking (OSS-CRS llm.py inspired)."""
    if paid_fallback != "OFF":
        raise ContinuityError("PAID_FALLBACK_FORBIDDEN", "PAID_FALLBACK must remain OFF")
    total_limit = Decimal("0.00")
    total_spent = Decimal("0.00")
    total_reserved = Decimal("0.00")
    executors: dict[str, dict[str, Any]] = {}
    for eid in sorted(per_executor_guards):
        g = per_executor_guards[eid]
        lim = g.limit_usd
        sp = g.spent_usd
        res = g.reserved_usd
        total_limit += lim
        total_spent += sp
        total_reserved += res
        executors[eid] = {
            "limit_usd": f"{lim:.2f}",
            "spent_usd": f"{sp:.2f}",
            "reserved_usd": f"{res:.2f}",
            "remaining_usd": f"{max(Decimal('0.00'), lim - sp - res):.2f}",
            "allow_paid": False,
        }
    return {
        "schema": "valexii.gate.shared_inference_budget.v1",
        "paid_fallback": "OFF",
        "financial_authority": "NONE",
        "totals": {
            "limit_usd": f"{total_limit:.2f}",
            "spent_usd": f"{total_spent:.2f}",
            "reserved_usd": f"{total_reserved:.2f}",
            "remaining_usd": f"{max(Decimal('0.00'), total_limit - total_spent - total_reserved):.2f}",
        },
        "executors": executors,
    }
