"""V17 Operation Providence regression, adversarial, intelligence, and visual contract tests.

Follows ARCHITECTURE.md 4-layer naming (`intake`, `audit`, `gate`, `surface`).
Preserves PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | PAID_FALLBACK=OFF |
FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | INDEPENDENT_ACCEPTANCE=HOLD.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest

from aurex.audit_business_reconstruction import (
    build_synthetic_business_corpus,
    evaluate_golden_and_corpus_lineage,
    execute_business_reconstruction_end_to_end,
)
from aurex.audit_model_registry import route_auesklis_capability
from aurex.audit_providence_intelligence import (
    build_bayesian_advisory_report,
    build_comparative_reference_contract,
    build_historical_business_timeline,
    build_mnemosyne_learning_report,
    build_predictive_amelioration_register,
    build_process_intelligence_report,
    compute_bayes_posterior,
    reconstruct_business_as_of,
)
from aurex.surface_visual_projection import (
    MODEL_ACTIVITY_STATES,
    build_historical_replay_projection,
    build_imperium_graph_projection,
    build_model_intelligence_projection,
    build_owner_mind_map_projection,
    build_predictive_ghost_projection,
    render_structured_financial_claim,
    serialize_projection_to_mermaid,
    validate_structured_financial_claim,
    validate_xaeli_monetary_grounding,
)
from scripts.post_handoff_self_rea import (
    export_review_zip,
    verify_canonical_operation_consistency,
)
from scripts.qualify_local_models import (
    execute_bounded_llama_inference,
    inspect_runtime_capabilities,
)


def _base_corpus() -> dict[str, object]:
    return {
        "company_name": "Providence Test Co (SYNTHETIC_DEMO)",
        "customers": [
            {"customer_id": "C1", "name": "Cust 1", "terms": "NET30"},
            {"customer_id": "C2", "name": "Cust 2", "terms": "NET30"},
        ],
        "vendors": [{"vendor_id": "V1", "name": "Vendor 1", "canonical_hint": "V1"}],
        "equipment": [{"equipment_id": "E1", "label": "Pump 1", "owner_vendor_id": "V1"}],
        "rate_cards": [
            {"rate_card_id": "R1", "service_code": "S1", "daily_rate_usd": "1000.00", "effective_from": "2026-01-01"}
        ],
        "jobs": [
            {"job_id": "J1", "customer_id": "C1", "equipment_id": "E1", "service_code": "S1", "rate_card_id": "R1", "days": 1},
            {"job_id": "J2", "customer_id": "C2", "equipment_id": "E1", "service_code": "S1", "rate_card_id": "R1", "days": 1},
        ],
        "field_tickets": [
            {"ticket_id": "T1", "revision": 1, "is_active": True, "job_id": "J1", "equipment_id": "E1", "vendor_id": "V1", "amount_usd": "1000.00", "currency": "USD", "status": "VERIFIED"}
        ],
        "invoices": [
            {"invoice_id": "I1", "ticket_id": "T1", "job_id": "J1", "customer_id": "C1", "amount_usd": "1000.00", "currency": "USD", "duplicate_of": "", "status": "ISSUED"}
        ],
        "payments": [],
        "credits": [],
        "expenses": [],
    }


# -------------------- A1: MANDATORY V16 ADVERSARIAL REMEDIATION --------------------

def test_a1_duplicate_credits_and_expenses_and_equal_value() -> None:
    c = _base_corpus()
    c["credits"] = [
        {"credit_id": "CR1", "invoice_id": "I1", "amount_usd": "100.00", "currency": "USD"},
        {"credit_id": "CR1", "invoice_id": "I1", "amount_usd": "100.00", "currency": "USD"},
        {"credit_id": "CR2", "invoice_id": "I1", "amount_usd": "100.00", "currency": "USD"},  # legitimate equal-value
    ]
    c["expenses"] = [
        {"expense_id": "EX1", "vendor_id": "V1", "amount_usd": "200.00", "currency": "USD"},
        {"expense_id": "EX1", "vendor_id": "V1", "amount_usd": "200.00", "currency": "USD"},
        {"expense_id": "EX2", "vendor_id": "V1", "amount_usd": "200.00", "currency": "USD"},  # legitimate equal-value
    ]
    bc = evaluate_golden_and_corpus_lineage(c)["business_corpus"]
    assert bc["categories"]["credits_adjustments_usd"] == "200.00"
    assert bc["categories"]["excluded_duplicate_credits_usd"] == "100.00"
    assert bc["categories"]["cash_expenditures_usd"] == "400.00"
    assert bc["categories"]["excluded_duplicate_expenses_usd"] == "200.00"
    assert len(bc["validation_issues"]["duplicate_credits"]) == 1
    assert len(bc["validation_issues"]["duplicate_expenses"]) == 1


def test_a1_conflicting_credits_and_expenses_quarantined() -> None:
    c = _base_corpus()
    c["credits"] = [
        {"credit_id": "CR-C", "invoice_id": "I1", "amount_usd": "100.00", "currency": "USD"},
        {"credit_id": "CR-C", "invoice_id": "I1", "amount_usd": "250.00", "currency": "USD"},
    ]
    c["expenses"] = [
        {"expense_id": "EX-C", "vendor_id": "V1", "amount_usd": "300.00", "currency": "USD"},
        {"expense_id": "EX-C", "vendor_id": "V1", "amount_usd": "450.00", "currency": "USD"},
    ]
    bc = evaluate_golden_and_corpus_lineage(c)["business_corpus"]
    assert bc["categories"]["credits_adjustments_usd"] == "0.00"
    assert bc["categories"]["cash_expenditures_usd"] == "0.00"
    assert len(bc["validation_issues"]["conflicting_duplicate_credits"]) == 2
    assert len(bc["validation_issues"]["conflicting_duplicate_expenses"]) == 2


def test_a1_cross_job_customer_unknown_vendor_invalid_ticket_downstream() -> None:
    # Invoice attached to different customer's job than its ticket
    c1 = _base_corpus()
    c1["invoices"] = [
        {"invoice_id": "I1", "ticket_id": "T1", "job_id": "J2", "customer_id": "C2", "amount_usd": "1000.00", "currency": "USD", "duplicate_of": "", "status": "ISSUED"}
    ]
    bc1 = evaluate_golden_and_corpus_lineage(c1)["business_corpus"]
    assert bc1["categories"]["invoiced_revenue_usd"] == "0.00"
    assert len(bc1["validation_issues"]["customer_mismatches"]) >= 1

    # Unknown vendor MUST NOT contribute qualified billable value
    c2 = _base_corpus()
    c2["field_tickets"][0]["vendor_id"] = "V-UNKNOWN"
    c2["invoices"] = []
    bc2 = evaluate_golden_and_corpus_lineage(c2)["business_corpus"]
    assert bc2["categories"]["verified_billable_services_usd"] == "0.00"
    assert len(bc2["validation_issues"]["vendor_ref_errors"]) == 1

    # Invalid ticket relationship blocks downstream invoice and payment qualification
    c3 = _base_corpus()
    c3["field_tickets"][0]["job_id"] = "J-INVALID"
    c3["payments"] = [{"payment_id": "P1", "invoice_id": "I1", "amount_usd": "500.00", "currency": "USD", "kind": "PAYMENT", "duplicate_of": ""}]
    bc3 = evaluate_golden_and_corpus_lineage(c3)["business_corpus"]
    assert bc3["categories"]["verified_billable_services_usd"] == "0.00"
    assert bc3["categories"]["invoiced_revenue_usd"] == "0.00"
    assert bc3["categories"]["cash_receipts_usd"] == "0.00"
    assert bc3["categories"]["unapplied_receipts_usd"] == "500.00"


def test_a1_conflicting_ticket_rev_eur_currency_unapplied_and_dup_master() -> None:
    # Conflicting records sharing ticket revision
    c1 = _base_corpus()
    c1["field_tickets"].append(
        {"ticket_id": "T1", "revision": 1, "is_active": True, "job_id": "J1", "equipment_id": "E1", "vendor_id": "V1", "amount_usd": "1500.00", "currency": "USD", "status": "VERIFIED"}
    )
    bc1 = evaluate_golden_and_corpus_lineage(c1)["business_corpus"]
    assert bc1["categories"]["verified_billable_services_usd"] == "0.00"
    assert bc1["categories"]["invoiced_revenue_usd"] == "0.00"
    assert len(bc1["validation_issues"]["conflicting_ticket_revisions"]) == 2

    # EUR invoice MUST NOT be counted as USD
    c2 = _base_corpus()
    c2["invoices"][0]["currency"] = "EUR"
    bc2 = evaluate_golden_and_corpus_lineage(c2)["business_corpus"]
    assert bc2["categories"]["invoiced_revenue_usd"] == "0.00"
    assert len(bc2["validation_issues"]["currency_mismatches"]) == 1

    # UNAPPLIED payment MUST NOT be treated as applied
    c3 = _base_corpus()
    c3["payments"] = [
        {"payment_id": "P1", "invoice_id": "I1", "amount_usd": "400.00", "currency": "USD", "kind": "UNAPPLIED", "duplicate_of": ""}
    ]
    bc3 = evaluate_golden_and_corpus_lineage(c3)["business_corpus"]
    assert bc3["categories"]["cash_receipts_usd"] == "0.00"
    assert bc3["categories"]["unapplied_receipts_usd"] == "400.00"
    assert bc3["categories"]["accounts_receivable_usd"] == "1000.00"
    assert len(bc3["validation_issues"]["unapplied_payments"]) == 1

    # Duplicate master records MUST NOT be silently overwritten
    c4 = _base_corpus()
    c4["customers"].append({"customer_id": "C1", "name": "Other Corp", "terms": "NET90"})
    bc4 = evaluate_golden_and_corpus_lineage(c4)["business_corpus"]
    assert len(bc4["validation_issues"]["conflicting_master_records"]) == 2
    assert bc4["categories"]["invoiced_revenue_usd"] == "0.00"


# -------------------- A2: XAELI CLAIM-BOUND FINANCIAL EXPLANATIONS --------------------

def test_a2_xaeli_rejects_all_v16_bypasses_and_promotion_attempts() -> None:
    claims = [
        {
            "operation_id": "op-a2",
            "diagnostic_ref": "diag-a2",
            "entity_id": "C1",
            "transaction_id": "INV-01",
            "financial_category": "accounts_receivable",
            "currency": "USD",
            "signed_amount": "100.00",
            "signed_amount_usd": "100.00",
            "evidence_id": "ev1",
            "evidence_digest": "a" * 64,
            "source_revision": "r1",
            "qualification_state": "QUALIFIED",
            "identity_qualification_state": "QUALIFIED_IDENTITY",
        },
        {
            "operation_id": "op-a2",
            "diagnostic_ref": "diag-a2",
            "entity_id": "C2",
            "transaction_id": "INV-02",
            "financial_category": "accounts_receivable",
            "currency": "USD",
            "signed_amount": "200.00",
            "signed_amount_usd": "200.00",
            "evidence_id": "ev2",
            "evidence_digest": "b" * 64,
            "source_revision": "r1",
            "qualification_state": "QUALIFIED",
            "identity_qualification_state": "QUALIFIED_IDENTITY",
        },
        {
            "operation_id": "op-a2",
            "diagnostic_ref": "diag-a2",
            "entity_id": "C3",
            "transaction_id": "INV-03",
            "financial_category": "accounts_receivable",
            "currency": "USD",
            "signed_amount": "300.00",
            "signed_amount_usd": "300.00",
            "evidence_id": "ev3",
            "evidence_digest": "c" * 64,
            "source_revision": "r1",
            "qualification_state": "OBSERVED",
            "identity_qualification_state": "QUALIFIED_PENDING_IDENTITY_RESOLUTION",
        },
    ]

    for bad in (
        "INV-01 owes $200 and INV-02 owes $100.",
        "INV-01 owes $0.",
        "INV-01 owes 200.",
        "INV-01 has paid $100 and owes $100.",
    ):
        res = validate_xaeli_monetary_grounding(bad, ["100.00", "200.00"], qualified_claims=claims, operation_id="op-a2")
        assert res["grounded"] is False, f"Bypass not rejected: {bad} -> {res}"

    # Reject promoting UNKNOWN_HOLD, NOT_RUN, DISPUTED, OBSERVED, or unresolved identity into QUALIFIED
    for bad_state in ("UNKNOWN_HOLD", "NOT_RUN", "DISPUTED", "OBSERVED"):
        ok, _ = validate_structured_financial_claim(
            {**claims[2], "qualification_state": "QUALIFIED"},
            qualified_claims=[{**claims[2], "qualification_state": bad_state}],
            expected_operation_id="op-a2",
            expected_diagnostic_ref="diag-a2",
        )
        assert ok is False, f"Promotion from {bad_state} to QUALIFIED must fail"

    ok_id, _ = validate_structured_financial_claim(
        {**claims[2], "qualification_state": "QUALIFIED", "identity_qualification_state": "QUALIFIED_IDENTITY"},
        qualified_claims=[{**claims[2], "qualification_state": "QUALIFIED", "identity_qualification_state": "QUALIFIED_PENDING_IDENTITY_RESOLUTION"}],
        expected_operation_id="op-a2",
        expected_diagnostic_ref="diag-a2",
    )
    assert ok_id is False

    # Deterministic template renders authoritative figure directly from structured claim
    rendered = render_structured_financial_claim(claims[0])
    assert "INV-01" in rendered and "$100.00" in rendered and "USD" in rendered


# -------------------- A3: SINGLE CANONICAL OPERATION CONSISTENCY --------------------

def test_a3_canonical_consistency_blocks_mismatched_zip(tmp_path: Path) -> None:
    ev = tmp_path / "ev"
    ev.mkdir()
    mmd_text = "flowchart TD\n  a[\"ok\"]\n"
    mmd_sha = hashlib.sha256(mmd_text.encode("utf-8")).hexdigest()
    (ev / "PONYTAIL_FOCUS_MAP.mmd").write_text(mmd_text, encoding="utf-8")
    (ev / "PHASE_RECEIPT.json").write_text(json.dumps({
        "canonical_operation_id": "op-1",
        "canonical_diagnostic_ref": "diag-1",
        "admitted_archive_sha256": "a" * 64,
        "admitted_records_sha256": "b" * 64,
        "canonical_projection_sha256": "c" * 64,
        "source_snapshot_digest": "d" * 64,
    }), encoding="utf-8")
    (ev / "UNIFIED_OPERATION_TRACE.json").write_text(json.dumps({
        "operation_id": "op-WRONG",
        "diagnostic_ref": "diag-1",
        "canonical_data_lineage": {
            "admitted_archive_sha256": "a" * 64,
            "admitted_records_sha256": "b" * 64,
        },
    }), encoding="utf-8")
    (ev / "VISUAL_IDENTITY_PARITY.json").write_text(json.dumps({
        "operation_id": "op-1",
        "diagnostic_ref": "diag-1",
        "focus_map_sha256": mmd_sha,
    }), encoding="utf-8")

    check = verify_canonical_operation_consistency(ev)
    assert check["consistent"] is False
    with pytest.raises(RuntimeError, match="CANONICAL_CONSISTENCY_FAILED"):
        export_review_zip(ev, tmp_path / "out.zip", enforce_consistency=True)


# -------------------- A4-A8: PROVIDENCE INTELLIGENCE --------------------

def test_a4_historical_business_reconstruction_and_as_of_query() -> None:
    corpus = build_synthetic_business_corpus(include_ops_events=True)
    tl = build_historical_business_timeline(corpus, operation_id="op-h", diagnostic_ref="diag-h")
    assert len(tl["event_types_covered"]) >= 14
    as_of_early = reconstruct_business_as_of(tl["events"], "2026-10-05")
    as_of_late = reconstruct_business_as_of(tl["events"], "2026-12-31")
    assert as_of_early["visible_event_count"] < as_of_late["visible_event_count"]
    # Revision history preserved (FT-103 r1 AND r2 present)
    ft103_revs = [e for e in tl["events"] if e.get("entity_id") == "FT-103"]
    assert len(ft103_revs) >= 2
    assert any(e.get("event_state") == "SCHEDULED_EVENT" and "PEC" in e.get("summary", "") for e in tl["events"])
    assert any(e.get("event_state") == "SCHEDULED_EVENT" and "H2S" in e.get("summary", "") for e in tl["events"])


def test_a5_process_intelligence_local_honesty_and_candidates() -> None:
    corpus = build_synthetic_business_corpus(include_ops_events=True)
    lin = evaluate_golden_and_corpus_lineage(corpus)
    tl = build_historical_business_timeline(corpus, operation_id="op-p", diagnostic_ref="diag-p")
    proc = build_process_intelligence_report(corpus, lin, tl, operation_id="op-p", diagnostic_ref="diag-p")
    assert proc["engine_label"] == "LOCAL_NETWORKX_PROCESS_INTELLIGENCE"
    assert proc["attributed_to_pm4py"] is False
    assert {c["package"] for c in proc["upstream_candidate_evaluation"]} == {"pm4py", "pgmpy", "simpy"}
    assert proc["findings"]


def test_a6_bayesian_math_ground_truth_and_abstention() -> None:
    # Closed-form Bayes check: P(H)=0.2, P(E|H)=0.8, P(E|~H)=0.1 => P(H|E)=0.16/(0.16+0.08)=2/3
    post = compute_bayes_posterior(Decimal("0.2"), Decimal("0.8"), Decimal("0.1"))
    assert abs(post - (Decimal("2") / Decimal("3"))) < Decimal("0.0001")

    corpus = build_synthetic_business_corpus(include_ops_events=True)
    lin = evaluate_golden_and_corpus_lineage(corpus)
    bay = build_bayesian_advisory_report(corpus, lin, operation_id="op-b", diagnostic_ref="diag-b")
    assert bay["engine_label"] == "LOCAL_TRANSPARENT_BAYESIAN_ADVISORY"
    assert bay["attributed_to_pgmpy"] is False
    assert len(bay["assessments"]) == 4
    assert bay["confirmed_recovery_usd"] == "0.00"
    assert any(a["abstained"] is True for a in bay["assessments"])

    ref = build_comparative_reference_contract()
    assert ref["customer_data_accessed"] is False
    assert ref["usb_corpus_accessed"] is False
    assert ref["west_texas_rates_fabricated"] is False


def test_a7_a8_predictive_amelioration_and_mnemosyne_learning() -> None:
    corpus = build_synthetic_business_corpus(include_ops_events=True)
    lin = evaluate_golden_and_corpus_lineage(corpus)
    tl = build_historical_business_timeline(corpus, operation_id="op-a7", diagnostic_ref="diag-a7")
    proc = build_process_intelligence_report(corpus, lin, tl, operation_id="op-a7", diagnostic_ref="diag-a7")
    bay = build_bayesian_advisory_report(corpus, lin, operation_id="op-a7", diagnostic_ref="diag-a7")
    aml = build_predictive_amelioration_register(proc, bay, operation_id="op-a7", diagnostic_ref="diag-a7")
    assert aml["ghost_financial_delta_usd"] == "0.00"
    assert aml["no_invented_roi"] is True
    assert all(p["outcome_status"] == "OUTCOME_NOT_OBSERVED" for p in aml["proposals"])

    lr = build_mnemosyne_learning_report(operation_id="op-a7", diagnostic_ref="diag-a7")
    assert lr["tier2_memory_status"] == "HOLD_UNAVAILABLE_CONTRACT"
    assert lr["fine_tuning_claimed"] is False
    assert lr["auto_execute_model_edits"] is False


# -------------------- A9: BOUNDED MODEL BRIDGE EXECUTION --------------------

def test_a9_bounded_inference_bridge_test_double_never_genuine(tmp_path: Path) -> None:
    # Create dummy executable/model/adapter placeholders for contract test only
    cli = tmp_path / "llama-cli"
    cli.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    m1 = tmp_path / "m1.gguf"
    m1.write_bytes(b"GGUF" + b"\x00" * 16)

    def _fake_runner(cmd: list[str], *, timeout_s: int, env: dict[str, str]) -> dict[str, object]:
        if "--help" in cmd:
            return {"returncode": 0, "stdout": "--single-turn --lora --no-display-prompt --temp", "stderr": "", "elapsed_s": 0.01, "peak_ram_mib": 10.0}
        return {"returncode": 0, "stdout": '{"tool_id":"get_handoff_receipt","arguments":{},"rationale":"ok"}', "stderr": "", "elapsed_s": 0.05, "peak_ram_mib": 50.0}

    caps = inspect_runtime_capabilities(cli, runner=_fake_runner)
    assert caps["supports_single_turn"] is True and caps["supports_lora"] is True

    secret = secrets.token_bytes(32)
    signer = lambda d: hmac.new(secret, d.encode("utf-8"), hashlib.sha256).hexdigest()

    res = execute_bounded_llama_inference(
        cli_path=cli,
        model_path=m1,
        model_artifact_id="model_1_qwen3_06b_q8_0",
        model_sha256="9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031",
        prompt="Select approved tool. Return JSON.",
        capability_profile="tool_routing",
        profile_id="shared_base",
        operation_id="op-bridge",
        required_json_keys=("tool_id",),
        runner=_fake_runner,
        signer=signer,
        is_test_double=True,
        allow_override_ram_for_test=True,
    )
    assert res["ok"] is True
    assert res["genuine_inference"] is False  # Test double MUST NOT count as genuine inference!
    assert res["receipt"]["receipt_provenance"] == "TEST_DOUBLE_NON_INFERENCE"
    assert res["receipt"]["inference_observed"] is False


# -------------------- TRACK B: VISUAL PROJECTIONS --------------------

def test_track_b_mind_map_replay_ghost_and_model_states(tmp_path: Path) -> None:
    corpus = build_synthetic_business_corpus(include_ops_events=True)
    lin = evaluate_golden_and_corpus_lineage(corpus)
    tl = build_historical_business_timeline(corpus, operation_id="op-b1", diagnostic_ref="diag-b1")
    proc = build_process_intelligence_report(corpus, lin, tl, operation_id="op-b1", diagnostic_ref="diag-b1")
    bay = build_bayesian_advisory_report(corpus, lin, operation_id="op-b1", diagnostic_ref="diag-b1")
    aml = build_predictive_amelioration_register(proc, bay, operation_id="op-b1", diagnostic_ref="diag-b1")

    mm = build_owner_mind_map_projection(corpus, lin, aml, operation_id="op-b1", diagnostic_ref="diag-b1")
    assert len(mm["branches"]) == 9
    assert {b["branch"] for b in mm["branches"]} == {
        "FINANCES", "OPERATIONS", "EQUIPMENT", "EMPLOYEES", "CUSTOMERS",
        "VENDORS", "RECORDS", "AUDIT PREPAREDNESS", "AMELIORATION",
    }
    for k in ("now", "changed", "next", "why", "proof"):
        assert k in mm["owner_hierarchy"]

    rep = build_historical_replay_projection(tl, as_of_date="2026-10-15")
    assert rep["as_of_date"] == "2026-10-15"

    ghost_proj = build_predictive_ghost_projection(bay, aml)
    assert ghost_proj["ghost_financial_delta_usd"] == "0.00"

    mi = build_model_intelligence_projection(verify_hashes=False)
    assert len(MODEL_ACTIVITY_STATES) == 10
    assert set(mi["model_activity_states"]) == set(MODEL_ACTIVITY_STATES)
    assert len(mi["pathway_stages"]) == 8

    # FT-103 r2 active, r1 clearly superseded in Mermaid
    proj = build_imperium_graph_projection(
        Path(__file__).resolve().parents[1],
        operation_receipt={"operation_id": "op-b1", "diagnostic_ref": "diag-b1"},
        business_records=corpus,
        business_lineage=lin,
        mode="attention",
    )
    mmd = serialize_projection_to_mermaid(proj)["mermaid_text"]
    assert "FT-103 r2 ($2000.00)" in mmd
    assert "SUPERSEDED" in mmd or "FT-103 r1" not in mmd


def test_track_b_http_routes_and_html_refinements() -> None:
    import http.client
    import threading
    from aurex.surface_visual_server import create_visual_server

    html = (Path(__file__).resolve().parents[1] / "demo" / "dispater_surface_visual.html").read_text(encoding="utf-8")
    for hook in ("data-context=", "imp-context-sel", "imp-v17-mindmap-btn", "imp-v17-replay-btn", "imp-v17-ghosts-btn", "prefers-reduced-motion"):
        assert hook in html, f"Missing HTML refinement hook: {hook}"
    assert "innerHTML" not in html and "outerHTML" not in html and "document.write" not in html

    srv = create_visual_server(port=0)
    port = srv.server_port
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        for path in ("/api/imperium/mind-map", "/api/imperium/historical-replay?as_of=2026-10-20", "/api/imperium/predictive-amelioration"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            body = resp.read()
            assert resp.status == 200
            assert "default-src 'none'" in (resp.getheader("Content-Security-Policy") or "")
            data = json.loads(body.decode("utf-8"))
            assert isinstance(data, dict)
            conn.close()
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
