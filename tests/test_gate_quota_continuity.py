"""Tests for AUESKLIS quota-aware multi-model continuity (gate layer)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from aurex.auesklis import AuesklisOrchestrator
from aurex.gate_quota_continuity import (
    AuthorizedHandoffPolicy,
    ContinuityAction,
    ContinuityError,
    ProviderQualification,
    QuotaContinuityCoordinator,
    QuotaObservation,
    QuotaState,
    accept_handoff_proposal,
    build_continuity_telemetry_event,
)
from aurex.llm_telemetry import summarize_events
from aurex.provider_recovery import (
    CostModel,
    ProviderDescriptor,
    ProviderRecoveryError,
    ProviderRecoveryManager,
    RecoveryDecision,
)
from aurex.workflows.budget import BudgetGuard

_NOW = datetime(2026, 12, 22, 18, 0, 0, tzinfo=UTC)
_SHA = "a" * 64
_BASE_SHA = "b" * 40


def _obs(provider_id: str, state: QuotaState, *, age_s: int = 0, remaining_requests: int | None = None) -> QuotaObservation:
    return QuotaObservation(
        provider_id=provider_id,
        state=state,
        observed_at_utc=_NOW - timedelta(seconds=age_s),
        source_sha256=_SHA,
        remaining_requests=remaining_requests,
    )


def _manager(allow_paid: bool = False) -> ProviderRecoveryManager:
    return ProviderRecoveryManager(
        ["cloud-free-a", "local-llama", "cloud-free-b", "cloud-paid-x"],
        providers=[
            ProviderDescriptor("cloud-free-a", CostModel.FREE),
            ProviderDescriptor("local-llama", CostModel.FREE),
            ProviderDescriptor("cloud-free-b", CostModel.FREE),
            ProviderDescriptor("cloud-paid-x", CostModel.PAID),
        ],
        allow_paid=allow_paid,
    )


def _quals() -> dict[str, ProviderQualification]:
    return {
        "cloud-free-a": ProviderQualification("cloud-free-a", CostModel.FREE, is_local_loopback=False, privacy_approved=True),
        "local-llama": ProviderQualification("local-llama", CostModel.FREE, is_local_loopback=True, privacy_approved=True, min_avail_ram_mib=512),
        "cloud-free-b": ProviderQualification("cloud-free-b", CostModel.FREE, is_local_loopback=False, privacy_approved=True),
        "cloud-paid-x": ProviderQualification("cloud-paid-x", CostModel.PAID, is_local_loopback=False, privacy_approved=True),
    }


def test_unknown_and_stale_quota_always_map_to_hold() -> None:
    policy = AuthorizedHandoffPolicy(
        primary_provider="cloud-free-a",
        candidate_providers=("local-llama",),
        provider_qualifications=_quals(),
    )
    coord = QuotaContinuityCoordinator(policy)
    mgr = _manager()

    # Missing observation -> HOLD
    d_missing = coord.evaluate(
        task_id="task-1", generation=1, base_sha=_BASE_SHA,
        provider_manager=mgr, quota_observations={}, now_utc=_NOW,
    )
    assert d_missing.action is ContinuityAction.HOLD
    assert d_missing.primary_quota_state is QuotaState.UNKNOWN
    assert d_missing.authority == "NONE"
    assert d_missing.production == "HOLD"
    assert d_missing.paid_fallback == "OFF"

    # Explicit UNKNOWN -> HOLD
    d_unk = coord.evaluate(
        task_id="task-1", generation=1, base_sha=_BASE_SHA,
        provider_manager=mgr,
        quota_observations={"cloud-free-a": _obs("cloud-free-a", QuotaState.UNKNOWN), "local-llama": _obs("local-llama", QuotaState.AVAILABLE)},
        now_utc=_NOW,
    )
    assert d_unk.action is ContinuityAction.HOLD

    # Stale AVAILABLE -> downgraded to UNKNOWN -> HOLD
    d_stale = coord.evaluate(
        task_id="task-1", generation=1, base_sha=_BASE_SHA,
        provider_manager=mgr,
        quota_observations={"cloud-free-a": _obs("cloud-free-a", QuotaState.AVAILABLE, age_s=600)},
        now_utc=_NOW,
    )
    assert d_stale.action is ContinuityAction.HOLD
    assert d_stale.primary_quota_state is QuotaState.UNKNOWN


def test_fallback_forbidden_preserved_on_provider_recovery_manager() -> None:
    with pytest.raises(ProviderRecoveryError, match="FALLBACK_FORBIDDEN"):
        RecoveryDecision(
            provider="cloud-free-a",
            action=ProviderRecoveryManager(["cloud-free-a"]).preflight("cloud-free-a").action,
            reason="TEST",
            fallback_provider="local-llama",
        )


def test_paid_fallback_off_hard_denies_paid_candidate_and_selects_qualified_local() -> None:
    policy = AuthorizedHandoffPolicy(
        primary_provider="cloud-free-a",
        candidate_providers=("cloud-paid-x", "local-llama"),
        provider_qualifications=_quals(),
        allow_paid=False,
    )
    coord = QuotaContinuityCoordinator(policy)
    mgr = _manager(allow_paid=False)
    decision = coord.evaluate(
        task_id="task-paid-guard",
        generation=1,
        base_sha=_BASE_SHA,
        provider_manager=mgr,
        quota_observations={
            "cloud-free-a": _obs("cloud-free-a", QuotaState.EXHAUSTED, remaining_requests=0),
            "cloud-paid-x": _obs("cloud-paid-x", QuotaState.AVAILABLE),
            "local-llama": _obs("local-llama", QuotaState.AVAILABLE),
        },
        now_utc=_NOW,
        checkpoint_sha256=_SHA,
        completed_steps=("ACQUIRED", "PROVIDER_PREFLIGHT"),
        avail_ram_mib=768,
    )
    assert decision.action is ContinuityAction.PROPOSE_HANDOFF
    assert decision.rejected_candidates == ({"provider_id": "cloud-paid-x", "reason": "PAID_FALLBACK_OFF"},)
    prop = decision.proposal
    assert prop is not None
    assert prop.to_provider == "local-llama"
    assert prop.next_generation == 2
    assert prop.requires_human_approval is True
    assert prop.preauthorized_by_policy is False
    assert prop.paid_fallback == "OFF"
    assert prop.authority == "NONE"
    assert prop.production == "HOLD"

    # Unapproved acceptance rejected by default
    with pytest.raises(ContinuityError, match="HUMAN_APPROVAL_REQUIRED"):
        accept_handoff_proposal(prop)

    accepted = accept_handoff_proposal(prop, operator_approval_id="op-approval-1")
    assert accepted["accepted"] is True
    assert accepted["approval_mode"] == "HUMAN_APPROVED"
    assert accepted["to_provider"] == "local-llama"


def test_preauthorized_local_continuity_bounded_by_ram_privacy_and_cost() -> None:
    policy = AuthorizedHandoffPolicy(
        primary_provider="cloud-free-a",
        candidate_providers=("local-llama",),
        provider_qualifications=_quals(),
        require_human_approval=False,
        allow_preauthorized_local_continuity=True,
    )
    coord = QuotaContinuityCoordinator(policy)
    mgr = _manager()
    obs = {
        "cloud-free-a": _obs("cloud-free-a", QuotaState.EXHAUSTED),
        "local-llama": _obs("local-llama", QuotaState.AVAILABLE),
    }

    # Insufficient RAM blocks local handoff
    d_low_ram = coord.evaluate(
        task_id="task-ram", generation=1, base_sha=_BASE_SHA,
        provider_manager=mgr, quota_observations=obs, now_utc=_NOW, avail_ram_mib=256,
    )
    assert d_low_ram.action is ContinuityAction.HOLD
    assert d_low_ram.rejected_candidates == ({"provider_id": "local-llama", "reason": "INSUFFICIENT_RAM_RESOURCE_HOLD"},)

    # Sufficient RAM allows pre-authorized local-loopback handoff
    d_ok = coord.evaluate(
        task_id="task-ram", generation=1, base_sha=_BASE_SHA,
        provider_manager=mgr, quota_observations=obs, now_utc=_NOW, avail_ram_mib=800,
    )
    assert d_ok.action is ContinuityAction.PROPOSE_HANDOFF
    assert d_ok.proposal is not None
    assert d_ok.proposal.requires_human_approval is False
    assert d_ok.proposal.preauthorized_by_policy is True
    acc = accept_handoff_proposal(d_ok.proposal)
    assert acc["approval_mode"] == "PREAUTHORIZED_POLICY"


def test_preauthorized_paid_policy_rejected_and_budget_guard_triggers_handoff() -> None:
    with pytest.raises(ContinuityError, match="PREAUTHORIZED_PAID_HANDOFF_FORBIDDEN"):
        AuthorizedHandoffPolicy(
            primary_provider="cloud-free-a",
            candidate_providers=("cloud-paid-x",),
            provider_qualifications=_quals(),
            allow_paid=True,
            allow_preauthorized_provider_continuity=True,
        )

    guard = BudgetGuard(limit_usd=Decimal("0.00"))
    guard.mark_insufficient_quota()
    policy = AuthorizedHandoffPolicy(
        primary_provider="cloud-free-a",
        candidate_providers=("cloud-free-b",),
        provider_qualifications=_quals(),
    )
    d = QuotaContinuityCoordinator(policy).evaluate(
        task_id="task-b", generation=1, base_sha=_BASE_SHA,
        provider_manager=_manager(),
        quota_observations={
            "cloud-free-a": _obs("cloud-free-a", QuotaState.AVAILABLE),
            "cloud-free-b": _obs("cloud-free-b", QuotaState.AVAILABLE),
        },
        now_utc=_NOW,
        budget_guard=guard,
    )
    assert d.action is ContinuityAction.PROPOSE_HANDOFF
    assert d.proposal is not None and d.proposal.trigger_reason == "BUDGET_EXHAUSTED"


def test_orchestrator_handoff_receipt_and_telemetry_no_prompt_leak(tmp_path: Path) -> None:
    db_path = str(tmp_path / "auesklis_test.sqlite")
    orch = AuesklisOrchestrator(db_path, clock=lambda: _NOW)
    orch.persist_assignment(
        {
            "task_id": "t-orch-1",
            "writer_id": "gemini-helium",
            "base_sha": _BASE_SHA,
            "generation": 1,
            "paths": ["aurex/gate_quota_continuity.py"],
            "retry": {"max_attempts": 2, "backoff_ms": 100},
        },
        provider="cloud-free-a",
    )
    lease = orch.acquire("t-orch-1", 1, "worker-1", ttl_seconds=60)
    orch.checkpoint("t-orch-1", 1, lease, "SYNTHETIC_CHECK", {"step": "ok"})
    receipt = orch.export_handoff_receipt("t-orch-1", 1)
    assert receipt["latest_checkpoint_sha256"] is not None
    assert receipt["completed_steps"] == ["ACQUIRED", "SYNTHETIC_CHECK"]
    assert receipt["authority"] == "NONE"
    assert receipt["production"] == "HOLD"

    policy = AuthorizedHandoffPolicy(
        primary_provider="cloud-free-a",
        candidate_providers=("local-llama",),
        provider_qualifications=_quals(),
    )
    decision = QuotaContinuityCoordinator(policy).evaluate_for_orchestrator(
        orch,
        task_id="t-orch-1",
        generation=1,
        provider_manager=_manager(),
        quota_observations={
            "cloud-free-a": _obs("cloud-free-a", QuotaState.EXHAUSTED),
            "local-llama": _obs("local-llama", QuotaState.AVAILABLE),
        },
        now_utc=_NOW,
        avail_ram_mib=800,
    )
    assert decision.action is ContinuityAction.PROPOSE_HANDOFF
    assert decision.proposal is not None
    assert decision.proposal.checkpoint_sha256 == receipt["latest_checkpoint_sha256"]

    ev = build_continuity_telemetry_event(
        run_id="run-cont-1", event_index=0, decision=decision, observed_at_utc=_NOW,
    )
    summary = summarize_events([ev], now=_NOW)
    assert summary.authority == "NONE"
    assert summary.safe_for_public_surface is False


def test_executor_availability_probe_is_honest_and_read_only(tmp_path: Path) -> None:
    from aurex.gate_quota_continuity import (
        AUTHORIZED_EXECUTORS,
        probe_local_executor_availability,
    )

    # Empty dir + constrained RAM: no false positive, broken symlink caught
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "opencode").symlink_to(tmp_path / "missing_target")
    report = probe_local_executor_availability(extra_bin_dirs=(bin_dir,), avail_ram_mib_override=512)
    assert set(report["executors"].keys()) == set(AUTHORIZED_EXECUTORS.keys())
    assert report["real_execution_performed"] is False
    assert report["network_calls_performed"] == 0
    assert report["credential_reads_performed"] == 0
    assert report["paid_fallback"] == "OFF"
    assert report["executors"]["opencode"]["availability_status"] == "HOLD_BROKEN_SYMLINK_UNAVAILABLE"
    for spec in report["executors"].values():
        assert spec["quota_state"] == "UNKNOWN"
        assert spec["real_execution_verified"] is False
        assert spec["simulated_execution_claimed"] is False
        assert spec["availability_status"].startswith("HOLD_")


def test_executor_handoff_envelope_binds_ancestry_budget_privacy_and_authority() -> None:
    from aurex.gate_quota_continuity import (
        build_executor_handoff_envelope,
        verify_executor_handoff_envelope,
    )

    ckpt_sha = "c" * 64
    policy = AuthorizedHandoffPolicy(
        primary_provider="cloud-free-a",
        candidate_providers=("local-llama",),
        provider_qualifications=_quals(),
    )
    decision = QuotaContinuityCoordinator(policy).evaluate(
        task_id="task-env-1",
        generation=1,
        base_sha=_BASE_SHA,
        provider_manager=_manager(),
        quota_observations={
            "cloud-free-a": _obs("cloud-free-a", QuotaState.EXHAUSTED),
            "local-llama": _obs("local-llama", QuotaState.AVAILABLE),
        },
        now_utc=_NOW,
        checkpoint_sha256=ckpt_sha,
        completed_steps=("ACQUIRED", "CHECKPOINT_1"),
        avail_ram_mib=1024,
    )
    assert decision.proposal is not None

    guard = BudgetGuard(limit_usd=Decimal("5.00"))
    env = build_executor_handoff_envelope(
        decision.proposal,
        repo_name="victormart43210-ship-it/Valexii-Aurex",
        branch_or_snapshot="af90d67",
        budget_guard=guard,
        handoffs_used=0,
        max_handoffs_per_task=3,
        operator_approval_id="op-approve-001",
    )
    verified = verify_executor_handoff_envelope(
        env,
        expected_task_id="task-env-1",
        expected_base_sha=_BASE_SHA,
        expected_checkpoint_sha256=ckpt_sha,
    )
    assert verified["verified"] is True
    assert verified["real_execution_verified"] is False
    assert verified["production"] == "HOLD"

    # Drift / tamper must fail closed
    with pytest.raises(ContinuityError, match="ANCESTRY_DRIFT"):
        verify_executor_handoff_envelope(
            env,
            expected_task_id="task-env-1",
            expected_base_sha="0" * 40,
            expected_checkpoint_sha256=ckpt_sha,
        )
    with pytest.raises(ContinuityError, match="CHECKPOINT_HASH_DRIFT"):
        verify_executor_handoff_envelope(
            env,
            expected_task_id="task-env-1",
            expected_base_sha=_BASE_SHA,
            expected_checkpoint_sha256="d" * 64,
        )
    with pytest.raises(ContinuityError, match="PRIVACY_NOT_APPROVED"):
        build_executor_handoff_envelope(
            decision.proposal,
            repo_name="victormart43210-ship-it/Valexii-Aurex",
            branch_or_snapshot="af90d67",
            privacy_approved=False,
            operator_approval_id="op-approve-001",
        )
