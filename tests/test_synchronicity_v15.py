"""V15 Operation Synchronicity regression tests for mandatory defects F1-F5 and Track A/B invariants.

Written BEFORE fixes (test-before-fix discipline). Preserves:
- PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | INDEPENDENT_ACCEPTANCE=HOLD
- Decimal integer-cents accounting and confirmed_recovery_usd == "0.00"
"""

from __future__ import annotations

import hashlib
import struct
import zipfile
from pathlib import Path

import pytest

from aurex.audit_business_reconstruction import (
    answer_business_xaeli_question,
    build_amelioration_register,
    build_audit_readiness_findings,
    build_synthetic_business_corpus,
    evaluate_golden_and_corpus_lineage,
    execute_business_reconstruction_end_to_end,
)
from aurex.audit_model_registry import (
    PINNED_MODEL_CATALOG,
    build_dell_qualification_script,
    inspect_gguf_deep,
    partition_inference_cache_key,
    route_auesklis_capability,
    verify_lora_compatibility,
    verify_manifest_integrity,
)
from aurex.surface_visual_projection import (
    validate_structured_financial_claim,
    validate_xaeli_monetary_grounding,
)


def _empty_corpus() -> dict[str, object]:
    return {
        "company_name": "Empty Synthetic Corp (SYNTHETIC_DEMO)",
        "customers": [],
        "vendors": [],
        "equipment": [],
        "rate_cards": [],
        "jobs": [],
        "field_tickets": [],
        "invoices": [],
        "payments": [],
        "credits": [],
        "expenses": [],
        "maintenance_records": [],
        "certification_events": [],
        "ground_truth_manifest": {},
    }


def _second_company_corpus() -> dict[str, object]:
    return {
        "company_name": "Red River Industrial Co. (SYNTHETIC_DEMO)",
        "customers": [{"customer_id": "RR-C01", "name": "Brazos Operating (SYNTH)", "terms": "NET30"}],
        "vendors": [{"vendor_id": "RR-V01", "name": "Red River Services LLC", "canonical_hint": "RR-V01"}],
        "equipment": [{"equipment_id": "RR-EQ-01", "label": "Hot Oil Unit 100", "owner_vendor_id": "RR-V01"}],
        "rate_cards": [{"rate_card_id": "RR-RC-01", "service_code": "HOTOIL", "daily_rate_usd": "800.00", "effective_from": "2026-01-01"}],
        "jobs": [
            {"job_id": "RR-JOB-01", "customer_id": "RR-C01", "equipment_id": "RR-EQ-01", "service_code": "HOTOIL", "rate_card_id": "RR-RC-01", "days": 2},
        ],
        "field_tickets": [
            {"ticket_id": "RR-FT-01", "revision": 1, "supersedes": "", "is_active": True, "job_id": "RR-JOB-01", "equipment_id": "RR-EQ-01", "vendor_id": "RR-V01", "amount_usd": "1600.00", "status": "VERIFIED"},
        ],
        "invoices": [
            {"invoice_id": "RR-INV-01", "ticket_id": "RR-FT-01", "job_id": "RR-JOB-01", "customer_id": "RR-C01", "amount_usd": "1600.00", "duplicate_of": "", "status": "ISSUED"},
        ],
        "payments": [
            {"payment_id": "RR-PAY-01", "invoice_id": "RR-INV-01", "amount_usd": "1000.00", "kind": "PARTIAL_PAYMENT"},
        ],
        "credits": [],
        "expenses": [
            {"expense_id": "RR-EXP-01", "vendor_id": "RR-V01", "category": "FUEL", "amount_usd": "120.00"},
        ],
        "maintenance_records": [
            {"record_id": "RR-MNT-01", "equipment_id": "RR-EQ-01", "status": "OVERDUE", "due_date": "2026-09-01", "summary": "Annual pressure test overdue"},
        ],
        "certification_events": [
            {"event_id": "RR-CERT-01", "employee_id": "RR-EMP-07", "certification": "H2S_SAFETY", "status": "EXPIRED", "expiry_date": "2026-08-15"},
        ],
        "ground_truth_manifest": {},
    }


def _make_pinned_manifest_entry(artifact_id: str) -> dict[str, object]:
    spec = next(a for a in PINNED_MODEL_CATALOG if a["artifact_id"] == artifact_id)
    return dict(spec)


# -------------------- F1: CANONICAL BUSINESS LINEAGE --------------------

def test_f1_single_admitted_archive_propagates_change_without_mesa(tmp_path: Path) -> None:
    base_corpus = build_synthetic_business_corpus()
    res_base = execute_business_reconstruction_end_to_end(
        work_dir=tmp_path / "base",
        corpus_override=base_corpus,
        task_id="v15-f1-base",
    )

    mod_corpus = build_synthetic_business_corpus()
    for ft in mod_corpus["field_tickets"]:
        if ft["ticket_id"] == "FT-102":
            ft["amount_usd"] = "950.00"  # +$350.00 unbilled ticket change
    res_mod = execute_business_reconstruction_end_to_end(
        work_dir=tmp_path / "mod",
        corpus_override=mod_corpus,
        task_id="v15-f1-mod",
    )

    assert res_base["identity_converged"] is True
    assert res_mod["identity_converged"] is True
    assert res_base["canonical_data_lineage"]["uses_legacy_mesa_fixture"] is False
    assert res_mod["canonical_data_lineage"]["uses_legacy_mesa_fixture"] is False

    base_unbilled = res_base["financial_lineage"]["business_corpus"]["categories"]["potential_unbilled_revenue_usd"]
    mod_unbilled = res_mod["financial_lineage"]["business_corpus"]["categories"]["potential_unbilled_revenue_usd"]
    assert base_unbilled == "600.00"
    assert mod_unbilled == "950.00"

    # Change must propagate through Morph-KGC digest, Focus map, and XAELI answers
    assert res_base["stages"]["morph_kgc_graph"]["canonical_nt_sha256"] != res_mod["stages"]["morph_kgc_graph"]["canonical_nt_sha256"]
    assert res_base["stages"]["imperium_two_mode"]["projection_sha256"] != res_mod["stages"]["imperium_two_mode"]["projection_sha256"]
    assert any("950.00" in ans["deterministic_facts"][0] for ans in res_mod["xaeli_answers"])


def test_f1_rejected_member_never_reaches_downstream(tmp_path: Path) -> None:
    bad_zip = tmp_path / "bad_member.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.csv", "ticket_id,amount_usd\nEVIL-1,9999.00\n")
        zf.writestr("customers.csv", "customer_id,name,terms\nC1,Ok,NET30\n")

    with pytest.raises(ValueError):
        execute_business_reconstruction_end_to_end(
            work_dir=tmp_path / "rej",
            archive_path_override=bad_zip,
            task_id="v15-f1-reject",
        )


def test_f1_two_distinct_companies_isolated(tmp_path: Path) -> None:
    r1 = execute_business_reconstruction_end_to_end(
        work_dir=tmp_path / "c1",
        corpus_override=build_synthetic_business_corpus(),
        task_id="v15-comp-1",
    )
    r2 = execute_business_reconstruction_end_to_end(
        work_dir=tmp_path / "c2",
        corpus_override=_second_company_corpus(),
        task_id="v15-comp-2",
    )
    assert r1["operation_id"] != r2["operation_id"]
    assert r1["diagnostic_ref"] != r2["diagnostic_ref"]
    r2_cats = r2["financial_lineage"]["business_corpus"]["categories"]
    assert r2_cats["verified_billable_services_usd"] == "1600.00"
    assert r2_cats["invoiced_revenue_usd"] == "1600.00"
    assert r2_cats["cash_receipts_usd"] == "1000.00"
    assert r2_cats["accounts_receivable_usd"] == "600.00"
    assert r2_cats["potential_unbilled_revenue_usd"] == "0.00"
    r2_blob = str(r2["audit_readiness"]) + str(r2["xaeli_answers"])
    assert "FT-102" not in r2_blob
    assert "Basin Ridge" not in r2_blob
    assert "RR-FT-01" in r2_blob or "RR-INV-01" in r2_blob


# -------------------- F2: FINANCIAL RELATIONSHIP VALIDATION --------------------

def test_f2_overbilling_never_offsets_unbilled_and_orphans_quarantined() -> None:
    corpus = {
        "company_name": "Relationship Test Co. (SYNTHETIC_DEMO)",
        "customers": [
            {"customer_id": "C1", "name": "Cust One", "terms": "NET30"},
            {"customer_id": "C2", "name": "Cust Two", "terms": "NET30"},
        ],
        "vendors": [{"vendor_id": "V1", "name": "Vendor One", "canonical_hint": "V1"}],
        "equipment": [{"equipment_id": "E1", "label": "Pump 1", "owner_vendor_id": "V1"}],
        "rate_cards": [{"rate_card_id": "RC1", "service_code": "S1", "daily_rate_usd": "200.00", "effective_from": "2026-01-01"}],
        "jobs": [
            {"job_id": "J1", "customer_id": "C1", "equipment_id": "E1", "service_code": "S1", "rate_card_id": "RC1", "days": 1},
            {"job_id": "J2", "customer_id": "C1", "equipment_id": "E1", "service_code": "S1", "rate_card_id": "RC1", "days": 1},
        ],
        "field_tickets": [
            {"ticket_id": "T1", "revision": 1, "supersedes": "", "is_active": True, "job_id": "J1", "equipment_id": "E1", "vendor_id": "V1", "amount_usd": "200.00", "status": "VERIFIED"},
            {"ticket_id": "T2", "revision": 1, "supersedes": "", "is_active": True, "job_id": "J2", "equipment_id": "E1", "vendor_id": "V1", "amount_usd": "200.00", "status": "VERIFIED"},
            {"ticket_id": "T3", "revision": 1, "supersedes": "", "is_active": False, "job_id": "J1", "equipment_id": "E1", "vendor_id": "V1", "amount_usd": "500.00", "status": "SUPERSEDED"},
            {"ticket_id": "T3", "revision": 2, "supersedes": "T3:r1", "is_active": False, "job_id": "J1", "equipment_id": "E1", "vendor_id": "V1", "amount_usd": "400.00", "status": "SUPERSEDED"},
        ],
        "invoices": [
            # Overbilled by $200 on T1 ($400 vs $200) — must NOT offset unbilled T2 ($200)!
            {"invoice_id": "I1", "ticket_id": "T1", "job_id": "J1", "customer_id": "C1", "amount_usd": "400.00", "duplicate_of": "", "status": "ISSUED"},
            # Customer mismatch (C2 instead of C1)
            {"invoice_id": "I-BAD-CUST", "ticket_id": "T1", "job_id": "J1", "customer_id": "C2", "amount_usd": "50.00", "duplicate_of": "", "status": "ISSUED"},
            # Orphan invoice (unknown ticket)
            {"invoice_id": "I-ORPH", "ticket_id": "T-NONE", "job_id": "J-NONE", "customer_id": "C1", "amount_usd": "75.00", "duplicate_of": "", "status": "ISSUED"},
        ],
        "payments": [
            {"payment_id": "P1", "invoice_id": "I1", "amount_usd": "100.00", "kind": "PARTIAL_PAYMENT"},
            {"payment_id": "P1-DUP", "invoice_id": "I1", "amount_usd": "100.00", "kind": "DUPLICATE_EXCLUDED", "duplicate_of": "P1"},
            {"payment_id": "P-UNAPP", "invoice_id": "INV-MISSING", "amount_usd": "300.00", "kind": "UNAPPLIED"},
        ],
        "credits": [
            {"credit_id": "CR1", "invoice_id": "I1", "amount_usd": "50.00", "reason": "Adjustment"},
        ],
        "expenses": [],
        "ground_truth_manifest": {},
    }
    res = evaluate_golden_and_corpus_lineage(corpus)
    bc = res["business_corpus"]
    cats = bc["categories"]
    assert bc["reconciliation_status"] == "RECONCILED_EXACT_CENTS"
    # T2 ($200) MUST still appear as potential unbilled even though I1 overbilled T1 by $200!
    assert cats["potential_unbilled_revenue_usd"] == "200.00"
    assert cats["unapplied_receipts_usd"] == "300.00"
    assert cats["excluded_duplicate_payments_usd"] == "100.00"
    assert cats["confirmed_recovery_usd"] == "0.00"
    assert bc["validation_issues"]["customer_mismatches"]
    assert bc["validation_issues"]["orphan_invoices"]
    assert bc["validation_issues"]["orphan_payments"]
    assert bc["per_invoice_balances"]["I1"] == "250.00"  # 400 - 100 - 50


# -------------------- F3: REMOVE HARDCODED BUSINESS INTELLIGENCE --------------------

def test_f3_empty_corpus_no_invented_findings_and_no_substring_ar() -> None:
    empty = _empty_corpus()
    lin = evaluate_golden_and_corpus_lineage(empty)
    audit = build_audit_readiness_findings(empty, lin)
    assert audit["findings"] == []

    aml = build_amelioration_register(audit=audit, lineage=lin)
    assert aml["proposals"] == []
    assert aml["ghost_financial_delta_usd"] == "0.00"

    qa_are = answer_business_xaeli_question("Are there any missing documents?", lin, audit)
    assert qa_are["intent"] != "accounts_receivable"
    assert "$700.00" not in str(qa_are)
    assert "FT-102" not in str(qa_are)

    qa_miss = answer_business_xaeli_question("Which records are missing?", lin, audit)
    assert "$700.00" not in str(qa_miss)
    assert "$600.00" not in str(qa_miss)
    assert "FT-102" not in str(qa_miss)

    qa_unknown = answer_business_xaeli_question("What is the weather on Mars tomorrow?", lin, audit)
    assert qa_unknown["qualification_status"] in ("UNKNOWN", "UNAVAILABLE")


# -------------------- F4: XAELI FINANCIAL GROUNDING --------------------

def test_f4_rejects_unformatted_signs_and_misattributed_claims() -> None:
    claims = [
        {
            "operation_id": "op-1234",
            "entity_id": "CUST-01",
            "transaction_id": "INV-101",
            "category": "invoiced_revenue",
            "currency": "USD",
            "signed_amount_usd": "1200.00",
            "evidence_id": "ev-inv-101",
            "source_revision": "r1",
            "qualification_state": "QUALIFIED",
        }
    ]
    for bad_text in (
        "Total is $999999",
        "Total is 999999 USD",
        "Amount owed is USD 999999",
        "Refund is -$1200.00",
        "INV-9999 owes $1200.00",
    ):
        res = validate_xaeli_monetary_grounding(
            bad_text,
            ["1200.00"],
            qualified_claims=claims,
            operation_id="op-1234",
        )
        assert res["grounded"] is False, f"Expected rejection for: {bad_text}"
        assert res["silently_corrected"] is False

    # Valid claim succeeds
    ok = validate_xaeli_monetary_grounding(
        "INV-101 invoiced revenue is $1,200.00 and confirmed recovery is $0.00.",
        ["1200.00"],
        qualified_claims=claims,
        operation_id="op-1234",
    )
    assert ok["grounded"] is True

    # Cross-operation claim rejected
    ok_c, err_c = validate_structured_financial_claim(
        {**claims[0], "operation_id": "op-OTHER"},
        qualified_claims=claims,
        expected_operation_id="op-1234",
    )
    assert ok_c is False and "OPERATION_ID_MISMATCH" in str(err_c)


# -------------------- F5: MODEL ARTIFACT & ROUTING TRUST --------------------

def test_f5_manifest_rejects_unknown_duplicate_and_parent_symlink(tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    f = real_dir / "evil.gguf"
    f.write_bytes(b"FAKE" * 5)
    sym_parent = tmp_path / "symdir"
    sym_parent.symlink_to(real_dir)
    sha = hashlib.sha256(f.read_bytes()).hexdigest()

    # Unknown artifact with caller-supplied digest & parent symlink
    res_unknown = verify_manifest_integrity(
        {
            "artifacts": [
                {
                    "artifact_id": "unknown_evil",
                    "immutable_url": "https://evil.example/evil.gguf",
                    "relative_path": "symdir/evil.gguf",
                    "expected_size_bytes": 20,
                    "published_sha256": sha,
                }
            ]
        },
        tmp_path,
    )
    assert res_unknown["ok"] is False
    assert any("UNKNOWN_ARTIFACT" in e or "SYMLINK" in e for e in res_unknown["errors"])

    # Duplicate artifact ID rejected
    e1 = _make_pinned_manifest_entry("model_1_qwen3_06b_q8_0")
    res_dup = verify_manifest_integrity({"artifacts": [e1, dict(e1)]}, tmp_path, compute_sha256=False)
    assert res_dup["ok"] is False
    assert any("DUPLICATE_ARTIFACT_ID" in e for e in res_dup["errors"])

    # Parent symlink on pinned relative path rejected
    spec = _make_pinned_manifest_entry("adapter_2_tldr_lora")
    trident = tmp_path / "TRIDENT_V14"
    trident.mkdir()
    real_ad = tmp_path / "real_adapters"
    real_ad.mkdir()
    (real_ad / "Qwen3-0.6B-tldr-lora-f16.gguf").write_bytes(b"GGUF" + b"\x00" * 100)
    (trident / "adapters").symlink_to(real_ad)
    res_sym_parent = verify_manifest_integrity({"artifacts": [spec]}, tmp_path, compute_sha256=False)
    assert res_sym_parent["ok"] is False
    assert any("SYMLINK" in e for e in res_sym_parent["errors"])


def test_f5_gguf_tensor_oob_and_base_model_mismatch(tmp_path: Path) -> None:
    # Build minimal synthetic GGUF with 1 tensor whose offset exceeds file size
    gguf = tmp_path / "oob.gguf"
    name = b"w0"
    data = bytearray()
    data += b"GGUF"
    data += struct.pack("<IQQ", 3, 1, 0)  # ver=3, n_tensors=1, n_kv=0
    data += struct.pack("<Q", len(name)) + name
    data += struct.pack("<I", 1) + struct.pack("<Q", 4)  # 1D, dim=4
    data += struct.pack("<I", 0) + struct.pack("<Q", 999999)  # F32, OOB offset
    gguf.write_bytes(bytes(data))
    info = inspect_gguf_deep(gguf)
    assert info["valid_gguf"] is False or bool(info.get("error"))

    # Base model metadata mismatch rejected
    base = {"valid_gguf": True, "architecture": "qwen3", "tensors": {"blk.0.attn_q.weight": {"dims": [1024, 1024]}}}
    adap = {
        "valid_gguf": True,
        "general_type": "adapter",
        "adapter_type": "lora",
        "architecture": "qwen3",
        "base_model_name": "WrongModel-7B",
        "base_model_repo_url": "https://huggingface.co/other/WrongModel-7B",
        "tensors": {
            "blk.0.attn_q.weight.lora_a": {"dims": [1024, 16]},
            "blk.0.attn_q.weight.lora_b": {"dims": [16, 1024]},
        },
    }
    res = verify_lora_compatibility(
        base,
        adap,
        base_artifact_id="model_1_qwen3_06b_q8_0",
        adapter_artifact_id="adapter_1_jarvis_router_lora",
        base_accepts_lora=True,
        runtime_lora_flag_supported=True,
    )
    assert res["status"] == "COMPATIBILITY_HOLD"
    assert any("BASE_MODEL_MISMATCH" in e for e in res["errors"])


def test_f5_routing_rejects_caller_boolean_and_accepts_verified_receipt() -> None:
    import hashlib
    import hmac
    import secrets
    from scripts.qualify_local_models import build_signed_test_receipt_for_pytest

    # Bare caller boolean MUST NOT activate model lane!
    d_spoof = route_auesklis_capability(
        task_kind="tool_routing",
        deterministic_sufficient=False,
        qualified_profiles={"router_lora": True},
    )
    assert d_spoof.lane == "DETERMINISTIC_ENGINE"
    assert d_spoof.selected_model_id is None

    # V16 D2 hardening: public-hash receipt WITHOUT supervisor trust verifier MUST fail closed!
    key = secrets.token_bytes(32)
    def _sign(digest: str) -> str:
        return hmac.new(key, digest.encode("utf-8"), hashlib.sha256).hexdigest()

    def _verify(receipt: dict[str, object], digest: str) -> bool:
        sig = str(receipt.get("supervisor_signature") or "")
        return hmac.compare_digest(sig, _sign(digest))

    valid_receipt = build_signed_test_receipt_for_pytest(
        profile_id="router_lora",
        model_artifact_id="model_1_qwen3_06b_q8_0",
        model_sha256="9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031",
        adapter_artifact_id="adapter_1_jarvis_router_lora",
        adapter_sha256="f20cf6a2499bddbe715281ef2b409e13621317fe257a020043d4a7612f485dcf",
        capability_profile="tool_routing",
        operation_id="op-test-v15-d2",
        signer=_sign,
    )
    # Without trust verifier -> MUST FAIL CLOSED
    d_notrust = route_auesklis_capability(
        task_kind="tool_routing",
        deterministic_sufficient=False,
        execution_receipts={"router_lora": valid_receipt},
        operation_id="op-test-v15-d2",
    )
    assert d_notrust.lane == "DETERMINISTIC_ENGINE"

    # With supervisor trust verifier strictly inside isolated pytest -> accepted
    d_ok = route_auesklis_capability(
        task_kind="tool_routing",
        deterministic_sufficient=False,
        execution_receipts={"router_lora": valid_receipt},
        receipt_trust_verifier=_verify,
        operation_id="op-test-v15-d2",
    )
    assert d_ok.lane == "ROUTER_LORA"
    assert d_ok.selected_model_id == "model_1_qwen3_06b_q8_0"

    # Tampered digest in receipt MUST fail closed!
    bad_receipt = {**valid_receipt, "adapter_sha256": "0" * 64}
    d_bad = route_auesklis_capability(
        task_kind="tool_routing",
        deterministic_sufficient=False,
        execution_receipts={"router_lora": bad_receipt},
        receipt_trust_verifier=_verify,
        operation_id="op-test-v15-d2",
    )
    assert d_bad.lane == "DETERMINISTIC_ENGINE"


# -------------------- TRACK B: CACHE PARTITION & DELL RUNNER --------------------

def test_b5_cache_partition_isolation() -> None:
    k1 = partition_inference_cache_key(
        model_id="m1",
        adapter_id="a1",
        operation_id="op-1",
        governance_header="PROD=HOLD|FIN=NONE",
        evidence_snapshot_sha256="a" * 64,
    )
    k2 = partition_inference_cache_key(
        model_id="m1",
        adapter_id="a1",
        operation_id="op-2",
        governance_header="PROD=HOLD|FIN=NONE",
        evidence_snapshot_sha256="a" * 64,
    )
    k3 = partition_inference_cache_key(
        model_id="m1",
        adapter_id="a2",
        operation_id="op-1",
        governance_header="PROD=HOLD|FIN=NONE",
        evidence_snapshot_sha256="a" * 64,
    )
    assert len({k1, k2, k3}) == 3


def test_b2_dell_qualification_script_contains_pinned_assets() -> None:
    script = build_dell_qualification_script()
    assert "Qwen3-0.6B-Q8_0.gguf" in script
    assert "qwen3-0.6b-multitask-Q4_K_M.gguf" in script
    assert "router-lora-f16.gguf" in script
    assert "Qwen3-0.6B-tldr-lora-f16.gguf" in script
    assert "b13665" in script
    assert "1280" in script
