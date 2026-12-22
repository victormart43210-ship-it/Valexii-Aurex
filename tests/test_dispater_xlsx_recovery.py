"""Adversarial recovery tests for bounded OOXML, formulas, and Decimal money.

All fixtures are synthetic and built locally with openpyxl/zipfile. No
network, no real workbook, and no cached Excel value is trusted as money:
verified Decimal countercalculation is the only formula path, and a stale
cache must be flagged rather than used.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import warnings
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook  # type: ignore[import-untyped]

from aurex.api import app
from aurex.dispater_ingest import (
    IngestError,
    ingest_source,
    ingest_xlsx_workbook,
    reconcile_xlsx_workbook,
)
from aurex.dispater_intelligence import InvalidSnapshot, reconcile_cents, reconcile_money
from aurex.dispater_xlsx import MAX_UNCOMPRESSED_BYTES, MAX_ZIP_ENTRIES, inspect_xlsx_workbook


def _save(book: Workbook) -> bytes:
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _base_workbook(invoice_amount: Any = "=45+45", rate_amount: Any = 100) -> bytes:
    book = Workbook()
    jobs = book.active
    assert jobs is not None
    jobs.title = "jobs"
    jobs.append(["job_id", "customer_id", "service_code", "date"])
    jobs.append(["J1", "C1", "S", "2026-03-01"])
    invoices = book.create_sheet("invoices")
    invoices.append(["invoice_id", "job_id", "amount", "status"])
    invoices.append(["I1", "J1", invoice_amount, "open"])
    rates = book.create_sheet("rates")
    rates.append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    rates.append(["R1", "C1", "S", "2026-01-01", "2026-12-31", rate_amount])
    return _save(book)


def _patch_zip_xml(raw: bytes, entry_name: str, replacer: Any) -> bytes:
    src = io.BytesIO(raw)
    dst = io.BytesIO()
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == entry_name:
                data = replacer(data)
            zout.writestr(info, data)
    return dst.getvalue()


def _zip_with_extras(
    raw: bytes, extras: list[tuple[str, bytes]], *, compression: int = zipfile.ZIP_STORED
) -> bytes:
    src = io.BytesIO(raw)
    dst = io.BytesIO()
    with (
        warnings.catch_warnings(),
        zipfile.ZipFile(src, "r") as zin,
        zipfile.ZipFile(dst, "w") as zout,
    ):
        warnings.simplefilter("ignore")
        for info in zin.infolist():
            zout.writestr(info, zin.read(info.filename))
        for name, data in extras:
            zout.writestr(name, data, compress_type=compression)
    return dst.getvalue()


def _inject_cache(raw: bytes, coord: str, formula_text: str, cached: str) -> bytes:
    pattern = re.compile(
        rf'(<c r="{coord}"[^>]*>)<f>{re.escape(formula_text)}</f>(?:<v\s*/>|<v>[^<]*</v>)?</c>'
    )
    replacement = rf"\1<f>{formula_text}</f><v>{cached}</v></c>"
    src = io.BytesIO(raw)
    dst = io.BytesIO()
    substitutions = 0
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename.casefold().endswith(".xml"):
                text, count = pattern.subn(replacement, data.decode("utf-8"))
                substitutions += count
                data = text.encode("utf-8")
            zout.writestr(info, data)
    assert substitutions == 1
    return dst.getvalue()


def _payments_workbook(payment_rows: list[list[Any]]) -> bytes:
    book = Workbook()
    jobs = book.active
    assert jobs is not None
    jobs.title = "jobs"
    jobs.append(["job_id", "customer_id", "service_code", "date"])
    jobs.append(["J1", "C1", "S", "2026-03-01"])
    invoices = book.create_sheet("invoices")
    invoices.append(["invoice_id", "job_id", "amount", "status"])
    invoices.append(["I1", "J1", "100.00", "open"])
    rates = book.create_sheet("rates")
    rates.append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    rates.append(["R1", "C1", "S", "2026-01-01", "2026-12-31", "100.00"])
    payments = book.create_sheet("payments")
    payments.append(["payment_id", "invoice_id", "amount", "kind", "job_id"])
    for row in payment_rows:
        payments.append(row)
    return _save(book)


# --- Recovered 01_reconciliation.py semantics, rebuilt on Decimal money ---


def test_reconcile_cents_recovered_semantics_and_guards() -> None:
    assert reconcile_cents(10000, 10000) == {
        "expected_cents": 10000,
        "received_cents": 10000,
        "difference_cents": 0,
        "status": "matched",
    }
    assert reconcile_cents(10000, 9000)["status"] == "short"
    assert reconcile_cents(10000, 9000)["difference_cents"] == -1000
    assert reconcile_cents(10000, 10100)["status"] == "over"
    with pytest.raises(TypeError):
        reconcile_cents(True, 0)  # bool is not an exact integer cent amount
    with pytest.raises(TypeError):
        reconcile_cents(10000, 9000.0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        reconcile_cents("10000", 0)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        reconcile_cents(-1, 0)


def test_reconcile_money_is_decimal_only() -> None:
    assert reconcile_money("100.00", "100.00")["status"] == "matched"
    assert reconcile_money("100.00", "90.00") == {
        "expected_cents": 10000,
        "received_cents": 9000,
        "difference_cents": -1000,
        "status": "short",
        "expected_usd": "100.00",
        "received_usd": "90.00",
        "difference_usd": "-10.00",
    }
    assert reconcile_money("90.00", "100.00")["status"] == "over"
    for bad in ("100.005", "-1.00", "1e2", "", " 100.00"):
        with pytest.raises(InvalidSnapshot):
            reconcile_money(bad, "1.00")
    with pytest.raises(InvalidSnapshot):
        reconcile_money(100.0, "1.00")  # type: ignore[arg-type]
    with pytest.raises(InvalidSnapshot):
        reconcile_money("1.00", True)  # type: ignore[arg-type]


# --- Verified formula path: scanner -> workbook -> DISPATER engine ---


def test_verified_formula_workbook_reconciles_end_to_end() -> None:
    raw = _base_workbook()
    result = reconcile_xlsx_workbook("tenant-a", "books.xlsx", raw)
    assert result["source_sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["authority_state"] == "HOLD"
    assert result["financial_authority"] == "NONE"
    assert result["human_review_required"] is True
    assert result["confirmed_recovery_usd"] == "0.00"
    # Invoice =45+45 verified to 90.00 against numeric rate cell 100 -> 100.00.
    assert result["financial_summary"]["potential_underbilling_usd"] == "10.00"
    assert result["financial_summary"]["identified_exposure_usd"] == "10.00"
    assert [finding["code"] for finding in result["findings"]] == ["RATE_MISMATCH"]
    amount_field = next(
        field
        for field in result["field_provenance"]
        if field["sheet"] == "invoices" and field["field"] == "amount"
    )
    assert amount_field["formula_text"] == "=45+45"
    assert amount_field["verified_calculation"] == "90.00"
    assert amount_field["cached_status"] == "NO_CACHED_VALUE"
    assert amount_field["calculation_status"] == "VERIFIED_NO_CACHE"
    rate_field = next(
        field
        for field in result["field_provenance"]
        if field["sheet"] == "rates" and field["field"] == "amount"
    )
    assert rate_field["value"] == "100.00"
    assert result["workbook"]["cache_discrepancies"] == []
    assert result["payment_reconciliation"][0]["status"] == "short"


def test_stale_cache_is_flagged_and_never_used_as_money() -> None:
    raw = _inject_cache(_base_workbook(), "C2", "45+45", "999")
    result = reconcile_xlsx_workbook("tenant-a", "stale.xlsx", raw)
    assert result["financial_summary"]["identified_exposure_usd"] == "10.00"
    assert result["workbook"]["cache_discrepancies"] == [
        {
            "sheet": "invoices",
            "cell": "C2",
            "formula_text": "=45+45",
            "cached_value": "999",
            "verified_calculation": "90.00",
        }
    ]
    amount_field = next(
        field
        for field in result["field_provenance"]
        if field["sheet"] == "invoices" and field["field"] == "amount"
    )
    assert amount_field["calculation_status"] == "CACHE_DISCREPANCY"
    assert amount_field["cached_value"] == "999"
    assert amount_field["value"] == "90.00"


def test_unsupported_formula_does_not_fall_back_to_cache() -> None:
    raw = _inject_cache(_base_workbook(invoice_amount="=TODAY()"), "C2", "TODAY()", "80.00")
    intel = inspect_xlsx_workbook(raw)
    assert intel["formula_cells"][0]["calculation_status"] == "UNKNOWN_HOLD"
    assert intel["formula_cells"][0]["cached_value"] == "80.00"
    with pytest.raises(IngestError, match="UNKNOWN/HOLD"):
        ingest_xlsx_workbook("tenant-a", "volatile.xlsx", raw)


# --- Zip expansion bounds (scanner path) ---


def test_scanner_rejects_excessive_zip_entry_count() -> None:
    base = _base_workbook()
    with zipfile.ZipFile(io.BytesIO(base)) as archive:
        extra_count = MAX_ZIP_ENTRIES + 1 - len(archive.infolist())
    many = _zip_with_extras(base, [(f"junk/{i}.txt", b"") for i in range(extra_count)])
    with pytest.raises(IngestError, match="^xlsx entry count exceeds limit$"):
        ingest_xlsx_workbook("tenant-a", "many.xlsx", many)


def test_scanner_rejects_oversized_outer_payload() -> None:
    # The stored entry fits. Only the ZIP headers put the archive over budget.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("junk.bin", bytes(MAX_UNCOMPRESSED_BYTES))
    assert len(buffer.getvalue()) > MAX_UNCOMPRESSED_BYTES
    with pytest.raises(IngestError, match="^xlsx compressed payload exceeds size limit$"):
        ingest_xlsx_workbook("tenant-a", "outer.xlsx", buffer.getvalue())


def test_scanner_rejects_zip_expansion_beyond_limits() -> None:
    raw = _zip_with_extras(
        _base_workbook(), [("junk.bin", bytes(MAX_UNCOMPRESSED_BYTES + 1))],
        compression=zipfile.ZIP_DEFLATED,
    )
    assert len(raw) <= MAX_UNCOMPRESSED_BYTES
    with pytest.raises(IngestError, match="^spreadsheet entry exceeds the size limit$"):
        ingest_xlsx_workbook("tenant-a", "entry.xlsx", raw)


def test_scanner_rejects_aggregate_zip_expansion() -> None:
    block = bytes(MAX_UNCOMPRESSED_BYTES // 2 + 1)
    raw = _zip_with_extras(
        _base_workbook(), [("a.bin", block), ("b.bin", block)], compression=zipfile.ZIP_DEFLATED
    )
    assert len(raw) <= MAX_UNCOMPRESSED_BYTES
    with pytest.raises(IngestError, match="^spreadsheet uncompressed size exceeds the limit$"):
        ingest_xlsx_workbook("tenant-a", "aggregate.xlsx", raw)


def test_scanner_rejects_duplicate_zip_entries() -> None:
    raw = _zip_with_extras(_base_workbook(), [("xl/workbook.xml", b"<workbook/>")])
    with pytest.raises(IngestError, match="duplicate spreadsheet entry"):
        ingest_xlsx_workbook("tenant-a", "dup.xlsx", raw)


# --- Legacy ingest_source bounds, contract preserved ---


def test_legacy_contract_unchanged_numeric_rejected_formula_id_sanitized() -> None:
    with pytest.raises(IngestError, match="numeric cell"):
        ingest_source(
            "tenant-a",
            "numbers.xlsx",
            _base_workbook(invoice_amount=100, rate_amount="100.00"),
            kind="xlsx",
        )
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "invoices"
    sheet.append(["invoice_id", "job_id", "amount", "status"])
    sheet.append(["=CMD()", "J1", "10.00", "open"])
    batch = ingest_source("tenant-a", "invoices.xlsx", _save(book), kind="xlsx")
    assert batch["dataset"]["invoices"][0]["invoice_id"] == "'=CMD()"


def test_legacy_xlsx_bounds_casefold_macro_duplicate_and_xxe() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/VBAPROJECT.BIN", b"x")
        archive.writestr("[Content_Types].xml", b"<Types/>")
    with pytest.raises(IngestError, match="macros"):
        ingest_source("tenant-a", "macro.xlsx", buffer.getvalue(), kind="xlsx")

    duplicate = _zip_with_extras(_base_workbook(), [("xl/workbook.xml", b"<workbook/>")])
    with pytest.raises(IngestError, match="duplicate entries"):
        ingest_source("tenant-a", "dup.xlsx", duplicate, kind="xlsx")

    xxe = _patch_zip_xml(
        _base_workbook(invoice_amount="100.00", rate_amount="100.00"),
        "xl/workbook.xml",
        lambda data: b"<!DOCTYPE foo>" + data,
    )
    with pytest.raises(IngestError, match="unsafe XML"):
        ingest_source("tenant-a", "xxe.xlsx", xxe, kind="xlsx")


def test_legacy_rejects_duplicate_and_oversized_headers() -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "invoices"
    sheet.append(["invoice_id", "job_id", "amount", "status", "amount"])
    sheet.append(["I1", "J1", "10.00", "open", "10.00"])
    with pytest.raises(IngestError, match="duplicate columns"):
        ingest_source("tenant-a", "dup-headers.xlsx", _save(book), kind="xlsx")

    wide = Workbook()
    wide_sheet = wide.active
    assert wide_sheet is not None
    wide_sheet.title = "invoices"
    headers = ["invoice_id", "job_id", "amount", "status"] + [f"extra_{index}" for index in range(61)]
    wide_sheet.append(headers)
    wide_sheet.append(["I1", "J1", "10.00", "open"] + ["x"] * 61)
    with pytest.raises(IngestError, match="column limit|dimensions exceed"):
        ingest_source("tenant-a", "wide.xlsx", _save(wide), kind="xlsx")


# --- Scanner literal-cell hardening ---


@pytest.mark.parametrize(
    ("value", "message"),
    [
        pytest.param(True, "unsupported cell type", id="boolean"),
        pytest.param(-5, "nonnegative", id="negative"),
        pytest.param(10.005, "exact Decimal cents", id="fractional-cents"),
    ],
)
def test_scanner_literal_cells_reject_bool_negative_and_fractional_cents(value: Any, message: str) -> None:
    with pytest.raises(IngestError, match=message):
        ingest_xlsx_workbook("tenant-a", "literal.xlsx", _base_workbook(invoice_amount=value))


def test_scanner_rejects_numeric_serial_dates() -> None:
    book = Workbook()
    jobs = book.active
    assert jobs is not None
    jobs.title = "jobs"
    jobs.append(["job_id", "customer_id", "service_code", "date"])
    jobs.append(["J1", "C1", "S", 46150])
    invoices = book.create_sheet("invoices")
    invoices.append(["invoice_id", "job_id", "amount", "status"])
    invoices.append(["I1", "J1", "100.00", "open"])
    rates = book.create_sheet("rates")
    rates.append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
    rates.append(["R1", "C1", "S", "2026-01-01", "2026-12-31", "100.00"])
    with pytest.raises(IngestError, match="serial"):
        ingest_xlsx_workbook("tenant-a", "serial.xlsx", _save(book))


def test_scanner_rejects_duplicate_headers_and_workbook_without_tables() -> None:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "invoices"
    sheet.append(["invoice_id", "job_id", "amount", "status", "amount"])
    sheet.append(["I1", "J1", "10.00", "open", "10.00"])
    with pytest.raises(IngestError, match="duplicate columns"):
        ingest_xlsx_workbook("tenant-a", "dup.xlsx", _save(book))

    ledger = Workbook()
    ledger_sheet = ledger.active
    assert ledger_sheet is not None
    ledger_sheet.title = "ledger"
    ledger_sheet.append(["qty", "rate"])
    ledger_sheet.append([2, 50])
    raw = _save(ledger)
    assert inspect_xlsx_workbook(raw)["worksheets"][0]["name"] == "ledger"
    with pytest.raises(IngestError, match="no supported reconciliation sheet"):
        ingest_xlsx_workbook("tenant-a", "ledger.xlsx", raw)


# --- Recovered cents cross-check inside the connected wrapper ---


def test_payment_reconciliation_cross_check() -> None:
    partial = reconcile_xlsx_workbook(
        "tenant-a", "partial.xlsx", _payments_workbook([["P1", "I1", "60.00", "PAYMENT", "J1"]])
    )
    row = partial["payment_reconciliation"][0]
    assert row["expected_cents"] == 10000
    assert row["received_cents"] == 6000
    assert row["difference_cents"] == -4000
    assert row["status"] == "short"
    assert row["received_net_usd"] == "60.00"
    assert "PARTIAL_PAYMENT" in {finding["code"] for finding in partial["findings"]}

    reversal = reconcile_xlsx_workbook(
        "tenant-a",
        "reversal.xlsx",
        _payments_workbook(
            [
                ["P1", "I1", "100.00", "PAYMENT", "J1"],
                ["P2", "I1", "40.00", "REVERSAL", "J1"],
            ]
        ),
    )
    assert reversal["payment_reconciliation"][0]["received_net_usd"] == "60.00"
    assert reversal["payment_reconciliation"][0]["difference_cents"] == -4000

    misapplied = reconcile_xlsx_workbook(
        "tenant-a", "misapplied.xlsx", _payments_workbook([["P1", "I1", "100.00", "PAYMENT", "OTHER"]])
    )
    assert misapplied["payment_reconciliation"][0]["received_cents"] == 0
    assert misapplied["payment_reconciliation"][0]["difference_cents"] == -10000
    assert "MISAPPLIED_PAYMENT" in {finding["code"] for finding in misapplied["findings"]}


# --- Malformed inputs ---


def test_malformed_workbooks_are_rejected() -> None:
    with pytest.raises(IngestError, match="not a readable workbook"):
        ingest_xlsx_workbook("tenant-a", "bad.xlsx", b"not a zip")
    with pytest.raises(IngestError, match="not a readable workbook"):
        ingest_source("tenant-a", "bad.xlsx", b"not a zip", kind="xlsx")
    broken = _patch_zip_xml(
        _base_workbook(), "xl/worksheets/sheet1.xml", lambda _data: b"<worksheet><broken>"
    )
    with pytest.raises(IngestError, match="malformed"):
        ingest_xlsx_workbook("tenant-a", "broken.xlsx", broken)


# --- HTTP connection: /documents xlsx uses the verified path ---


def test_documents_api_uses_verified_xlsx_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = "xlsx-recovery-token-0123456789"
    monkeypatch.setenv(
        "AUREX_DISPATER_TENANT_GRANTS",
        json.dumps({hashlib.sha256(token.encode()).hexdigest(): ["tenant-a"]}),
    )
    monkeypatch.setenv("AUREX_DISPATER_DB", str(tmp_path / "api.db"))
    client = TestClient(app, raise_server_exceptions=False)
    headers = {"Authorization": f"Bearer {token}"}
    accepted = client.post(
        "/v1/dispater/documents",
        headers=headers,
        json={
            "tenant_id": "tenant-a",
            "filename": "books.xlsx",
            "kind": "xlsx",
            "content_base64": base64.b64encode(_base_workbook()).decode(),
        },
    )
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert body["financial_authority"] == "NONE"
    assert body["ingestion_authenticated"] is False
    assert body["report"]["financial_summary"]["identified_exposure_usd"] == "10.00"
    assessment = body["assessment"]
    assert assessment["financial_summary"] == body["report"]["financial_summary"]
    assert assessment["emet_evidence_state"] == "OBSERVED"
    assert assessment["findings"][0]["source_rows"][1]["cells"]["amount"] == "C2"
    assert assessment["findings"][0]["xaeli"]["suspected_exposure_usd"] == "10.00"
    assert body["ingestion"]["workbook_intelligence"]["formula_status_counts"]
    amount_field = next(
        field
        for field in body["ingestion"]["field_provenance"]
        if field["sheet"] == "invoices" and field["field"] == "amount"
    )
    assert amount_field["formula_text"] == "=45+45"
    assert amount_field["verified_calculation"] == "90.00"

    denied = client.post(
        "/v1/dispater/documents",
        headers=headers,
        json={
            "tenant_id": "tenant-a",
            "filename": "volatile.xlsx",
            "kind": "xlsx",
            "content_base64": base64.b64encode(_base_workbook(invoice_amount="=TODAY()")).decode(),
        },
    )
    assert denied.status_code == 400


@pytest.mark.parametrize("amount", ["=1/3", "=-12", "=1E50", 1e50])
def test_inexact_or_out_of_bounds_amount_never_prices_a_finding(amount: Any) -> None:
    with pytest.raises(IngestError):
        reconcile_xlsx_workbook("t", "amounts.xlsx", _base_workbook(invoice_amount=amount))


def test_only_explicit_rounding_admits_fractional_formula_money() -> None:
    result = reconcile_xlsx_workbook("t", "round.xlsx", _base_workbook("=ROUND(1/3,2)"))
    assert result["financial_summary"]["potential_underbilling_usd"] == "99.67"


def test_unverified_formula_cannot_supply_a_header_or_hide_on_another_sheet() -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "invoices"
    sheet.append(["invoice_id", "job_id", "amount", "status"])
    sheet.append(["I", "J", 10, "paid"])
    book.create_sheet("instructions")["A1"] = "=TODAY()"
    with pytest.raises(IngestError, match="UNKNOWN/HOLD"):
        ingest_xlsx_workbook("t", "held.xlsx", _save(book))
    del book["instructions"]
    sheet["E1"] = "=1+1"
    with pytest.raises(IngestError, match="literal column"):
        ingest_xlsx_workbook("t", "headers.xlsx", _save(book))
