"""Deterministic simulated tests for Track III multi-executor continuity contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from aurex.gate_quota_continuity import (
    AUTHORIZED_EXECUTOR_CONTRACTS,
    ContinuityError,
    EngineeringCombinationMode,
    ProbeStatus,
    TaskContinuationLedger,
    build_imperium_continuity_projection,
    plan_engineering_combination,
    probe_local_executor_availability,
)


def test_unified_executor_contracts_cover_all_six_families() -> None:
    expected = {"gemini", "claude", "codex", "opencode", "nvidia_local", "local_inference"}
    assert set(AUTHORIZED_EXECUTOR_CONTRACTS.keys()) == expected
    for exec_id, ctr in AUTHORIZED_EXECUTOR_CONTRACTS.items():
        d = ctr.to_dict()
        assert d["executor_id"] == exec_id
        assert d["quota_state"] == "UNKNOWN"
        assert d["context_limit_tokens"] > 0
        assert len(d["task_capabilities"]) >= 1
        assert "resource_requirements" in d
        assert d["cost_authority"]
        assert d["privacy_class"]


def test_probe_distinguishes_all_status_states_and_never_qualifies_binary_alone(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_gemini = bin_dir / "gemini"
    fake_gemini.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_gemini.chmod(0o755)
    (bin_dir / "opencode").symlink_to(tmp_path / "missing")

    report = probe_local_executor_availability(extra_bin_dirs=(bin_dir,), avail_ram_mib_override=512)
    gem = report["executors"]["gemini"]
    assert ProbeStatus.BINARY_PRESENT.value in gem["probe_statuses"]
    assert ProbeStatus.QUOTA_UNKNOWN.value in gem["probe_statuses"]
    assert ProbeStatus.AUTHORIZATION_HOLD.value in gem["probe_statuses"]
    assert gem["qualified_for_execution"] is False
    assert gem["real_execution_verified"] is False

    nv = report["executors"]["nvidia_local"]
    assert ProbeStatus.RESOURCE_HOLD.value in nv["probe_statuses"]
    assert nv["qualified_for_execution"] is False

    oc = report["executors"]["opencode"]
    assert oc["availability_status"] == "HOLD_BROKEN_SYMLINK_UNAVAILABLE"


def test_engineering_combinations_modes_a_through_e_fail_closed(tmp_path: Path) -> None:
    probe = probe_local_executor_availability(extra_bin_dirs=(tmp_path,), avail_ram_mib_override=512)

    p_a = plan_engineering_combination(
        EngineeringCombinationMode.A_ARCH_PLUS_IMPL,
        role_executors={"architect": "gemini", "implementer": "codex"},
        probe_report=probe,
        simulated_mode=True,
    )
    assert p_a["status"] == "HOLD"
    assert p_a["execution_mode"] == "SIMULATED_DETERMINISTIC"
    assert any(h["reason"] == "PAID_FALLBACK_OFF" for h in p_a["holds"])

    # Mode B: self-review MUST be rejected
    p_b = plan_engineering_combination(
        EngineeringCombinationMode.B_IMPL_PLUS_ADVERSARIAL_REVIEW,
        role_executors={"implementer": "gemini", "adversarial_reviewer": "gemini"},
        probe_report=probe,
        simulated_mode=True,
    )
    assert p_b["status"] == "HOLD"
    assert any(h["reason"] == "SELF_REVIEW_FORBIDDEN" for h in p_b["holds"])

    # Mode C: deterministic tools verified locally, selective AI stays HOLD
    p_c = plan_engineering_combination(
        EngineeringCombinationMode.C_DETERMINISTIC_PLUS_SELECTIVE_AI,
        role_executors={"deterministic_tools": "stdlib_local", "selective_ai": "gemini"},
        probe_report=probe,
        simulated_mode=True,
    )
    assert p_c["bindings"]["deterministic_tools"]["qualified"] is True
    assert p_c["status"] == "HOLD"

    # Mode D: quota exhaustion handoff
    p_d = plan_engineering_combination(
        EngineeringCombinationMode.D_QUOTA_EXHAUSTION_HANDOFF,
        role_executors={"primary": "gemini", "handoff_target": "local_inference"},
        probe_report=probe,
        simulated_mode=True,
    )
    assert p_d["status"] == "HOLD"
    assert p_d["paid_fallback"] == "OFF"

    # Mode E: non-local executor rejected
    p_e = plan_engineering_combination(
        EngineeringCombinationMode.E_LOCAL_CONTINUATION,
        role_executors={"local_executor": "gemini"},
        probe_report=probe,
        simulated_mode=True,
    )
    assert p_e["status"] == "HOLD"
    assert any(h["reason"] == "NON_LOCAL_EXECUTOR_FORBIDDEN_IN_MODE_E" for h in p_e["holds"])


def test_ledger_handoff_lease_fencing_dedup_tamper_and_recovery(tmp_path: Path) -> None:
    ckpt = "a" * 64
    base_sha = "b" * 40
    db_path = tmp_path / "ledger.sqlite"
    with TaskContinuationLedger(db_path) as ledger:
        ledger.register_task(
            task_id="task-cont-1",
            base_sha=base_sha,
            owner_executor="gemini",
            lease_id="lease-1",
            checkpoint_digest=ckpt,
            remaining_work=("step-2", "step-3"),
            acceptance_requirements=("pytest_pass", "independent_review"),
            max_handoff_depth=2,
        )

        # Unapproved fallback blocked
        with pytest.raises(ContinuityError, match="FALLBACK_FORBIDDEN"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=1,
                lease_id="lease-1",
                expected_checkpoint_digest=ckpt,
                expected_base_sha=base_sha,
                to_executor="local_inference",
                new_lease_id="lease-2",
                idempotency_key="idem-deny",
                policy_approved=False,
            )

        # Wrong lease fenced out
        with pytest.raises(ContinuityError, match="WRONG_LEASE_FENCE"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=1,
                lease_id="lease-wrong",
                expected_checkpoint_digest=ckpt,
                expected_base_sha=base_sha,
                to_executor="local_inference",
                new_lease_id="lease-2",
                idempotency_key="idem-wrong-lease",
                policy_approved=True,
            )

        # Checkpoint tamper rejected
        with pytest.raises(ContinuityError, match="CHECKPOINT_DIGEST_MISMATCH"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=1,
                lease_id="lease-1",
                expected_checkpoint_digest="0" * 64,
                expected_base_sha=base_sha,
                to_executor="local_inference",
                new_lease_id="lease-2",
                idempotency_key="idem-tamper",
                policy_approved=True,
            )

        # Ancestry drift rejected
        with pytest.raises(ContinuityError, match="ANCESTRY_DRIFT"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=1,
                lease_id="lease-1",
                expected_checkpoint_digest=ckpt,
                expected_base_sha="9" * 40,
                to_executor="local_inference",
                new_lease_id="lease-2",
                idempotency_key="idem-ancestry",
                policy_approved=True,
            )

        # Valid simulated handoff 1 -> 2
        r1 = ledger.execute_handoff(
            task_id="task-cont-1",
            expected_generation=1,
            lease_id="lease-1",
            expected_checkpoint_digest=ckpt,
            expected_base_sha=base_sha,
            to_executor="local_inference",
            new_lease_id="lease-2",
            idempotency_key="idem-1",
            policy_approved=True,
        )
        assert r1["next_generation"] == 2
        assert r1["execution_mode"] == "SIMULATED_DETERMINISTIC"
        assert r1["real_execution_verified"] is False

        # Duplicate execution blocked
        with pytest.raises(ContinuityError, match="DUPLICATE_IDEMPOTENCY_KEY"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=2,
                lease_id="lease-2",
                expected_checkpoint_digest=ckpt,
                expected_base_sha=base_sha,
                to_executor="nvidia_local",
                new_lease_id="lease-3",
                idempotency_key="idem-1",
                policy_approved=True,
            )

        # Stale generation blocked
        with pytest.raises(ContinuityError, match="STALE_GENERATION"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=1,
                lease_id="lease-2",
                expected_checkpoint_digest=ckpt,
                expected_base_sha=base_sha,
                to_executor="nvidia_local",
                new_lease_id="lease-3",
                idempotency_key="idem-stale",
                policy_approved=True,
            )

        # Second handoff allowed (depth 2 == max), third blocked (recursion limit)
        ledger.execute_handoff(
            task_id="task-cont-1",
            expected_generation=2,
            lease_id="lease-2",
            expected_checkpoint_digest=ckpt,
            expected_base_sha=base_sha,
            to_executor="opencode",
            new_lease_id="lease-3",
            idempotency_key="idem-2",
            policy_approved=True,
        )
        with pytest.raises(ContinuityError, match="MAX_HANDOFF_DEPTH_EXCEEDED"):
            ledger.execute_handoff(
                task_id="task-cont-1",
                expected_generation=3,
                lease_id="lease-3",
                expected_checkpoint_digest=ckpt,
                expected_base_sha=base_sha,
                to_executor="gemini",
                new_lease_id="lease-4",
                idempotency_key="idem-3",
                policy_approved=True,
            )

        receipts = ledger.list_receipts("task-cont-1")
        assert len(receipts) == 2

    # Re-open SQLite DB (simulates interrupted process recovery)
    with TaskContinuationLedger(db_path) as recovered:
        state = recovered.get_task("task-cont-1")
        assert state["generation"] == 3
        assert state["remaining_work"] == ["step-2", "step-3"]
        proj = build_imperium_continuity_projection(handoff_receipts=recovered.list_receipts())
        assert proj["execution_mode_counts"]["simulated_deterministic_receipts"] == 2
        assert proj["execution_mode_counts"]["real_executions_verified"] == 0
        assert proj["production"] == "HOLD"
        assert proj["paid_fallback"] == "OFF"
        assert proj["authority"] == "NONE"
