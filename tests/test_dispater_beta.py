"""The workbook path must distinguish receivables from discrepancies and verify custody."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl  # type: ignore[import-untyped]
import pytest

from aurex.dispater_assessment import assess_local_workbook, assess_workbook_batch
from aurex.dispater_ingest import ingest_xlsx_workbook

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "industrial_synthetic"


def _assess_cash(tmp_path: Path, status: str, received: str, due: str | None,
                 as_of: str | None) -> dict[str, Any]:
    book = openpyxl.Workbook()
    book.active.title = "jobs"
    book["jobs"].append(["job_id", "customer_id", "service_code", "date"])
    book["jobs"].append(["J1", "C1", "HAUL", "2026-09-06"])
    book.create_sheet("rates").append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    book["rates"].append(["R1", "C1", "HAUL", "2026-09-01", "2026-09-30", "1250.00"])
    book.create_sheet("invoices").append(["invoice_id", "job_id", "amount", "status", "due_date", "as_of"])
    book["invoices"].append(["I1", "J1", "1250.00", status, due, as_of])
    book.create_sheet("payments").append(["payment_id", "invoice_id", "amount"])
    if received:
        book["payments"].append(["P1", "I1", received])
    path = tmp_path / "haul.xlsx"
    book.save(path)
    return assess_local_workbook(path, authorize_read_only=True)


@pytest.mark.parametrize("status,received,due,as_of,classification,exposure", [
    ("open", "800.25", None, None, "OUTSTANDING", "0.00"),
    ("open", "800.25", "2026-10-01", "2026-10-01", "OUTSTANDING", "0.00"),
    ("open", "800.25", "2026-10-01", "2026-10-02", "OVERDUE", "0.00"),
    ("open", "", "2026-10-01", "2026-10-02", "OVERDUE", "0.00"),
    ("open", "800.25", "2026-10-01", None, "OUTSTANDING", "0.00"),
    ("paid", "800.25", None, None, "PAID_SHORTFALL", "449.75"),
    ("open", "1300.00", None, None, "PAYMENT_MISMATCH", "50.00"),
    ("paid", "1250.00", None, None, "SETTLED", "0.00"),
])
def test_cash_application(tmp_path: Path, status: str, received: str, due: str | None,
                          as_of: str | None, classification: str, exposure: str) -> None:
    result = _assess_cash(tmp_path, status, received, due, as_of)
    row, = result["payment_reconciliation"]
    assert row["classification"] == classification
    assert result["financial_summary"]["identified_exposure_usd"] == exposure
    if classification in ("OUTSTANDING", "OVERDUE"):
        assert row["outstanding_usd"] == ("449.75" if received else "1250.00")
        assert row["aging_state"] == ("EVIDENCED" if due and as_of else "HOLD")
        assert all(f["xaeli"]["calculated_discrepancy_usd"] is None for f in result["findings"])
    if classification == "OVERDUE":
        assert result["findings"][0]["source_rows"][0]["cells"]["due_date"] == "E2"


def test_reject_invalid_aging_dates(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="date"):
        _assess_cash(tmp_path, "open", "630.67", "2026-02-30", "2026-10-02")


def test_coordinated_row_and_cell_tampering_cannot_rebind_workbook() -> None:
    path = EXAMPLES / "industrial_assessment.xlsx"
    raw = path.read_bytes()
    batch = ingest_xlsx_workbook("yard", path.name, raw)
    batch["dataset"]["invoices"][0]["amount"] = "12.34"
    for field in batch["field_provenance"]:
        if field["sheet"] == "invoices" and field["field"] == "amount":
            field.update(value="12.34", verified_calculation="12.34", formula_text="=12.34")
    with pytest.raises(ValueError, match="evidence"):
        assess_workbook_batch("yard", raw, batch)
