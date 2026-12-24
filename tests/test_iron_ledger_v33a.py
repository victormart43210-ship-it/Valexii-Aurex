"""Verification suite for MNEMOSYNE ELITE_002 — Operation Iron Ledger (V33A).

Stdlib-runnable (`python3 -W always tests/test_iron_ledger_v33a.py`) and pytest-compatible.
Zero openpyxl/duckdb/pytest skip on the live loopback ThreadingHTTPServer test.

Verifies:
1. Forensic Proof-of-Cash & REA Source-to-Ledger Tie-Out (exact Decimal/cents, float/NaN/Inf rejection,
   zero silent cross-job offset, explicit missing_link_ledger citations).
2. DOT 49 CFR Audit & Inspection Readiness across all 6 FMCSA pillars (`unknown != pass`,
   exact counts, deterministic readiness bands, HOS Decimal hours & float rejection).
3. Obsidian Equipment Make/Model Registry & Worldwide OEM Search Manifest (offline-first,
   mounted SHA-256 verification vs tampered/unmounted hold, `GATED_OPTIPLEX_ONLY`,
   `live_network_executed=False`).
4. Closed-Loop Amelioration Playbook (every variance/deficiency/missing doc mapped,
   required fields, `AUTO_CLEAR_ALLOWED=False`, exact `amelioration_readiness_delta`).
5. Unconditional live loopback ThreadingHTTPServer tests for GET /api/imperium/dot-equipment-readiness
   (200 OK, X-Payload-SHA256 exact byte match, section filter, 400 HPP duplicate params,
   403 bad Origin, 405 on POST).
6. Subprocess tests of scripts/dispater_ops_unix.py (JSON/summary stdout, stderr diagnostics,
   POSIX exit codes 0=CLEAN, 2=HOLD_OR_DEFICIENCY_PRESENT, 1=ERROR).
7. Hard locks: aurex/ 172/172 manifest match, _DISPATER_WEB_ALLOWLIST strictly 3 keys,
   recursive zero-float enforcement, governance locks intact.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_amelioration_chart import (
    AMELIORATION_PLAYBOOK_SCHEMA,
    build_closed_loop_amelioration_playbook,
)
from aurex.audit_business_reconstruction import (
    DOT_AUDIT_READINESS_SCHEMA,
    EQUIPMENT_REGISTRY_SCHEMA,
    IRON_LEDGER_BUNDLE_SCHEMA,
    PROOF_OF_CASH_SCHEMA,
    build_equipment_registry,
    build_iron_ledger_bundle,
    build_iron_ledger_corpus,
    build_proof_of_cash_tie_out,
    evaluate_dot_audit_readiness,
)
from aurex.surface_visual_server import _DISPATER_WEB_ALLOWLIST, create_visual_server


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Forbidden float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _assert_locks(locks: dict[str, Any]) -> None:
    assert locks["PRODUCTION"] == "HOLD"
    assert locks["FINANCIAL_AUTHORITY"] == "NONE"
    assert locks["COMPLIANCE_AUTHORITY"] == "NONE"
    assert locks["LIVE_INFERENCE"] == "HOLD"
    assert locks["MNEMOSYNE_TIER2"] == "LOCKED"
    assert locks["STATUS"] == "ADVISORY_ONLY"
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _mount_clean_vault(tmpdir: pathlib.Path) -> dict[str, str]:
    """Create real local PDF files under tmpdir for JLG 1055 clean verification."""
    doc_dir = tmpdir / "equipment" / "jlg-1055"
    doc_dir.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    for doc_type in ("OEM_OPERATOR_MANUAL", "OEM_SERVICE_MANUAL", "LOAD_CHART", "PM_HOUR_MILE_SCHEDULE"):
        content = f"%PDF-1.4\n% SYNTHETIC_TEST_FIXTURE {doc_type}\n".encode("utf-8")
        fpath = doc_dir / f"{doc_type.lower()}.pdf"
        fpath.write_bytes(content)
        hashes[doc_type] = hashlib.sha256(content).hexdigest()
    return hashes


def test_proof_of_cash_tie_out_exactness_and_adversarial() -> None:
    corpus = build_iron_ledger_corpus("basin_ridge")
    tie = build_proof_of_cash_tie_out(corpus)
    _assert_no_floats(tie)
    _assert_locks(tie["governance_locks"])
    assert tie["schema"] == PROOF_OF_CASH_SCHEMA
    assert tie["tie_out_status"] == "RECONCILED_WITH_GAPS"
    assert tie["has_blocking_gap"] is True
    # FT-101 ($1000) + FT-102 ($600) + FT-103:r2 ($2000) = $3600.00 verified
    assert tie["verified_ticket_total_usd"] == "3600.00"
    # INV-101 ($1000) + INV-103 ($2000) + INV-104 ($1350 disputed) = $4350.00 billed
    assert tie["billed_total_usd"] == "4350.00"
    assert tie["unbilled_work_exposure_usd"] == "600.00"
    assert tie["unmatched_invoice_usd"] == "1350.00"
    assert tie["reconciled_tie_out_delta_usd"] == "0.00"
    assert tie["open_receivables_usd"] == "700.00"
    assert tie["missing_link_count"] >= 5
    src_ids = {r["source_record_id"] for r in tie["missing_link_ledger"]}
    assert any("FT-102" in s for s in src_ids)
    assert any("INV-104" in s for s in src_ids)
    assert any("FT-104" in s for s in src_ids)

    # Adversarial: float, bool, NaN, Infinity MUST be rejected fail-closed
    for bad_val in (100.0, True, Decimal("NaN"), Decimal("Infinity"), "100.123", "abc"):
        bad_corpus = build_iron_ledger_corpus("iron_ledger_clean")
        bad_corpus["field_tickets"][0]["amount_usd"] = bad_val
        try:
            build_proof_of_cash_tie_out(bad_corpus)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError rejecting {bad_val!r}")

    # Adversarial: overbilling on one ticket MUST NOT offset unbilled on another
    cross_corpus = build_iron_ledger_corpus("iron_ledger_clean")
    cross_corpus["field_tickets"].append(
        {
            "ticket_id": "CL-FT-02",
            "revision": 1,
            "is_active": True,
            "job_id": "CL-JOB-02",
            "equipment_id": "CL-UNIT-01",
            "vendor_id": "CL-VEND-01",
            "amount_usd": "500.00",
            "status": "VERIFIED",
            "source_record_id": "src:cl:ft02:r1",
        }
    )
    cross_corpus["invoices"][0]["amount_usd"] = "1700.00"
    cross_tie = build_proof_of_cash_tie_out(cross_corpus)
    assert cross_tie["unbilled_work_exposure_usd"] == "500.00"
    assert cross_tie["unmatched_invoice_usd"] == "500.00"
    assert cross_tie["reconciled_tie_out_delta_usd"] == "0.00"
    assert any(r["gap_kind"] == "OVERBILLED_TICKET" for r in cross_tie["missing_link_ledger"])


def test_dot_49cfr_readiness_six_pillars_and_unknown_never_passes() -> None:
    corpus = build_iron_ledger_corpus("basin_ridge")
    dot = evaluate_dot_audit_readiness(corpus, as_of_date="2026-10-15")
    _assert_no_floats(dot)
    _assert_locks(dot["governance_locks"])
    assert dot["schema"] == DOT_AUDIT_READINESS_SCHEMA
    assert dot["unknown_equals_pass"] is False
    assert dot["pillar_count"] == 6
    assert dot["readiness_band"] == "MISSING_EVIDENCE_HOLD"
    assert dot["verified_count"] == 1
    assert dot["expiring_soon_count"] == 1  # HOS-101 (63.50h / 9.75h -> APPROACHING_OVERTIME)
    assert dot["expired_or_missing_count"] == 5
    assert dot["unknown_count"] == 2  # PART_382 UNKNOWN + PART_393_396 MISSING

    pillar_ids = {p["pillar_id"] for p in dot["pillars"]}
    assert pillar_ids == {"PART_391", "PART_382", "PART_395", "PART_396_17", "PART_396_11", "PART_393_396"}

    # Clean corpus -> AUDIT_READY_CANDIDATE
    clean_dot = evaluate_dot_audit_readiness(build_iron_ledger_corpus("iron_ledger_clean"), as_of_date="2026-10-15")
    assert clean_dot["readiness_band"] == "AUDIT_READY_CANDIDATE"
    assert clean_dot["verified_count"] == 6
    assert clean_dot["expired_or_missing_count"] == 0
    assert clean_dot["unknown_count"] == 0

    # Empty DOT records -> MISSING_EVIDENCE_HOLD (all 6 pillars missing)
    empty_dot = evaluate_dot_audit_readiness({"dot_records": []}, as_of_date="2026-10-15")
    assert empty_dot["readiness_band"] == "MISSING_EVIDENCE_HOLD"
    assert empty_dot["verified_count"] == 0
    assert empty_dot["expired_or_missing_count"] == 6
    assert empty_dot["unknown_count"] == 6

    # Deficient (expired only, no unknown/missing) -> DEFICIENT_HOLD
    def_corpus = build_iron_ledger_corpus("iron_ledger_clean")
    def_corpus["dot_records"][0]["status"] = "EXPIRED"
    def_dot = evaluate_dot_audit_readiness(def_corpus, as_of_date="2026-10-15")
    assert def_dot["readiness_band"] == "DEFICIENT_HOLD"

    # Adversarial: float HOS hours MUST be rejected
    bad_hos = build_iron_ledger_corpus("iron_ledger_clean")
    bad_hos["dot_records"][2]["hours_7day"] = 42.5
    try:
        evaluate_dot_audit_readiness(bad_hos, as_of_date="2026-10-15")
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError rejecting float hours_7day")


def test_equipment_registry_offline_manifest_and_vault_sha256() -> None:
    corpus = build_iron_ledger_corpus("basin_ridge")
    reg = build_equipment_registry(corpus)
    _assert_no_floats(reg)
    _assert_locks(reg["governance_locks"])
    assert reg["schema"] == EQUIPMENT_REGISTRY_SCHEMA
    assert reg["vault_mounted"] is False
    assert reg["network_execution"] == "GATED_OPTIPLEX_ONLY"
    assert reg["live_network_executed"] is False
    assert reg["asset_count"] == 5
    assert reg["verified_doc_count"] == 0
    assert reg["missing_doc_count"] > 0

    for entry in reg["oem_search_manifest"]:
        assert entry["network_execution"] == "GATED_OPTIPLEX_ONLY"
        assert entry["live_network_executed"] is False
        assert entry["canonical_query_strings"]
        assert entry["target_doc_types"]

    # Mounted vault with real SHA-256 verification
    with tempfile.TemporaryDirectory() as td:
        vroot = pathlib.Path(td)
        hashes = _mount_clean_vault(vroot)
        clean_corpus = build_iron_ledger_corpus("iron_ledger_clean")
        clean_corpus["equipment_assets"][0]["expected_doc_sha256"] = hashes
        mounted_reg = build_equipment_registry(clean_corpus, vault_root=vroot)
        assert mounted_reg["vault_mounted"] is True
        assert mounted_reg["verified_doc_count"] == 4
        assert mounted_reg["missing_doc_count"] == 0

        # Tampered expected SHA-256 MUST fail closed
        clean_corpus["equipment_assets"][0]["expected_doc_sha256"]["LOAD_CHART"] = "0" * 64
        tampered_reg = build_equipment_registry(clean_corpus, vault_root=vroot)
        assert tampered_reg["verified_doc_count"] == 3
        assert tampered_reg["missing_doc_count"] == 1
        assert tampered_reg["assets"][0]["missing_required_docs"][0]["mount_status"] == "DISPUTED_SHA256_MISMATCH"

    # Unrecognized Make/Model stays UNKNOWN_MAKE_MODEL_HOLD
    unk_reg = build_equipment_registry(
        {"equipment_assets": [{"unit_id": "U-99", "make": "MysteryCo", "model": "X-9000", "serial_or_vin": "SN-99"}]}
    )
    assert unk_reg["assets"][0]["catalog_match"] == "UNKNOWN_MAKE_MODEL_HOLD"
    assert unk_reg["missing_doc_count"] == 3


def test_closed_loop_amelioration_playbook_invariants() -> None:
    bundle = build_iron_ledger_bundle(dataset="basin_ridge", as_of_date="2026-10-15")
    _assert_no_floats(bundle)
    _assert_locks(bundle["governance_locks"])
    assert bundle["schema"] == IRON_LEDGER_BUNDLE_SCHEMA
    assert bundle["hold_or_deficiency_present"] is True

    pb = bundle["amelioration_playbook"]
    assert pb["schema"] == AMELIORATION_PLAYBOOK_SCHEMA
    assert pb["governance"]["AUTO_CLEAR_ALLOWED"] is False
    assert pb["governance"]["STATUS"] == "ADVISORY_ONLY"
    assert pb["governance"]["FINANCIAL_AUTHORITY"] == "NONE"
    assert pb["governance"]["COMPLIANCE_AUTHORITY"] == "NONE"

    domains_seen = {a["domain"] for a in pb["actions"]}
    assert domains_seen == {"FINANCIAL_RECON", "DOT_COMPLIANCE", "EQUIPMENT_DOCS"}

    required_keys = {
        "action_id",
        "domain",
        "priority",
        "blocking_hold_id",
        "root_cause_summary",
        "required_evidence_artifact",
        "regulatory_or_accounting_basis",
        "deterministic_clearance_rule",
        "governance_lock",
    }
    for act in pb["actions"]:
        assert required_keys.issubset(act.keys())
        assert act["governance_lock"]["AUTO_CLEAR_ALLOWED"] is False
        assert act["governance_lock"]["STATUS"] == "ADVISORY_ONLY"
        assert act["governance_lock"]["AUTHORITY"] == "NONE"

    delta = pb["amelioration_readiness_delta"]
    assert delta["auto_cleared_count"] == 0
    assert delta["current_blocking_holds"] == (
        delta["by_priority"]["P0_BLOCKING_HOLD"] + delta["by_priority"]["P1_HIGH"]
    )
    assert delta["eligible_for_human_reverification_count"] == delta["current_blocking_holds"]
    assert sum(delta["by_domain"].values()) == pb["action_count"]
    assert len(pb["playbook_sha256"]) == 64

    # Calling directly with empty inputs produces zero actions cleanly
    empty_pb = build_closed_loop_amelioration_playbook()
    assert empty_pb["action_count"] == 0
    assert empty_pb["amelioration_readiness_delta"]["auto_cleared_count"] == 0


def test_live_loopback_http_route_stdlib_only() -> None:
    """Unconditional live loopback ThreadingHTTPServer test (NO openpyxl skip!)."""
    server = create_visual_server(port=0)
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"

        # 1. 200 OK + exact X-Payload-SHA256 verification
        with urllib.request.urlopen(f"{base}/api/imperium/dot-equipment-readiness?dataset=basin_ridge&section=all", timeout=5) as resp:
            assert resp.status == 200
            raw = resp.read()
            hdr_sha = resp.headers.get("X-Payload-SHA256")
            assert hdr_sha == hashlib.sha256(raw).hexdigest()
            data = json.loads(raw.decode("utf-8"))
            _assert_no_floats(data)
            _assert_locks(data["governance_locks"])
            assert data["schema"] == IRON_LEDGER_BUNDLE_SCHEMA
            assert data["dot_audit_readiness"]["pillar_count"] == 6
            assert data["equipment_registry"]["live_network_executed"] is False

        # 2. Section filter
        with urllib.request.urlopen(f"{base}/api/imperium/dot-equipment-readiness?dataset=basin_ridge&section=dot", timeout=5) as resp:
            assert resp.status == 200
            raw = resp.read()
            assert resp.headers.get("X-Payload-SHA256") == hashlib.sha256(raw).hexdigest()
            sec = json.loads(raw.decode("utf-8"))
            assert sec["section"] == "dot"
            assert "dot_audit_readiness" in sec

        # 3. 400 on HPP duplicate query parameter
        try:
            urllib.request.urlopen(f"{base}/api/imperium/dot-equipment-readiness?dataset=basin_ridge&dataset=mesa_october", timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        else:
            raise AssertionError("Expected 400 on duplicate dataset HPP param")

        # 4. 403 on non-loopback Origin header
        req_bad_origin = urllib.request.Request(
            f"{base}/api/imperium/dot-equipment-readiness?dataset=basin_ridge",
            headers={"Origin": "https://evil.example"},
        )
        try:
            urllib.request.urlopen(req_bad_origin, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
        else:
            raise AssertionError("Expected 403 on invalid Origin")

        # 5. 405 on POST
        req_post = urllib.request.Request(
            f"{base}/api/imperium/dot-equipment-readiness",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req_post, timeout=5)
        except urllib.error.HTTPError as exc:
            assert exc.code == 405
        else:
            raise AssertionError("Expected 405 on POST to GET-only route")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_unix_cli_subprocess_formats_and_exit_codes() -> None:
    cli = str(ROOT / "scripts" / "dispater_ops_unix.py")

    # 1. Hold dataset -> exit 2 + clean JSON stdout + stderr diagnostic
    proc_hold = subprocess.run(
        [sys.executable, cli, "--dataset", "basin_ridge", "--mode", "all", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_hold.returncode == 2, f"Expected exit 2, got {proc_hold.returncode}: {proc_hold.stderr}"
    parsed = json.loads(proc_hold.stdout)
    _assert_no_floats(parsed)
    assert parsed["hold_or_deficiency_present"] is True
    assert "dispater-ops:" in proc_hold.stderr

    # 2. Summary format -> exit 2
    proc_sum = subprocess.run(
        [sys.executable, cli, "--dataset", "basin_ridge", "--mode", "dot", "--format", "summary"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_sum.returncode == 2
    assert "[DOT]" in proc_sum.stdout
    assert "unknown_equals_pass=False" in proc_sum.stdout

    # 3. Clean dataset WITHOUT vault -> exit 2 (unknown != pass!)
    proc_clean_unmounted = subprocess.run(
        [sys.executable, cli, "--dataset", "iron_ledger_clean", "--mode", "all", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_clean_unmounted.returncode == 2

    # 4. Clean dataset WITH real mounted vault -> exit 0 (CLEAN)
    with tempfile.TemporaryDirectory() as td:
        vroot = pathlib.Path(td)
        _mount_clean_vault(vroot)
        proc_clean = subprocess.run(
            [sys.executable, cli, "--dataset", "iron_ledger_clean", "--mode", "all", "--format", "json", "--vault-root", str(vroot)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc_clean.returncode == 0, f"Expected exit 0, got {proc_clean.returncode}: {proc_clean.stderr}"
        clean_json = json.loads(proc_clean.stdout)
        assert clean_json["hold_or_deficiency_present"] is False
        assert clean_json["equipment_registry"]["verified_doc_count"] == 4

    # 5. Unknown dataset -> exit 1 (ERROR)
    proc_err = subprocess.run(
        [sys.executable, cli, "--dataset", "does_not_exist", "--mode", "all", "--format", "json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_err.returncode == 1
    assert "dispater-ops:" in proc_err.stderr


def test_hard_locks_manifest_and_allowlist() -> None:
    manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
    actual_modules = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
    assert len(actual_modules) == 172
    assert manifest["expected_count"] == 172
    assert actual_modules == sorted(manifest["approved_modules"])

    assert len(_DISPATER_WEB_ALLOWLIST) == 3
    assert set(_DISPATER_WEB_ALLOWLIST) == {
        "scene-contract.mjs",
        "imperium-graph-engine.mjs",
        "renderer-adapter.mjs",
    }


def _run_all_stdlib() -> None:
    tests = [
        test_proof_of_cash_tie_out_exactness_and_adversarial,
        test_dot_49cfr_readiness_six_pillars_and_unknown_never_passes,
        test_equipment_registry_offline_manifest_and_vault_sha256,
        test_closed_loop_amelioration_playbook_invariants,
        test_live_loopback_http_route_stdlib_only,
        test_unix_cli_subprocess_formats_and_exit_codes,
        test_hard_locks_manifest_and_allowlist,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"V33A_SUITE_PASS: {len(tests)}/{len(tests)} (V33A_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP)")


if __name__ == "__main__":
    _run_all_stdlib()
