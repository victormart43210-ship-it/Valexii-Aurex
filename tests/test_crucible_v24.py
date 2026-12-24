"""OPERATION CRUCIBLE (V24) — Business-Financial Forensic REA & Dirty Oilfield Gauntlet.

Runnable directly with stdlib Python:
    python3 -W always tests/test_crucible_v24.py
And discoverable by pytest on host .venv-med:
    pytest -q tests/test_crucible_v24.py

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface. Product: DISPATER.
- Pure Decimal / exact integer cents arithmetic (zero binary float math).
- Independent ground-truth generator lives strictly in this test module (never imported by aurex/).
- UNKNOWN / UNAVAILABLE never defaults to PASS.
- confirmed_recovery_usd == "0.00", financial_authority == "NONE", PRODUCTION == "HOLD".
"""

from __future__ import annotations

import ast
import io
import json
import random
import sys
import time
import tracemalloc
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_duckdb_reconcile import (  # noqa: E402
    DuckDBReconcileError,
    cents_to_usd,
    run_business_forensic_rea,
)
from aurex.audit_self_rea_scanner import verify_approved_module_manifest  # noqa: E402
from aurex.intake_reconstruction import (  # noqa: E402
    canonical_digest,
    normalize_ocr_text,
    parse_dirty_csv_records,
    parse_dirty_currency_cents,
    parse_dirty_date,
    parse_dirty_xlsx_workbook,
)


def _assert_raises(exc_type: type[BaseException], fn: Any, *args: Any, match: str = "", **kwargs: Any) -> BaseException:
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        if match and match not in str(exc):
            raise AssertionError(f"Expected {match!r} in {str(exc)!r}") from exc
        return exc
    raise AssertionError(f"Expected {exc_type.__name__} to be raised")


def _build_ooxml_zip(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            raw = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(name, raw)
    return buf.getvalue()


def _base_xlsx_files(
    *,
    extra_files: dict[str, bytes | str] | None = None,
    content_types_extra: str = "",
    wb_rels_extra: str = "",
    sheets_xml: dict[str, str] | None = None,
    sheet_defs: list[tuple[str, str, str, str]] | None = None,
    shared_strings: list[str] | None = None,
) -> dict[str, bytes | str]:
    defs = sheet_defs or [("rId1", "1", "Tickets", "visible")]
    ss = shared_strings or []
    files: dict[str, bytes | str] = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f"{content_types_extra}"
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            + "".join(
                f'<sheet name="{name}" sheetId="{sid}" state="{state}" r:id="{rid}"/>'
                for rid, sid, name, state in defs
            )
            + "</sheets></workbook>"
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="{rid}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="worksheets/sheet{i}.xml"/>'
                for i, (rid, _sid, _name, _state) in enumerate(defs, start=1)
            )
            + wb_rels_extra
            + "</Relationships>"
        ),
    }
    if ss:
        files["xl/sharedStrings.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            + "".join(f"<si><t>{s}</t></si>" for s in ss)
            + "</sst>"
        )
    if sheets_xml:
        files.update(sheets_xml)
    else:
        files["xl/worksheets/sheet1.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>ticket_id</t></is></c></row></sheetData>'
            "</worksheet>"
        )
    if extra_files:
        files.update(extra_files)
    return files


def generate_crucible_fixture(ticket_count: int, *, seed: int = 20261224, tenant_id: str = "TENANT-CRUCIBLE-A") -> tuple[dict[str, Any], dict[str, Any]]:
    """Independent deterministic oilfield fixture generator + separate ground-truth manifest.

    Ground truth is computed directly during planting and NEVER passed into the REA engine.
    """
    rng = random.Random(seed + ticket_count)
    base_day = date(2026, 1, 5)
    declared_ccs = ["CC-100", "CC-200"]
    shadow_cc = "CC-SHADOW-99"
    vendors = [
        ("Iron Bend Rentals LLC", "IRONBEND"),
        ("Mesa Ridge Drilling Co.", "MESARIDGE"),
        ("Canyon Vacuum Services Inc", "CANYONVACUUM"),
    ]
    wells = [f"WELL-{i:03d}" for i in range(1, 13)]
    crews = [f"CREW-{i:02d}" for i in range(1, 7)]
    equipment = [f"EQ-{i:03d}" for i in range(1, 21)]

    dispatches: list[dict[str, Any]] = []
    tickets: list[dict[str, Any]] = []
    approvals: list[dict[str, Any]] = []
    invoices: list[dict[str, Any]] = []
    payments: list[dict[str, Any]] = []
    rate_cards: list[dict[str, Any]] = [
        {
            "rate_id": "RC-IB-PUMP",
            "tenant_id": tenant_id,
            "vendor_name": "Iron Bend Rentals LLC",
            "service_code": "PUMP-2500",
            "contracted_rate_usd": "200.00",
            "effective_start": "2026-01-01",
            "effective_end": "2026-12-31",
        },
        {
            "rate_id": "RC-MR-DRILL",
            "tenant_id": tenant_id,
            "vendor_name": "Mesa Ridge Drilling Co.",
            "service_code": "DRILL-675",
            "contracted_rate_usd": "150.00",
            "effective_start": "2026-01-01",
            "effective_end": "2026-12-31",
        },
        {
            "rate_id": "RC-CV-VAC",
            "tenant_id": tenant_id,
            "vendor_name": "Canyon Vacuum Services Inc",
            "service_code": "VAC-130",
            "contracted_rate_usd": "100.00",
            "effective_start": "2026-01-01",
            "effective_end": "2026-12-31",
        },
    ]

    # Independent ground-truth tallies (exact integer cents)
    gt_ticket_billed_cents = 0
    gt_unbilled_cents = 0
    gt_rate_variance_cents = 0
    gt_mob_without_ticket: list[str] = []
    gt_ticket_without_invoice: list[str] = []
    gt_invoice_without_approval: list[str] = []
    gt_duplicate_invoices: list[str] = []
    gt_duplicate_payments: list[str] = []
    gt_orphan_invoices: list[str] = []
    gt_orphan_payments: list[str] = []
    gt_non_usd_invoices: list[str] = []

    for i in range(1, ticket_count + 1):
        vendor_name, _vkey = vendors[i % len(vendors)]
        if i % 10 == 0 and vendor_name == "Iron Bend Rentals LLC":
            vendor_name = "  iron bend  rental, inc. "  # OCR/legal-suffix alias
        svc_code, base_rate_c = (
            ("PUMP-2500", 20000) if _vkey == "IRONBEND"
            else ("DRILL-675", 15000) if _vkey == "MESARIDGE"
            else ("VAC-130", 10000)
        )
        well = wells[i % len(wells)]
        crew = crews[i % len(crews)]
        equip = f"EQ-BASE-{i:04d}"  # Unique by default so only planted overlaps trigger
        d_date = base_day + timedelta(days=(i * 180) // ticket_count)
        tk_date = d_date + timedelta(days=1)
        # Deliberate bottleneck in ticket_to_approval (20 days vs 1-3 elsewhere)
        app_lag = 20 if i % 4 == 0 else rng.randint(2, 4)
        app_date = tk_date + timedelta(days=app_lag)
        inv_date = app_date + timedelta(days=2)
        pay_date = inv_date + timedelta(days=5)

        did = f"DSP-{i:04d}"
        tid_code = f"TK-{i:04d}"
        inv_id = f"INV-{i:04d}"
        pay_id = f"PAY-{i:04d}"
        cc = shadow_cc if (i == 1 or i == 17) else declared_ccs[i % len(declared_ccs)]

        dispatches.append({
            "dispatch_id": did,
            "tenant_id": tenant_id,
            "well_id": well,
            "crew_id": crew,
            "equipment_id": equip,
            "vendor_name": vendor_name,
            "service_code": svc_code,
            "cost_center": cc,
            "dispatch_date": d_date.isoformat(),
            "mobilization_amount_usd": "250.00",
        })

        bill_hours = 10
        stby_hours = 1 if i % 3 != 0 else 2
        rate_c = base_rate_c
        # Plant chronological price creep on late IRONBEND tickets (+20%)
        if _vkey == "IRONBEND" and i > (ticket_count * 7) // 10:
            rate_c = 24000
            gt_rate_variance_cents += (rate_c - base_rate_c) * bill_hours

        # Plant high standby ratio on CANYONVACUUM
        if _vkey == "CANYONVACUUM":
            stby_hours = 10  # 10 / (10 + 10) = 0.50 >= 0.30

        mob_c = 25000
        total_c = rate_c * bill_hours + mob_c
        gt_ticket_billed_cents += total_c

        tickets.append({
            "ticket_id": tid_code,
            "tenant_id": tenant_id,
            "dispatch_id": did,
            "well_id": well,
            "crew_id": crew,
            "equipment_id": equip,
            "vendor_name": vendor_name,
            "service_code": svc_code,
            "cost_center": cc,
            "service_date": tk_date.isoformat(),
            "submitted_date": tk_date.isoformat(),
            "rental_start": tk_date.isoformat(),
            "rental_end": (tk_date + timedelta(days=1)).isoformat(),
            "billable_hours": f"{bill_hours}.00",
            "standby_hours": f"{stby_hours}.00",
            "mobilization_amount_usd": cents_to_usd(mob_c),
            "rate_usd": cents_to_usd(rate_c),
            "total_amount_usd": cents_to_usd(total_c),
            "status": "ACTIVE",
        })

        # Plant ticket without invoice (item 3 and item 7)
        if i in (3, 7):
            gt_ticket_without_invoice.append(tid_code)
            gt_unbilled_cents += total_c
            continue

        # Plant invoice without approval (PENDING only — item 5)
        if i == 5:
            gt_invoice_without_approval.append(inv_id)
            approvals.append({
                "approval_id": f"APP-{i:04d}-P",
                "tenant_id": tenant_id,
                "invoice_id": inv_id,
                "ticket_id": tid_code,
                "approval_date": app_date.isoformat(),
                "disposition": "PENDING",
            })
        elif i == 11:
            # Plant reject -> resubmit rework loop
            approvals.append({
                "approval_id": f"APP-{i:04d}-R",
                "tenant_id": tenant_id,
                "invoice_id": inv_id,
                "ticket_id": tid_code,
                "approval_date": (app_date - timedelta(days=1)).isoformat(),
                "disposition": "REJECTED",
            })
            approvals.append({
                "approval_id": f"APP-{i:04d}-A",
                "tenant_id": tenant_id,
                "invoice_id": inv_id,
                "ticket_id": tid_code,
                "approval_date": app_date.isoformat(),
                "disposition": "APPROVED",
            })
        else:
            approvals.append({
                "approval_id": f"APP-{i:04d}",
                "tenant_id": tenant_id,
                "invoice_id": inv_id,
                "ticket_id": tid_code,
                "approval_date": app_date.isoformat(),
                "disposition": "APPROVED",
            })

        invoices.append({
            "invoice_id": inv_id,
            "tenant_id": tenant_id,
            "ticket_id": tid_code,
            "vendor_name": vendor_name,
            "invoice_date": inv_date.isoformat(),
            "amount_usd": cents_to_usd(total_c),
            "cost_center": cc,
            "currency": "USD",
        })
        payments.append({
            "payment_id": pay_id,
            "tenant_id": tenant_id,
            "invoice_id": inv_id,
            "vendor_name": vendor_name,
            "payment_date": pay_date.isoformat(),
            "amount_usd": cents_to_usd(total_c),
        })

    # Plant negative-space anomalies explicitly
    # 1. Mobilization without ticket
    dispatches.append({
        "dispatch_id": "DSP-ORPHAN-MOB-1",
        "tenant_id": tenant_id,
        "well_id": wells[0],
        "crew_id": crews[0],
        "equipment_id": "EQ-MOB-999",
        "vendor_name": "Iron Bend Rentals LLC",
        "service_code": "PUMP-2500",
        "cost_center": declared_ccs[0],
        "dispatch_date": "2026-08-01",
        "mobilization_amount_usd": "400.00",
    })
    gt_mob_without_ticket.append("DSP-ORPHAN-MOB-1")

    # 2. Overlapping rental window on EQ-OVERLAP-77 + inverted window on EQ-INVERT-88
    for suf, rs, re_s, d_str in (("A", "2026-09-01", "2026-09-05", "2026-09-01"), ("B", "2026-09-04", "2026-09-08", "2026-09-04")):
        tk = f"TK-OVL-{suf}"
        tickets.append({
            "ticket_id": tk,
            "tenant_id": tenant_id,
            "well_id": wells[1],
            "crew_id": crews[1],
            "equipment_id": "EQ-OVERLAP-77",
            "vendor_name": "Iron Bend Rentals LLC",
            "service_code": "PUMP-OVL",
            "cost_center": declared_ccs[0],
            "service_date": d_str,
            "rental_start": rs,
            "rental_end": re_s,
            "billable_hours": "5.00",
            "standby_hours": "0.00",
            "rate_usd": "200.00",
            "total_amount_usd": "1000.00",
            "status": "ACTIVE",
        })
        gt_ticket_billed_cents += 100000
        gt_unbilled_cents += 100000
        gt_ticket_without_invoice.append(tk)

    tickets.append({
        "ticket_id": "TK-INV-WIN",
        "tenant_id": tenant_id,
        "well_id": wells[2],
        "crew_id": crews[2],
        "equipment_id": "EQ-INVERT-88",
        "vendor_name": "Mesa Ridge Drilling Co.",
        "service_code": "DRILL-675",
        "cost_center": declared_ccs[0],
        "service_date": "2026-09-10",
        "rental_start": "2026-09-12",
        "rental_end": "2026-09-09",
        "billable_hours": "4.00",
        "standby_hours": "0.00",
        "rate_usd": "150.00",
        "total_amount_usd": "600.00",
        "status": "ACTIVE",
    })
    gt_ticket_billed_cents += 60000
    gt_unbilled_cents += 60000
    gt_ticket_without_invoice.append("TK-INV-WIN")

    # 3. Duplicate invoice & duplicate payment
    dup_ref_inv = invoices[0]
    invoices.append({**dup_ref_inv, "invoice_id": "INV-DUP-01"})
    gt_duplicate_invoices.append("INV-DUP-01")
    gt_invoice_without_approval.append("INV-DUP-01")  # Duplicate excluded before approval check
    dup_ref_pay = payments[0]
    payments.append({**dup_ref_pay, "payment_id": "PAY-DUP-01"})
    gt_duplicate_payments.append("PAY-DUP-01")

    # 4. Orphan invoice & orphan payment
    invoices.append({
        "invoice_id": "INV-ORPHAN-01",
        "tenant_id": tenant_id,
        "ticket_id": "TK-DOES-NOT-EXIST",
        "vendor_name": "Mesa Ridge Drilling Co.",
        "invoice_date": "2026-09-15",
        "amount_usd": "777.00",
        "cost_center": declared_ccs[0],
        "currency": "USD",
    })
    gt_orphan_invoices.append("INV-ORPHAN-01")
    payments.append({
        "payment_id": "PAY-ORPHAN-01",
        "tenant_id": tenant_id,
        "invoice_id": "INV-DOES-NOT-EXIST",
        "vendor_name": "Mesa Ridge Drilling Co.",
        "payment_date": "2026-09-16",
        "amount_usd": "555.00",
    })
    gt_orphan_payments.append("PAY-ORPHAN-01")

    # 5. Split-payment masking: 3 x $4,200.00 = $12,600.00 in 4 days (< $10,000 each)
    for k, d_off in enumerate((0, 2, 4), start=1):
        payments.append({
            "payment_id": f"PAY-SPLIT-{k}",
            "tenant_id": tenant_id,
            "invoice_id": "INV-SPLIT-GHOST",
            "vendor_name": "Split Mask Vendor LLC",
            "payment_date": (date(2026, 10, 1) + timedelta(days=d_off)).isoformat(),
            "amount_usd": "4200.00",
        })
        gt_orphan_payments.append(f"PAY-SPLIT-{k}")

    # 6. Non-USD quarantined invoice
    invoices.append({
        "invoice_id": "INV-EUR-01",
        "tenant_id": tenant_id,
        "ticket_id": "TK-0001",
        "vendor_name": "Mesa Ridge Drilling Co.",
        "invoice_date": "2026-10-05",
        "amount_usd": "EUR 900.00",
        "currency": "EUR",
    })
    gt_non_usd_invoices.append("INV-EUR-01")

    records = {
        "cost_centers": declared_ccs,
        "dispatches": dispatches,
        "tickets": tickets,
        "approvals": approvals,
        "invoices": invoices,
        "payments": payments,
        "rate_cards": rate_cards,
    }
    ground_truth = {
        "schema": "valexii.crucible_v24.ground_truth.v1",
        "ticket_count_base": ticket_count,
        "shadow_cost_center": shadow_cc,
        "bottleneck_stage": "ticket_to_approval",
        "standby_alert_vendor": "CANYONVACUUM",
        "price_creep_vendor": "IRONBEND",
        "expected_ticket_billed_usd": cents_to_usd(gt_ticket_billed_cents),
        "expected_unbilled_usd": cents_to_usd(gt_unbilled_cents),
        "expected_rate_variance_usd": cents_to_usd(gt_rate_variance_cents),
        "expected_mob_without_ticket": sorted(gt_mob_without_ticket),
        "expected_ticket_without_invoice": sorted(gt_ticket_without_invoice),
        "expected_orphan_invoices": sorted(gt_orphan_invoices),
        "expected_orphan_payments": sorted(gt_orphan_payments),
        "expected_duplicate_invoices": sorted(gt_duplicate_invoices),
        "expected_duplicate_payments": sorted(gt_duplicate_payments),
        "expected_split_payment_ids": ["PAY-SPLIT-1", "PAY-SPLIT-2", "PAY-SPLIT-3"],
        "expected_non_usd_invoices": sorted(gt_non_usd_invoices),
        "expected_overlapping_equipment": "EQ-OVERLAP-77",
        "expected_inverted_ticket": "TK-INV-WIN",
    }
    ground_truth["manifest_sha256"] = canonical_digest(ground_truth)
    return records, ground_truth


# =============================================================================
# Test Cases
# =============================================================================


def test_v24_dirty_csv_formula_injection_blocked_and_neutralized() -> None:
    payloads = [
        "=CMD|' /C calc'!A0",
        "+1+1",
        "-2+3",
        "@SUM(A1:A2)",
        "\t=1+1",
        "\r=1+1",
        "   =HYPERLINK('http://evil.invalid')",
    ]
    rows = ["ticket_id,vendor,amount"]
    for i, bad in enumerate(payloads, start=1):
        escaped = bad.replace('"', '""')
        rows.append(f'TK-{i},"{escaped}",100.00')
    # Legitimate negative credit in declared numeric field must pass
    rows.append("TK-CRED,Clean Vendor,-450.00")
    csv_bytes = ("\r\n".join(rows) + "\r\n").encode("utf-8")

    blocked = parse_dirty_csv_records(
        csv_bytes,
        tenant_id="TENANT-SEC",
        table_name="tickets",
        required_headers=("ticket_id", "vendor", "amount"),
        numeric_fields=("amount",),
        formula_mode="block",
    )
    assert len(blocked["records"]) == 1
    assert blocked["records"][0]["ticket_id"] == "TK-CRED"
    assert blocked["records"][0]["amount"] == "-450.00"
    assert len(blocked["quarantined_rows"]) == len(payloads)
    assert all(q["reason"] == "FORMULA_INJECTION_BLOCKED" for q in blocked["quarantined_rows"])

    neutral = parse_dirty_csv_records(
        csv_bytes,
        tenant_id="TENANT-SEC",
        table_name="tickets",
        required_headers=("ticket_id", "vendor", "amount"),
        numeric_fields=("amount",),
        formula_mode="neutralize",
    )
    assert len(neutral["records"]) == len(payloads) + 1
    for rec in neutral["records"][: len(payloads)]:
        assert rec["vendor"].startswith("'")
        assert rec["_provenance"]["raw_values"]["vendor"] != rec["vendor"]

    # Header formula injection hard-fails
    _assert_raises(
        ValueError,
        parse_dirty_csv_records,
        b"=BAD,vendor\n1,ok\n",
        tenant_id="TENANT-SEC",
        table_name="tickets",
        match="FORMULA_INJECTION_BLOCKED",
    )


def test_v24_dirty_xlsx_blocks_macros_external_links_xxe_and_traversal() -> None:
    cases = [
        ("vba_bin", _base_xlsx_files(extra_files={"xl/vbaProject.bin": b"\xd0\xcf\x11\xe0"}), "XLSX_MACRO_PAYLOAD_BLOCKED"),
        ("vba_xml", _base_xlsx_files(extra_files={"xl/vbaData.xml": "<vba/>"}), "XLSX_MACRO_PAYLOAD_BLOCKED"),
        (
            "macro_ct",
            _base_xlsx_files(
                content_types_extra='<Override PartName="/xl/workbook.xml" ContentType="application/vnd.ms-excel.sheet.macroEnabled.main+xml"/>'
            ),
            "XLSX_MACRO_PAYLOAD_BLOCKED",
        ),
        (
            "external_part",
            _base_xlsx_files(extra_files={"xl/externalLinks/externalLink1.xml": "<externalLink/>"}),
            "XLSX_EXTERNAL_LINK_BLOCKED",
        ),
        (
            "external_rel",
            _base_xlsx_files(
                wb_rels_extra='<Relationship Id="rId9" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.invalid" TargetMode="External"/>'
            ),
            "XLSX_EXTERNAL_LINK_BLOCKED",
        ),
        (
            "external_formula",
            _base_xlsx_files(
                sheets_xml={
                    "xl/worksheets/sheet1.xml": (
                        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                        '<row r="1"><c r="A1"><f>[OtherBook.xlsx]Sheet1!A1</f><v>42</v></c></row>'
                        "</sheetData></worksheet>"
                    )
                }
            ),
            "XLSX_EXTERNAL_LINK_BLOCKED",
        ),
        (
            "webservice_formula",
            _base_xlsx_files(
                sheets_xml={
                    "xl/worksheets/sheet1.xml": (
                        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                        '<row r="1"><c r="A1"><f>WEBSERVICE("http://example.invalid")</f><v>x</v></c></row>'
                        "</sheetData></worksheet>"
                    )
                }
            ),
            "XLSX_EXTERNAL_LINK_BLOCKED",
        ),
        (
            "xxe_doctype",
            _base_xlsx_files(
                sheets_xml={
                    "xl/worksheets/sheet1.xml": '<!DOCTYPE x [<!ENTITY a "b">]><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>'
                }
            ),
            "XLSX_UNSAFE_XML_BLOCKED",
        ),
        (
            "zip_traversal",
            _base_xlsx_files(extra_files={"../escape.xml": "<bad/>"}),
            "XLSX_ZIP_PATH_TRAVERSAL_BLOCKED",
        ),
    ]
    for label, files, expected_code in cases:
        raw = _build_ooxml_zip(files)
        _assert_raises(ValueError, parse_dirty_xlsx_workbook, raw, tenant_id="TENANT-SEC", match=expected_code)

    # Duplicate case-colliding zip entry
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", "<workbook/>")
        zf.writestr("xl/WORKBOOK.xml", "<workbook/>")
    _assert_raises(ValueError, parse_dirty_xlsx_workbook, buf.getvalue(), tenant_id="TENANT-SEC", match="XLSX_DUPLICATE_ZIP_ENTRY")


def test_v24_dirty_xlsx_multisheet_merged_hidden_cached_formulas() -> None:
    files = _base_xlsx_files(
        sheet_defs=[
            ("rId1", "1", "Tickets", "visible"),
            ("rId2", "2", "HiddenRates", "hidden"),
            ("rId3", "3", "SecretAdjust", "veryHidden"),
        ],
        shared_strings=["well_id", "ticket_id", "amount", "notes", "WELL-01", "TK-1", "TK-2", "=CMD|calc"],
        sheets_xml={
            "xl/worksheets/sheet1.xml": (
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                "<sheetData>"
                '<row r="1">'
                '<c r="A1" t="s"><v>0</v></c>'
                '<c r="B1" t="s"><v>1</v></c>'
                '<c r="C1" t="s"><v>2</v></c>'
                '<c r="D1" t="s"><v>3</v></c>'
                "</row>"
                '<row r="2">'
                '<c r="A2" t="s"><v>4</v></c>'
                '<c r="B2" t="s"><v>5</v></c>'
                '<c r="C2"><f>600*2</f><v>1200.00</v></c>'
                '<c r="D2" t="s"><v>7</v></c>'
                "</row>"
                '<row r="3">'
                '<c r="B3" t="s"><v>6</v></c>'
                '<c r="C3"><f>B3*2</f></c>'
                "</row>"
                '<row r="4">'
                '<c r="B4" t="inlineStr"><is><t>TK-3</t></is></c>'
                '<c r="C4" t="e"><f>1/0</f><v>#DIV/0!</v></c>'
                "</row>"
                "</sheetData>"
                '<mergeCells count="1"><mergeCell ref="A2:A3"/></mergeCells>'
                "</worksheet>"
            ),
            "xl/worksheets/sheet2.xml": (
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="inlineStr"><is><t>rate</t></is></c></row>'
                '<row r="2"><c r="A2"><v>200.00</v></c></row>'
                "</sheetData></worksheet>"
            ),
            "xl/worksheets/sheet3.xml": (
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
                '<row r="1"><c r="A1" t="inlineStr"><is><t>adj</t></is></c></row>'
                "</sheetData></worksheet>"
            ),
        },
    )
    raw = _build_ooxml_zip(files)
    parsed = parse_dirty_xlsx_workbook(raw, tenant_id="TENANT-X", formula_mode="block")
    assert parsed["formulas_evaluated"] is False
    assert parsed["financial_authority"] == "NONE"
    assert sorted(parsed["hidden_sheets"]) == ["HiddenRates", "SecretAdjust"]
    by_name = {s["name"]: s for s in parsed["sheets"]}
    assert by_name["HiddenRates"]["visibility_status"] == "HIDDEN_SHEET_FLAGGED"
    assert by_name["SecretAdjust"]["visibility_status"] == "VERY_HIDDEN_SHEET_FLAGGED"

    # Merged cell propagated with exact anchor provenance
    t_rows = by_name["Tickets"]["rows"]
    assert t_rows[1]["well_id"] == "WELL-01"
    assert t_rows[1]["_provenance"]["cells"]["well_id"]["merged_from"] == "Tickets!A2"
    # Cached formula stays CACHED_UNVERIFIED (never promoted to VERIFIED)
    assert t_rows[0]["_provenance"]["cells"]["amount"]["status"] == "CACHED_UNVERIFIED"
    assert t_rows[0]["_provenance"]["cells"]["amount"]["formula_text"] == "600*2"
    # Formula injection string cell blocked
    assert t_rows[0]["_provenance"]["cells"]["notes"]["status"] == "FORMULA_INJECTION_BLOCKED"
    assert t_rows[0]["notes"] == ""
    # Missing cached value & #DIV/0! stay UNKNOWN_HOLD
    assert len(parsed["unknown_hold_cells"]) == 2
    assert {c["cell_ref"] for c in parsed["unknown_hold_cells"]} == {"Tickets!C3", "Tickets!C4"}


def test_v24_dirty_dates_currencies_and_ocr_normalization() -> None:
    assert parse_dirty_date("2026-10-14")["iso_date"] == "2026-10-14"
    assert parse_dirty_date("2026.10.14")["iso_date"] == "2026-10-14"
    assert parse_dirty_date("10/24/2026")["iso_date"] == "2026-10-24"
    amb = parse_dirty_date("04/07/2026")
    assert amb["status"] == "PARSED" and amb["ambiguous"] is True
    assert parse_dirty_date("14-Oct-2026")["iso_date"] == "2026-10-14"
    assert parse_dirty_date("45567")["status"] == "AMBIGUOUS_EXCEL_SERIAL_DATE_HOLD"
    assert parse_dirty_date("2026-02-30")["status"] == "INVALID_DATE_HOLD"
    assert parse_dirty_date(45567.0)["status"] == "INVALID_DATE_HOLD"
    assert parse_dirty_date(True)["status"] == "INVALID_DATE_HOLD"

    assert parse_dirty_currency_cents("$1,234.56")["cents"] == 123456
    assert parse_dirty_currency_cents("(450.00)")["cents"] == -45000
    assert parse_dirty_currency_cents("USD 1,200.00")["cents"] == 120000
    assert parse_dirty_currency_cents("1.234")["status"] == "SUB_CENT_PRECISION_HOLD"
    assert parse_dirty_currency_cents("EUR 500.00")["status"] == "NON_USD_QUARANTINED"
    assert parse_dirty_currency_cents("€500.00")["status"] == "NON_USD_QUARANTINED"
    assert parse_dirty_currency_cents("CAD 100.00")["status"] == "NON_USD_QUARANTINED"
    assert parse_dirty_currency_cents("=1+2")["status"] == "FORMULA_INJECTION_BLOCKED"
    assert parse_dirty_currency_cents(12.34)["status"] == "INVALID_AMOUNT_HOLD"
    assert parse_dirty_currency_cents(False)["status"] == "INVALID_AMOUNT_HOLD"
    ocr_cur = parse_dirty_currency_cents("S1,2O0.5O", allow_ocr_repair=True)
    assert ocr_cur["cents"] == 120050 and ocr_cur["ocr_corrected"] is True

    ocr_id = normalize_ocr_text("FT-0O1l", kind="id")
    assert ocr_id["normalized"] == "FT-0011" and ocr_id["ocr_corrected"] is True
    v1 = normalize_ocr_text("Iron Bend Rentals LLC", kind="vendor")
    v2 = normalize_ocr_text("  iron bend  rental, inc. ", kind="vendor")
    assert v1["cluster_key"] == v2["cluster_key"] == "IRONBEND"
    assert v1["raw_value"] != v2["raw_value"]


def test_v24_crucible_ground_truth_and_scale_benchmark_100_500_1000() -> None:
    # Separate cold-start initialization (including lazy DuckDB import/lock setup)
    # from steady-state/warm latency budgets so real regressions are still caught.
    warm_records, _ = generate_crucible_fixture(10, tenant_id="TENANT-WARMUP")
    t_cold0 = time.perf_counter()
    warm_report = run_business_forensic_rea(warm_records, tenant_id="TENANT-WARMUP")
    cold_elapsed = time.perf_counter() - t_cold0
    assert warm_report["financial_authority"] == "NONE"
    assert warm_report["compliance_authority"] == "NONE"
    assert warm_report["permitted_effect"] == "NONE"
    assert warm_report["totals"]["confirmed_recovery_usd"] == "0.00"
    assert warm_report["governance_locks"]["PRODUCTION"] == "HOLD"
    if warm_report["duckdb_executed"]:
        assert warm_report["duckdb_status"] == "EXECUTED_LOCKED"
    else:
        assert warm_report["duckdb_status"] == "UNAVAILABLE"
    cold_start_metrics = {
        "tickets": 10,
        "cold_start_elapsed_s": round(cold_elapsed, 4),
        "duckdb_executed": warm_report["duckdb_executed"],
        "duckdb_status": warm_report["duckdb_status"],
        "duckdb_version": warm_report["duckdb_version"],
    }
    print("CRUCIBLE_V24_COLD_START_METRICS=" + json.dumps(cold_start_metrics, sort_keys=True))

    budgets = (
        (100, 1.5, 32.0),
        (500, 4.5, 64.0),  # N4020 host ceiling (observed 3.239s-3.415s with DuckDB 1.5.6)
        (1000, 12.0, 128.0),  # N4020 host ceiling (observed 9.334s with DuckDB 1.5.6)
    )
    metrics_out: list[dict[str, Any]] = []
    for count, max_seconds, max_mib in budgets:
        records, gt = generate_crucible_fixture(count, tenant_id=f"TENANT-SCALE-{count}")
        # Un-instrumented steady-state/warm wall-clock latency (avoids tracemalloc inflation)
        t0 = time.perf_counter()
        report = run_business_forensic_rea(records, tenant_id=f"TENANT-SCALE-{count}")
        elapsed = time.perf_counter() - t0
        # Separate bounded peak-allocation probe
        tracemalloc.start()
        run_business_forensic_rea(records, tenant_id=f"TENANT-SCALE-{count}")
        _cur_b, peak_b = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        peak_mib = peak_b / (1024 * 1024)

        metrics_out.append({
            "tickets": count,
            "elapsed_s": round(elapsed, 4),
            "peak_mib": round(peak_mib, 2),
            "duckdb_status": report["duckdb_status"],
            "reconciliation_status": report["reconciliation_status"],
        })

        # Scale budgets
        assert elapsed < max_seconds, f"{count} tickets took {elapsed:.3f}s > {max_seconds}s"
        assert peak_mib < max_mib, f"{count} tickets used {peak_mib:.2f} MiB > {max_mib} MiB"

        # Governance & authority locks
        assert report["financial_authority"] == "NONE"
        assert report["compliance_authority"] == "NONE"
        assert report["permitted_effect"] == "NONE"
        assert report["totals"]["confirmed_recovery_usd"] == "0.00"
        assert report["governance_locks"]["PRODUCTION"] == "HOLD"
        assert report["report_integrity_status"] == "VERIFIED"

        # Honest DuckDB status (real execution on host, UNAVAILABLE in stdlib sandbox)
        if report["duckdb_executed"]:
            assert report["reconciliation_status"] == "RECONCILED_EXACT_CENTS"
            assert report["duckdb_decimal_mismatches"] == {}
        else:
            assert report["duckdb_status"] == "UNAVAILABLE"

        # Exact Decimal conservation against independent ground-truth manifest
        assert report["totals"]["ticket_billed_usd"] == gt["expected_ticket_billed_usd"]
        assert report["totals"]["unbilled_ticket_exposure_usd"] == gt["expected_unbilled_usd"]
        assert report["totals"]["rate_variance_exposure_usd"] == gt["expected_rate_variance_usd"]

        # Layer 1: shadow org/asset topology
        shadow_ccs = {x["cost_center"] for x in report["topology"]["shadow_cost_centers"]}
        assert gt["shadow_cost_center"] in shadow_ccs
        assert any(a["vendor_cluster"] == "IRONBEND" for a in report["topology"]["ambiguous_vendor_aliases"])

        # Layer 2: bottleneck & rework loops
        assert report["workflow"]["bottleneck_stage"] == gt["bottleneck_stage"]
        assert any(r["kind"] == "REJECT_RESUBMIT_LOOP" for r in report["workflow"]["rework_loops"])

        # Layer 3: standby ratio & price creep
        assert any(s["vendor_cluster"] == gt["standby_alert_vendor"] for s in report["rate_card"]["standby_alerts"])
        assert any(p["vendor_cluster"] == gt["price_creep_vendor"] for p in report["rate_card"]["price_creep_findings"])

        # Layer 4: 100% recall on negative-space anomalies
        ns = report["negative_space"]
        assert sorted(x["dispatch_id"] for x in ns["mobilization_without_ticket"]) == gt["expected_mob_without_ticket"]
        assert sorted(x["ticket_id"] for x in ns["ticket_without_invoice"]) == gt["expected_ticket_without_invoice"]
        assert any(x["invoice_id"] == "INV-0005" for x in ns["invoice_without_approval"])
        assert sorted(x["invoice_id"] for x in ns["orphan_invoices"]) == gt["expected_orphan_invoices"]
        assert sorted(x["payment_id"] for x in ns["orphan_payments"]) == gt["expected_orphan_payments"]
        assert sorted(x["invoice_id"] for x in ns["duplicate_invoices"]) == gt["expected_duplicate_invoices"]
        assert sorted(x["payment_id"] for x in ns["duplicate_payments"]) == gt["expected_duplicate_payments"]
        assert sorted(x["id"] for x in ns["quarantined_non_usd"]) == gt["expected_non_usd_invoices"]
        assert any(w["kind"] == "OVERLAPPING_RENTAL_WINDOW" and w["equipment_id"] == gt["expected_overlapping_equipment"] for w in ns["impossible_rental_windows"])
        assert any(w["kind"] == "INVERTED_RENTAL_WINDOW" and w["ticket_id"] == gt["expected_inverted_ticket"] for w in ns["impossible_rental_windows"])
        assert any(sp["payment_ids"] == gt["expected_split_payment_ids"] for sp in ns["split_payment_masking"])

    print("CRUCIBLE_V24_SCALE_METRICS=" + json.dumps(metrics_out, sort_keys=True))


def test_v24_adversarial_tenant_bleed_tamper_and_disputed_states() -> None:
    rec_a, _ = generate_crucible_fixture(20, seed=101, tenant_id="TENANT-ALPHA")
    rec_b = {
        "cost_centers": ["CC-BETA"],
        "dispatches": [],
        "tickets": [
            {
                "ticket_id": "TK-BETA-1",
                "tenant_id": "TENANT-BETA",
                "well_id": "WELL-BETA-9",
                "crew_id": "CREW-BETA",
                "equipment_id": "EQ-BETA",
                "vendor_name": "Beta Services LLC",
                "service_code": "VAC-130",
                "cost_center": "CC-BETA",
                "service_date": "2026-11-01",
                "billable_hours": "5.00",
                "standby_hours": "0.00",
                "total_amount_usd": "500.00",
            }
        ],
        "approvals": [],
        "invoices": [],
        "payments": [],
        "rate_cards": [],
    }
    rep_a = run_business_forensic_rea(rec_a, tenant_id="TENANT-ALPHA")
    rep_b = run_business_forensic_rea(rec_b, tenant_id="TENANT-BETA")
    assert rep_a["tenant_id"] == "TENANT-ALPHA" and rep_b["tenant_id"] == "TENANT-BETA"
    assert rep_b["totals"]["ticket_billed_usd"] == "500.00"
    assert not any("CC-SHADOW-99" in n["object_id"] for n in rep_b["topology"]["nodes"])
    assert not any("IRONBEND" in n["object_id"] for n in rep_b["topology"]["nodes"])

    # Cross-tenant bleed injection must fail closed
    bleed = dict(rec_b)
    bleed["tickets"] = [*rec_b["tickets"], rec_a["tickets"][0]]
    _assert_raises(DuckDBReconcileError, run_business_forensic_rea, bleed, tenant_id="TENANT-BETA", match="CROSS_TENANT_BLEED_DETECTED")

    # Missing tenant_id must fail closed
    missing_tid = dict(rec_b)
    missing_tid["tickets"] = [{k: v for k, v in rec_b["tickets"][0].items() if k != "tenant_id"}]
    _assert_raises(DuckDBReconcileError, run_business_forensic_rea, missing_tid, tenant_id="TENANT-BETA", match="MISSING_TENANT_SCOPE")

    # 1-cent DuckDB/Decimal mismatch triggers DISPUTED_FINDING
    disputed_f = run_business_forensic_rea(rec_b, tenant_id="TENANT-BETA", inject_duckdb_mismatch_cents=1)
    assert disputed_f["reconciliation_status"] == "DISPUTED_FINDING"
    assert disputed_f["duckdb_decimal_mismatches"]["ticket_billed"] == {
        "python_decimal_cents": 50000,
        "duckdb_cents": 50001,
    }

    # Tampered corpus manifest digest triggers DISPUTED_REPORT
    disputed_r = run_business_forensic_rea(rec_b, tenant_id="TENANT-BETA", expected_manifest_sha256="0" * 64)
    assert disputed_r["report_integrity_status"] == "DISPUTED_REPORT"

    # Revision cycle detected
    cyc_rec = {
        "cost_centers": ["CC-C"],
        "tickets": [
            {"ticket_id": "TK-C1", "tenant_id": "T-C", "vendor_name": "V", "service_code": "S", "service_date": "2026-10-01", "total_amount_usd": "100.00", "supersedes_ticket_id": "TK-C2"},
            {"ticket_id": "TK-C2", "tenant_id": "T-C", "vendor_name": "V", "service_code": "S", "service_date": "2026-10-02", "total_amount_usd": "100.00", "supersedes_ticket_id": "TK-C1"},
        ],
    }
    cyc_rep = run_business_forensic_rea(cyc_rec, tenant_id="T-C")
    assert len(cyc_rep["workflow"]["revision_cycles"]) >= 1

    # Unknown/missing amount never defaults to PASS
    unk_rec = {
        "tickets": [
            {"ticket_id": "TK-UNK", "tenant_id": "T-U", "vendor_name": "V", "service_code": "S", "service_date": "2026-10-01", "total_amount_usd": "UNKNOWN"},
        ],
    }
    unk_rep = run_business_forensic_rea(unk_rec, tenant_id="T-U")
    assert len(unk_rep["negative_space"]["unknown_hold_records"]) == 1
    assert unk_rep["reconciliation_status"] != "PASS"

    # Signed VENDOR crosswalk override succeeds; tampered signature fails closed
    ov_core = {
        "raw_alias": "Beta Alt Name",
        "canonical_id": "BETA_CANON",
        "entity_kind": "VENDOR",
        "approved_by": "owner_human",
        "reason": "verified tax id match",
    }
    good_ov = [{**ov_core, "override_sha256": canonical_digest(ov_core)}]
    ov_rec = {
        "tickets": [
            {"ticket_id": "TK-OV1", "tenant_id": "T-O", "vendor_name": "Beta Alt Name", "service_code": "S", "service_date": "2026-10-01", "total_amount_usd": "100.00"},
        ]
    }
    ov_rep = run_business_forensic_rea(ov_rec, tenant_id="T-O", crosswalk_overrides=good_ov)
    assert any(n["object_id"] == "company:BETA_CANON" for n in ov_rep["topology"]["nodes"])
    bad_ov = [{**ov_core, "override_sha256": "f" * 64}]
    _assert_raises(DuckDBReconcileError, run_business_forensic_rea, ov_rec, tenant_id="T-O", crosswalk_overrides=bad_ov, match="INVALID_CROSSWALK_OVERRIDE_SIGNATURE")


def test_v24_manifest_and_stdlib_invariants_preserved() -> None:
    # 1. intake_reconstruction.py remains 100% Python stdlib
    src = (ROOT / "aurex" / "intake_reconstruction.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    stdlib = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in stdlib, f"Non-stdlib import: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] in stdlib, f"Non-stdlib import: {node.module}"

    # 2. Approved module manifest remains exact at 172 modules (Option B zero-drift)
    mres = verify_approved_module_manifest(ROOT)
    assert mres["ok"] is True, f"Manifest drift detected: {mres}"
    assert mres["discovered_count"] == mres["expected_count"] == 172
    assert mres["unexpected_paths"] == []
    assert mres["missing_paths"] == []
    assert mres["symlink_paths"] == []
    assert mres["vendor_paths"] == []


def _run_all() -> int:
    tests = [obj for name, obj in list(globals().items()) if name.startswith("test_") and callable(obj)]
    passed = 0
    for fn in tests:
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        print(f"PASS {fn.__name__} ({dt:.3f}s)")
        passed += 1
    print(f"ALL {passed}/{len(tests)} V24 CRUCIBLE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
