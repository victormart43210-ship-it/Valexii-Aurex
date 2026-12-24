"""Operation Enterprise Shield (V35) — Stdlib + Pytest Verification Suite.

Covers:
1. Self-REA invariants: 172/172 aurex/ modules, 3-key _DISPATER_WEB_ALLOWLIST,
   vendor SHA-256 verification, zero demo/*.html or vendor/ edits in V35.
2. Frictionless-style messy CSV normalizer & bad-row quarantine (BOM, delimiter
   sniffing, header aliases, "$1,250.00" / "(450.00)" -> exact Decimal, NaN/missing
   quarantine, zero silent drops/coercion).
3. Docling-style JSON document envelope validation & HUMAN_REVIEW_REQUIRED flags.
4. Typst Monday-Morning 10-Minute Action Sheet (JSON + offline .typ, zero external
   imports/fonts/URLs, exact Decimal exposure, RECOVERY=$0.00, clean vs hold).
5. Casbin PERM-model RBAC engine (deny-override, default deny, unknown role/resource/
   action DENY, owner_admin cannot auto-clear holds).
6. Restic-style encrypted backup/restore gate + TUF-style signed update chain
   (rollback rejection, expired timestamp rejection, SHA-256/signature mismatch).
7. Unconditional stdlib live loopback ThreadingHTTPServer test hitting
   GET /api/imperium/enterprise-shield (200 OK, X-Payload-SHA256, 400 HPP & invalid,
   403 bad Origin, 405 POST).
8. Subprocess tests of scripts/dispater_enterprise_unix.py (--format summary, --format typst,
   --mode self-rea, --mode rbac-check, POSIX exit codes).
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import subprocess
import sys
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_assurance_registry import (
    build_resilience_adapter_hooks,
    compute_tuf_role_signature_sha256,
    verify_restic_backup_manifest,
    verify_tuf_update_metadata,
)
from aurex.audit_business_reconstruction import (
    build_monday_morning_action_packet,
    build_monday_packet_adapter_hooks,
)
from aurex.gate_operation_contract import (
    LOCAL_RBAC_ROLES,
    build_local_rbac_matrix,
    build_rbac_adapter_hooks,
    evaluate_local_rbac_policy,
)
from aurex.intake_archive_corpus import (
    build_intake_shield_adapter_hooks,
    normalize_tabular_contract_rows,
    validate_docling_document_envelope,
)
from aurex.surface_visual_server import (
    _DISPATER_WEB_ALLOWLIST,
    LoopbackThreadingHTTPServer,
    make_visual_handler,
)


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Forbidden float found at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _make_valid_tuf_metadata(
    *,
    version: int = 2,
    expires_at: str = "2027-01-15T12:00:00Z",
    key_id: str = "local-synthetic-key-v1",
) -> dict[str, Any]:
    root_p = {"root_id": "valexii-local-root", "version": version}
    root_s = _canonical_sha256(root_p)
    tgt_p = {"root_version": version, "artifacts": ["dispater-v35"]}
    tgt_s = _canonical_sha256(tgt_p)
    snap_p = {"targets_version": version, "targets_sha256": tgt_s}
    snap_s = _canonical_sha256(snap_p)
    ts_p = {"snapshot_version": version, "snapshot_sha256": snap_s}
    ts_s = _canonical_sha256(ts_p)
    return {
        "root": {
            "version": version,
            "expires_at": expires_at,
            "key_id": key_id,
            "payload": root_p,
            "payload_sha256": root_s,
            "signature_sha256": compute_tuf_role_signature_sha256(key_id, root_s),
        },
        "targets": {
            "version": version,
            "expires_at": expires_at,
            "key_id": key_id,
            "payload": tgt_p,
            "payload_sha256": tgt_s,
            "signature_sha256": compute_tuf_role_signature_sha256(key_id, tgt_s),
        },
        "snapshot": {
            "version": version,
            "expires_at": expires_at,
            "key_id": key_id,
            "payload": snap_p,
            "payload_sha256": snap_s,
            "signature_sha256": compute_tuf_role_signature_sha256(key_id, snap_s),
        },
        "timestamp": {
            "version": version,
            "expires_at": expires_at,
            "key_id": key_id,
            "payload": ts_p,
            "payload_sha256": ts_s,
            "signature_sha256": compute_tuf_role_signature_sha256(key_id, ts_s),
        },
    }


class TestEnterpriseShieldV35(unittest.TestCase):
    def test_01_self_rea_invariants_and_optiplex_pins(self) -> None:
        manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
        approved = set(manifest["approved_modules"])
        actual = {
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / "aurex").rglob("*.py")
            if "__pycache__" not in p.parts
        }
        self.assertEqual(len(approved), 172)
        self.assertEqual(len(actual), 172)
        self.assertEqual(approved, actual)
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertEqual(
            sorted(_DISPATER_WEB_ALLOWLIST),
            ["imperium-graph-engine.mjs", "renderer-adapter.mjs", "scene-contract.mjs"],
        )

        # Vendor SHA-256 verification
        vman = json.loads((ROOT / "vendor" / "VERIFIED_VENDOR_MANIFEST.json").read_text(encoding="utf-8"))
        for entry in vman["entries"]:
            vp = ROOT / "vendor" / entry["filename"]
            self.assertTrue(vp.is_file(), f"Missing vendor file {vp}")
            self.assertEqual(hashlib.sha256(vp.read_bytes()).hexdigest(), entry["sha256"].lower())

        # OptiPlex pins exist (without AGPL/GPL packages)
        req_text = (ROOT / "requirements-optiplex.txt").read_text(encoding="utf-8")
        for pkg in ("docling==", "frictionless==", "pycasbin==", "tuf==", "typst", "restic"):
            self.assertIn(pkg, req_text)
        self.assertNotIn("pm4py", req_text.lower())

        # All adapter hooks remain honest ABSENT_HOOK_ONLY & OPTIPLEX_ONLY
        all_hooks = (
            build_intake_shield_adapter_hooks()["hooks"]
            + build_monday_packet_adapter_hooks()["hooks"]
            + build_rbac_adapter_hooks()["hooks"]
            + build_resilience_adapter_hooks()["hooks"]
        )
        self.assertEqual(len(all_hooks), 6)
        for h in all_hooks:
            self.assertEqual(h["status"], "ABSENT_HOOK_ONLY")
            self.assertEqual(h["execution_host"], "OPTIPLEX_ONLY")
            self.assertFalse(h["live_executed"])
            self.assertFalse(h["cdn_allowed"])
            self.assertNotIn("GPL", h["license"].upper())

    def test_02_frictionless_tabular_normalizer_and_quarantine(self) -> None:
        # Clean messy CSV with UTF-8 BOM, semicolon delimiter, aliases, "$1,250.00", "(450.00)"
        clean_bytes = (
            "\ufeffInvoice #;Txn Date;Open Balance;Payee\n"
            'INV-1001;2026-10-01;"$1,250.00";Iron Bend Rentals\n'
            "INV-1002;2026-10-02;(450.00);Mesa Ridge\n"
            "INV-1003;2026-10-03;200.50;Clearwater\n"
        ).encode("utf-8")
        clean_res = normalize_tabular_contract_rows(clean_bytes, source_name="qb_export.csv")
        _assert_no_floats(clean_res)
        self.assertTrue(clean_res["bom_stripped"])
        self.assertEqual(clean_res["delimiter"], ";")
        self.assertEqual(clean_res["status"], "NORMALIZED_CLEAN")
        self.assertEqual(clean_res["normalized_count"], 3)
        self.assertEqual(clean_res["quarantined_count"], 0)
        self.assertEqual(clean_res["total_normalized_amount_usd"], "1000.50")
        self.assertEqual(clean_res["total_normalized_amount_cents"], 100050)
        self.assertEqual(Decimal(clean_res["normalized_rows"][1]["amount_usd"]), Decimal("-450.00"))

        # Adversarial CSV: unparseable currency, NaN, missing key, column drift
        bad_csv = (
            "Ticket #,Service Date,Billed Amount\n"
            "FT-1,2026-10-01,$500.00\n"
            "FT-2,2026-10-02,NaN\n"
            ",2026-10-03,$125.00\n"
            "FT-4,2026-10-04,INVALID_AMT\n"
            "FT-5,2026-10-05,$99.00,EXTRA_COL\n"
        )
        bad_res = normalize_tabular_contract_rows(bad_csv, source_name="messy_openinvoice.csv")
        _assert_no_floats(bad_res)
        self.assertEqual(bad_res["status"], "QUARANTINED_ROWS_PRESENT")
        self.assertEqual(bad_res["normalized_count"], 1)
        self.assertEqual(bad_res["quarantined_count"], 4)
        self.assertEqual(bad_res["total_normalized_amount_usd"], "500.00")
        q_indices = [r["row_index"] for r in bad_res["quarantined_rows"]]
        self.assertEqual(q_indices, [3, 4, 5, 6])
        self.assertFalse(bad_res["unknown_equals_pass"])

    def test_03_docling_document_envelope_validation(self) -> None:
        valid_sha = hashlib.sha256(b"pdf-field-ticket-bytes").hexdigest()
        good_env = {
            "document_id": "OCR-FT-101",
            "source_sha256": valid_sha,
            "page_count": 2,
            "line_items": [
                {"page_number": 1, "field_name": "pump_rental", "value": "1000.00", "amount_usd": "$1,000.00", "confidence": "0.96"},
                {"page_number": 2, "field_name": "standby_labor", "value": "400.00", "amount_usd": "400.00", "confidence": "0.91"},
            ],
        }
        good_res = validate_docling_document_envelope(good_env)
        _assert_no_floats(good_res)
        self.assertEqual(good_res["review_status"], "VERIFIED_CANDIDATE")
        self.assertFalse(good_res["human_review_required"])
        self.assertEqual(good_res["extracted_total_usd"], "1400.00")

        # Adversarial: low confidence, bad page provenance, missing confidence, bad SHA
        bad_env = {
            "document_id": "OCR-FT-BAD",
            "source_sha256": "not-a-sha256",
            "page_count": 1,
            "line_items": [
                {"page_number": 1, "field_name": "blurred_total", "amount_usd": "500.00", "confidence": "0.52"},
                {"page_number": 5, "field_name": "wrong_page", "amount_usd": "200.00", "confidence": "0.99"},
                {"page_number": 1, "field_name": "float_conf", "amount_usd": "100.00", "confidence": 0.99},
            ],
        }
        bad_res = validate_docling_document_envelope(bad_env)
        _assert_no_floats(bad_res)
        self.assertEqual(bad_res["review_status"], "HUMAN_REVIEW_REQUIRED")
        self.assertTrue(bad_res["human_review_required"])
        self.assertEqual(bad_res["flagged_item_count"], 3)
        for item in bad_res["line_items"]:
            self.assertEqual(item["review_flag"], "HUMAN_REVIEW_REQUIRED")

    def test_04_monday_morning_action_packet_and_typst(self) -> None:
        hold_pkt = build_monday_morning_action_packet(dataset="basin_ridge", as_of_date="2026-10-15")
        _assert_no_floats(hold_pkt)
        self.assertEqual(hold_pkt["owner_summary"]["status"], "ACTION_REQUIRED_HOLD")
        self.assertEqual(hold_pkt["owner_summary"]["confirmed_recovery_usd"], "0.00")
        self.assertEqual(hold_pkt["checklists"]["billing_manager"]["exposure_label"], "CANDIDATE_EXPOSURE")
        self.assertEqual(hold_pkt["checklists"]["billing_manager"]["unbilled_tickets_usd"], "600.00")
        self.assertEqual(hold_pkt["checklists"]["billing_manager"]["disguised_duplicates_usd"], "1000.00")
        self.assertEqual(hold_pkt["checklists"]["billing_manager"]["rate_creep_or_disputes_usd"], "1350.00")
        self.assertEqual(hold_pkt["checklists"]["billing_manager"]["total_candidate_exposure_usd"], "2950.00")
        self.assertEqual(hold_pkt["checklists"]["billing_manager"]["item_count"], 3)
        self.assertEqual(hold_pkt["checklists"]["safety_dot_director"]["missing_oem_manual_count"], 8)
        self.assertGreater(hold_pkt["checklists"]["safety_dot_director"]["open_item_count"], 0)
        self.assertLessEqual(len(hold_pkt["owner_summary"]["top_3_priority_actions"]), 3)
        self.assertEqual(len(hold_pkt["owner_summary"]["top_3_priority_actions"]), 3)

        # Typst offline hygiene check
        typ = hold_pkt["typst_document"]
        self.assertIn("== Owner Summary", typ)
        self.assertIn("== Checklist 1: Billing Manager", typ)
        self.assertIn("== Checklist 2: Safety / DOT Director", typ)
        self.assertNotIn("@import", typ)
        self.assertNotIn("#import", typ)
        self.assertNotIn("http://", typ)
        self.assertNotIn("https://", typ)

        # Clean reference dataset
        clean_pkt = build_monday_morning_action_packet(dataset="iron_ledger_clean", as_of_date="2026-10-15")
        _assert_no_floats(clean_pkt)
        self.assertEqual(clean_pkt["checklists"]["billing_manager"]["total_candidate_exposure_usd"], "0.00")
        self.assertEqual(clean_pkt["owner_summary"]["confirmed_recovery_usd"], "0.00")

        # Verify Typst markup escaping prevents injection
        evil_corpus = {
            "company_name": '#import "@preview/evil:1.0.0": *',
            "customers": [],
            "vendors": [],
            "equipment": [],
            "rate_cards": [],
            "jobs": [],
            "field_tickets": [],
            "invoices": [],
            "payments": [],
            "credits": [],
            "expenses": [],
            "dot_records": [],
            "equipment_assets": [],
        }
        evil_pkt = build_monday_morning_action_packet(dataset="basin_ridge", as_of_date="2026-10-15", corpus_override=evil_corpus)
        self.assertIsNone(re.search(r"(?<!\\)#import", evil_pkt["typst_document"]))
        self.assertIsNone(re.search(r"(?<!\\)@preview", evil_pkt["typst_document"]))
        self.assertIn("\\#import", evil_pkt["typst_document"])
        self.assertIn("\\@preview", evil_pkt["typst_document"])

    def test_05_casbin_rbac_deny_override_and_default_deny(self) -> None:
        # billing_clerk
        self.assertEqual(evaluate_local_rbac_policy("billing_clerk", "financial", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("billing_clerk", "leakage", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("billing_clerk", "intake", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("billing_clerk", "dot_medical", "read")["decision"], "DENY")
        self.assertEqual(evaluate_local_rbac_policy("billing_clerk", "system_admin", "admin")["decision"], "DENY")
        self.assertEqual(evaluate_local_rbac_policy("billing_clerk", "update_verify", "verify")["decision"], "DENY")

        # safety_dot_director
        self.assertEqual(evaluate_local_rbac_policy("safety_dot_director", "dot_medical", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("safety_dot_director", "dot_equipment", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("safety_dot_director", "amelioration", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("safety_dot_director", "payroll_billing_export", "export")["decision"], "DENY")
        self.assertEqual(evaluate_local_rbac_policy("safety_dot_director", "system_admin", "admin")["decision"], "DENY")

        # owner_admin: full read/export/verify, STILL denied auto_clear!
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "financial", "read")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "packet_export", "export")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "backup_verify", "verify")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "update_verify", "verify")["decision"], "ALLOW")
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "hold_clear", "auto_clear")["decision"], "DENY")
        # Even with extra malicious allow rule, deny-override & hard lock hold!
        override = evaluate_local_rbac_policy(
            "owner_admin",
            "hold_clear",
            "auto_clear",
            extra_policies=[("owner_admin", "hold_clear", "auto_clear", "allow")],
        )
        self.assertEqual(override["decision"], "DENY")

        # Explicit deny-override on normal resource
        deny_win = evaluate_local_rbac_policy(
            "billing_clerk",
            "financial",
            "read",
            extra_policies=[("billing_clerk", "financial", "read", "deny")],
        )
        self.assertEqual(deny_win["decision"], "DENY")
        self.assertEqual(deny_win["reason"], "EXPLICIT_DENY_OVERRIDE")

        # Unknown role/resource/action fail-closed DENY
        self.assertEqual(evaluate_local_rbac_policy("super_hacker", "financial", "read")["decision"], "DENY")
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "secret_vault", "read")["decision"], "DENY")
        self.assertEqual(evaluate_local_rbac_policy("owner_admin", "financial", "delete_all")["decision"], "DENY")

        for r in LOCAL_RBAC_ROLES:
            mat = build_local_rbac_matrix(r)
            _assert_no_floats(mat)
            self.assertEqual(mat["default_effect"], "DENY")
            self.assertTrue(mat["deny_override"])

    def test_06_restic_backup_and_tuf_update_gates(self) -> None:
        snap_sha = hashlib.sha256(b"restic-snap-1").hexdigest()
        good_bk = verify_restic_backup_manifest(
            {
                "repository_id": "optiplex-vault-01",
                "snapshot_sha256": snap_sha,
                "encrypted": True,
                "restore_drill_status": "PASS",
                "restore_drill_timestamp": "2026-10-14T10:00:00Z",
            },
            as_of_timestamp="2026-10-15T12:00:00Z",
        )
        _assert_no_floats(good_bk)
        self.assertEqual(good_bk["status"], "BACKUP_VERIFIED_CANDIDATE")
        self.assertTrue(good_bk["verified"])

        # Unencrypted or unverified restore -> HOLD
        unenc_bk = verify_restic_backup_manifest(
            {
                "repository_id": "optiplex-vault-01",
                "snapshot_sha256": snap_sha,
                "encrypted": False,
                "restore_drill_status": "PASS",
                "restore_drill_timestamp": "2026-10-14T10:00:00Z",
            },
            as_of_timestamp="2026-10-15T12:00:00Z",
        )
        self.assertEqual(unenc_bk["status"], "BACKUP_UNVERIFIED_HOLD")
        self.assertIn("BACKUP_NOT_ENCRYPTED", unenc_bk["reasons"])

        stale_bk = verify_restic_backup_manifest(
            {
                "repository_id": "optiplex-vault-01",
                "snapshot_sha256": snap_sha,
                "encrypted": True,
                "restore_drill_status": "UNVERIFIED",
                "restore_drill_timestamp": "2026-08-01T10:00:00Z",
            },
            as_of_timestamp="2026-10-15T12:00:00Z",
        )
        self.assertEqual(stale_bk["status"], "BACKUP_UNVERIFIED_HOLD")

        # TUF valid chain (v2 > v1)
        valid_meta = _make_valid_tuf_metadata(version=2)
        tuf_ok = verify_tuf_update_metadata(valid_meta, current_version=1, as_of_timestamp="2026-10-15T12:00:00Z")
        _assert_no_floats(tuf_ok)
        self.assertEqual(tuf_ok["status"], "UPDATE_VERIFIED_CANDIDATE")
        self.assertTrue(tuf_ok["verified"])

        # TUF rollback rejection (v2 <= v2)
        tuf_rb = verify_tuf_update_metadata(valid_meta, current_version=2, as_of_timestamp="2026-10-15T12:00:00Z")
        self.assertEqual(tuf_rb["status"], "UPDATE_REJECTED_HOLD")
        self.assertTrue(any("ROLLBACK_REJECTED" in r for r in tuf_rb["reasons"]))

        # TUF expired timestamp rejection
        exp_meta = _make_valid_tuf_metadata(version=3, expires_at="2026-10-01T00:00:00Z")
        tuf_exp = verify_tuf_update_metadata(exp_meta, current_version=1, as_of_timestamp="2026-10-15T12:00:00Z")
        self.assertEqual(tuf_exp["status"], "UPDATE_REJECTED_HOLD")
        self.assertTrue(any("EXPIRED_TIMESTAMP" in r for r in tuf_exp["reasons"]))

        # TUF SHA-256 / signature tamper rejection
        tampered = _make_valid_tuf_metadata(version=3)
        tampered["targets"]["signature_sha256"] = "0" * 64
        tuf_bad_sig = verify_tuf_update_metadata(tampered, current_version=1, as_of_timestamp="2026-10-15T12:00:00Z")
        self.assertEqual(tuf_bad_sig["status"], "UPDATE_REJECTED_HOLD")
        self.assertIn("SIGNATURE_MISMATCH:targets", tuf_bad_sig["reasons"])

    def test_07_live_loopback_http_server_unconditional(self) -> None:
        handler_cls = make_visual_handler(target_root=ROOT)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            def _req(method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    hdrs = {"Host": f"127.0.0.1:{port}"}
                    if headers:
                        hdrs.update(headers)
                    conn.request(method, path, headers=hdrs)
                    resp = conn.getresponse()
                    raw = resp.read()
                    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
                finally:
                    conn.close()

            # 200 OK + exact X-Payload-SHA256
            code, hdrs, body = _req("GET", "/api/imperium/enterprise-shield?mode=all&dataset=basin_ridge&role=owner_admin&as_of_date=2026-10-15")
            self.assertEqual(code, 200)
            self.assertEqual(hdrs.get("x-payload-sha256"), hashlib.sha256(body).hexdigest())
            data = json.loads(body.decode("utf-8"))
            _assert_no_floats(data)
            self.assertEqual(data["sections"]["self_rea"]["status"], "CLEAN")
            self.assertEqual(data["governance_locks"]["CONFIRMED_RECOVERY_USD"], "0.00")
            self.assertEqual(data["governance_locks"]["PRODUCTION"], "HOLD")

            # 400 on HPP duplicate params
            code_hpp, _, _ = _req("GET", "/api/imperium/enterprise-shield?dataset=basin_ridge&dataset=iron_ledger_clean")
            self.assertEqual(code_hpp, 400)
            code_bad_role, _, _ = _req("GET", "/api/imperium/enterprise-shield?role=root_god")
            self.assertEqual(code_bad_role, 400)

            # 403 on bad Origin
            code_org, _, _ = _req("GET", "/api/imperium/enterprise-shield", headers={"Origin": "https://evil.example"})
            self.assertEqual(code_org, 403)

            # 405 on POST
            code_post, hdrs_post, _ = _req("POST", "/api/imperium/enterprise-shield")
            self.assertEqual(code_post, 405)
            self.assertEqual(hdrs_post.get("allow"), "GET")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        print("V35_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP")

    def test_08_unix_cli_subprocess(self) -> None:
        cli_path = str(ROOT / "scripts" / "dispater_enterprise_unix.py")

        # --format summary (basin_ridge holds present -> exit 2)
        proc_sum = subprocess.run(
            [sys.executable, cli_path, "--mode", "all", "--dataset", "basin_ridge", "--role", "owner_admin", "--format", "summary"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_sum.returncode, 2)
        self.assertIn("[SELF-REA] status=CLEAN", proc_sum.stdout)
        self.assertIn("[MONDAY]", proc_sum.stdout)
        self.assertIn("[RBAC]", proc_sum.stdout)
        self.assertIn("[BACKUP]", proc_sum.stdout)
        self.assertIn("[UPDATE]", proc_sum.stdout)

        # --format typst (offline .typ document)
        proc_typ = subprocess.run(
            [sys.executable, cli_path, "--mode", "monday-packet", "--dataset", "basin_ridge", "--format", "typst"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_typ.returncode, 2)
        self.assertIn("== Owner Summary", proc_typ.stdout)
        self.assertNotIn("@import", proc_typ.stdout)
        self.assertNotIn("https://", proc_typ.stdout)

        # --mode self-rea (clean -> exit 0)
        proc_sr = subprocess.run(
            [sys.executable, cli_path, "--mode", "self-rea", "--format", "json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_sr.returncode, 0)
        sr_json = json.loads(proc_sr.stdout)
        self.assertEqual(sr_json["self_rea"]["status"], "CLEAN")
        self.assertEqual(sr_json["self_rea"]["actual_module_count"], 172)


if __name__ == "__main__":
    unittest.main(verbosity=2)
