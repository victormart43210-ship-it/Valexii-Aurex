"""Exercise the local command, real workbook evidence and monetary classifications."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl  # type: ignore[import-untyped]
import pytest

from aurex.dispater_assessment import assess_local_workbook, assess_workbook_batch
from aurex.dispater_ingest import IngestError, ingest_xlsx_workbook
from aurex.dispater_intelligence import (
    InvalidSnapshot,
    RevenueLeakageEngine,
    digest,
    verify_receipt,
)
from aurex.emet import VerifierRegistration, VerifierRegistry

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "industrial_synthetic"
OCTOBER = EXAMPLES / "mesa_october.xlsx"


def _command(path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "aurex.dispater_demo", "--input", str(path), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )


def test_cli_grant_precedes_read_and_invalid_input_never_replaces_export(tmp_path: Path) -> None:
    missing = tmp_path / "missing.xlsx"
    with pytest.raises(PermissionError):
        assess_local_workbook(missing)
    output = tmp_path / "keep.json"
    output.write_text("original")
    denied = _command(missing, "--output", str(output))
    assert denied.returncode == 2 and "--authorize-read-only" in denied.stderr
    assert "No such file" not in denied.stderr
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"broken")
    for source in (bad, missing, tmp_path / "bad.xls"):
        result = _command(source, "--authorize-read-only", "--output", str(output))
        assert result.returncode == 2 and "Traceback" not in result.stderr
        assert output.read_text() == "original"
    link = tmp_path / "link.xlsx"
    link.symlink_to(OCTOBER)
    with pytest.raises(OSError):
        assess_local_workbook(link, authorize_read_only=True)


def test_cli_preserves_workbook_and_explains_actual_findings(tmp_path: Path) -> None:
    source = tmp_path / "operator export.xlsx"
    source.write_bytes(OCTOBER.read_bytes())
    output = tmp_path / "report.json"
    result = _command(
        source, "--authorize-read-only", "--tenant-id", "yard-07", "--output", str(output)
    )
    assert result.returncode == 0, result.stderr
    assert source.read_bytes() == OCTOBER.read_bytes()
    review = json.loads(output.read_text())
    assert review.pop("assessment_sha256") == digest(review)
    assert verify_receipt(review["engine_report"])
    assert review["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert review["tenant_id"] == "yard-07"
    assert review["financial_authority"] == review["permitted_effect"] == "NONE"
    assert review["independent_verification"] == "NOT_VERIFIED"
    assert review["evidence_roots"] == 1
    assert review["emet_evidence_state"] == "OBSERVED"
    assert review["model_execution"] == "NOT_RUN"
    assert review["finding_count"] == 9
    assert review["counts"]["jobs"] == 70
    book = openpyxl.load_workbook(source)
    for item in review["findings"]:
        assert item["source_filename"] == source.name
        assert item["code"] in result.stdout
        assert item["recommended_review"] in result.stdout
        assert item["xaeli"]["observed_facts"] == item["evidence"]
        assert item["xaeli"]["finding_sha256"] == item["finding_sha256"]
        assert item["xaeli"]["confirmed_recovery_usd"] == "0.00"
        assert item["xaeli"]["independent_verification"] == "NOT_VERIFIED"
        assert item["emet_claim_state"] in ("DETECTED", "SUSPECTED")
        for row, evidence in zip(item["source_rows"], item["evidence"], strict=True):
            assert digest(row["values"]) == evidence["record_sha256"] == row["record_sha256"]
            assert f"{row['sheet']} row {row['row']}" in result.stdout
            for field, cell in row["cells"].items():
                original = book[row["sheet"]][cell]
                assert str(original.row) == row["row"]
                assert book[row["sheet"]].cell(1, original.column).value == field
    book.close()


@pytest.mark.parametrize(
    "name,rental,under,over,vendor,gap,rate_class",
    [
        ("mesa_october", "FT-4212", "11550.00", "625.25", "6200.00", "725.00", "POTENTIAL_OVERBILLING"),
        ("mesa_revised", "FT-4211", "12485.65", "0.00", "5875.75", "274.50", "POTENTIAL_UNDERBILLING"),
    ],
)
def test_repriced_reordered_workbooks(
    name: str, rental: str, under: str, over: str, vendor: str, gap: str, rate_class: str
) -> None:
    result = assess_local_workbook(EXAMPLES / f"{name}.xlsx", authorize_read_only=True)
    summary = result["financial_summary"]
    assert summary["potential_underbilling_usd"] == under
    assert summary["potential_overbilling_usd"] == over
    assert summary["potential_duplicate_expense_usd"] == vendor
    assert summary["unverified_exposure_usd"] == "0.00"
    assert summary["outstanding_receivables_usd"] == gap
    assert summary["receivable_separation"] == "SEPARATED"
    assert summary["event_separation"] == "NOT_APPLICABLE"
    assert summary["withheld_unresolved_usd"] == "0.00"
    assert Decimal(summary["identified_exposure_usd"]) == (
        Decimal(under) + Decimal(over) + Decimal(vendor)
    )
    assert summary["confirmed_recovery_usd"] == "0.00"
    items = {f["subject"]: f for f in result["findings"]}
    assert items[rental]["exposure_usd"] == "3500.00"
    assert items["RM-8520"]["exposure_class"] == rate_class
    assert items["RM-8512"]["exposure_usd"] == "300.00"
    assert items["RM-8531"]["exposure_usd"] == "450.00"
    assert items["FT-4219"]["qualification"] == "INSUFFICIENT_EVIDENCE"
    assert items["FT-4219"]["emet_claim_state"] == "DETECTED"
    assert items["FT-4219"]["exposure_usd"] == "0.00"
    assert items["RM-8527"]["code"] == "PARTIAL_PAYMENT"
    assert items["RM-8527"]["qualification"] == "INSUFFICIENT_EVIDENCE"
    assert items["RM-8527"]["emet_claim_state"] == "DETECTED"
    assert items["RM-8527"]["exposure_usd"] == "0.00"
    assert items["RM-8527"]["xaeli"]["calculated_discrepancy_usd"] is None
    cash = {r["invoice_id"]: r for r in result["payment_reconciliation"]}
    assert cash["RM-8534"]["adjustment_usd"] == "-350.00"
    assert cash["RM-8541"]["adjustment_usd"] == "180.00"
    assert cash["RM-8545"]["received_net_usd"] == "2450.00"
    assert cash["RM-8527"]["classification"] == "OUTSTANDING"
    assert cash["RM-8527"]["aging_state"] == "HOLD"
    assert cash["RM-8527"]["outstanding_usd"] == gap
    assert sum((Decimal(r["outstanding_usd"]) for r in result["payment_reconciliation"]), Decimal("0.00")) == Decimal(gap)
    assert [key for key, row in cash.items() if row["status"] != "matched"] == ["RM-8527"]


def _workbook() -> Any:
    book = openpyxl.Workbook()
    book.active.title = "jobs"
    book["jobs"].append(["date", "service_code", "job_id", "customer_id"])
    book["jobs"].append(["2026-09-03", "HAUL", "work-03", "Client-9"])
    book.create_sheet("rates").append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    book["rates"].append(["sched-04", "Client-9", "HAUL", "2026-09-01", "2026-09-30", "=5*741.09"])
    book.create_sheet("invoices").append(["invoice_id", "job_id", "amount", "status"])
    return book


def test_arbitrary_records_change_the_result_and_ambiguities_withhold(tmp_path: Path) -> None:
    book = _workbook()
    path = tmp_path / "shift.xlsx"

    def read() -> dict[str, Any]:
        book.save(path)
        return assess_local_workbook(path, authorize_read_only=True)

    missing, = read()["findings"]
    assert missing["exposure_usd"] == "3705.45"
    book["invoices"].append(["doc-06", "work-03", "3210.19", "open"])
    priced, = read()["findings"]
    assert priced["exposure_usd"] == "495.26"
    book["invoices"]["C2"] = "3705.45"
    assert read()["findings"] == []
    book["invoices"].append(["doc-07", "work-03", "3210.19", "open"])
    disputed = read()
    assert disputed["financial_summary"]["withheld_unresolved_usd"] == "6915.64"
    assert disputed["financial_summary"]["identified_exposure_usd"] == "0.00"
    assert disputed["financial_summary"]["outstanding_receivables_usd"] == "0.00"
    book["invoices"].delete_rows(2, 2)
    book["rates"].append(["sched-05", "Client-9", "HAUL", "2026-09-01", "2026-09-30", 4000])
    conflict, = read()["findings"]
    assert conflict["code"] == "AMBIGUOUS_RATE"
    assert conflict["qualification"] == "INSUFFICIENT_EVIDENCE"
    assert len(conflict["source_rows"]) == 3
    assert conflict["exposure_usd"] == "0.00"
    del book["invoices"]
    with pytest.raises(IngestError, match="invoices"):
        read()


@pytest.mark.parametrize("field,value", [
    ("tenant_id", "other"), ("currency", "EUR"), ("dataset_type", "CUSTOMER_EXPORT"),
    ("status", "cancelled"),
])
def test_declared_scope_cannot_be_ignored(tmp_path: Path, field: str, value: str) -> None:
    book = _workbook()
    book["jobs"]["E1"] = field
    book["jobs"]["E2"] = value
    path = tmp_path / "conflict.xlsx"
    book.save(path)
    with pytest.raises(IngestError, match=field):
        assess_local_workbook(path, authorize_read_only=True)


@pytest.mark.parametrize("change", ["source", "record", "missing", "tenant", "cell"])
def test_evidence_tampering_blocks_publication(change: str) -> None:
    stream = io.BytesIO()
    _workbook().save(stream)
    raw = stream.getvalue()
    batch = ingest_xlsx_workbook("yard", "test.xlsx", raw)
    if change == "source":
        raw += b"changed"
    elif change == "record":
        batch["dataset"]["jobs"][0]["date"] = "2026-10-01"
    elif change == "missing":
        batch["field_provenance"].pop()
    elif change == "tenant":
        batch["provenance"][0]["tenant_id"] = "other"
    else:
        batch["field_provenance"][0]["cell"] = "B8"
    with pytest.raises(ValueError):
        assess_workbook_batch("yard", raw, batch)


def test_invalid_adjustment_and_unpriced_overtime_fail_closed() -> None:
    raw = OCTOBER.read_bytes()
    batch = ingest_xlsx_workbook("yard", "actual.xlsx", raw)
    del batch["dataset"]["rates"][11]["overtime_rate"]
    engine = RevenueLeakageEngine("yard")
    result = engine.reconcile_records(batch["dataset"])
    assert result["financial_summary"]["potential_underbilling_usd"] == "11100.00"
    overtime = [f for f in result["findings"] if f["code"] == "OVERTIME_UNPRICED"]
    assert len(overtime) == 8
    assert all(f["exposure_usd"] == "0.00" for f in overtime)
    batch["dataset"]["adjustments"][0]["invoice_id"] = "unknown"
    with pytest.raises(InvalidSnapshot, match="adjustment"):
        engine.reconcile_records(batch["dataset"])


def test_governed_countercheck_is_not_limited_to_pinned_amounts(tmp_path: Path) -> None:
    from test_ascension_vii_convergence import _grant

    from aurex import dispater_assessment as audit

    book = openpyxl.load_workbook(EXAMPLES / "industrial_assessment.xlsx")
    book["rates"]["F2"] = "=1900*2"
    book["invoices"]["C2"] = "=1500+1825.47"
    stream = io.BytesIO()
    book.save(stream)
    raw = stream.getvalue()
    registry = VerifierRegistry((VerifierRegistration("review-desk", audit.TENANT),))
    event = audit.assess_synthetic_xlsx(
        str(tmp_path / "governed.db"), _grant(), registry,
        workbook_bytes=raw, expected_sha256=hashlib.sha256(raw).hexdigest(),
    )
    assert event.exposure == "474.53"
    assert event.confirmed_recovery == "0.00"


def test_cross_customer_or_incomplete_payment_sheet_cannot_imply_a_shortage(tmp_path: Path) -> None:
    book = _workbook()
    path = tmp_path / "customer.xlsx"
    book["invoices"]["E1"] = "customer_id"
    book["invoices"].append(["doc-06", "work-03", 3000, "paid", "Client-9"])
    book.save(path)
    with pytest.raises(IngestError, match="payments worksheet"):
        assess_local_workbook(path, authorize_read_only=True)
    book.create_sheet("payments").append(["payment_id", "invoice_id", "amount", "customer_id"])
    book["payments"].append(["p-2", "doc-06", 3000, "Client-8"])
    book.save(path)
    with pytest.raises(IngestError, match="Conflicting customer for payment"):
        assess_local_workbook(path, authorize_read_only=True)
    book["invoices"]["E2"] = "Client-8"
    book.save(path)
    with pytest.raises(IngestError, match="Conflicting customer for invoice"):
        assess_local_workbook(path, authorize_read_only=True)
