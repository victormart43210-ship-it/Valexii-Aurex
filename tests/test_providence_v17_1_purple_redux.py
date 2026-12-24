"""V17.1 Operation Providence — Purple Redux adversarial & visual regression suite.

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
    compute_financial_lineage_duckdb,
    evaluate_golden_and_corpus_lineage,
    load_business_corpus_from_admitted_archive,
)
from aurex.audit_model_registry import build_dell_qualification_script
from aurex.audit_providence_intelligence import (
    build_bayesian_advisory_report,
    build_historical_business_timeline,
    reconstruct_business_as_of,
)
from aurex.surface_visual_projection import (
    build_historical_replay_projection,
    build_model_intelligence_projection,
    render_structured_financial_claim,
    validate_structured_financial_claim,
)
from scripts.post_handoff_self_rea import (
    MANDATORY_V17_1_ARTIFACTS,
    export_review_zip,
)
from scripts.qualify_local_models import (
    _compute_runtime_library_sha256,
    _observe_adapter_activation,
    _parse_perf_token_counts,
    _validate_structured_output_strict,
    execute_bounded_llama_inference,
    verify_signed_model_receipt,
)


def _base_corpus() -> dict[str, object]:
    return {
        "company_name": "Purple Redux Test Co (SYNTHETIC_DEMO)",
        "customers": [
            {"customer_id": "C1", "name": "Cust 1", "terms": "NET30"},
            {"customer_id": "C2", "name": "Cust 2", "terms": "NET60"},
        ],
        "vendors": [{"vendor_id": "V1", "name": "Vendor 1", "canonical_hint": "V1"}],
        "equipment": [{"equipment_id": "E1", "label": "Pump 1", "owner_vendor_id": "V1"}],
        "rate_cards": [
            {"rate_card_id": "R1", "service_code": "S1", "daily_rate_usd": "1000.00", "effective_from": "2026-01-01"}
        ],
        "jobs": [
            {"job_id": "J1", "customer_id": "C1", "equipment_id": "E1", "service_code": "S1", "rate_card_id": "R1", "days": 1},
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


def _sample_verified_claim() -> dict[str, object]:
    return {
        "operation_id": "op-v171",
        "diagnostic_ref": "diag-v171",
        "entity_id": "C1",
        "transaction_id": "INV-101",
        "financial_category": "accounts_receivable",
        "currency": "USD",
        "signed_amount": "100.00",
        "signed_amount_usd": "100.00",
        "evidence_id": "ev-1",
        "evidence_digest": "a" * 64,
        "source_revision": "r1",
        "qualification_state": "QUALIFIED",
        "identity_qualification_state": "QUALIFIED_IDENTITY",
    }


# -------------------- FINDING 1: XAELI CANONICAL CLAIM SCHEMA --------------------

def test_v171_f1_rejects_contradictory_aliases_and_renders_only_verified() -> None:
    ref = _sample_verified_claim()
    bad_amt = {**ref, "signed_amount": "999999.00", "signed_amount_usd": "100.00"}
    ok, reason = validate_structured_financial_claim(
        bad_amt, qualified_claims=[ref], expected_operation_id="op-v171", expected_diagnostic_ref="diag-v171"
    )
    assert ok is False and "CONTRADICTORY_AMOUNT_ALIAS" in reason

    with pytest.raises(ValueError, match="CONTRADICTORY_AMOUNT_ALIAS"):
        render_structured_financial_claim(
            bad_amt, qualified_claims=[ref], expected_operation_id="op-v171", expected_diagnostic_ref="diag-v171"
        )

    bad_cat = {**ref, "financial_category": "cash_receipts", "category": "accounts_receivable"}
    ok_cat, reason_cat = validate_structured_financial_claim(
        bad_cat, qualified_claims=[ref], expected_operation_id="op-v171", expected_diagnostic_ref="diag-v171"
    )
    assert ok_cat is False and "CONTRADICTORY_CATEGORY_ALIAS" in reason_cat

    # Blank/missing identity state on ref MUST NOT promote into QUALIFIED_IDENTITY
    ref_blank_id = {**ref, "identity_qualification_state": ""}
    ok_id, _ = validate_structured_financial_claim(
        ref, qualified_claims=[ref_blank_id], expected_operation_id="op-v171", expected_diagnostic_ref="diag-v171"
    )
    assert ok_id is False

    # Wrong diagnostic_ref MUST fail even when expected_diagnostic_ref is omitted
    bad_diag = {**ref, "diagnostic_ref": "diag-WRONG"}
    ok_diag, _ = validate_structured_financial_claim(bad_diag, qualified_claims=[ref], expected_operation_id="op-v171")
    assert ok_diag is False

    # Positive control: renders verified canonical record directly
    rendered = render_structured_financial_claim(
        ref, qualified_claims=[ref], expected_operation_id="op-v171", expected_diagnostic_ref="diag-v171"
    )
    assert "INV-101" in rendered and "$100.00" in rendered and "USD" in rendered and "999999" not in rendered


# -------------------- FINDING 2: RELATIONSHIP & SCHEMA BOUNDARIES --------------------

def test_v171_f2_blocks_draft_disputed_blank_vendor_order_eur_and_dup_headers(tmp_path: Path) -> None:
    # Draft ticket cannot qualify downstream invoice
    c_draft = _base_corpus()
    c_draft["field_tickets"][0]["status"] = "DRAFT"
    bc_draft = evaluate_golden_and_corpus_lineage(c_draft)["business_corpus"]
    assert bc_draft["categories"]["invoiced_revenue_usd"] == "0.00"
    assert len(bc_draft["validation_issues"]["unsupported_status_tickets"]) == 1

    # Disputed ticket cannot qualify downstream invoice
    c_disp = _base_corpus()
    c_disp["field_tickets"][0]["status"] = "DISPUTED_RATE"
    bc_disp = evaluate_golden_and_corpus_lineage(c_disp)["business_corpus"]
    assert bc_disp["categories"]["invoiced_revenue_usd"] == "0.00"
    assert bc_disp["categories"]["disputed_amounts_usd"] == "1000.00"

    # Blank relationships rejected
    c_blank = _base_corpus()
    c_blank["field_tickets"][0]["job_id"] = ""
    c_blank["invoices"][0]["job_id"] = ""
    c_blank["invoices"][0]["customer_id"] = ""
    bc_blank = evaluate_golden_and_corpus_lineage(c_blank)["business_corpus"]
    assert bc_blank["categories"]["verified_billable_services_usd"] == "0.00"
    assert bc_blank["categories"]["invoiced_revenue_usd"] == "0.00"

    # Unknown expense vendor MUST NOT contribute cash_expenditures_usd
    c_exp = _base_corpus()
    c_exp["expenses"] = [{"expense_id": "EX1", "vendor_id": "V-UNKNOWN", "amount_usd": "250.00", "currency": "USD"}]
    bc_exp = evaluate_golden_and_corpus_lineage(c_exp)["business_corpus"]
    assert bc_exp["categories"]["cash_expenditures_usd"] == "0.00"
    assert any(e.get("expense_id") == "EX1" for e in bc_exp["validation_issues"]["vendor_ref_errors"])

    # Conflicting currency/status duplicate invoices are order-independent
    dup_rows = [
        {"invoice_id": "I1", "ticket_id": "T1", "job_id": "J1", "customer_id": "C1", "amount_usd": "1000.00", "currency": "USD", "duplicate_of": "", "status": "ISSUED"},
        {"invoice_id": "I1", "ticket_id": "T1", "job_id": "J1", "customer_id": "C1", "amount_usd": "1000.00", "currency": "EUR", "duplicate_of": "", "status": "DRAFT"},
    ]
    c_a = _base_corpus(); c_a["invoices"] = list(dup_rows)
    c_b = _base_corpus(); c_b["invoices"] = list(reversed(dup_rows))
    bc_a = evaluate_golden_and_corpus_lineage(c_a)["business_corpus"]
    bc_b = evaluate_golden_and_corpus_lineage(c_b)["business_corpus"]
    assert bc_a["categories"]["invoiced_revenue_usd"] == "0.00"
    assert bc_b["categories"]["invoiced_revenue_usd"] == "0.00"
    assert len(bc_a["validation_issues"]["conflicting_duplicate_invoices"]) == 2
    assert len(bc_b["validation_issues"]["conflicting_duplicate_invoices"]) == 2

    # EUR payment NEVER enters USD categories (isolated in non_usd_quarantined)
    c_eur = _base_corpus()
    c_eur["payments"] = [{"payment_id": "P-EUR", "invoice_id": "I1", "amount_usd": "500.00", "currency": "EUR", "kind": "PAYMENT", "duplicate_of": ""}]
    bc_eur = evaluate_golden_and_corpus_lineage(c_eur)["business_corpus"]
    assert bc_eur["categories"]["cash_receipts_usd"] == "0.00"
    assert bc_eur["categories"]["unapplied_receipts_usd"] == "0.00"
    assert bc_eur["non_usd_quarantined"] == {"EUR": "500.00"}

    # Duplicate CSV currency header rejected fail-closed
    zpath = tmp_path / "dup_hdr.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("invoices.csv", "invoice_id,ticket_id,job_id,customer_id,amount_usd,currency,currency,status\nI1,T1,J1,C1,100.00,EUR,USD,ISSUED\n")
    with pytest.raises(ValueError, match="DUPLICATE_CSV_HEADER"):
        load_business_corpus_from_admitted_archive(zpath, operation_id="op-hdr", diagnostic_ref="diag-hdr")

    # Genuine DuckDB primary authority verified
    lin = compute_financial_lineage_duckdb(
        expected_contractual_cents=100000,
        verified_billable_items=[{"id": "T1", "amount_usd": "1000.00"}],
        invoice_items=[{"id": "I1", "amount_usd": "1000.00"}],
        payment_items=[{"id": "P1", "amount_usd": "400.00"}],
        credit_items=[],
        expense_items=[],
        disputed_items=[],
    )
    assert lin["authority_engine"] == "DUCKDB_PRIMARY_WITH_DECIMAL_RECHECK"
    assert lin["categories"]["accounts_receivable_usd"] == "600.00"


# -------------------- FINDING 3: ARCHIVE COMPLETENESS --------------------

def test_v171_f3_mandatory_archive_completeness_and_sanitizer_block(tmp_path: Path) -> None:
    ev = tmp_path / "ev"
    ev.mkdir()
    # Missing mandatory artifacts MUST fail closed
    (ev / "PHASE_RECEIPT.json").write_text("{}\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="ARCHIVE_MISSING_MANDATORY_ARTIFACTS"):
        export_review_zip(ev, tmp_path / "miss.zip", enforce_completeness=True)

    # Mandatory artifact flagged by secret scanner MUST fail closed (never silently omitted!)
    for name in MANDATORY_V17_1_ARTIFACTS:
        (ev / name).write_text("clean content\n", encoding="utf-8")
    (ev / "CANDIDATE_DIFF.patch").write_text("-----BEGIN " + "RSA PRIVATE KEY-----\nfake\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="ARCHIVE_MANDATORY_ARTIFACT_SANITIZED_OUT"):
        export_review_zip(ev, tmp_path / "sanitized_out.zip", enforce_completeness=True)

    # Positive control: clean complete set passes and verifies actual ZIP member hashes
    (ev / "CANDIDATE_DIFF.patch").write_text("--- a/x\n+++ b/x\n", encoding="utf-8")
    res = export_review_zip(ev, tmp_path / "ok.zip", enforce_completeness=True)
    assert res["mandatory_all_present_and_verified"] is True
    assert res["mandatory_checked_count"] == len(MANDATORY_V17_1_ARTIFACTS)


# -------------------- FINDING 4: MODEL VERIFICATION & SUPERVISOR --------------------

def test_v171_f4_rejects_shell_script_non_model_and_verifies_real_lib_hash(tmp_path: Path) -> None:
    fake_cli = tmp_path / "llama-cli"
    fake_cli.write_text('#!/bin/sh\necho \'{"tool_id":"fake"}\'\n', encoding="utf-8")
    fake_cli.chmod(0o755)
    fake_m = tmp_path / "m.gguf"
    fake_m.write_bytes(b"NOT_GGUF_DATA")
    res = execute_bounded_llama_inference(
        cli_path=fake_cli,
        model_path=fake_m,
        model_artifact_id="m",
        model_sha256="0" * 64,
        prompt="p",
        capability_profile="tool_routing",
        profile_id="shared_base",
        operation_id="op-f4",
        required_json_keys=("tool_id",),
        allow_override_ram_for_test=True,
    )
    assert res["ok"] is False
    assert res["genuine_inference"] is False
    assert res["status"] == "RUNTIME_BINARY_NOT_ELF"

    # Real library hash differs from path string hash
    lib_dir = tmp_path / "libs"
    lib_dir.mkdir()
    (lib_dir / "libggml.so").write_bytes(b"\x7fELFfake_lib_bytes")
    assert _compute_runtime_library_sha256(lib_dir) != hashlib.sha256(str(lib_dir).encode()).hexdigest()

    # Perf tokens & LoRA observation helpers parse accurately
    ctx, gen = _parse_perf_token_counts("prompt eval time = 12.3 ms / 42 tokens\neval time = 55.1 ms / 7 runs")
    assert ctx == 42 and gen == 7
    assert _observe_adapter_activation("loaded lora router-lora-f16.gguf", Path("/x/router-lora-f16.gguf")) is True
    assert _observe_adapter_activation("no adapter info", Path("/x/router-lora-f16.gguf")) is False

    # Strict output validation rejects prompt echo and disallowed tool_id
    ok_echo, _ = _validate_structured_output_strict({"tool_id": "x"}, prompt='{"tool_id":"x"}', raw_stdout='{"tool_id":"x"}', required_keys=("tool_id",))
    assert ok_echo is False
    ok_enum, _ = _validate_structured_output_strict({"tool_id": "approve_payment"}, prompt="p", raw_stdout='{"tool_id":"approve_payment"}', required_keys=("tool_id",), allowed_values={"tool_id": ("get_handoff_receipt",)})
    assert ok_enum is False

    # Dell qualification script connects to actual supervisor
    dell = build_dell_qualification_script()
    assert "scripts/qualify_local_models.py" in dell
    assert "--execute-live" in dell

    # Receipt verifier rejects test doubles and unsigned receipts
    ok_td, _ = verify_signed_model_receipt({"receipt_provenance": "TEST_DOUBLE_NON_INFERENCE", "inference_observed": True})
    assert ok_td is False


# -------------------- FINDING 5: BITEMPORAL HISTORICAL RECONSTRUCTION --------------------

def test_v171_f5_no_invented_events_and_bitemporal_knowledge_time() -> None:
    bare = _base_corpus()
    tl_bare = build_historical_business_timeline(bare, operation_id="op-h1", diagnostic_ref="diag-h1")
    assert sum(1 for e in tl_bare["events"] if e["event_type"] == "employee_assignment") == 0
    assert sum(1 for e in tl_bare["events"] if e["event_type"] == "field_ticket_signature") == 0
    assert sum(1 for e in tl_bare["events"] if "PEC" in e.get("event_id", "")) == 0
    assert all(e["event_date"] is None and e["date_resolution_status"] == "UNRESOLVED" for e in tl_bare["events"])

    # Late-ingested event (occurred 2026-10-05, ingested 2026-10-29) MUST NOT leak into as_of 2026-10-15
    events = [
        {"event_id": "EV-KNOWN", "event_date": "2026-10-05", "ingested_date": "2026-10-10", "event_state": "OBSERVED_EVENT"},
        {"event_id": "EV-LATE", "event_date": "2026-10-05", "ingested_date": "2026-10-29", "event_state": "OBSERVED_EVENT"},
    ]
    snap_early = reconstruct_business_as_of(events, "2026-10-15")
    assert snap_early["visible_event_count"] == 1
    assert snap_early["late_ingested_not_yet_known_count"] == 1
    assert snap_early["visible_events"][0]["event_id"] == "EV-KNOWN"

    snap_late = reconstruct_business_as_of(events, "2026-10-30")
    assert snap_late["visible_event_count"] == 2
    assert snap_late["late_ingested_not_yet_known_count"] == 0

    # Canonical corpus with include_ops_events=True supplies genuine dated synthetic lifecycle events
    synth = build_synthetic_business_corpus(include_ops_events=True)
    assert len(synth["lifecycle_events"]) >= 20
    tl_synth = build_historical_business_timeline(synth, operation_id="op-h2", diagnostic_ref="diag-h2")
    assert tl_synth["all_14_event_types_present"] is True
    rep = build_historical_replay_projection(tl_synth, as_of_date="2026-10-20")
    assert rep["bitemporal_enforced"] is True
    assert rep["late_ingested_not_yet_known_count"] >= 1


# -------------------- FINDING 6: BAYESIAN PREDICATES --------------------

def test_v171_f6_bayesian_abstains_on_zero_ar_and_completed_maintenance() -> None:
    c = _base_corpus()
    c["payments"] = [{"payment_id": "P1", "invoice_id": "I1", "amount_usd": "1000.00", "currency": "USD", "kind": "PAYMENT", "duplicate_of": ""}]
    c["maintenance_records"] = [{"record_id": "M1", "equipment_id": "E1", "status": "COMPLETED", "due_date": "2026-09-01"}]
    lin = evaluate_golden_and_corpus_lineage(c)
    assert lin["business_corpus"]["categories"]["accounts_receivable_usd"] == "0.00"
    bay = build_bayesian_advisory_report(c, lin, operation_id="op-b", diagnostic_ref="diag-b")
    by_id = {a["assessment_id"]: a for a in bay["assessments"]}
    assert by_id["BAY-01"]["abstained"] is True and by_id["BAY-01"]["posterior_probability"] is None
    assert by_id["BAY-03"]["abstained"] is True and by_id["BAY-03"]["posterior_probability"] is None
    assert by_id["BAY-01"]["observed_evidence"] == []
    assert by_id["BAY-03"]["observed_evidence"] == []

    # Positive control: partial payment on NET60 + OVERDUE maintenance produce accurate grounded evidence
    c_pos = _base_corpus()
    c_pos["customers"][0]["terms"] = "NET60"
    c_pos["payments"] = [{"payment_id": "P1", "invoice_id": "I1", "amount_usd": "400.00", "currency": "USD", "kind": "PARTIAL_PAYMENT", "duplicate_of": ""}]
    c_pos["maintenance_records"] = [{"record_id": "M-OD", "equipment_id": "E1", "status": "OVERDUE", "due_date": "2026-09-01"}]
    lin_pos = evaluate_golden_and_corpus_lineage(c_pos)
    bay_pos = build_bayesian_advisory_report(c_pos, lin_pos, operation_id="op-bp", diagnostic_ref="diag-bp")
    by_pos = {a["assessment_id"]: a for a in bay_pos["assessments"]}
    assert by_pos["BAY-01"]["abstained"] is False
    assert any("NET60" in e for e in by_pos["BAY-01"]["observed_evidence"])
    assert not any("NET45" in e for e in by_pos["BAY-01"]["observed_evidence"])
    assert by_pos["BAY-03"]["abstained"] is False
    assert any("M-OD" in e for e in by_pos["BAY-03"]["observed_evidence"])


# -------------------- TRACK B: VISUAL INTELLIGENCE & MODEL PATHWAY --------------------

def test_v171_track_b_pathway_bounds_animation_and_html_safety() -> None:
    mi = build_model_intelligence_projection(verify_hashes=False)
    labels = [s["label"] for s in mi["pathway_stages"]]
    assert labels == [
        "Owner question",
        "AUESKLIS",
        "Governed retrieval",
        "Verified model and adapter",
        "Output validation",
        "EMET",
        "XAELI",
        "Supporting evidence",
    ]
    assert mi["idle_animation"] is False
    assert mi["max_visible_nodes"] == 500
    assert mi["max_visible_edges"] == 1500
    assert len(mi["nodes"]) <= 500 and len(mi["edges"]) <= 1500

    html = (Path(__file__).resolve().parents[1] / "demo" / "dispater_surface_visual.html").read_text(encoding="utf-8")
    for hook in ("imp-pathway-row", "imp-compare-grid", "imp-radial-grid", "imp-replay-bar", "LATE_INGESTED_HELD"):
        assert hook in html, f"Missing Track B V17.1 hook: {hook}"
    assert "innerHTML" not in html and "outerHTML" not in html and "document.write" not in html
