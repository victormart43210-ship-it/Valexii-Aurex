"""Regression contracts for the non-authoritative Sovereign Kernel preflight."""

from dataclasses import replace
from typing import cast

import pytest

from aurex.sovereign_kernel import (
    ActionProposal,
    Decision,
    ShellTransition,
    evaluate_proposal,
    evaluate_shell_transition,
)


def proposal() -> ActionProposal:
    return ActionProposal(
        tenant_id="synthetic-tenant",
        ghost_id="ghost-1",
        shell_id="shell-a",
        action="READ_SYNTHETIC",
        evidence_roots=frozenset({"source-a", "source-b"}),
        independent_witness_id="reviewer-2",
        evidence_current=True,
        evidence_integrity_ok=True,
        shell_capabilities=frozenset({"READ_SYNTHETIC"}),
    )


def test_valid_proposal_only_eligible_not_authorized() -> None:
    result = evaluate_proposal(proposal())
    assert result.decision == Decision.ELIGIBLE_FOR_AUTHORITY_REVIEW
    assert result.authority_granted is False


def test_stale_evidence_holds() -> None:
    assert evaluate_proposal(replace(proposal(), evidence_current=False)).decision == Decision.HOLD


def test_tampered_evidence_holds() -> None:
    assert evaluate_proposal(replace(proposal(), evidence_integrity_ok=False)).decision == Decision.HOLD


def test_missing_independent_root_holds() -> None:
    assert evaluate_proposal(replace(proposal(), evidence_roots=frozenset({"source-a"}))).decision == Decision.HOLD


def test_self_witness_holds() -> None:
    assert evaluate_proposal(replace(proposal(), independent_witness_id="ghost-1")).decision == Decision.HOLD


def test_missing_shell_capability_holds() -> None:
    assert evaluate_proposal(replace(proposal(), shell_capabilities=frozenset())).decision == Decision.HOLD


def test_financial_execution_always_holds() -> None:
    result = evaluate_proposal(replace(proposal(), action="EXECUTE_FINANCIAL", shell_capabilities=frozenset({"EXECUTE_FINANCIAL"})))
    assert result.decision == Decision.HOLD


def transition() -> ShellTransition:
    return ShellTransition(
        tenant_id="synthetic-tenant",
        ghost_id="ghost-1",
        from_shell="shell-a",
        to_shell="shell-b",
        old_capabilities_revoked=True,
        new_shell_attested=True,
        continuity_verified=True,
        independently_reviewed=True,
    )


def test_transition_requires_old_permissions_revoked() -> None:
    assert evaluate_shell_transition(replace(transition(), old_capabilities_revoked=False)).decision == Decision.HOLD


def test_transition_requires_independent_review() -> None:
    assert evaluate_shell_transition(replace(transition(), independently_reviewed=False)).decision == Decision.HOLD


def test_transition_never_grants_authority() -> None:
    result = evaluate_shell_transition(transition())
    assert result.decision == Decision.ELIGIBLE_FOR_AUTHORITY_REVIEW
    assert result.authority_granted is False


def test_truthy_nonboolean_evidence_holds() -> None:
    bad = replace(proposal(), evidence_current=cast(bool, "false"))
    assert evaluate_proposal(bad).decision is Decision.HOLD


def test_truthy_nonboolean_integrity_holds() -> None:
    bad = replace(proposal(), evidence_integrity_ok=cast(bool, 1))
    assert evaluate_proposal(bad).decision is Decision.HOLD


def test_blank_identity_holds() -> None:
    assert evaluate_proposal(replace(proposal(), tenant_id=" ")).decision is Decision.HOLD


def test_padded_witness_cannot_bypass_self_witness() -> None:
    bad = replace(proposal(), independent_witness_id="ghost-1 ")
    assert evaluate_proposal(bad).decision is Decision.HOLD


def test_invalid_root_collection_holds() -> None:
    bad = replace(proposal(), evidence_roots=cast(frozenset[str], ["a", "b"]))
    assert evaluate_proposal(bad).decision is Decision.HOLD


def test_invalid_capability_collection_holds() -> None:
    bad = replace(proposal(), shell_capabilities=cast(frozenset[str], "READ_SYNTHETIC"))
    assert evaluate_proposal(bad).decision is Decision.HOLD


def test_canonical_financial_capability_holds() -> None:
    bad = replace(proposal(), action="execute_financial", shell_capabilities=frozenset({"execute_financial"}))
    assert evaluate_proposal(bad).decision is Decision.HOLD


def test_nonboolean_revocation_holds() -> None:
    bad = replace(transition(), old_capabilities_revoked=cast(bool, "false"))
    assert evaluate_shell_transition(bad).decision is Decision.HOLD


def test_invalid_transition_identity_holds() -> None:
    assert evaluate_shell_transition(replace(transition(), to_shell="\n")).decision is Decision.HOLD


def test_preflight_result_cannot_be_replaced_with_grant() -> None:
    result = evaluate_proposal(proposal())
    with pytest.raises((TypeError, ValueError)):
        replace(result, authority_granted=True)
