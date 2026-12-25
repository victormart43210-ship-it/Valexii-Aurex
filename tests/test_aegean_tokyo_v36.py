#!/usr/bin/env python3
"""Comprehensive stdlib + pytest verification suite for Operation Aegean-Tokyo Bridge (V36).

Covers:
1. Self-REA invariants: 172/172 aurex/ modules, 3-key _DISPATER_WEB_ALLOWLIST,
   commercial-safe OptiPlex adapter hooks (embulk, fluent_bit, dgsh, umlgraph, cheetah_grid),
   zero AGPL/GPL deps.
2. Embulk/Fluent-Bit-inspired auto_guess_and_route_drop() positive + adversarial tests
   for Samsara HOS/ELD, DVIR, Telemetry (Odometer/Engine-Hours), Legacy XLSX, QuickBooks CSV,
   and strict quarantine of bad rows/formats (unknown != pass; never coerce invalid to 0).
3. Pure-stdlib .xlsx ZIP/XML formula forensics (ZERO openpyxl skip): detects #REF!, #DIV/0!,
   hardcoded numeric override inside formula column, cached-value drift, cross-sheet link,
   zip-bomb/XML-entity guards, and DuckDB/Decimal optimization blueprint (AUTO_APPLY_ALLOWED=False).
4. UMLGraph declarative lineage projection + recursive zero-float / governance-lock checks.
5. Unconditional stdlib live loopback ThreadingHTTPServer tests for
   GET /api/imperium/samsara-excel-forensics (200 OK, X-Payload-SHA256, 400 HPP dup params,
   400 bad dataset, 403 bad Origin, 405 POST).
6. Subprocess tests of scripts/dispater_rescue_unix.py verifying POSIX exit code 2 on findings
   and 0 on clean synthetic workbook/drops, plus --xlsx & --samsara-csv flags.
7. HTML/JS checks: node --check on demo/dispater_surface_visual.html inline script(s),
   zero external URLs, zero innerHTML in V36 JS code, and preserved V26-V35 anchors.
"""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_business_reconstruction import (
    audit_xlsx_formula_forensics,
    build_samsara_excel_forensics_report,
)
from aurex.intake_archive_corpus import (
    auto_guess_and_route_drop,
    build_aegean_tokyo_adapter_hooks,
)
from aurex.surface_visual_projection import build_samsara_excel_forensics_projection
from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    _GET_ONLY_ROUTES,
    make_visual_handler,
)


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    """Recursively enforce exact Decimal/int/str arithmetic (zero Python floats)."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        raise AssertionError(f"Float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_no_floats(v, f"{path}[{i}]")


def _assert_governance_locks(locks: dict[str, Any]) -> None:
    assert locks["PRODUCTION"] == "HOLD"
    assert locks["FINANCIAL_AUTHORITY"] == "NONE"
    assert locks["COMPLIANCE_AUTHORITY"] == "NONE"
    assert locks["LIVE_INFERENCE"] == "HOLD"
    assert locks["MNEMOSYNE_TIER2"] == "LOCKED"
    assert locks["STATUS"] == "ADVISORY_ONLY"
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _make_minimal_xlsx(
    sheet1_rows_xml: str,
    *,
    sheet2_xml: str | None = None,
    extra_entries: dict[str, bytes] | None = None,
) -> bytes:
    """Build a minimal valid .xlsx ZIP archive using ONLY Python stdlib zipfile + XML."""
    wb_sheets = '<sheet name="LegacyLedger" sheetId="1" r:id="rId1"/>'
    wb_rels_extra = ""
    ct_extra = ""
    if sheet2_xml is not None:
        wb_sheets += '<sheet name="Rates" sheetId="2" r:id="rId2"/>'
        wb_rels_extra = (
            '<Relationship Id="rId2" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet2.xml"/>'
        )
        ct_extra = (
            '<Override PartName="/xl/worksheets/sheet2.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        )

    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        f"{ct_extra}</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<sheets>{wb_sheets}</sheets></workbook>"
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        f"{wb_rels_extra}</Relationships>"
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{sheet1_rows_xml}</sheetData></worksheet>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet1)
        if sheet2_xml is not None:
            zf.writestr("xl/worksheets/sheet2.xml", sheet2_xml)
        for name, data in (extra_entries or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestAegeanTokyoV36(unittest.TestCase):
    def test_01_hard_locks_and_adapter_hooks(self) -> None:
        manifest_path = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        approved = set(mdata.get("approved_modules") or [])
        actual = {
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / "aurex").rglob("*.py")
            if "__pycache__" not in p.parts
        }
        self.assertEqual(len(approved), 172)
        self.assertEqual(len(actual), 172)
        self.assertEqual(approved, actual)
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertIn("/api/imperium/samsara-excel-forensics", _GET_ONLY_ROUTES)

        hooks_manifest = build_aegean_tokyo_adapter_hooks()
        self.assertTrue(hooks_manifest["agpl_rejected"])
        by_id = {h["id"]: h for h in hooks_manifest["hooks"]}
        expected_licenses = {
            "embulk": "Apache-2.0",
            "fluent_bit": "Apache-2.0",
            "dgsh": "Apache-2.0",
            "umlgraph": "BSD-3-Clause",
            "cheetah_grid": "MIT",
        }
        self.assertEqual(set(by_id.keys()), set(expected_licenses.keys()))
        for hid, lic in expected_licenses.items():
            self.assertEqual(by_id[hid]["license"], lic)
            self.assertEqual(by_id[hid]["status"], "ABSENT_HOOK_ONLY")
            self.assertEqual(by_id[hid]["execution_host"], "OPTIPLEX_ONLY")
            self.assertFalse(by_id[hid]["live_executed"])
        _assert_no_floats(hooks_manifest)

    def test_02_auto_guess_samsara_hos_dvir_telemetry_and_quarantine(self) -> None:
        # HOS / ELD CSV: 1 approaching OT, 1 violation, 1 malformed NaN (must quarantine, never coerce to 0)
        hos_csv = (
            "driver_id,cycle_hours_remaining,drive_hours_remaining,shift_hours_remaining,violations,date\n"
            "EMP-041,6.00,1.25,1.50,NONE,2026-10-15\n"
            "EMP-042,0.00,-0.25,0.50,11H_DRIVE_EXCEEDED,2026-10-15\n"
            "EMP-BAD,NaN,2.00,5.00,NONE,2026-10-15\n"
        ).encode("utf-8")
        hos_res = auto_guess_and_route_drop("hos_dump.csv", hos_csv)
        self.assertEqual(hos_res["detected_format"], "SAMSARA_HOS_ELD_CSV")
        self.assertEqual(hos_res["route_target"], "dot_part_395_hos")
        self.assertEqual(hos_res["normalized_count"], 2)
        self.assertEqual(hos_res["quarantined_count"], 1)
        self.assertEqual(hos_res["alert_count"], 2)
        self.assertEqual(hos_res["status"], "QUARANTINED_ROWS_PRESENT")
        self.assertIn("49 CFR Part 395", {a["cfr_basis"] for a in hos_res["alerts"]})
        self.assertFalse(hos_res["unknown_equals_pass"])
        _assert_no_floats(hos_res)
        _assert_governance_locks(hos_res["governance_locks"])

        # DVIR CSV: 1 unclosed safety defect, 1 closed, 1 ambiguous sign-off (quarantine!)
        dvir_csv = (
            "unit_id,defect_type,mechanic_signed_off,inspection_date\n"
            "TRK-201,Hydraulic leak,false,2026-10-14\n"
            "TRK-202,Windshield chip,true,2026-10-14\n"
            "TRK-203,Brake light,MAYBE,2026-10-14\n"
        ).encode("utf-8")
        dvir_res = auto_guess_and_route_drop("dvir.csv", dvir_csv)
        self.assertEqual(dvir_res["detected_format"], "SAMSARA_DVIR_CSV")
        self.assertEqual(dvir_res["normalized_count"], 2)
        self.assertEqual(dvir_res["quarantined_count"], 1)
        self.assertEqual(dvir_res["alert_count"], 1)
        self.assertEqual(dvir_res["alerts"][0]["cfr_basis"], "49 CFR Part 396.11")
        _assert_no_floats(dvir_res)

        # Telemetry CSV: 1 valid, 1 negative odometer (quarantine, never coerce to 0!)
        tel_csv = (
            "unit_id,make_model,odometer_miles,engine_hours,recorded_date\n"
            "TRK-201,Kenworth T880,18500.5,610.25,2026-10-15\n"
            "TRK-BAD,Kenworth T880,-12.0,100.00,2026-10-15\n"
        ).encode("utf-8")
        tel_res = auto_guess_and_route_drop("odometer.csv", tel_csv)
        self.assertEqual(tel_res["detected_format"], "SAMSARA_TELEMETRY_CSV")
        self.assertEqual(tel_res["normalized_count"], 1)
        self.assertEqual(tel_res["quarantined_count"], 1)
        _assert_no_floats(tel_res)

        # QuickBooks CSV routing
        qb_csv = (
            "Invoice #,Amount,Txn Date\n"
            "INV-1,\"$1,250.00\",2026-10-01\n"
            "INV-BAD,not-a-number,2026-10-02\n"
        ).encode("utf-8")
        qb_res = auto_guess_and_route_drop("qb_export.csv", qb_csv)
        self.assertEqual(qb_res["detected_format"], "QUICKBOOKS_OPENINVOICE_CSV")
        self.assertEqual(qb_res["normalized_count"], 1)
        self.assertEqual(qb_res["quarantined_count"], 1)
        self.assertEqual(qb_res["metadata"]["total_normalized_amount_usd"], "1250.00")

        # Unrecognized CSV & binary drop -> fail-closed quarantine
        unk_res = auto_guess_and_route_drop("mystery.csv", b"foo,bar,baz\n1,2,3\n")
        self.assertEqual(unk_res["detected_format"], "UNKNOWN_UNRECOGNIZED")
        self.assertEqual(unk_res["status"], "QUARANTINED_UNKNOWN_FORMAT")
        self.assertEqual(unk_res["quarantined_count"], 1)

        bin_res = auto_guess_and_route_drop("blob.bin", b"\x00\x01\x02\x03")
        self.assertEqual(bin_res["status"], "QUARANTINED_UNKNOWN_FORMAT")
        self.assertEqual(bin_res["quarantined_count"], 1)

    def test_03_pure_stdlib_xlsx_formula_forensics_no_openpyxl_skip(self) -> None:
        # Build a 10-row ledger: rows 2-10 use =B*C except row 6 hardcoded literal 999,
        # row 7 has stale cached <v> (1050 vs 1000), row 8 has #REF!, row 9 cross-sheet link!
        rows = [
            '<row r="1"><c r="B1" t="inlineStr"><is><t>Qty</t></is></c>'
            '<c r="C1" t="inlineStr"><is><t>Rate</t></is></c>'
            '<c r="D1" t="inlineStr"><is><t>Total</t></is></c></row>'
        ]
        for r in range(2, 12):
            if r == 6:
                rows.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}"><v>999</v></c></row>'
                )
            elif r == 7:
                rows.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}"><f>B{r}*C{r}</f><v>1050</v></c></row>'
                )
            elif r == 8:
                rows.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}" t="e"><f>#REF!*C{r}</f><v>#REF!</v></c></row>'
                )
            elif r == 9:
                rows.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c>'
                    f'<c r="D{r}"><f>B{r}*C{r}</f><v>1000</v></c>'
                    f'<c r="E{r}"><f>Rates!B2</f><v>500</v></c></row>'
                )
            elif r == 10:
                rows.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c>'
                    f'<c r="D{r}" t="e"><f>B{r}/0</f><v>#DIV/0!</v></c></row>'
                )
            else:
                rows.append(
                    f'<row r="{r}"><c r="B{r}"><v>2</v></c><c r="C{r}"><v>500</v></c><c r="D{r}"><f>B{r}*C{r}</f><v>1000</v></c></row>'
                )

        sheet2 = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="2"><c r="B2"><v>500</v></c></row></sheetData></worksheet>'
        )
        xlsx_bytes = _make_minimal_xlsx("".join(rows), sheet2_xml=sheet2)

        # Auto-guess router routes .xlsx cleanly
        routed = auto_guess_and_route_drop("legacy_bookkeeper.xlsx", xlsx_bytes)
        self.assertEqual(routed["detected_format"], "LEGACY_EXCEL_XLSX")
        self.assertEqual(routed["route_target"], "audit_xlsx_formula_forensics")

        # Pure-stdlib forensics scanner
        res = audit_xlsx_formula_forensics(xlsx_bytes, source_name="legacy_bookkeeper.xlsx")
        self.assertTrue(res["stdlib_only"])
        self.assertFalse(res["openpyxl_used"])
        self.assertFalse(res["auto_apply_allowed"])
        self.assertEqual(res["status"], "FORENSIC_FINDINGS_HOLD")

        counts = res["counts_by_type"]
        self.assertGreaterEqual(counts.get("FORMULA_ERROR", 0), 2)
        self.assertEqual(counts.get("HARDCODED_OVERRIDE", 0), 1)
        self.assertEqual(counts.get("CACHED_VALUE_DRIFT", 0), 1)
        self.assertEqual(counts.get("CROSS_SHEET_LINK", 0), 1)

        err_tokens = {f.get("error_token") for f in res["findings"] if f["defect_type"] == "FORMULA_ERROR"}
        self.assertIn("#REF!", err_tokens)
        self.assertIn("#DIV/0!", err_tokens)

        ovrd = next(f for f in res["findings"] if f["defect_type"] == "HARDCODED_OVERRIDE")
        self.assertEqual(ovrd["cell_ref"], "D6")
        self.assertEqual(ovrd["expected_pattern"], "=B{R}*C{R}")

        drift = next(f for f in res["findings"] if f["defect_type"] == "CACHED_VALUE_DRIFT")
        self.assertEqual(drift["cell_ref"], "D7")
        self.assertEqual(drift["variance_decimal"], "-50.00")

        # Optimization blueprint checks
        bp = res["optimization_blueprint"]
        self.assertGreaterEqual(len(bp), 4)
        for rule in bp:
            self.assertFalse(rule["auto_apply_allowed"])
            self.assertEqual(rule["status"], "ADVISORY_ONLY")
            self.assertIn("SELECT", rule["duckdb_sql_replacement"])
        _assert_no_floats(res)
        _assert_governance_locks(res["governance_locks"])

        # Adversarial XML entity declaration guard
        evil_xlsx = _make_minimal_xlsx(
            '<row r="2"><c r="A2"><v>1</v></c></row>',
            extra_entries={"xl/worksheets/sheet9.xml": b'<!DOCTYPE foo [<!ENTITY xxe "boom">]><worksheet/>'},
        )
        evil_res = audit_xlsx_formula_forensics(evil_xlsx, source_name="evil.xlsx")
        self.assertEqual(evil_res["status"], "FORENSIC_FINDINGS_HOLD")
        self.assertTrue(any("WORKSHEET_PARSE_HOLD" in e for e in evil_res["guard_errors"]))

    def test_04_projection_lineage_and_clean_vs_hold(self) -> None:
        hold_proj = build_samsara_excel_forensics_projection(dataset="basin_ridge")
        self.assertTrue(hold_proj["hold_or_finding_present"])
        self.assertEqual(hold_proj["status"], "HOLD_OR_FORENSIC_FINDING")
        lg = hold_proj["umlgraph_lineage"]
        self.assertEqual(lg["node_count"], 6)
        self.assertEqual(lg["edge_count"], 7)
        self.assertGreater(hold_proj["xlsx_forensics"]["finding_count"], 0)
        self.assertGreater(hold_proj["samsara_alert_count"], 0)
        self.assertTrue(any(a["source"] == "SAMSARA_TELEMETRY_PM" for a in hold_proj["samsara_alerts"]))
        _assert_no_floats(hold_proj)
        _assert_governance_locks(hold_proj["governance_locks"])

        clean_proj = build_samsara_excel_forensics_projection(dataset="iron_ledger_clean")
        self.assertFalse(clean_proj["hold_or_finding_present"])
        self.assertEqual(clean_proj["status"], "CLEAN_CANDIDATE")
        self.assertEqual(clean_proj["xlsx_forensics"]["finding_count"], 0)
        self.assertEqual(clean_proj["samsara_alert_count"], 0)
        self.assertEqual(clean_proj["quarantine_count"], 0)
        _assert_no_floats(clean_proj)
        _assert_governance_locks(clean_proj["governance_locks"])

    def test_05_live_loopback_http_server_unconditional(self) -> None:
        handler_cls = make_visual_handler(target_root=ROOT)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1) 200 OK + X-Payload-SHA256 verification
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/imperium/samsara-excel-forensics?dataset=basin_ridge&as_of_date=2026-10-15")
            resp = conn.getresponse()
            raw = resp.read()
            hdr_sha = resp.getheader("X-Payload-SHA256")
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(hdr_sha, hashlib.sha256(raw).hexdigest())
            payload = json.loads(raw.decode("utf-8"))
            self.assertEqual(payload["schema"], "valexii.surface.samsara_excel_forensics.v1")
            self.assertTrue(payload["hold_or_finding_present"])
            _assert_no_floats(payload)
            _assert_governance_locks(payload["governance_locks"])

            # 2) 400 on HPP duplicate query params
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/imperium/samsara-excel-forensics?dataset=basin_ridge&dataset=iron_ledger_clean")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 400)

            # 3) 400 on unknown dataset
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/imperium/samsara-excel-forensics?dataset=not_real")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 400)

            # 4) 403 on bad Origin header
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request(
                "GET",
                "/api/imperium/samsara-excel-forensics?dataset=basin_ridge",
                headers={"Origin": "https://evil.example"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 403)

            # 5) 405 on POST
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", "/api/imperium/samsara-excel-forensics", body=b"{}")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        print("V36_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP")

    def test_06_rescue_unix_cli_subprocess(self) -> None:
        cli = str(ROOT / "scripts" / "dispater_rescue_unix.py")

        # Forensic findings dataset -> POSIX exit code 2
        proc_hold = subprocess.run(
            [sys.executable, cli, "--dataset", "basin_ridge", "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_hold.returncode, 2, msg=proc_hold.stderr)
        data = json.loads(proc_hold.stdout)
        self.assertTrue(data["hold_or_finding_present"])
        self.assertEqual(data["status"], "HOLD_OR_FORENSIC_FINDING")
        _assert_no_floats(data)
        _assert_governance_locks(data["governance_locks"])

        # Clean dataset -> POSIX exit code 0
        proc_clean = subprocess.run(
            [sys.executable, cli, "--dataset", "iron_ledger_clean", "--format", "summary"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_clean.returncode, 0, msg=proc_clean.stderr)
        self.assertIn("CLEAN_CANDIDATE", proc_clean.stdout)
        self.assertIn("RECOVERY=$0.00", proc_clean.stdout)

        # Custom --xlsx + --samsara-csv -> POSIX exit code 2
        with tempfile.TemporaryDirectory() as tmp:
            xp = Path(tmp) / "custom.xlsx"
            sp = Path(tmp) / "dvir.csv"
            xp.write_bytes(
                _make_minimal_xlsx(
                    '<row r="2"><c r="A2" t="e"><f>#REF!</f><v>#REF!</v></c></row>'
                )
            )
            sp.write_text(
                "unit_id,defect_type,mechanic_signed_off,inspection_date\n"
                "TRK-999,Steering play,false,2026-10-15\n",
                encoding="utf-8",
            )
            proc_custom = subprocess.run(
                [sys.executable, cli, "--dataset", "iron_ledger_clean", "--xlsx", str(xp), "--samsara-csv", str(sp), "--format", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_custom.returncode, 2, msg=proc_custom.stderr)
            cdata = json.loads(proc_custom.stdout)
            self.assertEqual(cdata["xlsx_forensics"]["finding_count"], 1)
            self.assertEqual(cdata["samsara_alert_count"], 1)

    def test_07_html_js_syntax_zero_external_urls_and_zero_innerhtml_v36(self) -> None:
        html_path = ROOT / "demo" / "dispater_surface_visual.html"
        html = html_path.read_text(encoding="utf-8")

        # Preserved V26-V35 DOM anchors
        for anchor in ('id="bottom-bar"', 'id="xaeli-orb-btn"', 'id="slice-inset"', "renderProcessMiningCard(", "renderExplainWorkbenchCard(", "renderRescueForensicsCard("):
            self.assertIn(anchor, html)

        # Zero external HTTP(S) URLs inside demo/dispater_surface_visual.html (exclude SVG XML namespace literal)
        urls = re.findall(r"https?://[^\s'\"<>]+", html)
        external = [u for u in urls if u != "http://www.w3.org/2000/svg"]
        self.assertEqual(external, [], f"External URLs found: {external}")

        # Zero innerHTML inside V36 JS block (and across entire HTML document)
        marker = "let v36RfTab = 'lineage';"
        self.assertIn(marker, html)
        v36_block = html.split(marker, 1)[1].split("async function exportObsidianJson", 1)[0]
        self.assertNotIn("innerHTML", html)
        self.assertNotIn("innerHTML", v36_block)
        self.assertNotIn("outerHTML", v36_block)
        self.assertNotIn("document.write", v36_block)
        self.assertIn("createElementNS", v36_block)
        self.assertIn("v36-rescue-forensics-card", v36_block)

        # node --check on extracted inline <script> blocks
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.DOTALL | re.IGNORECASE)
        self.assertGreaterEqual(len(scripts), 1)
        with tempfile.TemporaryDirectory() as tmp:
            for idx, src in enumerate(scripts):
                if not src.strip():
                    continue
                js_file = Path(tmp) / f"inline_{idx}.js"
                js_file.write_text(src, encoding="utf-8")
                chk = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True, check=False)
                self.assertEqual(chk.returncode, 0, msg=f"node --check failed for inline script {idx}: {chk.stderr}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
