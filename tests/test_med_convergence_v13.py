"""V13 Mediterranean Convergence functional integration tests (WS1-WS5 + unified workflow + HTTP API)."""

from __future__ import annotations

import http.client
import json
import threading
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from aurex.audit_morph_kgc_graph import (
    materialize_dispater_knowledge_graph,
    validate_no_remote_sources,
)
from aurex.audit_skrub_prep import (
    build_synthetic_oilfield_tables,
    run_skrub_oilfield_preparation,
)
from aurex.gate_med_convergence import (
    MED_UPSTREAM_CATALOG,
    build_med_convergence_summary,
    execute_mediterranean_convergence_operation,
)
from aurex.gate_pysmt_policy import run_formal_policy_verification
from aurex.surface_visual_server import create_visual_server

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# WS1 — France: skrub / INRIA
# ---------------------------------------------------------------------------


def test_ws1_skrub_functional_oilfield_matching_and_firewall() -> None:
    ft, rc, gt = build_synthetic_oilfield_tables()
    res = run_skrub_oilfield_preparation(
        ft,
        rc,
        gt,
        operation_id="op-ws1-test",
        diagnostic_ref="diag-ws1-test",
    )
    assert res["upstream_executed"] is True
    assert res["qualification_status"] == "FUNCTIONAL_INTEGRATION_VERIFIED"
    assert res["upstream_version"] == "0.12.0"
    assert res["inputs_unchanged"] is True
    assert res["financial_authority"] == "NONE"
    assert res["financial_delta_from_fuzzy_matches_usd"] == "0.00"
    assert res["fuzzy_promoted_to_financial_fact_count"] == 0

    metrics = res["ground_truth_metrics"]
    assert metrics["precision"] == 1.0
    assert metrics["recall"] == 1.0
    assert metrics["false_positives"] == 0
    assert metrics["false_negatives"] == 0

    by_id = {c["source_identifiers"]["source_id"]: c for c in res["candidates"]}
    # Exact match positive control
    assert by_id["FT-1001"]["ambiguity_status"] == "EXACT_MATCH"
    assert by_id["FT-1001"]["proposed_rate_card_id"] == "RC-2001"
    # Known legitimate fuzzy matches require owner review
    for fid, exp_rc in (("FT-1002", "RC-2001"), ("FT-1003", "RC-2002"), ("FT-1004", "RC-2003")):
        assert by_id[fid]["ambiguity_status"] == "CANDIDATE_FUZZY"
        assert by_id[fid]["proposed_rate_card_id"] == exp_rc
        assert by_id[fid]["owner_review_required"] is True
        assert by_id[fid]["promoted_to_financial_fact"] is False
    # Ambiguous match enters HOLD
    assert by_id["FT-1005"]["ambiguity_status"] == "AMBIGUOUS_HOLD"
    assert by_id["FT-1005"]["proposed_rate_card_id"] is None
    assert by_id["FT-1005"]["owner_review_required"] is True
    # Unrelated entity stays separate
    assert by_id["FT-1006"]["ambiguity_status"] == "UNMATCHED_HOLD"
    assert by_id["FT-1006"]["proposed_rate_card_id"] is None
    # Missing evidence explicitly reported
    assert by_id["FT-1007"]["ambiguity_status"] == "MISSING_EVIDENCE_HOLD"
    assert "evidence_id" in by_id["FT-1007"]["missing_evidence_fields"]
    assert "vendor_name" in by_id["FT-1007"]["missing_evidence_fields"]


# ---------------------------------------------------------------------------
# WS3 — Spain: Morph-KGC / UPM
# ---------------------------------------------------------------------------


def test_ws3_morph_kgc_deterministic_sequential_and_no_remote() -> None:
    skrub_res = run_skrub_oilfield_preparation()
    ghosts = [{"id": "ghost:kg:01", "label": "Speculative ghost ($99999.00)"}]

    r1 = materialize_dispater_knowledge_graph(
        ROOT,
        dataset="mesa_october",
        operation_id="op-ws3-test",
        diagnostic_ref="diag-ws3-test",
        inferred_candidates=skrub_res["candidates"],
        proposed_ghosts=ghosts,
    )
    r2 = materialize_dispater_knowledge_graph(
        ROOT,
        dataset="mesa_october",
        operation_id="op-ws3-test",
        diagnostic_ref="diag-ws3-test",
        inferred_candidates=skrub_res["candidates"],
        proposed_ghosts=ghosts,
    )

    assert r1["upstream_executed"] is True
    assert r1["qualification_status"] == "FUNCTIONAL_INTEGRATION_VERIFIED"
    assert r1["number_of_processes_configured"] == 1
    assert r1["number_of_processes_effective"] == 1
    assert r1["multiprocessing_children_delta"] == 0
    assert r1["derived_projection_only"] is True
    assert r1["independent_ledger_created"] is False
    assert r1["mnemosyne_authority_modified"] is False
    assert r1["financial_authority"] == "NONE"
    assert r1["ghost_financial_delta_usd"] == "0.00"
    assert r1["triple_count"] > 50
    assert r1["observed_finding_nodes"] == 9
    assert r1["proposed_ghost_nodes"] == 1
    # Byte-deterministic canonical N-Triples SHA-256 across 2 consecutive runs
    assert r1["canonical_nt_sha256"] == r2["canonical_nt_sha256"]
    assert r1["relation_class_triple_counts"]["observed_marker_triples"] > 0
    assert r1["relation_class_triple_counts"]["inferred_marker_triples"] > 0
    assert r1["relation_class_triple_counts"]["proposed_ghost_marker_triples"] > 0


def test_ws3_morph_kgc_rejects_remote_sources_traversal_and_secrets() -> None:
    with pytest.raises(ValueError, match="REMOTE_KG_SOURCE_REJECTED"):
        validate_no_remote_sources('rml:source "https://evil.example/data.csv" ;', "")

    with pytest.raises(ValueError, match="PATH_TRAVERSAL_REJECTED"):
        validate_no_remote_sources("", "mappings = ../../etc/passwd")

    with pytest.raises(ValueError, match="SECRET_LIKE_CONTENT_REJECTED_FROM_KG"):
        materialize_dispater_knowledge_graph(
            ROOT,
            proposed_ghosts=[{"id": "sk-" + "live-ABCDEF0123456789"}],
        )


# ---------------------------------------------------------------------------
# WS4 — Italy: pySMT + Z3 formal policy verification
# ---------------------------------------------------------------------------


def test_ws4_pysmt_z3_six_properties_counterexamples_and_correspondence() -> None:
    res = run_formal_policy_verification(
        operation_id="op-ws4-test",
        diagnostic_ref="diag-ws4-test",
    )
    assert res["upstream_executed"] is True
    assert res["qualification_status"] == "FUNCTIONAL_INTEGRATION_VERIFIED"
    assert res["solver_name"] == "z3"
    assert res["global_lock_used_for_unsat"] is False
    assert res["all_prohibited_unsat"] is True
    assert res["all_relaxed_counterexamples_sat"] is True
    assert res["positive_control_sat"]["result"] == "SAT"
    assert len(res["properties"]) == 6
    for prop in res["properties"]:
        assert prop["enforcement_check"] == "UNSAT"
        assert prop["relaxed_rule_counterexample_result"] == "SAT"
        assert prop["relaxed_rule_counterexample_model"] is not None
        assert prop["passed"] is True
    corr = res["python_validator_correspondence"]
    assert corr["p4_mismatches"] == 0
    assert corr["p3_p5_mismatches"] == 0
    assert corr["p3_p5_mnemosyne_grid_checked"] == 128
    assert corr["zero_mismatches"] is True


# ---------------------------------------------------------------------------
# WS2 (pyJedAI) & WS5 (POMDPPlanners) honest RESOURCE_HOLD_FOR_DELL checks
# ---------------------------------------------------------------------------


def test_ws2_and_ws5_honestly_report_resource_hold_for_dell() -> None:
    by_id = {w["capability_id"]: w for w in MED_UPSTREAM_CATALOG}
    assert by_id["skrub"]["status"] == "FUNCTIONAL_INTEGRATION_VERIFIED"
    assert by_id["morph_kgc"]["status"] == "FUNCTIONAL_INTEGRATION_VERIFIED"
    assert by_id["pysmt_z3"]["status"] == "FUNCTIONAL_INTEGRATION_VERIFIED"
    assert by_id["pyjedai"]["status"] == "RESOURCE_HOLD_FOR_DELL"
    assert by_id["pomdp_planners"]["status"] == "RESOURCE_HOLD_FOR_DELL"
    assert by_id["pyjedai"]["dell_continuation"]
    assert by_id["pomdp_planners"]["dell_continuation"]


# ---------------------------------------------------------------------------
# Connected End-to-End Convergence + Read-Only Loopback HTTP Endpoint
# ---------------------------------------------------------------------------


def test_connected_med_convergence_workflow_and_http_api(tmp_path: Path) -> None:
    # Build small authorized synthetic mixed archive
    zpath = tmp_path / "synthetic_mixed.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("src/helper.py", "def add_cents(a: int, b: int) -> int:\n    return a + b\n")
        zf.writestr(
            "data/ledger.csv",
            "entry_id,vendor,amount_usd,finding_code\nAP-1,Iron Bend Rentals,100.25,OK\nAP-2,Mesa Ridge Drilling,250.50,RATE_DIFF\n",
        )

    trace = execute_mediterranean_convergence_operation(
        zpath,
        work_dir=tmp_path / "work",
        target_root=ROOT,
        dataset="mesa_october",
        task_id="v13-e2e-test",
    )
    assert trace["identity_converged"] is True
    assert trace["verified_integration_count"] == 3
    assert trace["total_workstreams"] == 5
    assert trace["financial_separation"]["confirmed_recovery_usd"] == "0.00"
    assert trace["financial_separation"]["hypothetical_ghost_delta_usd"] == "0.00"
    assert trace["financial_separation"]["fuzzy_match_delta_usd"] == "0.00"
    assert Decimal(trace["financial_separation"]["observed_exposure_usd"]) == Decimal("37736.15")
    assert trace["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"

    # Test read-only HTTP API endpoint
    server = create_visual_server(port=0, target_root=ROOT)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
        try:
            conn.request("GET", "/api/imperium/med-convergence?live=0")
            r = conn.getresponse()
            body = json.loads(r.read().decode("utf-8"))
            assert r.status == 200
            assert body["verified_integration_count"] == 3
            assert body["resource_hold_for_dell_count"] == 2
            assert body["governance_locks"]["PRODUCTION"] == "HOLD"

            # Cross-origin rejected fail-closed
            conn.request(
                "GET",
                "/api/imperium/med-convergence",
                headers={"Origin": "https://evil.example"},
            )
            r_bad = conn.getresponse()
            r_bad.read()
            assert r_bad.status == 403
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    summary = build_med_convergence_summary(include_live_execution=False, target_root=ROOT)
    assert summary["verified_integration_count"] == 3
