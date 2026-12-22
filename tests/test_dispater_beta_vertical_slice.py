"""End-to-end regressions for the DISPATER beta workbook vertical slice and operator server."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import openpyxl  # type: ignore[import-untyped]
import pytest
from fastapi.testclient import TestClient
from test_dispater_demo_server import local_demo_server, request

from aurex.api import app
from aurex.dispater_assessment import assess_local_workbook, assess_workbook_batch
from aurex.dispater_demo import format_assessment
from aurex.dispater_ingest import IngestError, ingest_xlsx_workbook
from aurex.dispater_intelligence import RevenueLeakageEngine, digest, verify_receipt

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "industrial_synthetic"


@pytest.mark.parametrize(
    "filename,exposure,receivables,findings_count",
    [
        ("mesa_october.xlsx", "18375.25", "725.00", 9),
        ("mesa_revised.xlsx", "18361.40", "274.50", 9),
        ("red_mesa_field_services.xlsx", "17000.00", "0.00", 5),
        ("industrial_assessment.xlsx", "10.00", "90.00", 1),
    ],
)
def test_all_synthetic_workbooks_conserve_exposure_and_receivables(
    filename: str, exposure: str, receivables: str, findings_count: int
) -> None:
    result = assess_local_workbook(EXAMPLES / filename, authorize_read_only=True)
    summary = result["financial_summary"]
    assert result["status"] == "ADVISORY_ONLY"
    assert result["financial_authority"] == result["permitted_effect"] == "NONE"
    assert verify_receipt(result["engine_report"])
    assert result["finding_count"] == findings_count
    assert summary["identified_exposure_usd"] == exposure
    assert summary["outstanding_receivables_usd"] == receivables
    assert summary["receivable_separation"] == "SEPARATED"
    assert summary["confirmed_recovery_usd"] == "0.00"
    recon_outstanding = sum(
        (Decimal(row["outstanding_usd"]) for row in result["payment_reconciliation"]),
        Decimal("0.00"),
    )
    assert recon_outstanding == Decimal(receivables)

    rendered = format_assessment(result)
    assert "Outstanding receivables" in rendered
    for label in ("NOW", "CHANGED", "NEXT", "WHY", "PROOF"):
        assert label in rendered


def test_disputed_report_when_receivables_countercheck_disagrees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = (EXAMPLES / "mesa_october.xlsx").read_bytes()
    batch = ingest_xlsx_workbook("synthetic-yard", "mesa_october.xlsx", raw)
    original = RevenueLeakageEngine.reconcile_records

    def skewed(self: RevenueLeakageEngine, dataset: dict[str, Any]) -> dict[str, Any]:
        report = original(self, dataset)
        body = {k: v for k, v in report.items() if k != "receipt_sha256"}
        body["financial_summary"] = {
            **body["financial_summary"],
            "outstanding_receivables_usd": "0.00",
        }
        body["receipt_sha256"] = digest(body)
        return body

    monkeypatch.setattr(RevenueLeakageEngine, "reconcile_records", skewed)
    with pytest.raises(ValueError, match="^DISPUTED_REPORT$"):
        assess_workbook_batch("synthetic-yard", raw, batch)


def test_unsupported_formula_stays_unknown_hold_and_refuses_assessment(tmp_path: Path) -> None:
    book = openpyxl.Workbook()
    book.active.title = "jobs"
    book["jobs"].append(["job_id", "customer_id", "service_code", "date"])
    book["jobs"].append(["J1", "C1", "HAUL", "2026-09-03"])
    book.create_sheet("rates").append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    book["rates"].append(["R1", "C1", "HAUL", "2026-09-01", "2026-09-30", "=VLOOKUP(A2,A1:F2,6,FALSE)"])
    book.create_sheet("invoices").append(["invoice_id", "job_id", "amount", "status"])
    book["invoices"].append(["I1", "J1", "100.00", "open"])
    path = tmp_path / "unsupported_formula.xlsx"
    book.save(path)
    with pytest.raises(IngestError, match="UNKNOWN/HOLD"):
        assess_local_workbook(path, authorize_read_only=True)


def test_api_documents_and_dashboard_expose_separated_receivables(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    token = "beta-slice-token-0123456789abcdef"
    grants = {hashlib.sha256(token.encode()).hexdigest(): ["synthetic-yard"]}
    monkeypatch.setenv("AUREX_SERVICE_TOKEN", token)
    monkeypatch.setenv("AUREX_DISPATER_TENANT_GRANTS", json.dumps(grants))
    monkeypatch.setenv("AUREX_DISPATER_DB", str(tmp_path / "dispater.db"))
    headers = {"Authorization": f"Bearer {token}"}
    raw = (EXAMPLES / "mesa_october.xlsx").read_bytes()

    client = TestClient(app)
    res = client.post(
        "/v1/dispater/documents",
        headers=headers,
        json={
            "tenant_id": "synthetic-yard",
            "filename": "mesa_october.xlsx",
            "kind": "xlsx",
            "content_base64": base64.b64encode(raw).decode("ascii"),
        },
    )
    assert res.status_code == 200, res.text
    dash = client.get("/v1/dispater/dashboard?tenant_id=synthetic-yard", headers=headers)
    assert dash.status_code == 200
    body = dash.json()
    assert body["identified_exposure_usd"] == "18375.25"
    assert body["potential_duplicate_expense_usd"] == "6200.00"
    assert body["outstanding_receivables_usd"] == "725.00"
    assert body["confirmed_recovery_usd"] == "0.00"


def test_demo_server_lists_and_assesses_real_workbooks() -> None:
    with local_demo_server() as port:
        code, listing = request(port, "GET", "/api/workbooks")
        assert code == 200
        assert listing["financial_authority"] == "NONE"
        names = {item["name"]: item for item in listing["workbooks"]}
        assert "mesa_october.xlsx" in names
        assert names["mesa_october.xlsx"]["sha256"] == hashlib.sha256(
            (EXAMPLES / "mesa_october.xlsx").read_bytes()
        ).hexdigest()

        # Missing read-only authorization must fail closed (403).
        code, denied = request(
            port,
            "POST",
            "/api/assess-workbook",
            body=json.dumps({"workbook_name": "mesa_october.xlsx", "authorize_read_only": False}).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert code == 403 and "authorize_read_only" in denied["error"]

        # Path traversal must fail closed (422).
        code, _ = request(
            port,
            "POST",
            "/api/assess-workbook",
            body=json.dumps({"workbook_name": "../pyproject.toml", "authorize_read_only": True}).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert code == 422

        # Authorized allowlisted workbook assessment returns actual verified result.
        code, assessed = request(
            port,
            "POST",
            "/api/assess-workbook",
            body=json.dumps({"workbook_name": "mesa_october.xlsx", "authorize_read_only": True}).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert code == 200
        assert assessed["financial_summary"]["identified_exposure_usd"] == "18375.25"
        assert assessed["financial_summary"]["outstanding_receivables_usd"] == "725.00"
        assert assessed["financial_summary"]["confirmed_recovery_usd"] == "0.00"
        assert verify_receipt(assessed["engine_report"])

        # Uploaded local .xlsx workbook bytes run through the real assessment pipeline.
        revised_bytes = (EXAMPLES / "mesa_revised.xlsx").read_bytes()
        code, uploaded = request(
            port,
            "POST",
            "/api/assess-workbook",
            body=json.dumps({
                "filename": "mesa_revised.xlsx",
                "content_base64": base64.b64encode(revised_bytes).decode("ascii"),
                "authorize_read_only": True,
            }).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert code == 200
        assert uploaded["financial_summary"]["identified_exposure_usd"] == "18361.40"
        assert uploaded["financial_summary"]["outstanding_receivables_usd"] == "274.50"
        assert uploaded["financial_summary"]["confirmed_recovery_usd"] == "0.00"

        # Uploaded workbook with unsupported formula stays HOLD / fails closed (422).
        book = openpyxl.Workbook()
        book.active.title = "jobs"
        book["jobs"].append(["job_id", "customer_id", "service_code", "date"])
        book["jobs"].append(["J1", "C1", "HAUL", "2026-09-03"])
        book.create_sheet("rates").append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
        book["rates"].append(["R1", "C1", "HAUL", "2026-09-01", "2026-09-30", "=INDEX(A1:F2,2,6)"])
        book.create_sheet("invoices").append(["invoice_id", "job_id", "amount", "status"])
        book["invoices"].append(["I1", "J1", "100.00", "open"])
        buf = io.BytesIO()
        book.save(buf)
        code, bad_formula = request(
            port,
            "POST",
            "/api/assess-workbook",
            body=json.dumps({
                "filename": "hold.xlsx",
                "content_base64": base64.b64encode(buf.getvalue()).decode("ascii"),
                "authorize_read_only": True,
            }).encode(),
            headers={"Content-Type": "application/json"},
        )
        assert code == 422 and "UNKNOWN/HOLD" in bad_formula["error"]
