"""Negative regression tests and positive controls for V12 governance repairs (P0-A, P0-B, P0-C)."""

from __future__ import annotations

import hashlib
import json
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from aurex.audit_duckdb_reconcile import AUTHORIZED_FIXTURES
from aurex.surface_visual_projection import (
    _build_dispater_financial_subgraph,
    _classify_node_states,
    _is_approved_mnemosyne_tier2_record,
    answer_deterministic_xaeli_query,
    build_imperium_graph_projection,
    verify_mnemosyne_tier2_record,
)

ROOT = Path(__file__).resolve().parents[1]


def _canonical_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _make_signed_mnemosyne_record(**overrides: Any) -> dict[str, Any]:
    core: dict[str, Any] = {
        "schema": "valexii.sax_os.mnemosyne_record.v1",
        "record_id": "mnem:valid-001",
        "hold_state": "APPROVED",
        "owner_approved": True,
        "self_approval_granted": False,
        "author": "agent-writer-1",
        "reviewer": "human-reviewer-2",
        "independent_review": "PASS",
        "quarantine_status": "CLEAR",
        "summary": "Synthetic qualified playbook note.",
    }
    core.update(overrides)
    digest = _canonical_sha256(core)
    return {**core, "record_sha256": digest}


# ---------------------------------------------------------------------------
# P0-A — Financial evidence qualification
# ---------------------------------------------------------------------------


def test_p0a_positive_control_hash_verified_fixtures() -> None:
    sub = _build_dispater_financial_subgraph(ROOT)
    assert sub["reconciled_with_fixture_summary"] is True
    assert set(sub["datasets_loaded"]) == {"mesa_october", "mesa_revised"}
    assert sub["financial_authority"] == "NONE"
    assert Decimal(sub["observed_exposure_usd"]) == Decimal("37736.15")
    for ds_name in ("mesa_october", "mesa_revised"):
        meta = sub["per_dataset_reconciled"][ds_name]
        assert meta["fixture_hash_verified"] is True
        assert meta["fixture_sha256"] == AUTHORIZED_FIXTURES[ds_name]["expected_sha256"]
        assert meta["reconciled"] is True


def test_p0a_rejects_altered_fixture_even_with_matching_internal_totals(tmp_path: Path) -> None:
    src = ROOT / "examples" / "industrial_synthetic" / "results" / "mesa_october.json"
    dst = tmp_path / "examples" / "industrial_synthetic" / "results" / "mesa_october.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(src.read_text(encoding="utf-8"))
    # Tamper finding AND financial_summary so internal re-sum matches 100%
    data["findings"][0]["exposure_usd"] = "99999.00"
    new_total = sum(Decimal(f["exposure_usd"]) for f in data["findings"])
    data["financial_summary"]["identified_exposure_usd"] = f"{new_total:.2f}"
    dst.write_text(json.dumps(data), encoding="utf-8")

    # Copy genuine mesa_revised so only mesa_october is tampered
    src_rev = ROOT / "examples" / "industrial_synthetic" / "results" / "mesa_revised.json"
    dst_rev = tmp_path / "examples" / "industrial_synthetic" / "results" / "mesa_revised.json"
    shutil.copy2(src_rev, dst_rev)

    sub = _build_dispater_financial_subgraph(tmp_path)
    assert sub["reconciled_with_fixture_summary"] is False
    assert "mesa_october" not in sub["datasets_loaded"]
    oct_meta = sub["per_dataset_reconciled"]["mesa_october"]
    assert oct_meta["loaded"] is False
    assert oct_meta["reconciled"] is False
    assert oct_meta["fixture_hash_verified"] is False
    assert oct_meta["reason"] == "DISPUTED_FIXTURE_HASH"
    # Verify altered $99,999.00 never enters graph totals
    assert Decimal(sub["observed_exposure_usd"]) == Decimal("18635.90")
    gap_nodes = [n for n in sub["nodes"] if n["id"] == "evidence:dispater:fixture_rejected:mesa_october"]
    assert len(gap_nodes) == 1
    classified = _classify_node_states(gap_nodes[0])
    assert classified["qualification_state"] == "HOLD"
    assert classified["evidence_state"] == "OBSERVED_DEFECT"


def test_p0a_rejects_unauthorized_missing_and_symlink_fixtures(tmp_path: Path) -> None:
    sub_unauth = _build_dispater_financial_subgraph(ROOT, dataset_names=("customer_live_prod",))
    assert sub_unauth["reconciled_with_fixture_summary"] is False
    assert sub_unauth["per_dataset_reconciled"]["customer_live_prod"]["reason"] == "UNAUTHORIZED_FIXTURE"

    sub_missing = _build_dispater_financial_subgraph(tmp_path, dataset_names=("mesa_october",))
    assert sub_missing["reconciled_with_fixture_summary"] is False
    assert sub_missing["per_dataset_reconciled"]["mesa_october"]["reason"] == "FIXTURE_MISSING"

    link_dst = tmp_path / "examples" / "industrial_synthetic" / "results" / "mesa_october.json"
    link_dst.parent.mkdir(parents=True, exist_ok=True)
    link_dst.symlink_to(ROOT / "examples" / "industrial_synthetic" / "results" / "mesa_october.json")
    sub_sym = _build_dispater_financial_subgraph(tmp_path, dataset_names=("mesa_october",))
    assert sub_sym["reconciled_with_fixture_summary"] is False
    assert sub_sym["per_dataset_reconciled"]["mesa_october"]["fixture_hash_verified"] is False


# ---------------------------------------------------------------------------
# P0-B — Fail-closed classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_status",
    [
        "FAILED",
        "NOT_RUN",
        "UNAVAILABLE",
        "DISPUTED_FINDING",
        "DISPUTED_REPORT",
        "UNKNOWN_HOLD",
        "ERROR",
        "REJECTED",
        "DENIED",
        "RESOURCE_HOLD_FOR_DELL",
        "DEPENDENCY_HOLD",
        "COMPATIBILITY_HOLD",
        "LICENSE_HOLD",
        "TOTALLY_UNSUPPORTED_STATE_XYZ",
    ],
)
def test_p0b_non_qualified_and_unknown_states_never_default_to_verified(bad_status: str) -> None:
    node = {
        "id": f"test:node:{bad_status}",
        "kind": "capability",
        "observation_class": "OBSERVED_ARTIFACT",
        "status": bad_status,
    }
    classified = _classify_node_states(node)
    assert classified["qualification_state"] not in ("QUALIFIED_LOCAL", "VERIFIED", "DISCREPANCY_VERIFIED")
    assert classified["evidence_state"] != "VERIFIED"
    assert classified["qualification_state"] == "HOLD"
    assert classified["financial_authority"] == "NONE"


def test_p0b_empty_or_conflicting_qualification_state_fails_closed() -> None:
    empty = _classify_node_states({"id": "test:empty", "kind": "capability"})
    assert empty["qualification_state"] == "HOLD"
    assert empty["evidence_state"] == "UNKNOWN_EVIDENCE"

    conflict = _classify_node_states(
        {
            "id": "test:conflict",
            "kind": "capability",
            "observation_class": "OBSERVED_ARTIFACT",
            "status": "ACTIVE_LOCAL",
            "qualification_state": "DISPUTED_FINDING",
        }
    )
    assert conflict["qualification_state"] == "HOLD"
    assert conflict["evidence_state"] == "OBSERVED_DEFECT"


def test_p0b_positive_controls_explicitly_qualified() -> None:
    for ok_status in (
        "ACTIVE_LOCAL",
        "ADVISORY_ONLY",
        "EXECUTED_VERIFIED",
        "FUNCTIONAL_INTEGRATION_VERIFIED",
        "QUALIFIED_LOCAL",
        "RECONCILED_EXACT_CENTS",
        "VERIFIED",
    ):
        res = _classify_node_states(
            {
                "id": f"test:ok:{ok_status}",
                "kind": "capability",
                "observation_class": "OBSERVED_ARTIFACT",
                "status": ok_status,
            }
        )
        assert res["evidence_state"] == "VERIFIED"
        assert res["qualification_state"] == "QUALIFIED_LOCAL"
        assert res["financial_authority"] == "NONE"


# ---------------------------------------------------------------------------
# P0-C — MNEMOSYNE approval & trust contract
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_review", ["FAIL", "FAILED", "DENIED", "REJECTED", "HOLD", "UNKNOWN", "MAYBE", "", None])
def test_p0c_rejects_bad_or_unsupported_review_states(bad_review: Any) -> None:
    rec = _make_signed_mnemosyne_record(independent_review=bad_review)
    ok, reason = verify_mnemosyne_tier2_record(rec, trust_verifier=lambda _r, _d: True)
    assert ok is False
    assert reason == "INVALID_INDEPENDENT_REVIEW_STATE"


def test_p0c_rejects_self_approval_and_missing_identities() -> None:
    trust_ok = lambda _r, _d: True

    r_same = _make_signed_mnemosyne_record(author="Alice", reviewer="alice")
    assert verify_mnemosyne_tier2_record(r_same, trust_verifier=trust_ok) == (False, "SELF_APPROVAL_AUTHOR_EQUALS_REVIEWER")

    r_flag = _make_signed_mnemosyne_record(self_approval_granted=True)
    assert verify_mnemosyne_tier2_record(r_flag, trust_verifier=trust_ok) == (False, "SELF_APPROVAL_NOT_EXPLICITLY_FALSE")

    r_missing_flag = _make_signed_mnemosyne_record()
    del r_missing_flag["self_approval_granted"]
    r_missing_flag["record_sha256"] = _canonical_sha256({k: v for k, v in r_missing_flag.items() if k != "record_sha256"})
    assert verify_mnemosyne_tier2_record(r_missing_flag, trust_verifier=trust_ok) == (False, "SELF_APPROVAL_NOT_EXPLICITLY_FALSE")

    r_no_reviewer = _make_signed_mnemosyne_record(reviewer="")
    assert verify_mnemosyne_tier2_record(r_no_reviewer, trust_verifier=trust_ok) == (False, "MISSING_REVIEWER_IDENTITY")

    r_no_owner = _make_signed_mnemosyne_record(owner_approved=False)
    assert verify_mnemosyne_tier2_record(r_no_owner, trust_verifier=trust_ok) == (False, "MISSING_OWNER_APPROVAL")


def test_p0c_rejects_arbitrary_64hex_hash_and_holds_without_trust_contract() -> None:
    rec = _make_signed_mnemosyne_record()
    forged = dict(rec)
    forged["record_sha256"] = "a" * 64
    assert verify_mnemosyne_tier2_record(forged, trust_verifier=lambda _r, _d: True) == (False, "RECORD_SHA256_MISMATCH")

    # Even a genuinely hashed approved record stays on HOLD without independent trust evidence
    assert verify_mnemosyne_tier2_record(rec) == (False, "TRUST_CONTRACT_UNAVAILABLE")
    assert _is_approved_mnemosyne_tier2_record(rec) is False

    # Rejected if trust verifier returns False
    assert verify_mnemosyne_tier2_record(rec, trust_verifier=lambda _r, _d: False) == (False, "TRUST_VERIFICATION_FAILED")

    # Positive control: exact canonical digest + distinct author/reviewer + PASS + independent trust verifier
    assert verify_mnemosyne_tier2_record(rec, trust_verifier=lambda _r, _d: True) == (True, "APPROVED_AND_TRUST_VERIFIED")

    # In XAELI retrieval without trust verifier, retrieval remains HOLD_UNAVAILABLE_CONTRACT
    res = answer_deterministic_xaeli_query(
        "Where am I missing money?",
        target_root=ROOT,
        dataset="mesa_october",
        mnemosyne_records=[rec, forged],
    )
    assert res["mnemosyne_tier2_status"] == "HOLD_UNAVAILABLE_CONTRACT"
    assert res["mnemosyne_records_used"] == []
    assert res["excluded_unapproved_mnemosyne_count"] == 2
    assert "TRUST_CONTRACT_UNAVAILABLE" in res["mnemosyne_rejection_reasons"]
    assert "RECORD_SHA256_MISMATCH" in res["mnemosyne_rejection_reasons"]


def test_p0abc_full_projection_positive_control() -> None:
    proj = build_imperium_graph_projection(ROOT)
    assert proj["financial_totals"]["reconciled_with_fixture_summary"] is True
    assert proj["financial_totals"]["observed_exposure_usd"] == "37736.15"
    assert proj["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
