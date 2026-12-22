from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aurex.api import app
from aurex.dispater_assessment import synthetic_industrial_customer_assessment
from aurex.dispater_intelligence import RevenueLeakageEngine


def test_synthetic_industrial_customer_assessment_exposes_citations_and_hashes() -> None:
    result = synthetic_industrial_customer_assessment()

    assert result["schema"] == "aurex.synthetic.industrial_customer_assessment.v1"
    assert result["status"] == "ADVISORY_ONLY"
    assert result["authority_state"] == "HOLD"
    assert result["financial_authority"] == "NONE"
    assert result["permitted_effect"] == "NONE"
    assert result["human_review_required"] is True
    assert result["dataset_type"] == "SYNTHETIC_ONLY"
    assert result["confirmed_recovery_usd"] == "0.00"

    summary = result["financial_summary"]
    assert summary["identified_exposure_usd"] == "10.00"
    # The signed delta is billed minus contracted, 90.00 - 100.00.
    assert summary["potential_underbilling_usd"] == "10.00"
    assert summary["potential_overbilling_usd"] == "0.00"
    assert summary["unverified_exposure_usd"] == "0.00"
    assert summary["withheld_unresolved_usd"] == "0.00"
    assert summary["confirmed_recovery_usd"] == "0.00"
    assert summary["human_confirmed_discrepancy_usd"] == "0.00"

    citations = result["workbook_citations"]
    assert citations
    by_field = {(c["table"], c["field"]): c for c in citations}
    assert by_field[("invoices", "amount")]["cell_ref"] == "invoices!C2"
    assert by_field[("invoices", "amount")]["formula_text"] == "=45+45"
    assert by_field[("invoices", "amount")]["verified_calculation"] == "90.00"
    assert by_field[("rates", "amount")]["cell_ref"] == "rates!F2"
    assert by_field[("rates", "amount")]["formula_text"] == "=50*2"
    assert by_field[("rates", "amount")]["verified_calculation"] == "100.00"
    assert by_field[("jobs", "job_id")]["cell_ref"] == "jobs!A2"

    for citation in citations:
        assert citation["source_sha256"] == result["source_sha256"]
        assert len(citation["source_sha256"]) == 64

    hashes = result["source_hashes"]
    assert hashes["workbook_sha256"] == result["source_sha256"]
    assert len(hashes["dataset_sha256"]) == 64
    assert len(hashes["receipt_sha256"]) == 64
    assert result["source_sha256_verified"] is True

    assert result["workbook_intelligence"]["external_links_present"] is False
    assert result["workbook_intelligence"]["broken_references"] == []
    assert result["findings"][0]["exposure_class"] == "POTENTIAL_UNDERBILLING"
    assert result["findings"][0]["exposure_usd"] == "10.00"


def test_synthetic_industrial_customer_assessment_rejects_tampered_source(monkeypatch: pytest.MonkeyPatch) -> None:
    from aurex import dispater_assessment as audit

    real = audit._read_xlsx_fixture

    def tampered() -> bytes:
        raw = bytearray(real())
        # flip a byte in payload area to break pinned hash/integrity
        raw[-20] ^= 0x01
        return bytes(raw)

    monkeypatch.setattr(audit, "_read_xlsx_fixture", tampered)
    with pytest.raises(ValueError, match="^SOURCE_INTEGRITY$"):
        synthetic_industrial_customer_assessment()


def test_golden_ledger_invariants_preserved() -> None:
    # Preserve existing Golden Ledger fixture semantics (independent of new assessment).
    dataset = {
        "tenant_id": "golden",
        "dataset_type": "SYNTHETIC_ONLY",
        "jobs": [
            {"job_id": "J1", "customer_id": "C1", "service_code": "S", "date": "2026-01-01"},
            {"job_id": "J2", "customer_id": "C1", "service_code": "S", "date": "2026-01-02"},
        ],
        "rates": [
            {
                "rate_id": "R1",
                "customer_id": "C1",
                "service_code": "S",
                "start": "2026-01-01",
                "end": "2026-12-31",
                "amount": "100.00",
            }
        ],
        "invoices": [
            {"invoice_id": "I1", "job_id": "J1", "amount": "110.00", "status": "open"},
            {"invoice_id": "I2A", "job_id": "J2", "amount": "80.00", "status": "open"},
            {"invoice_id": "I2B", "job_id": "J2", "amount": "70.00", "status": "open"},
        ],
        "payments": [],
    }
    report = RevenueLeakageEngine("golden").reconcile_records(dataset)
    summary = report["financial_summary"]
    assert summary["identified_exposure_usd"] == "10.00"
    assert summary["potential_overbilling_usd"] == "10.00"
    assert summary["withheld_unresolved_usd"] == "150.00"
    assert summary["confirmed_recovery_usd"] == "0.00"
    # Explicitly never equate exposure with recovery
    assert summary["confirmed_recovery_usd"] != summary["identified_exposure_usd"]


@pytest.fixture
def auth_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    import hashlib
    import json

    token = "12345678901234567890123456789012"
    grants = {hashlib.sha256(token.encode()).hexdigest(): ["synthetic-yard", "other"]}
    monkeypatch.setenv("AUREX_SERVICE_TOKEN", token)
    monkeypatch.setenv("AUREX_DISPATER_TENANT_GRANTS", json.dumps(grants))
    monkeypatch.setenv("AUREX_DISPATER_DB", str(tmp_path / "dispater.db"))
    return TestClient(app)


def test_industrial_assessment_api_route(auth_client: TestClient) -> None:
    headers = {"Authorization": "Bearer 12345678901234567890123456789012"}
    res = auth_client.get("/v1/dispater/industrial-assessment?tenant_id=synthetic-yard", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["financial_authority"] == "NONE"
    assert body["authority_state"] == "HOLD"
    assert body["source_hashes"]["workbook_sha256"]
    assert body["workbook_citations"][0]["cell_ref"].startswith("jobs!")
    assert body["financial_summary"]["confirmed_recovery_usd"] == "0.00"

    denied = auth_client.get("/v1/dispater/industrial-assessment?tenant_id=other", headers=headers)
    assert denied.status_code == 403


def test_wrong_direction_prevents_governed_qualification(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from test_ascension_vii_convergence import _grant

    from aurex import dispater_assessment as audit
    from aurex.database import list_evidence
    from aurex.emet import VerifierRegistration, VerifierRegistry

    reconcile = RevenueLeakageEngine.reconcile_records

    def misclassified(engine: RevenueLeakageEngine, dataset: dict[str, Any]) -> dict[str, Any]:
        report = reconcile(engine, dataset)
        summary = report["financial_summary"]
        summary["potential_overbilling_usd"] = summary["potential_underbilling_usd"]
        summary["potential_underbilling_usd"] = "0.00"
        return report

    monkeypatch.setattr(RevenueLeakageEngine, "reconcile_records", misclassified)
    db = str(tmp_path / "wrong-direction.db")
    registry = VerifierRegistry((VerifierRegistration("review-desk", audit.TENANT),))
    with pytest.raises(ValueError, match="^DISPUTED_REPORT$"):
        audit.assess_synthetic_xlsx(db, _grant(), registry)
    assert not list_evidence(db)
