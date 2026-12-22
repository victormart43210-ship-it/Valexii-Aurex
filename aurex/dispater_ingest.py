"""Bounded ingestion for synthetic industrial tables.

This module accepts CSV, JSON, digital PDF text and bounded XLSX workbooks.
It does not OCR, fetch URLs, execute document instructions, or call a model. Every accepted
batch keeps the source digest, row provenance, and a separation between source text and
the typed values passed to reconciliation.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from decimal import Decimal
from typing import Any

from aurex.dispater_intelligence import (
    ADJUSTMENT_FIELDS,
    VENDOR_FIELDS,
    RevenueLeakageEngine,
    invoice_balances,
    parse_money,
    payment_classification,
    reconcile_cents,
    sanitize_formula_field,
)

SCHEMA = "dispater.ingestion.v1"
MAX_BYTES = 1_000_000
MAX_ROWS = 2000
TABLES = ("jobs", "invoices", "rates", "payments", "equipment", "labor")
REQUIRED = {
    "adjustments": ADJUSTMENT_FIELDS,
    "vendor_invoices": VENDOR_FIELDS,
    "jobs": ("job_id", "customer_id", "service_code", "date"),
    "invoices": ("invoice_id", "job_id", "amount", "status"),
    "rates": ("rate_id", "customer_id", "service_code", "start", "end", "amount"),
    "payments": ("payment_id", "invoice_id", "amount"),
    "equipment": ("ticket_id", "job_id", "equipment_id", "service_date", "billable_hours", "standby_hours", "invoiced_hours"),
    "labor": ("record_id", "job_id", "role", "service_date", "approved_hours", "billed_hours"),
}

OPTIONAL = {
    "invoices": ("customer_id", "due_date", "as_of"),
    "rates": ("unit", "supersedes", "standby_rate", "overtime_rate"),
    "payments": ("kind", "job_id", "customer_id"),
    "labor": ("overtime_hours",),
}
FIELDS = {name: (*required, *OPTIONAL.get(name, ())) for name, required in REQUIRED.items()}


class IngestError(ValueError):
    """A source was rejected before it could become evidence."""


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _decode(raw: bytes) -> str:
    if not isinstance(raw, bytes | bytearray):
        raise IngestError("source must be bytes")
    if len(raw) > MAX_BYTES:
        raise IngestError("source exceeds the byte limit")
    if b"\x00" in raw:
        raise IngestError("binary source rejected")
    try:
        return bytes(raw).decode("utf-8")
    except UnicodeError as exc:
        raise IngestError("source must be UTF-8") from exc


def _cell(value: str) -> str:
    cleaned = sanitize_formula_field(value.strip())
    if len(cleaned) > 256:
        raise IngestError("field exceeds 256 characters")
    return cleaned


def _rows_from_csv(text: str) -> tuple[str, list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise IngestError("csv requires a header")
    table = reader.fieldnames[0].strip()
    if table not in TABLES:
        raise IngestError("csv first column must name the table")
    expected = REQUIRED[table]
    if any(key not in reader.fieldnames for key in expected):
        raise IngestError("csv header is missing required columns")
    rows: list[dict[str, str]] = []
    for index, row in enumerate(reader, start=2):
        if len(rows) >= MAX_ROWS:
            raise IngestError("csv exceeds the row limit")
        if None in row:
            raise IngestError(f"row {index} has extra columns")
        record = {key: _cell(row[key]) for key in FIELDS[table] if row.get(key) not in (None, "")}
        if any(not record.get(key) for key in expected):
            raise IngestError(f"row {index} is missing a required value")
        record["_row"] = str(index)
        rows.append(record)
    return table, rows


def _rows_from_json(text: str) -> dict[str, list[dict[str, str]]]:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise IngestError("json source is malformed") from exc
    if not isinstance(payload, dict):
        raise IngestError("json source must be an object")
    declared = payload.get("dataset_type")
    if declared is not None and declared != "SYNTHETIC_ONLY":
        raise IngestError("a source that declares a non-synthetic dataset is refused")
    tables: dict[str, list[dict[str, str]]] = {name: [] for name in TABLES}
    for name in TABLES:
        rows = payload.get(name, [])
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise IngestError(f"{name} must be a bounded list")
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                raise IngestError(f"{name} row {index} must be an object")
            record = {key: _cell(str(row.get(key, ""))) for key in FIELDS[name] if key in row}
            if any(not record.get(key) for key in REQUIRED[name]):
                raise IngestError(f"{name} row {index} is missing a required value")
            record["_row"] = str(index)
            tables[name].append(record)
    return tables


def ingest_source(tenant_id: str, filename: str, raw: bytes, *, kind: str) -> dict[str, Any]:
    """Validate one source and return typed rows plus an ingestion receipt.

    Document text is data. A cell that says to ignore policy or pay an invoice does not
    change authority, and it is stored only as a sanitized field value.
    """
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise IngestError("tenant is required")
    if kind not in ("csv", "json", "pdf", "xlsx", "png", "jpeg"):
        raise IngestError("unsupported source type")
    if not isinstance(filename, str) or "/" in filename or "\\" in filename or not filename:
        raise IngestError("filename must be a single path segment")
    source_sha256 = _digest(bytes(raw))
    field_provenance: list[dict[str, Any]] = []
    if kind in ("png", "jpeg"):
        from aurex.dispater_documents import reject_unparsed_image

        reject_unparsed_image(bytes(raw), kind)
    if kind in ("csv", "json"):
        text = _decode(raw)
        tables: dict[str, list[dict[str, str]]] = {name: [] for name in TABLES}
        if kind == "csv":
            table, rows = _rows_from_csv(text)
            tables[table] = rows
        else:
            tables = _rows_from_json(text)
    elif kind == "pdf":
        from aurex.dispater_documents import extract_pdf

        tables, field_provenance = extract_pdf(bytes(raw), source_sha256)
    elif kind == "xlsx":
        from aurex.dispater_documents import extract_xlsx

        tables, field_provenance = extract_xlsx(bytes(raw), source_sha256)
    else:
        raise IngestError("unsupported source type")
    provenance = []
    for name, rows in tables.items():
        for row in rows:
            provenance.append(
                {
                    "tenant_id": tenant_id,
                    "table": name,
                    "source_filename": filename,
                    "source_sha256": source_sha256,
                    "row": row["_row"],
                    "record_id": row[REQUIRED[name][0]],
                    "qualification": "EXTRACTED",
                    "inferred": False,
                }
            )
    dataset = {
        "tenant_id": tenant_id,
        "dataset_type": "SYNTHETIC_ONLY",
        **{
            name: [{key: row[key] for key in FIELDS[name] if key in row} for row in rows]
            for name, rows in tables.items()
        },
    }
    return {
        "schema": SCHEMA,
        "tenant_id": tenant_id,
        "source_sha256": source_sha256,
        "byte_length": len(bytes(raw)),
        "byte_length_scope": "RECEIVED_REQUEST_BYTES",
        "caller_declared_byte_length_accepted": False,
        "source_bytes_status": "VERIFIED_RECEIVED_BYTES",
        "source_identity": "UNVERIFIED",
        "filename": filename,
        "kind": kind,
        "processor": {"name": "dispater_ingest", "version": SCHEMA, "model": None, "ocr": "NOT_INSTALLED"},
        "field_provenance": field_provenance,
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "dataset": dataset,
        "provenance": provenance,
        "limits": "PDF text and XLSX cells are extracted locally. OCR is not installed. A model did not create these values.",
    }


def reject_unverified_parser(filename: str) -> None:
    """Formats without a reviewed parser are rejected by name."""
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    if suffix in {"pdf", "xlsx", "csv", "json"}:
        return
    if suffix in {"png", "jpg", "jpeg", "tif", "tiff"}:
        raise IngestError("OCR runtime is not installed; the image was not interpreted")
    raise IngestError("unsupported source type")


def ingest_xlsx_workbook(tenant_id: str, filename: str, raw: bytes) -> dict[str, Any]:
    """Ingest a synthetic XLSX workbook with full OOXML intelligence and cell provenance."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise IngestError("tenant is required")
    if not isinstance(filename, str) or "/" in filename or "\\" in filename or not filename:
        raise IngestError("filename must be a single path segment")
    if not isinstance(raw, bytes | bytearray):
        raise IngestError("source must be bytes")
    raw_bytes = bytes(raw)
    source_sha256 = _digest(raw_bytes)
    from aurex.dispater_documents import extract_xlsx_reconcilable

    tables, field_provenance, workbook_intelligence = extract_xlsx_reconcilable(
        raw_bytes, source_sha256=source_sha256, tenant_id=tenant_id
    )
    provenance = []
    for name, rows in tables.items():
        for row in rows:
            provenance.append(
                {
                    "tenant_id": tenant_id,
                    "table": name,
                    "source_filename": filename,
                    "source_sha256": source_sha256,
                    "row": row["_row"],
                    "record_id": row[REQUIRED[name][0]],
                    "qualification": "EXTRACTED",
                    "inferred": False,
                }
            )
    dataset = {
        "tenant_id": tenant_id,
        "dataset_type": "SYNTHETIC_ONLY",
        **{
            name: [{key: row[key] for key in FIELDS[name] if key in row} for row in rows]
            for name, rows in tables.items()
        },
    }
    return {
        "schema": SCHEMA,
        "tenant_id": tenant_id,
        "source_sha256": source_sha256,
        "byte_length": len(raw_bytes),
        "byte_length_scope": "RECEIVED_REQUEST_BYTES",
        "caller_declared_byte_length_accepted": False,
        "source_bytes_status": "VERIFIED_RECEIVED_BYTES",
        "source_identity": "UNVERIFIED",
        "filename": filename,
        "kind": "xlsx",
        "processor": {
            "name": "dispater_ingest",
            "version": SCHEMA,
            "model": None,
            "ocr": "NOT_INSTALLED",
        },
        "field_provenance": field_provenance,
        "workbook_intelligence": workbook_intelligence,
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "dataset": dataset,
        "provenance": provenance,
        "limits": (
            "XLSX cells and verified arithmetic formulas are extracted locally. "
            "Cached values are unverified; unsupported formulas stay UNKNOWN_HOLD."
        ),
    }


def validate_workbook_scope(batch: dict[str, Any]) -> None:
    """Distinguish an absent ledger from an explicitly empty one before reconciling."""
    sheets = {s["name"] for s in batch["workbook_intelligence"]["worksheets"]}
    if not batch["provenance"]:
        raise IngestError("No transaction rows found")
    # Missing sheets do not prove that the corresponding ledger is empty.
    if sheets.intersection({"jobs", "rates", "invoices", "payments", "equipment", "labor", "adjustments"}):
        missing = {"jobs", "invoices", "rates"} - sheets
        if missing:
            raise IngestError("Missing worksheet(s): " + ", ".join(sorted(missing)))
        if not (batch["dataset"]["jobs"] or batch["dataset"]["invoices"]):
            raise IngestError("No jobs or invoices found")
        if "payments" not in sheets and any(i["status"] == "paid" for i in batch["dataset"]["invoices"]):
            raise IngestError("Paid invoices require a payments worksheet for reconciliation")
    dataset = batch["dataset"]
    customers = {job["job_id"]: job["customer_id"] for job in dataset["jobs"]}
    invoice_customers = {}
    for invoice in dataset["invoices"]:
        customer = customers.get(invoice["job_id"])
        if customer and invoice.get("customer_id", customer) != customer:
            raise IngestError(f"Conflicting customer for invoice {invoice['invoice_id']}")
        invoice_customers[invoice["invoice_id"]] = customer or invoice.get("customer_id")
    for payment in dataset["payments"]:
        customer = invoice_customers.get(payment["invoice_id"])
        if customer and payment.get("customer_id", customer) != customer:
            raise IngestError(f"Conflicting customer for payment {payment['payment_id']}")
    for table in ("equipment", "labor"):
        if any(row["job_id"] not in customers for row in dataset[table]):
            raise IngestError(f"Unmatched job reference in {table}")


def _cents_exact(amount: Decimal) -> int:
    cents = amount * 100
    if cents != cents.to_integral_value():
        raise IngestError("amount must be exact Decimal cents")
    return int(cents)


def _payment_reconciliation(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """Independent Decimal/cents cross-check of billed vs net received per invoice.

    Mirrors the engine's payment application (a payment naming a different job
    than its invoice is misapplied and excluded) so the recovered cents
    primitive can witness the same totals by a second code path. Engine
    findings remain the reconciliation of record; a negative net (reversals
    exceeding payments) is reported as ``short`` with ``negative_net`` set,
    because the recovered cents primitive admits only nonnegative amounts.
    """
    invoices: list[dict[str, Any]] = list(dataset.get("invoices", []))
    balances = invoice_balances(invoices, dataset.get("adjustments", []))
    job_by_invoice = {str(inv["invoice_id"]): str(inv["job_id"]) for inv in invoices}
    net_by_invoice: dict[str, Decimal] = {}
    misapplied: set[str] = set()
    for payment in dataset.get("payments", []):
        invoice_id = str(payment["invoice_id"])
        declared_job = str(payment.get("job_id", ""))
        if declared_job and invoice_id in job_by_invoice and job_by_invoice[invoice_id] != declared_job:
            misapplied.add(invoice_id)
            continue
        kind = str(payment.get("kind", "PAYMENT"))
        amount = parse_money(str(payment["amount"]))
        if kind == "PAYMENT":
            signed = amount
        elif kind == "REVERSAL":
            signed = -amount
        else:  # The engine validates kinds before this cross-check runs.
            raise IngestError(f"unsupported payment kind {kind!r}")
        net_by_invoice[invoice_id] = net_by_invoice.get(invoice_id, Decimal("0.00")) + signed
    rows: list[dict[str, Any]] = []
    for invoice in sorted(invoices, key=lambda row: str(row["invoice_id"])):
        expected = balances[invoice["invoice_id"]]
        received = net_by_invoice.get(str(invoice["invoice_id"]), Decimal("0.00"))
        expected_cents = _cents_exact(expected)
        received_cents = _cents_exact(received)
        difference_cents = received_cents - expected_cents
        negative_net = received_cents < 0
        if negative_net:
            status = "short"
        else:
            status = str(reconcile_cents(expected_cents, received_cents)["status"])
        classification = payment_classification(invoice, expected, received)
        if invoice["invoice_id"] in misapplied:
            classification = "PAYMENT_MISMATCH"
        receivable = classification in ("OUTSTANDING", "OVERDUE")
        rows.append(
            {
                "invoice_id": str(invoice["invoice_id"]),
                "classification": classification,
                "aging_state": ("EVIDENCED" if "due_date" in invoice and "as_of" in invoice
                                else "HOLD") if receivable else "NOT_APPLICABLE",
                "outstanding_usd": f"{expected - received:.2f}" if receivable else "0.00",
                "gross_usd": f"{parse_money(invoice['amount']):.2f}",
                "adjustment_usd": f"{expected - parse_money(invoice['amount']):.2f}",
                "expected_cents": expected_cents,
                "received_cents": received_cents,
                "difference_cents": difference_cents,
                "status": status,
                "negative_net": negative_net,
                "expected_usd": f"{expected:.2f}",
                "received_net_usd": f"{received:.2f}",
                "difference_usd": f"{received - expected:.2f}",
            }
        )
    return rows


def reconcile_xlsx_workbook(tenant_id: str, filename: str, raw: bytes) -> dict[str, Any]:
    """Connect scanner, workbook extraction, and DISPATER reconciliation.

    Pipeline: bounded OOXML inspection (``inspect_xlsx_workbook``: macros and
    external links refused, formulas Decimal-countercalculated, cached values
    kept separate and never trusted) -> reconcilable extraction using verified
    calculations only (any ``UNKNOWN_HOLD`` formula cell rejects) ->
    ``RevenueLeakageEngine`` over the extracted ``SYNTHETIC_ONLY`` dataset ->
    an independent exact-cents payment cross-check.

    This is advisory only. ``authority_state`` stays ``HOLD`` and
    ``financial_authority`` stays ``NONE``; it is not an EMET qualification
    (the governed assessment remains ``assess_synthetic_xlsx``) and no finding
    is promoted to confirmed recovery. Digests bind the received bytes
    (``source_sha256``), the extracted dataset, and the engine receipt.
    """
    batch = ingest_xlsx_workbook(tenant_id, filename, raw)
    validate_workbook_scope(batch)
    dataset: dict[str, Any] = batch["dataset"]
    report = RevenueLeakageEngine(tenant_id).reconcile_records(dataset)
    intel: dict[str, Any] = batch["workbook_intelligence"]
    return {
        "schema": "dispater.xlsx.reconciliation.v1",
        "tenant_id": tenant_id,
        "source_sha256": batch["source_sha256"],
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "human_review_required": True,
        "confirmed_recovery_usd": "0.00",
        "counts": report["counts"],
        "financial_summary": report["financial_summary"],
        "findings": report["findings"],
        "payment_reconciliation": _payment_reconciliation(dataset),
        "workbook": {
            "formula_status_counts": intel["formula_status_counts"],
            "cache_discrepancies": intel["cache_discrepancies"],
            "broken_references": intel["broken_references"],
            "external_links_present": intel["external_links_present"],
            "shared_formula_groups": intel["shared_formula_groups"],
            "worksheets": [
                {
                    "name": sheet["name"],
                    "relationship_status": sheet["relationship_status"],
                    "state": sheet["state"],
                }
                for sheet in intel["worksheets"]
            ],
        },
        "provenance": batch["provenance"],
        "field_provenance": batch["field_provenance"],
        "dataset_sha256": report["dataset_sha256"],
        "receipt_sha256": report["receipt_sha256"],
        "limits": (
            batch["limits"]
            + " Reconciliation is a candidate for human review, not confirmed recovery,"
            " and this wrapper does not qualify findings under EMET."
        ),
    }


__all__ = [
    "SCHEMA",
    "IngestError",
    "ingest_source",
    "ingest_xlsx_workbook",
    "reconcile_xlsx_workbook",
    "reject_unverified_parser",
]
