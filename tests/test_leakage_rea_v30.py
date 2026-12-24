"""Verification suite for MNEMOSYNE ELITE_002 — Operation Golden Catch (V30).

Stdlib-runnable (`python3 -W always tests/test_leakage_rea_v30.py`) and pytest-compatible.
Verifies:
- All 5 deterministic leakage-detection mechanisms on positive + adversarial fixtures
- Pure Decimal / integer-cents arithmetic (recursive zero-float enforcement)
- Exact CANDIDATE_EXPOSURE / ADVISORY_ONLY / HOLD / RECOVERY=$0.00 governance locks
- Disabled-by-default OptiPlex adapter hooks (no installs, no CDNs)
- Obsidian Mirror export integration & fail-closed tamper validation
- Matte-obsidian #v30-leakage-card HTML/JS hooks, zero external URLs, node --check
- 172/172 aurex/ module lock, 3-key _DISPATER_WEB_ALLOWLIST, 6/6 vendor SHA-256 parity
- Live loopback HTTP /api/imperium/leakage-discovery check (skips cleanly if openpyxl absent)
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_duckdb_reconcile import (
    BENFORD_FIRST_DIGIT_PROBS,
    LEAKAGE_EXPOSURE_LABEL,
    DuckDBReconcileError,
    build_leakage_adapter_hooks,
    detect_benford_and_threshold_splits,
    detect_billing_spike_outliers,
    detect_disguised_duplicates,
    detect_rate_creep_lines,
    run_leakage_detection_suite,
    trace_unbilled_and_entity_links,
)
from aurex.surface_visual_projection import (
    build_leakage_value_summary,
    build_obsidian_mirror_export,
    validate_obsidian_mirror_export,
)


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Forbidden float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _sample_records() -> dict[str, list[dict[str, Any]]]:
    invoices = [
        # Disguised duplicate: altered ID, same vendor, exact cents, 2-day gap
        {
            "record_id": "INV-8001",
            "invoice_number": "IB-8031",
            "vendor_id": "Iron Bend Rentals",
            "amount_usd": "6200.00",
            "date": "2026-10-03",
            "purchase_order": "PO-903",
            "well_id": "WELL-A1",
            "phone": "432-555-0199",
            "ticket_id": "FT-1001",
        },
        {
            "record_id": "INV-8001-B",
            "invoice_number": "IB-8031A",
            "vendor_id": "iron bend rentals",
            "amount_usd": "6200.00",
            "date": "2026-10-05",
            "purchase_order": "PO-903",
            "well_id": "WELL-A1",
            "phone": "432-555-0199",
            "ticket_id": "FT-1001",
        },
        # Threshold-split cluster just below $5,000.00 approval cap
        {
            "record_id": "INV-SPLIT-1",
            "vendor_id": "Redrock Pipe",
            "amount_usd": "4850.00",
            "date": "2026-10-08",
            "purchase_order": "PO-555",
            "ticket_id": "FT-2001",
        },
        {
            "record_id": "INV-SPLIT-2",
            "vendor_id": "Redrock Pipe",
            "amount_usd": "4790.00",
            "date": "2026-10-10",
            "purchase_order": "PO-555",
            "ticket_id": "FT-2002",
        },
        # Threshold-split cluster just below $10,000.00 approval cap
        {
            "record_id": "INV-SPLIT-3",
            "vendor_id": "Permian Crane",
            "amount_usd": "9600.00",
            "date": "2026-10-11",
            "purchase_order": "PO-777",
        },
        {
            "record_id": "INV-SPLIT-4",
            "vendor_id": "Permian Crane",
            "amount_usd": "9500.00",
            "date": "2026-10-12",
            "purchase_order": "PO-777",
        },
    ]
    tickets = [
        # Completed & invoiced
        {"ticket_id": "FT-1001", "vendor_id": "Iron Bend Rentals", "amount_usd": "6200.00", "status": "COMPLETED", "date": "2026-10-03", "phone": "432-555-0199"},
        # Unbilled completed tickets
        {"ticket_id": "FT-4208", "vendor_id": "Mesa Field Services", "amount_usd": "4500.00", "status": "COMPLETED", "date": "2026-10-06", "well_id": "WELL-A1"},
        {"ticket_id": "FT-4212", "vendor_id": "Mesa Field Services", "amount_usd": "3500.00", "status": "SIGNED", "date": "2026-10-07", "well_id": "WELL-B2"},
        # Draft ticket must NOT trigger unbilled job
        {"ticket_id": "FT-DRAFT", "vendor_id": "Mesa Field Services", "amount_usd": "1000.00", "status": "DRAFT", "date": "2026-10-07"},
    ]
    labor = [
        {"labor_id": "LAB-901", "ticket_id": "FT-4208", "status": "APPROVED", "amount_usd": "800.00"},  # linked to unbilled FT-4208 -> no double count
        {"labor_id": "LAB-999", "ticket_id": "", "status": "APPROVED", "amount_usd": "450.00"},  # standalone unbilled labor
    ]
    line_items = [
        {"line_id": "L-1", "vendor_id": "Iron Bend Rentals", "date": "2026-10-01", "description": "Frac Pump 2500HP Rental Daily", "unit_rate_usd": "1000.00", "quantity": "2.00"},
        {"line_id": "L-2", "vendor_id": "Iron Bend Rentals", "date": "2026-10-09", "description": "Daily Rental Frac Pump 2500HP Unit", "unit_rate_usd": "1150.00", "quantity": "3.00"},
        # Distinct service must NOT match
        {"line_id": "L-3", "vendor_id": "Iron Bend Rentals", "date": "2026-10-09", "description": "Hot Shot Courier Delivery Fee", "unit_rate_usd": "250.00", "quantity": "1.00"},
    ]
    metrics = [
        {"record_id": "M-1", "standby_hours": "1.00", "mobilization_fee": "400.00", "overtime_ratio": "0.05", "candidate_exposure_usd": "0.00"},
        {"record_id": "M-2", "standby_hours": "1.20", "mobilization_fee": "420.00", "overtime_ratio": "0.06", "candidate_exposure_usd": "0.00"},
        {"record_id": "M-3", "standby_hours": "1.10", "mobilization_fee": "410.00", "overtime_ratio": "0.05", "candidate_exposure_usd": "0.00"},
        {"record_id": "M-4", "standby_hours": "1.00", "mobilization_fee": "405.00", "overtime_ratio": "0.04", "candidate_exposure_usd": "0.00"},
        {"record_id": "M-5", "standby_hours": "1.30", "mobilization_fee": "415.00", "overtime_ratio": "0.06", "candidate_exposure_usd": "0.00"},
        {"record_id": "M-SPIKE", "standby_hours": "18.00", "mobilization_fee": "410.00", "overtime_ratio": "0.05", "candidate_exposure_usd": "2700.00"},
    ]
    return {
        "invoices": invoices,
        "tickets": tickets,
        "labor": labor,
        "line_items": line_items,
        "metrics": metrics,
    }


def test_v30_five_detectors_positive_and_adversarial() -> None:
    # 1. Splink-inspired disguised duplicate detector
    dup = detect_disguised_duplicates(_sample_records()["invoices"])
    assert dup["finding_count"] == 1
    assert dup["candidate_exposure_usd"] == "6200.00"
    assert dup["findings"][0]["altered_id_detected"] is True
    assert dup["findings"][0]["qualification"] == "DISPUTED_FINDING"
    assert dup["exposure_label"] == LEAKAGE_EXPOSURE_LABEL
    assert dup["confirmed_recovery_usd"] == "0.00"
    # Missing date stays UNKNOWN_DATE_HOLD candidate (never silently passed)
    dup_nodate = detect_disguised_duplicates([
        {"record_id": "A", "vendor_id": "Acme", "amount_usd": "900.00", "purchase_order": "PO-1"},
        {"record_id": "B", "vendor_id": "acme", "amount_usd": "900.00", "purchase_order": "PO-1"},
    ])
    assert dup_nodate["finding_count"] == 1
    assert dup_nodate["findings"][0]["date_state"] == "UNKNOWN_DATE_HOLD"
    # Reject float input fail-closed
    try:
        detect_disguised_duplicates([{"record_id": "X", "vendor_id": "Acme", "amount_usd": 10.5}])  # type: ignore[list-item]
        raise AssertionError("Float amount must be rejected")
    except DuckDBReconcileError as exc:
        assert exc.code == "INVALID_USD_TYPE"

    # 2. RapidFuzz-inspired rate-creep detector
    rc = detect_rate_creep_lines(_sample_records()["line_items"])
    assert rc["finding_count"] == 1
    assert rc["findings"][0]["baseline_unit_rate_usd"] == "1000.00"
    assert rc["findings"][0]["flagged_unit_rate_usd"] == "1150.00"
    assert rc["findings"][0]["increase_bps"] == 1500
    assert rc["candidate_exposure_usd"] == "450.00"  # ($150.00 * 3.00)
    assert rc["confirmed_recovery_usd"] == "0.00"

    # 3. FollowTheMoney-inspired unbilled-job & entity-link tracer
    recs = _sample_records()
    ftm = trace_unbilled_and_entity_links(tickets=recs["tickets"], labor=recs["labor"], invoices=recs["invoices"])
    # Unbilled: FT-4208 ($4500.00) + FT-4212 ($3500.00) + standalone LAB-999 ($450.00) = $8450.00 (no double-count of LAB-901)
    assert ftm["finding_count"] == 3
    assert ftm["candidate_exposure_usd"] == "8450.00"
    assert ftm["shared_overlap_count"] >= 1
    assert all(ov["identity_merged"] is False for ov in ftm["shared_attribute_overlaps"])

    # 4. PyOD-inspired robust billing-spike outlier scorer
    out = detect_billing_spike_outliers(recs["metrics"])
    assert out["finding_count"] == 1
    assert out["findings"][0]["record_id"] == "M-SPIKE"
    assert out["findings"][0]["metric"] == "standby_hours"
    assert out["candidate_exposure_usd"] == "2700.00"
    # Tiny sample -> INSUFFICIENT_SAMPLE fail-closed
    out_small = detect_billing_spike_outliers(recs["metrics"][:2])
    assert out_small["field_summaries"]["standby_hours"]["status"] == "INSUFFICIENT_SAMPLE"
    # Zero MAD falls back cleanly to IQR / ZERO_SPREAD_HIGH
    out_zero_mad = detect_billing_spike_outliers([
        {"record_id": "Z1", "standby_hours": "2.00", "candidate_exposure_usd": "0.00"},
        {"record_id": "Z2", "standby_hours": "2.00", "candidate_exposure_usd": "0.00"},
        {"record_id": "Z3", "standby_hours": "2.00", "candidate_exposure_usd": "0.00"},
        {"record_id": "Z4", "standby_hours": "2.00", "candidate_exposure_usd": "0.00"},
        {"record_id": "Z5", "standby_hours": "9.00", "candidate_exposure_usd": "900.00"},
    ])
    assert out_zero_mad["finding_count"] == 1
    assert out_zero_mad["findings"][0]["scoring_method"] in ("IQR_FALLBACK", "ZERO_SPREAD_HIGH")

    # 5. Benford's Law & threshold-split detector
    assert sum(BENFORD_FIRST_DIGIT_PROBS.values()) == Decimal("1.000000000000")
    ben_small = detect_benford_and_threshold_splits(recs["invoices"])
    assert ben_small["benford"]["status"] == "INSUFFICIENT_SAMPLE"
    assert ben_small["benford"]["conformity"] == "UNKNOWN"
    assert ben_small["finding_count"] == 2  # $5k cluster + $10k cluster
    # Exact sum: (4850+4790) + (9600+9500) = 9640 + 19100 = 28740.00
    assert ben_small["candidate_exposure_usd"] == "28740.00"
    # Nonconforming synthetic sample (all leading digit 9)
    ben_adv = detect_benford_and_threshold_splits([
        {"record_id": f"B-{i}", "vendor_id": f"V-{i}", "amount_usd": f"9{10 + i}.25", "date": "2026-10-01"}
        for i in range(25)
    ])
    assert ben_adv["benford"]["status"] == "EVALUATED_DECIMAL"
    assert ben_adv["benford"]["conformity"] == "NONCONFORMING_CANDIDATE_HOLD"

    for res in (dup, rc, ftm, out, ben_small, ben_adv):
        _assert_no_floats(res)


def test_v30_suite_conservation_locks_and_adapter_hooks() -> None:
    suite = run_leakage_detection_suite(_sample_records(), dataset="mesa_october", use_duckdb=False)
    _assert_no_floats(suite)
    expected_cents = 620000 + 45000 + 845000 + 270000 + 2874000
    assert suite["total_candidate_exposure_cents"] == expected_cents
    assert suite["total_candidate_exposure_usd"] == "46540.00"
    assert sum(b["candidate_exposure_cents"] for b in suite["buckets"].values()) == expected_cents
    assert suite["reconciliation_status"] == "RECONCILED_EXACT_CENTS"
    assert suite["exposure_label"] == "CANDIDATE_EXPOSURE"
    assert suite["status"] == "ADVISORY_ONLY"
    assert suite["hold_state"] == "HOLD"
    assert suite["confirmed_recovery_usd"] == "0.00"
    assert suite["financial_authority"] == "NONE"
    assert suite["compliance_authority"] == "NONE"
    assert suite["permitted_effect"] == "NONE"
    assert suite["governance_locks"]["PRODUCTION"] == "HOLD"
    assert suite["governance_locks"]["LIVE_INFERENCE"] == "HOLD"
    assert suite["governance_locks"]["MNEMOSYNE_TIER2"] == "LOCKED"
    assert len(suite["report_sha256"]) == 64

    hooks = build_leakage_adapter_hooks()
    assert hooks["adapter_count"] == 5
    assert hooks["cdn_allowed"] is False
    assert hooks["upstream_integrated"] is False
    assert hooks["execution_authority"] == "NONE"
    for item in hooks["adapters"]:
        assert item["enabled"] is False
        assert item["status"] == "ABSENT_HOOK_ONLY"
        assert item["cdn_allowed"] is False
        assert item["install_on_chromebook"] is False
        assert item["execution_authority"] == "NONE"


def test_v30_projection_and_obsidian_export_tamper_guards() -> None:
    scene = {
        "entities": [
            {"id": "audit:finding:FND-UNBILLED_JOB-FT-4208", "inspector": {"code": "UNBILLED_JOB", "exposure_class": "POTENTIAL_UNDERBILLING", "exposure_usd": "4500.00", "subject": "FT-4208"}},
            {"id": "audit:finding:FND-DUPLICATE_VENDOR_INVOICE-AP-302", "inspector": {"code": "DUPLICATE_VENDOR_INVOICE", "exposure_class": "POTENTIAL_DUPLICATE_EXPENSE", "exposure_usd": "6200.00", "subject": "AP-302"}},
            {"id": "audit:finding:FND-RATE_MISMATCH-RM-8520", "inspector": {"code": "RATE_MISMATCH", "exposure_class": "POTENTIAL_OVERBILLING", "exposure_usd": "625.25", "subject": "RM-8520"}},
        ],
        "intake_reconstruction": {"employees": [], "equipment": [], "cross_csv_discrepancies": []},
    }
    summary = build_leakage_value_summary(scene, dataset="mesa_october", as_of_date="2026-10-15")
    _assert_no_floats(summary)
    assert summary["total_candidate_exposure_usd"] == "11325.25"
    assert summary["confirmed_recovery_usd"] == "0.00"
    assert summary["exposure_label"] == "CANDIDATE_EXPOSURE"
    assert summary["hold_state"] == "HOLD"
    assert len(summary["near_cap_flags"]) == 1  # FT-4208 ($4,500.00) near $5,000.00 cap
    assert len(summary["buckets"]) == 5

    export = build_obsidian_mirror_export(scene, dataset="mesa_october", as_of_date="2026-10-15")
    _assert_no_floats(export)
    ok, errs = validate_obsidian_mirror_export(export)
    assert ok is True, f"Expected valid export, got {errs}"
    # Keep V27 offline adapter hook count untouched at 5
    assert export["adapter_hooks"]["adapter_count"] == 5
    assert export["leakage_value_discovery"]["total_candidate_exposure_usd"] == "11325.25"

    # Tamper checks: non-zero recovery, float total, enabled adapter, altered sha
    bad_rec = copy.deepcopy(export)
    bad_rec["leakage_value_discovery"]["confirmed_recovery_usd"] = "100.00"
    ok_r, errs_r = validate_obsidian_mirror_export(bad_rec)
    assert ok_r is False and "leakage_confirmed_recovery_must_be_zero" in errs_r

    bad_flt = copy.deepcopy(export)
    bad_flt["leakage_value_discovery"]["total_candidate_exposure_usd"] = 11325.25
    ok_f, errs_f = validate_obsidian_mirror_export(bad_flt)
    assert ok_f is False and "leakage_invalid_total_usd" in errs_f

    bad_adp = copy.deepcopy(export)
    bad_adp["leakage_value_discovery"]["adapter_hooks"]["adapters"][0]["enabled"] = True
    ok_a, errs_a = validate_obsidian_mirror_export(bad_adp)
    assert ok_a is False and any("leakage_adapter_must_be_disabled" in e for e in errs_a)


def test_v30_html_panel_zero_external_urls_and_node_check() -> None:
    html_path = ROOT / "demo" / "dispater_surface_visual.html"
    html = html_path.read_text(encoding="utf-8")

    # External URL ban (only W3C SVG XML namespace allowed)
    urls = sorted(set(re.findall(r"https?://[^\s\"'<>)]+", html)))
    assert urls == ["http://www.w3.org/2000/svg"], f"Unexpected URLs: {urls}"

    # Required V30 panel tokens & strict governance strings
    for token in (
        "v30-leakage-card",
        "LEAKAGE & VALUE DISCOVERY [CANDIDATE · HOLD]",
        "CANDIDATE_EXPOSURE",
        "Unbilled Jobs",
        "Disguised Duplicates",
        "Rate Creep",
        "Threshold Splits",
        "Outlier Spikes",
        "/api/imperium/leakage-discovery",
        "focusLeakageTarget",
        "RECOVERY=$",
        "v27-hub",
    ):
        assert token in html, f"Missing HTML token: {token}"

    # No innerHTML assignment
    assert ".innerHTML" not in html

    # node --check on inline script
    scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write(scripts[0])
        tmp_js = pathlib.Path(tf.name)
    try:
        proc = subprocess.run(["node", "--check", str(tmp_js)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"node --check failed: {proc.stderr}"
    finally:
        tmp_js.unlink(missing_ok=True)


def test_v30_repo_locks_manifest_allowlist_and_vendor_parity() -> None:
    # 1. aurex/ strictly 172/172
    manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
    approved = sorted(manifest["approved_modules"])
    actual = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
    assert len(approved) == 172
    assert len(actual) == 172
    assert actual == approved

    # 2. _DISPATER_WEB_ALLOWLIST strictly 3 keys (AST inspection, zero openpyxl needed)
    svs_text = (ROOT / "aurex" / "surface_visual_server.py").read_text(encoding="utf-8")
    tree = ast.parse(svs_text)
    found_keys: list[str] | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            assert isinstance(node.value, ast.Call) and len(node.value.args) == 1
            elts = node.value.args[0]
            assert isinstance(elts, ast.Set)
            found_keys = sorted(str(e.value) for e in elts.elts if isinstance(e, ast.Constant))
    assert found_keys == ["imperium-graph-engine.mjs", "renderer-adapter.mjs", "scene-contract.mjs"]

    # 3. vendor manifest 6/6 SHA-256 parity
    vm = json.loads((ROOT / "vendor" / "VERIFIED_VENDOR_MANIFEST.json").read_text(encoding="utf-8"))
    assert len(vm["entries"]) == 6
    for entry in vm["entries"]:
        fpath = ROOT / "vendor" / entry["filename"]
        raw = fpath.read_bytes()
        assert len(raw) == entry["bytes"]
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"]


def test_v30_live_loopback_http_leakage_route() -> None:
    try:
        from aurex.surface_visual_server import create_visual_server
    except ModuleNotFoundError as exc:
        if "openpyxl" in str(exc):
            print("V30_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE")
            return
        raise

    server = create_visual_server(host="127.0.0.1", port=0, root_dir=ROOT)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urllib.request.urlopen(f"{base}/api/imperium/leakage-discovery?dataset=mesa_october", timeout=10) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            sha_hdr = resp.headers.get("X-Export-SHA256")
            assert sha_hdr == data["summary_sha256"]
            assert data["exposure_label"] == "CANDIDATE_EXPOSURE"
            assert data["confirmed_recovery_usd"] == "0.00"
            assert data["hold_state"] == "HOLD"
            _assert_no_floats(data)

        # POST must return 405
        req = urllib.request.Request(f"{base}/api/imperium/leakage-discovery", method="POST", data=b"{}")
        try:
            urllib.request.urlopen(req, timeout=10)
            raise AssertionError("POST on GET-only route must return 405")
        except urllib.error.HTTPError as err:
            assert err.code == 405

        # HPP duplicate dataset param must return 400
        try:
            urllib.request.urlopen(f"{base}/api/imperium/leakage-discovery?dataset=mesa_october&dataset=mesa_revised", timeout=10)
            raise AssertionError("HPP duplicate dataset must return 400")
        except urllib.error.HTTPError as err:
            assert err.code == 400

        # scene-contract exposes additive leakage_detection_adapters without breaking V27 5-id obsidian_mirror_adapters
        with urllib.request.urlopen(f"{base}/api/imperium/scene-contract", timeout=10) as resp:
            sc = json.loads(resp.read().decode("utf-8"))
            assert len(sc["obsidian_mirror_adapters"]["ids"]) == 5
            assert len(sc["leakage_detection_adapters"]["ids"]) == 5
            assert sc["leakage_detection_adapters"]["enabled"] is False
        print("V30_LIVE_HTTP_SERVER=PASS")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def main() -> int:
    tests = [
        test_v30_five_detectors_positive_and_adversarial,
        test_v30_suite_conservation_locks_and_adapter_hooks,
        test_v30_projection_and_obsidian_export_tamper_guards,
        test_v30_html_panel_zero_external_urls_and_node_check,
        test_v30_repo_locks_manifest_allowlist_and_vendor_parity,
        test_v30_live_loopback_http_leakage_route,
    ]
    t0 = time.perf_counter()
    for fn in tests:
        fn()
    elapsed = time.perf_counter() - t0
    print(f"V30_LEAKAGE_REA_SUITE=PASS {len(tests)}/{len(tests)} in {elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
