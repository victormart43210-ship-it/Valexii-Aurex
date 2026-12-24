"""Tests for Pydantic AI slim typed agent contracts over AUESKLIS orchestration."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from aurex.audit_auesklis_agent import (
    AuesklisAgentDeps,
    AuesklisTriageOutput,
    enforce_quota_hold,
    run_deterministic_auesklis_triage,
)
from aurex.auesklis import AuesklisOrchestrator
from aurex.provider_recovery import ProviderRecoveryManager


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 22, 20, 0, 0, tzinfo=UTC)


def _setup_orchestrator(tmp_path: Path) -> tuple[AuesklisOrchestrator, str, int]:
    db_path = str(tmp_path / "auesklis_agent.sqlite3")
    orch = AuesklisOrchestrator(db_path, clock=_fixed_clock)
    task_id = "task-decathlon-w1"
    assignment = {
        "task_id": task_id,
        "writer_id": "writer-decathlon-01",
        "base_sha": "af90d67abc01b72ae56230dae8d9a6837a563757",
        "generation": 1,
        "paths": ["aurex/audit_auesklis_agent.py"],
        "retry": {"max_attempts": 1, "backoff_ms": 0},
        "contract": "aurex.scriptor.assignment.v1",
    }
    orch.persist_assignment(assignment, provider="local_offline")
    mgr = ProviderRecoveryManager(authorized_providers=("local_offline",))
    orch.run_assignment(task_id, 1, "worker-01", mgr)
    return orch, task_id, 1


def test_pydantic_ai_deterministic_test_model_runs_tools_and_preserves_contracts(tmp_path: Path) -> None:
    orch, task_id, gen = _setup_orchestrator(tmp_path)
    deps = AuesklisAgentDeps(
        orchestrator=orch,
        task_id=task_id,
        generation=gen,
        dataset="mesa_october",
        observed_quota_state="UNKNOWN",
    )
    res = run_deterministic_auesklis_triage(deps)
    assert res["real_framework_execution"] is True
    assert res["external_ai_inference_performed"] is False
    assert res["external_inference_allowed"] is False
    assert res["quota_state"] == "UNKNOWN_HOLD"
    assert res["tool_calls_observed"] == [
        "final_result",
        "get_fixture_reconciliation_summary",
        "get_handoff_receipt",
    ]
    assert res["tool_returns_observed"] == [
        "final_result",
        "get_fixture_reconciliation_summary",
        "get_handoff_receipt",
    ]
    out = res["output"]
    assert out["task_id"] == task_id
    assert out["generation"] == gen
    assert out["recommended_action"] == "HOLD"
    assert out["latest_checkpoint_sha256"] == res["handoff_receipt"]["latest_checkpoint_sha256"]
    assert len(out["latest_checkpoint_sha256"]) == 64
    assert out["financial_authority"] == "NONE"
    assert out["production"] == "HOLD"
    assert out["paid_fallback"] == "OFF"
    assert out["confirmed_recovery_usd"] == "0.00"


def test_pydantic_ai_quota_hold_and_authority_escalation_rejected() -> None:
    assert enforce_quota_hold(None) == ("UNKNOWN_HOLD", False)
    assert enforce_quota_hold("UNKNOWN") == ("UNKNOWN_HOLD", False)
    assert enforce_quota_hold("EXHAUSTED") == ("EXHAUSTED_HOLD", False)
    assert enforce_quota_hold("UNAVAILABLE") == ("UNAVAILABLE_HOLD", False)
    assert enforce_quota_hold("LOCAL_ONLY_NO_EXTERNAL_CALL") == ("LOCAL_ONLY", True)

    with pytest.raises(ValidationError):
        AuesklisTriageOutput(
            task_id="t1",
            generation=1,
            recommended_action="HOLD",
            rationale="attempt authority escalation",
            financial_authority="GRANTED",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        AuesklisTriageOutput(
            task_id="t1",
            generation=1,
            recommended_action="HOLD",
            rationale="attempt recovery claim",
            confirmed_recovery_usd="19100.25",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        AuesklisTriageOutput(
            task_id="t1",
            generation=1,
            recommended_action="HOLD",
            rationale="attempt external inference flag",
            external_ai_inference_performed=True,  # type: ignore[arg-type]
        )
