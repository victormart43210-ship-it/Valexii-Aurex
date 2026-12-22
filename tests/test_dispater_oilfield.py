"""Synthetic workbook and supplier posting regressions for the local DISPATER demo."""

from pathlib import Path
from typing import Any

import pytest

from aurex.dispater_ingest import reconcile_xlsx_workbook
from aurex.dispater_intelligence import InvalidSnapshot, RevenueLeakageEngine, verify_receipt


def _posting(entry: str, **changes: str) -> dict[str, str]:
    return {
        "entry_id": entry,
        "vendor_id": "Pipe Co",
        "invoice_number": "P-17",
        "date": "2026-03-05",
        "purchase_order": "PO-881",
        "amount": "85.40",
        "kind": "INVOICE",
    } | changes


def _expenses(*rows: dict[str, str]) -> dict[str, Any]:
    return RevenueLeakageEngine("yard").reconcile_records({
        "tenant_id": "yard", "dataset_type": "SYNTHETIC_ONLY",
        "jobs": [], "invoices": [], "rates": [], "payments": [],
        "vendor_invoices": list(rows),
    })


def test_extra_postings_are_counted_once_each_and_never_as_revenue() -> None:
    report = _expenses(_posting("a"), _posting("b"), _posting("c"))
    assert verify_receipt(report)
    summary = report["financial_summary"]
    assert summary["potential_duplicate_expense_usd"] == "170.80"
    assert summary["potential_underbilling_usd"] == "0.00"
    assert summary["potential_overbilling_usd"] == "0.00"
    assert summary["confirmed_recovery_usd"] == "0.00"
    finding, = report["findings"]
    assert finding["code"] == "DUPLICATE_VENDOR_INVOICE"
    assert len(finding["evidence"]) == 3
    assert finding["exposure_usd"] == "170.80"


def test_separate_vendors_documents_and_credits_are_not_duplicates() -> None:
    report = _expenses(
        _posting("a"), _posting("b", vendor_id="Cable Co"),
        _posting("c", invoice_number="P-18"), _posting("d", kind="CREDIT"),
    )
    assert report["findings"] == []
    assert report["financial_summary"]["potential_duplicate_expense_usd"] == "0.00"


@pytest.mark.parametrize("change", [
    {"date": "2026-03-06"}, {"purchase_order": "PO-882"}, {"amount": "50.00"}, {"kind": "CREDIT"}
])
def test_conflicting_vendor_evidence_is_withheld(change: dict[str, str]) -> None:
    result = _expenses(_posting("a"), _posting("b"), _posting("c", **change))
    finding, = result["findings"]
    assert finding["qualification"] == "INSUFFICIENT_EVIDENCE"
    assert result["financial_summary"]["potential_duplicate_expense_usd"] == "0.00"


@pytest.mark.parametrize("change", [
    {"entry_id": "a"}, {"kind": "VOID"}, {"vendor_id": " "}, {"amount": "10.001"},
])
def test_rejects_invalid_vendor_postings(change: dict[str, str]) -> None:
    with pytest.raises(InvalidSnapshot):
        _expenses(_posting("a"), _posting("b", **change))


WORKBOOK = Path(__file__).resolve().parents[1] / "examples/industrial_synthetic/red_mesa_field_services.xlsx"


def test_oilfield_workbook_prices_three_omissions_and_one_extra_vendor_posting() -> None:
    result = reconcile_xlsx_workbook("synthetic-yard", WORKBOOK.name, WORKBOOK.read_bytes())
    summary = result["financial_summary"]
    assert summary["potential_underbilling_usd"] == "10800.00"
    assert summary["potential_duplicate_expense_usd"] == "6200.00"
    assert summary["confirmed_recovery_usd"] == "0.00"
    assert summary["potential_overbilling_usd"] == "0.00"
    assert result["counts"]["vendor_invoices"] == 8
    assert len(result["payment_reconciliation"]) == 18
    assert all(p["status"] == "matched" for p in result["payment_reconciliation"])
    assert {(f["code"], f["subject"], f["exposure_usd"]) for f in result["findings"]} == {
        ("UNBILLED_JOB", "FT-4208", "4500.00"),
        ("UNBILLED_JOB", "FT-4212", "3500.00"),
        ("UNBILLED_JOB", "FT-4215", "2800.00"),
        ("DUPLICATE_VENDOR_INVOICE", "AP-302", "6200.00"),
        ("HOURS_EVIDENCE_MISSING", "FT-4219", "0.00"),
    }
