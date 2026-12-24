#!/usr/bin/env python3
"""V26 Legacy Redux, Visual Harmony & Dual-Hat Hardening Verification Suite.

Stdlib-runnable (`python3 -W always tests/test_legacy_redux_v26.py`) and pytest-compatible.
Covers:
1. Bug #1 regression: Self-REA replay_scrubber guard + `node --check` on both HTML surfaces.
2. Visual harmony: V26 dark companion palette tokens, zero external URLs, label decluttering & MICRO culling.
3. Manifest & boundary locks: aurex/ strictly 172/172, _DISPATER_WEB_ALLOWLIST strictly 3 keys, zero vendor/ edits.
4. White-hat invariants: loopback binding, CSP/headers, symlink/traversal, formula injection, Decimal conservation.
5. Gray-hat adversarial simulations: hostile/oversized CSV & JSON, HPP, stale/cross-tenant receipts, HTTP 400/403/405.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_duckdb_reconcile import run_business_forensic_rea
from aurex.audit_oss_capabilities import (
    build_canonical_receipt_manifest,
    verify_signed_receipt_manifest,
)
from aurex.surface_visual_projection import verify_mnemosyne_tier2_record
from aurex.intake_reconstruction import MAX_CSV_PAYLOAD_BYTES, parse_csv_snapshot
from aurex.sax_os_rea_engine import build_sax_os_self_rea_scene
from aurex.surface_visual_routing import compute_exact_financial_lineage
from scripts.export_cfo_audit_packet import (
    MAX_INPUT_JSON_BYTES,
    _validate_forensic_report,
    export_cfo_audit_packet,
)
from scripts.export_cfo_audit_packet import main as export_cfo_main

_EXTERNAL_URL_RE = re.compile(r"(?i)(?:https?://|ftp://|ws://|wss://|fonts\.googleapis|@import\s+url)")
_PALETTE_TOKENS = ("#070B12", "#22C55E", "#EF4444", "#F59E0B", "#38BDF8")
_REQUIRED_ALLOWLIST = frozenset(
    {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"}
)


def _sample_records(tenant_id: str = "TENANT-V26") -> dict[str, list[dict[str, Any]]]:
    return {
        "dispatches": [
            {
                "tenant_id": tenant_id,
                "dispatch_id": "D-1",
                "well_id": "W-1",
                "cost_center": "CC-100",
                "vendor_name": "Acme Oilfield",
                "service_date": "2026-10-01",
                "mobilization_usd": "250.00",
                "currency": "USD",
            }
        ],
        "tickets": [
            {
                "tenant_id": tenant_id,
                "ticket_id": "T-1",
                "dispatch_id": "D-1",
                "well_id": "W-1",
                "cost_center": "CC-100",
                "vendor_name": "Acme Oilfield",
                "service_date": "2026-10-02",
                "billed_usd": "1200.00",
                "standby_hours": "2.00",
                "currency": "USD",
            },
            {
                "tenant_id": tenant_id,
                "ticket_id": "T-HOSTILE",
                "dispatch_id": "D-1",
                "well_id": "W-1",
                "cost_center": "CC-100",
                "vendor_name": "=CMD|' /C calc'!A0",
                "service_date": "2026-10-03",
                "billed_usd": "100.00",
                "notes": "  +SUM(A1:A2)",
                "currency": "USD",
            },
        ],
        "invoices": [
            {
                "tenant_id": tenant_id,
                "invoice_id": "INV-1",
                "ticket_id": "T-1",
                "well_id": "W-1",
                "cost_center": "CC-100",
                "vendor_name": "Acme Oilfield",
                "invoice_date": "2026-10-05",
                "amount_usd": "1200.00",
                "approval_status": "APPROVED",
                "currency": "USD",
            }
        ],
        "payments": [
            {
                "tenant_id": tenant_id,
                "payment_id": "PAY-1",
                "invoice_id": "INV-1",
                "vendor_name": "Acme Oilfield",
                "payment_date": "2026-10-10",
                "amount_usd": "1200.00",
                "currency": "USD",
            }
        ],
    }


def _check_inline_js_with_node(html_path: Path) -> None:
    txt = html_path.read_text(encoding="utf-8")
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", txt, re.S)
    assert scripts, f"No inline scripts found in {html_path}"
    for sc in scripts:
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as tf:
            tf.write(sc)
            tmp = Path(tf.name)
        try:
            proc = subprocess.run(["node", "--check", str(tmp)], capture_output=True, text=True, check=False)
            assert proc.returncode == 0, f"node --check failed for {html_path}: {proc.stderr}"
        finally:
            tmp.unlink(missing_ok=True)


def test_v26_bug1_replay_scrubber_guard_and_node_syntax() -> None:
    main_html = ROOT / "demo" / "dispater_surface_visual.html"
    teardown_html = ROOT / "demo" / "sax_os_3d_teardown.html"
    _check_inline_js_with_node(main_html)
    _check_inline_js_with_node(teardown_html)

    html = main_html.read_text(encoding="utf-8")
    m = re.search(r"function getReplaySteps\(scene\)\s*\{[^}]+\}", html)
    assert m, "getReplaySteps helper missing in dispater_surface_visual.html"
    assert "getReplaySteps(state.scene)" in html
    assert "getReplaySteps(s)" in html
    assert "SELF_REA_FRAMES (" in html
    assert "NO_SCRUBBER" in html
    assert "s.stale_data_guard && s.stale_data_guard.status" in html
    assert "s.camera && s.camera.presets" in html

    # Execute the exact extracted getReplaySteps helper in Node against a real Self-REA scene
    self_rea = build_sax_os_self_rea_scene(ROOT)
    assert "transitions" not in self_rea
    assert len(self_rea.get("tandem_teardown_frames", [])) >= 1

    harness = (
        f"{m.group(0)}\n"
        "const fs = require('fs');\n"
        "const cases = JSON.parse(fs.readFileSync(0, 'utf8'));\n"
        "const out = cases.map(c => getReplaySteps(c).length);\n"
        "console.log(JSON.stringify(out));\n"
    )
    cases = [
        None,
        {},
        {"transitions": {}},
        {"transitions": {"replay_scrubber": {}}},
        {"transitions": {"replay_scrubber": {"steps": "bad"}}},
        {"transitions": {"replay_scrubber": {"steps": [{"index": 0}, {"index": 1}]}}},
        self_rea,
    ]
    proc = subprocess.run(
        ["node", "-e", harness],
        input=json.dumps(cases),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed: {proc.stderr}"
    counts = json.loads(proc.stdout.strip())
    assert counts == [0, 0, 0, 0, 0, 2, 0], f"Unexpected replay step counts: {counts}"


def test_v26_visual_harmony_dark_palette_and_label_decluttering() -> None:
    main_html = (ROOT / "demo" / "dispater_surface_visual.html").read_text(encoding="utf-8")
    teardown_html = (ROOT / "demo" / "sax_os_3d_teardown.html").read_text(encoding="utf-8")

    for name, content in (("dispater_surface_visual.html", main_html), ("sax_os_3d_teardown.html", teardown_html)):
        for tok in _PALETTE_TOKENS:
            assert tok in content, f"Palette token {tok} missing in {name}"
        sanitized = content.replace("const SVG_NS = 'http://www.w3.org/2000/svg';", "")
        hits = _EXTERNAL_URL_RE.findall(sanitized)
        assert not hits, f"External URL reference found in {name}: {hits}"

    # Verify MICRO overlap culling re-enabled and KEEP_DETERMINISTIC capping/clustering active
    assert "&& zoomTier !== 'MICRO'" not in main_html
    assert "const MAX_KEEP_DET_LABELS = 6;" in main_html
    assert "audit:hypothesis:amelioration:keep_deterministic:" in main_html
    assert "KEEP_DETERMINISTIC [HYP · HOLD]" in main_html

    # Verify CFO offline HTML includes dark companion palette and zero external URLs
    report = run_business_forensic_rea(_sample_records(), tenant_id="TENANT-V26")
    with tempfile.TemporaryDirectory() as td:
        export_cfo_audit_packet(report, out_dir=Path(td))
        html_out = (Path(td) / "executive_summary.html").read_text(encoding="utf-8")
        assert "@media (prefers-color-scheme: dark)" in html_out
        for tok in _PALETTE_TOKENS:
            assert tok in html_out, f"Palette token {tok} missing in executive_summary.html"
        assert not _EXTERNAL_URL_RE.findall(html_out)


def test_v26_manifest_allowlist_and_governance_locks() -> None:
    manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
    actual = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
    expected = sorted(manifest["approved_modules"])
    assert len(expected) == 172
    assert actual == expected, f"aurex drift: added={set(actual)-set(expected)} missing={set(expected)-set(actual)}"

    server_src = (ROOT / "aurex" / "surface_visual_server.py").read_text(encoding="utf-8")
    tree = ast.parse(server_src)
    allowlist_vals: set[str] | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            assert isinstance(node.value, ast.Call)
            assert node.value.args and isinstance(node.value.args[0], ast.Set)
            allowlist_vals = {elt.value for elt in node.value.args[0].elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)}
    assert allowlist_vals == _REQUIRED_ALLOWLIST, f"Allowlist drifted: {allowlist_vals}"

    # Verify zero vendor/ edits in working tree
    proc = subprocess.run(["git", "diff", "--name-only", "vendor/"], cwd=ROOT, capture_output=True, text=True, check=False)
    assert proc.returncode == 0
    assert proc.stdout.strip() == "", f"vendor/ modified: {proc.stdout}"


def test_v26_white_hat_static_and_decimal_conservation() -> None:
    server_src = (ROOT / "aurex" / "surface_visual_server.py").read_text(encoding="utf-8")
    assert 'LOOPBACK_HOST = "127.0.0.1"' in server_src
    assert '"live_inference": "HOLD"' in server_src
    assert '"mnemosyne_tier2": "LOCKED"' in server_src
    assert 'Method GET not allowed on POST-only route' in server_src
    assert 'allow_header="POST"' in server_src
    assert 'Provide a single as_of query parameter' in server_src
    assert 'Provide a single {pname} query parameter' in server_src
    assert 'Provide a single {qname} query parameter' in server_src
    assert "_send_headers_safe(self) and not _write_response_bytes(self.wfile, mse_body)" in server_src

    # Exact Decimal/cents conservation check
    report = run_business_forensic_rea(_sample_records(), tenant_id="TENANT-V26")
    assert report["financial_authority"] == "NONE"
    assert report["compliance_authority"] == "NONE"
    assert report["permitted_effect"] == "NONE"
    assert report["totals"]["confirmed_recovery_usd"] == "0.00"
    assert report["governance_locks"]["PRODUCTION"] == "HOLD"

    lineage = compute_exact_financial_lineage(None, as_of="2026-10-15")
    assert lineage["status"] == "UNAVAILABLE"
    assert lineage["categories_usd"]["verified_billable_services_usd"] == "0.00"


def test_v26_gray_hat_adversarial_payloads_and_receipts() -> None:
    # 1. Hostile CSV formula-injection payloads across all 6 prefixes + leading whitespace
    hostile_prefixes = ("=1+1", "+1+1", "-1+1", "@SUM(A1)", "\t=1+1", "\r=1+1", "   =CMD|' /C calc'!A0")
    records = _sample_records("TENANT-V26-GRAY")
    for i, payload in enumerate(hostile_prefixes):
        records["tickets"].append(
            {
                "tenant_id": "TENANT-V26-GRAY",
                "ticket_id": f"T-INJ-{i}",
                "dispatch_id": "D-1",
                "well_id": "W-1",
                "cost_center": "CC-100",
                "vendor_name": payload,
                "service_date": "2026-10-03",
                "billed_usd": "10.00",
                "currency": "USD",
            }
        )
    report = run_business_forensic_rea(records, tenant_id="TENANT-V26-GRAY")
    with tempfile.TemporaryDirectory() as td:
        out_dir = Path(td) / "pkt"
        manifest = export_cfo_audit_packet(report, out_dir=out_dir, formula_mode="block")
        assert manifest["governance_locks"]["LIVE_INFERENCE"] == "HOLD"
        assert manifest["governance_locks"]["MNEMOSYNE_TIER2"] == "LOCKED"
        assert manifest["mnemosyne_tier2_unlocked"] is False
        assert manifest["financial_authority"] == "NONE"
        csv_text = (out_dir / "findings.csv").read_text(encoding="utf-8")
        assert "CMD|' /C calc'" not in csv_text
        assert "SUM(A1:A2)" not in csv_text

        # Oversized CSV payload rejected
        oversized_csv = "ticket_id,vendor_name\n" + ("T1," + "A" * 1024 + "\n") * ((MAX_CSV_PAYLOAD_BYTES // 1024) + 16)
        try:
            parse_csv_snapshot("tickets", oversized_csv, filename="huge.csv", authorize_read_only=True)
            raise AssertionError("Oversized CSV should have been rejected")
        except ValueError:
            pass

        # Unsafe tenant_id, tampered governance locks, non-zero confirmed_recovery_usd rejected
        for bad_mut in (
            {"tenant_id": "../escape"},
            {"tenant_id": "bad;tenant"},
            {"financial_authority": "FULL"},
            {"permitted_effect": "EXECUTE"},
            {"governance_locks": {"PRODUCTION": "RELEASED"}},
            {"totals": {**report["totals"], "confirmed_recovery_usd": "1.00"}},
        ):
            bad_report = {**report, **bad_mut}
            try:
                _validate_forensic_report(bad_report)
                raise AssertionError(f"Bad report should fail validation: {bad_mut}")
            except ValueError:
                pass

        # Symlink & oversized CLI input rejected
        real_json = Path(td) / "report.json"
        real_json.write_text(json.dumps(report), encoding="utf-8")
        sym_json = Path(td) / "sym.json"
        sym_json.symlink_to(real_json)
        try:
            export_cfo_main(["--report-json", str(sym_json), "--out-dir", str(Path(td) / "out_sym")])
            raise AssertionError("Symlink --report-json should fail")
        except SystemExit:
            pass

        big_json = Path(td) / "big.json"
        with big_json.open("wb") as fh:
            fh.truncate(MAX_INPUT_JSON_BYTES + 1)
        try:
            export_cfo_main(["--report-json", str(big_json), "--out-dir", str(Path(td) / "out_big")])
            raise AssertionError("Oversized --report-json should fail")
        except SystemExit:
            pass

        # Stale / expired / wrong-scope / cross-tenant / tampered receipts fail closed
        rec_manifest = manifest["receipt_manifest"]
        report_bytes = (out_dir / "forensic_report.json").read_bytes()
        for label, kwargs in (
            (
                "wrong_scope",
                {
                    "actual_payload_bytes": report_bytes,
                    "signature_bytes": b"\x00" * 64,
                    "required_scope": "wrong.scope.v99",
                    "now_utc": "2026-12-24T00:00:00Z",
                },
            ),
            (
                "expired",
                {
                    "actual_payload_bytes": report_bytes,
                    "signature_bytes": b"\x00" * 64,
                    "required_scope": rec_manifest["scope"],
                    "now_utc": "2099-01-01T00:00:00Z",
                },
            ),
            (
                "tampered_payload",
                {
                    "actual_payload_bytes": b'{"tampered":true}',
                    "signature_bytes": b"\x00" * 64,
                    "required_scope": rec_manifest["scope"],
                    "now_utc": "2026-12-24T00:00:00Z",
                },
            ),
            (
                "rollback_version",
                {
                    "actual_payload_bytes": report_bytes,
                    "signature_bytes": b"\x00" * 64,
                    "required_scope": rec_manifest["scope"],
                    "min_trusted_version": 99,
                    "now_utc": "2026-12-24T00:00:00Z",
                },
            ),
        ):
            try:
                res = verify_signed_receipt_manifest(rec_manifest, **kwargs)
            except (ValueError, RuntimeError):
                continue
            assert res.get("verified") is not True, f"{label} should never verify"
            assert res.get("independent_acceptance") == "HOLD"

        # Cross-tenant mismatch
        other_manifest = build_canonical_receipt_manifest(
            subject_id="cfo-audit-packet:TENANT-OTHER",
            version=1,
            payload_sha256=rec_manifest["payload_sha256"],
            scope=rec_manifest["scope"],
            issued_at_utc=rec_manifest["issued_at_utc"],
            expires_at_utc=rec_manifest["expires_at_utc"],
            artifacts=rec_manifest["artifacts"],
            metadata={"tenant_id": "TENANT-OTHER"},
        )
        assert other_manifest["manifest_sha256"] != rec_manifest["manifest_sha256"]

        # Tier-2 non-escalation check
        ok_t2, reason_t2 = verify_mnemosyne_tier2_record({"record_id": "r1", "tenant_id": "TENANT-V26"})
        assert ok_t2 is False, f"Tier-2 must stay locked: {ok_t2} {reason_t2}"


def test_v26_gray_hat_live_loopback_http_adversarial() -> None:
    if importlib.util.find_spec("openpyxl") is None:
        print("V26_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE")
        return

    from aurex.surface_visual_server import create_visual_server

    srv = create_visual_server(port=0)
    port = srv.server_port
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    def _req(method: str, path: str, *, headers: dict[str, str] | None = None, body: bytes | None = None) -> tuple[int, str | None, str]:
        hdrs = dict(headers or {})
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.headers.get("Allow"), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers.get("Allow"), exc.read().decode("utf-8", "replace")

    try:
        # 1. Health locks
        st, _, txt = _req("GET", "/api/health")
        assert st == 200
        health = json.loads(txt)
        assert health["live_inference"] == "HOLD"
        assert health["mnemosyne_tier2"] == "LOCKED"
        assert health["production"] == "HOLD"
        assert health["financial_authority"] == "NONE"

        # 2. Disallowed methods (405 + Allow)
        st, allow, _ = _req("GET", "/api/intake/csv")
        assert st == 405 and allow == "POST", f"Expected 405 POST for GET /api/intake/csv, got {st} {allow}"
        for m in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"):
            st, allow, _ = _req(m, "/api/health")
            assert st == 405 and allow == "GET", f"Expected 405 GET for {m} /api/health, got {st} {allow}"

        # 3. Host / Origin spoofing (403)
        st, _, _ = _req("GET", "/api/health", headers={"Host": "evil.example:8788"})
        assert st == 403
        st, _, _ = _req("GET", "/api/scene", headers={"Origin": "http://evil.example"})
        assert st == 403

        # 4. HPP duplicate query params & traversal (400)
        st, _, _ = _req("GET", "/api/imperium/visual-routing?as_of=2026-10-15&as_of=2026-10-16")
        assert st == 400
        st, _, _ = _req("GET", "/api/imperium/unified-workspace?tenant=a&tenant=b")
        assert st == 400
        st, _, _ = _req("GET", "/api/imperium/unified-workspace?tenant=../etc")
        assert st == 400

        # 5. Unauthorized CSV intake (403), HPP CSV intake (400), oversized POST (413)
        st, _, _ = _req(
            "POST",
            "/api/intake/csv",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"contract_kind": "tickets", "csv_text": "a,b\n1,2\n"}).encode("utf-8"),
        )
        assert st == 403
        st, _, _ = _req(
            "POST",
            "/api/intake/csv?contract_kind=tickets&contract_kind=invoices&authorize_read_only=true",
            headers={"Content-Type": "text/csv"},
            body=b"a,b\n1,2\n",
        )
        assert st == 400
        st, _, _ = _req(
            "POST",
            "/api/intake/csv",
            headers={"Content-Type": "application/json"},
            body=b"{" + (b" " * (MAX_CSV_PAYLOAD_BYTES + 1024)) + b"}",
        )
        assert st == 413

        # 6. Self-REA MSE export headers & body
        st, _, mse = _req("GET", "/api/sax-os/self-rea?format=mse")
        assert st == 200 and "FAMIX" in mse
        print("V26_LIVE_HTTP_SERVER=PASS")
    finally:
        srv.shutdown()
        srv.server_close()


def _run_all() -> int:
    tests = [
        test_v26_bug1_replay_scrubber_guard_and_node_syntax,
        test_v26_visual_harmony_dark_palette_and_label_decluttering,
        test_v26_manifest_allowlist_and_governance_locks,
        test_v26_white_hat_static_and_decimal_conservation,
        test_v26_gray_hat_adversarial_payloads_and_receipts,
        test_v26_gray_hat_live_loopback_http_adversarial,
    ]
    t0 = time.perf_counter()
    for fn in tests:
        ts = time.perf_counter()
        fn()
        print(f"PASS {fn.__name__} ({time.perf_counter() - ts:.3f}s)")
    print(f"ALL {len(tests)}/{len(tests)} V26 LEGACY REDUX TESTS PASSED in {time.perf_counter() - t0:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
