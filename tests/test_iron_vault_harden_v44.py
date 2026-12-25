#!/usr/bin/env python3
"""Operation Iron Vault (V44) — stdlib + pytest verification & self-hardening suite.

Covers:
1. All 5 Global Forensic Rescue & Financial Reconstruction Engines (pure stdlib,
   exact Decimal / integer-cents arithmetic ONLY, zero floats, zero GPL/AGPL deps):
   - TigerBeetle (Apache-2.0, South Africa): balanced double-entry integer-cents
     journal + fail-closed UNBALANCED_LEDGER_HOLD + float/bool/negative rejection.
   - Splink (MIT, UK MoJ): pure-Decimal Fellegi-Sunter linkage & duplicate clustering
     with probabilities in 0.0000..1.0000 and AUTO_MERGE_ALLOWED=False.
   - Formance Ledger / Numscript (MIT, France): exact-cent standby/fuel/retainage
     splits with zero rounding drift and fail-closed invalid rule HOLD.
   - IronCalc (MIT/Apache-2.0, Europe): pure-Decimal recursive-descent formula replay,
     cached-value override detection, circular/unsupported formula HOLD.
   - dlt (Apache-2.0, Germany): schema inference, alias normalization, unmapped-column
     quarantine (unknown_equals_pass=False), formula-injection preview neutralization.
2. 5 permissive OptiPlex hooks (ABSENT_HOOK_ONLY, OPTIPLEX_ONLY, gpl_agpl_rejected=True)
   and requirements-optiplex.txt entries.
3. Unconditional stdlib live loopback ThreadingHTTPServer tests hitting:
   - /api/imperium/iron-vault-rescue (200 OK, X-Payload-SHA256, 400 HPP/invalid,
     403 bad Origin, 405 POST).
   - Hardened routes: /api/imperium/historical-replay (400 HPP on duplicate as_of,
     X-Payload-SHA256), /api/imperium/obsidian-mirror-export (400 HPP blank duplicate,
     X-Payload-SHA256), /api/imperium/graph-projection?format=mermaid (X-Payload-SHA256),
     /api/imperium/continuity-summary (X-Payload-SHA256).
4. Full-system hardening assertions:
   - 172/172 Self-REA coverage + manifest match.
   - 100% HTML <-> Python /api/imperium/* route parity (zero dead routes).
   - node --check on inline JS & dispater-web/*.mjs.
   - Zero innerHTML, zero visible EMET, 3D | 4D only, #monday-brief-panel closed,
     Brain Trust inside #xaeli-drawer, _DISPATER_WEB_ALLOWLIST strictly 3 keys.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_self_rea_scanner import run_full_system_self_rea
from aurex.surface_visual_projection import (
    DLT_NORMALIZE_SCHEMA,
    IRONCALC_REPLAY_SCHEMA,
    IRON_VAULT_ADAPTER_HOOKS_SCHEMA,
    IRON_VAULT_RESCUE_SCHEMA,
    NUMSCRIPT_SPLIT_SCHEMA,
    SPLINK_LINKAGE_SCHEMA,
    TIGERBEETLE_JOURNAL_SCHEMA,
    build_iron_vault_adapter_hooks,
    build_iron_vault_rescue_bundle,
    build_tigerbeetle_double_entry_journal,
    dlt_normalize_messy_intake,
    evaluate_numscript_split,
    splink_cluster_dirty_entities,
    verify_ironcalc_formula_replay,
)
from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    _GET_ONLY_ROUTES,
    _POST_ONLY_ROUTES,
    _XAELI_GET_ROUTES,
    _XAELI_POST_ROUTES,
    make_visual_handler,
)

MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
REQ_OPTIPLEX_PATH = ROOT / "requirements-optiplex.txt"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")


def _assert_no_floats(obj: Any, path: str = "$") -> None:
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
    assert locks["PERMITTED_EFFECT"] == "NONE"
    assert locks["AUTO_APPLY_ALLOWED"] is False
    assert locks["AUTO_CLEAR_ALLOWED"] is False
    assert locks["ZERO_DISK_WRITE"] is True
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"
    assert locks["gpl_agpl_rejected"] is True
    assert locks["millenniumdb_gpl2_rejected"] is True


class TestIronVaultHardenV44(unittest.TestCase):
    def test_01_tigerbeetle_balanced_and_unbalanced_hold(self) -> None:
        balanced = build_tigerbeetle_double_entry_journal(
            [
                {
                    "transfer_id": "t1",
                    "debit_account": "cash:ops",
                    "credit_account": "ar:mesa",
                    "amount_cents": 125050,
                    "code": 101,
                    "memo": "Balanced receipt",
                },
                {
                    "transfer_id": "t2",
                    "debit_account": "escrow:retainage",
                    "credit_account": "cash:ops",
                    "amount_cents": 12505,
                    "code": 102,
                    "memo": "Retainage holdback",
                },
            ],
            dataset="mesa_october",
        )
        self.assertEqual(balanced["schema"], TIGERBEETLE_JOURNAL_SCHEMA)
        self.assertEqual(balanced["spdx_license"], "Apache-2.0")
        self.assertEqual(balanced["origin"], "South Africa")
        self.assertTrue(balanced["balanced"])
        self.assertEqual(balanced["status"], "BALANCED_DOUBLE_ENTRY_ADVISORY")
        self.assertEqual(balanced["total_debits_cents"], balanced["total_credits_cents"])
        self.assertEqual(balanced["delta_cents"], 0)
        self.assertEqual(balanced["financial_authority"], "NONE")
        self.assertFalse(balanced["AUTO_APPLY_ALLOWED"])
        _assert_no_floats(balanced)

        # Unbalanced posting MUST fail closed with UNBALANCED_LEDGER_HOLD
        unbalanced = build_tigerbeetle_double_entry_journal(
            [
                {
                    "transfer_id": "bad1",
                    "debit_account": "cash:ops",
                    "credit_account": "ar:mesa",
                    "debit_cents": 50000,
                    "credit_cents": 49999,
                }
            ],
            dataset="mesa_october",
        )
        self.assertFalse(unbalanced["balanced"])
        self.assertEqual(unbalanced["status"], "UNBALANCED_LEDGER_HOLD")
        self.assertEqual(unbalanced["delta_cents"], 1)
        self.assertTrue(any("unbalanced_ledger_delta_cents:1" in v for v in unbalanced["violations"]))

        # Float / bool / negative amounts MUST fail closed
        bad_types = build_tigerbeetle_double_entry_journal(
            [
                {"transfer_id": "flt", "debit_account": "a", "credit_account": "b", "amount_cents": 10.5},
                {"transfer_id": "bl", "debit_account": "a", "credit_account": "b", "amount_cents": True},
                {"transfer_id": "neg", "debit_account": "a", "credit_account": "b", "amount_cents": -100},
            ],
            dataset="mesa_october",
        )
        self.assertFalse(bad_types["balanced"])
        self.assertEqual(bad_types["status"], "UNBALANCED_LEDGER_HOLD")
        self.assertEqual(len(bad_types["violations"]), 3)

    def test_02_splink_probabilistic_linkage_exact_decimal(self) -> None:
        records = [
            {"record_id": "V1", "name": "Permian Water Haulers LLC", "entity_type": "vendor", "tax_or_dot_id": "TX-991", "source_table": "invoices"},
            {"record_id": "V2", "name": "Permian Water Hualers L.L.C.", "entity_type": "vendor", "tax_or_dot_id": "TX-991", "source_table": "tickets"},
            {"record_id": "V3", "name": "Pecos Sand Logistics Inc", "entity_type": "vendor", "tax_or_dot_id": "TX-204", "source_table": "invoices"},
            {"record_id": "E1", "name": "Unit EQ-PUMP-25", "entity_type": "equipment", "tax_or_dot_id": "VIN-25", "source_table": "dispatch"},
            {"record_id": "E2", "name": "Unit EQ PUMP 25", "entity_type": "equipment", "tax_or_dot_id": "VIN-25", "source_table": "dvir"},
        ]
        res = splink_cluster_dirty_entities(records, threshold="0.8000")
        self.assertEqual(res["schema"], SPLINK_LINKAGE_SCHEMA)
        self.assertEqual(res["spdx_license"], "MIT")
        self.assertEqual(res["duplicate_cluster_count"], 2)
        self.assertFalse(res["AUTO_MERGE_ALLOWED"])
        self.assertEqual(res["financial_authority"], "NONE")
        for pair in res["candidate_pairs"]:
            self.assertRegex(pair["match_probability"], r"^(?:0\.\d{4}|1\.0000)$")
            self.assertGreaterEqual(float(pair["match_probability"]), 0.8)
            self.assertLessEqual(float(pair["match_probability"]), 1.0)
        cluster_members = {frozenset(c["member_ids"]) for c in res["clusters"]}
        self.assertIn(frozenset({"V1", "V2"}), cluster_members)
        self.assertIn(frozenset({"E1", "E2"}), cluster_members)
        _assert_no_floats(res)

        with self.assertRaises(ValueError):
            splink_cluster_dirty_entities(records, threshold=0.8)  # type: ignore[arg-type]

    def test_03_formance_numscript_exact_cent_splits(self) -> None:
        # Prime-like odd gross amount to stress rounding drift!
        split = evaluate_numscript_split(
            gross_cents=100001,
            fuel_surcharge_bps=451,
            standby_bps=1503,
            retainage_bps=1000,
            operator_share_bps=3333,
            subcontractor_share_bps=6667,
        )
        self.assertEqual(split["schema"], NUMSCRIPT_SPLIT_SCHEMA)
        self.assertEqual(split["spdx_license"], "MIT")
        self.assertEqual(split["origin"], "France")
        self.assertTrue(split["valid"])
        self.assertEqual(split["status"], "NUMSCRIPT_EXACT_SPLIT_ADVISORY")
        self.assertEqual(split["drift_cents"], 0)
        self.assertEqual(
            sum(p["amount_cents"] for p in split["postings"]),
            split["total_pool_cents"],
        )
        self.assertIn("send $pool", split["numscript_dsl"])
        self.assertFalse(split["AUTO_APPLY_ALLOWED"])
        _assert_no_floats(split)

        # Bad split bps != 10000 -> INVALID_NUMSCRIPT_RULE_HOLD
        bad = evaluate_numscript_split(
            gross_cents=100000,
            operator_share_bps=6000,
            subcontractor_share_bps=3500,
        )
        self.assertFalse(bad["valid"])
        self.assertEqual(bad["status"], "INVALID_NUMSCRIPT_RULE_HOLD")
        self.assertIn("share_bps_must_sum_to_10000", bad["violations"])

    def test_04_ironcalc_formula_override_and_cycle_detection(self) -> None:
        replay = verify_ironcalc_formula_replay(
            {
                "A1": {"cached_value": "1000.00"},
                "A2": {"cached_value": "250.50"},
                "A3": {"formula": "=SUM(A1:A2)", "cached_value": "1250.50"},
                "A4": {"formula": "=SUM(A1:A2)", "cached_value": "1500.50"},  # tampered override
                "A5": {"formula": "=ROUND(A3*0.10,2)", "cached_value": "125.05"},
                "A6": {"formula": "=AVERAGE(A1:A2)", "cached_value": "625.25"},
                "A7": {"formula": "=MIN(A1,A2)", "cached_value": "250.50"},
                "A8": {"formula": "=MAX(A1,A2)", "cached_value": "1000.00"},
            }
        )
        self.assertEqual(replay["schema"], IRONCALC_REPLAY_SCHEMA)
        self.assertEqual(replay["spdx_license"], "MIT/Apache-2.0")
        self.assertEqual(replay["status"], "FORMULA_OVERRIDE_HOLD")
        self.assertEqual(replay["override_count"], 1)
        by_cell = {c["cell"]: c for c in replay["cells"]}
        self.assertFalse(by_cell["A3"]["override_detected"])
        self.assertTrue(by_cell["A4"]["override_detected"])
        self.assertEqual(by_cell["A4"]["evaluated_value"], "1250.50")
        self.assertEqual(by_cell["A4"]["delta_usd"], "250.00")
        self.assertEqual(by_cell["A4"]["status"], "FORMULA_OVERRIDE_DETECTED")
        self.assertFalse(by_cell["A5"]["override_detected"])
        _assert_no_floats(replay)

        # Circular reference & unsupported formula MUST fail closed
        err_replay = verify_ironcalc_formula_replay(
            {
                "C1": {"formula": "=C2+1", "cached_value": "1.00"},
                "C2": {"formula": "=C1+1", "cached_value": "2.00"},
                "C3": {"formula": "=VLOOKUP(1,A1:B2,2)", "cached_value": "0.00"},
            }
        )
        self.assertEqual(err_replay["status"], "FORMULA_REPLAY_ERROR_HOLD")
        self.assertEqual(err_replay["error_count"], 3)
        err_by_cell = {c["cell"]: c for c in err_replay["cells"]}
        self.assertEqual(err_by_cell["C1"]["status"], "CIRCULAR_FORMULA_HOLD")
        self.assertEqual(err_by_cell["C3"]["status"], "UNSUPPORTED_FORMULA_HOLD")

    def test_05_dlt_schema_drift_quarantine(self) -> None:
        messy = [
            {
                "Ticket #": "T-10",
                "Fecha": "2026-10-15",
                "Truck #": "EQ-PUMP-25",
                "Vendor": "Mesa Services",
                "Hrs": "10",
                "Amt ($)": "1500.00",
                "mystery_col": "=CMD|' /C calc'!A0",
            },
            {
                "Ticket #": "T-11",
                "Fecha": "2026-10-15",
                "Truck #": "EQ-PUMP-26",
                "Vendor": "Red Mesa",
                "Hrs": "twelve",  # type drift vs "10"
                "Amt ($)": "900.00",
                "mystery_col": "manual note",
            },
        ]
        res = dlt_normalize_messy_intake(messy, target_table="field_tickets")
        self.assertEqual(res["schema"], DLT_NORMALIZE_SCHEMA)
        self.assertEqual(res["spdx_license"], "Apache-2.0")
        self.assertEqual(res["status"], "SCHEMA_DRIFT_QUARANTINE_HOLD")
        self.assertFalse(res["unknown_equals_pass"])
        self.assertIn("mystery_col", res["quarantined_columns"])
        self.assertEqual(res["mapped_columns"]["Truck #"], "unit_id")
        self.assertEqual(res["mapped_columns"]["Fecha"], "service_date")
        self.assertEqual(res["mapped_columns"]["Amt ($)"], "amount_usd")
        self.assertEqual(res["inferred_schema"]["Hrs"], "MIXED_DRIFT")
        self.assertTrue(any("type_drift:Hrs" in f for f in res["drift_flags"]))
        self.assertTrue(
            res["normalized_rows_preview"][0]["quarantined"]["mystery_col"].startswith("'=")
        )
        _assert_no_floats(res)

    def test_06_unified_bundle_hooks_and_requirements(self) -> None:
        b1 = build_iron_vault_rescue_bundle(dataset="mesa_october", as_of_date="2026-10-15")
        b2 = build_iron_vault_rescue_bundle(dataset="mesa_october", as_of_date="2026-10-15")
        self.assertEqual(b1["schema"], IRON_VAULT_RESCUE_SCHEMA)
        self.assertEqual(b1["payload_sha256"], b2["payload_sha256"])
        self.assertTrue(b1["synthetic_only"])
        self.assertTrue(b1["tigerbeetle_journal"]["balanced"])
        self.assertEqual(b1["numscript_split_audit"]["drift_cents"], 0)
        self.assertGreaterEqual(b1["splink_entity_linkage"]["duplicate_cluster_count"], 1)
        self.assertGreaterEqual(b1["ironcalc_formula_replay"]["override_count"], 1)
        self.assertFalse(b1["dlt_schema_drift_intake"]["unknown_equals_pass"])
        _assert_no_floats(b1)
        _assert_governance_locks(b1["governance_locks"])
        self.assertIsNone(EXTERNAL_URL_RE.search(json.dumps(b1, sort_keys=True)))

        hooks = build_iron_vault_adapter_hooks()
        self.assertEqual(hooks["schema"], IRON_VAULT_ADAPTER_HOOKS_SCHEMA)
        self.assertEqual(hooks["hook_count"], 5)
        self.assertTrue(hooks["gpl_agpl_rejected"])
        expected_lics = {
            "tigerbeetle": "Apache-2.0",
            "splink": "MIT",
            "formance_numscript": "MIT",
            "ironcalc": "MIT/Apache-2.0",
            "dlt": "Apache-2.0",
        }
        self.assertEqual({h["hook_id"]: h["spdx_license"] for h in hooks["hooks"]}, expected_lics)
        for h in hooks["hooks"]:
            self.assertEqual(h["status"], "ABSENT_HOOK_ONLY")
            self.assertEqual(h["execution_host"], "OPTIPLEX_ONLY")
            self.assertFalse(h["enabled"])
            self.assertTrue(h["gpl_agpl_rejected"])
            self.assertNotIn("GPL", h["spdx_license"].upper())

        req_text = REQ_OPTIPLEX_PATH.read_text(encoding="utf-8")
        self.assertIn("Operation Iron Vault (V44)", req_text)
        self.assertIn("do NOT install on Chromebook", req_text)
        for pkg in ("tigerbeetle==", "splink==", "ironcalc==", "dlt=="):
            self.assertIn(pkg, req_text)

    def test_07_live_loopback_http_and_hardened_routes_unconditional(self) -> None:
        self.assertIn("/api/imperium/iron-vault-rescue", _GET_ONLY_ROUTES)
        handler_cls = make_visual_handler(target_root=ROOT)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _req(
            method: str,
            path: str,
            headers: dict[str, str] | None = None,
        ) -> tuple[int, dict[str, str], bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            try:
                conn.request(method, path, headers=headers or {})
                resp = conn.getresponse()
                body = resp.read()
                hdrs = {k.lower(): v for k, v in resp.getheaders()}
                return resp.status, hdrs, body
            finally:
                conn.close()

        try:
            # Primary V44 route: 200 OK + X-Payload-SHA256
            st, hdrs, body = _req(
                "GET",
                "/api/imperium/iron-vault-rescue?dataset=mesa_october&as_of_date=2026-10-15",
            )
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("x-payload-sha256"), hashlib.sha256(body).hexdigest())
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed["schema"], IRON_VAULT_RESCUE_SCHEMA)
            self.assertTrue(parsed["tigerbeetle_journal"]["balanced"])
            self.assertEqual(parsed["numscript_split_audit"]["drift_cents"], 0)
            self.assertEqual(parsed["adapter_hooks"]["hook_count"], 5)
            _assert_no_floats(parsed)
            _assert_governance_locks(parsed["governance_locks"])

            # Alternate dataset
            st_alt, hdrs_alt, body_alt = _req(
                "GET",
                "/api/imperium/iron-vault-rescue?dataset=basin_ridge&as_of_date=2026-10-15",
            )
            self.assertEqual(st_alt, 200)
            self.assertEqual(hdrs_alt.get("x-payload-sha256"), hashlib.sha256(body_alt).hexdigest())

            # HPP duplicate params -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/iron-vault-rescue?dataset=mesa_october&dataset=basin_ridge")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/iron-vault-rescue?as_of_date=2026-10-15&as_of_date=2026-10-16")[0],
                400,
            )
            # Invalid dataset / date -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/iron-vault-rescue?dataset=bad_ds")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/iron-vault-rescue?as_of_date=not-a-date")[0],
                400,
            )
            # Bad Origin -> 403
            self.assertEqual(
                _req(
                    "GET",
                    "/api/imperium/iron-vault-rescue?dataset=mesa_october",
                    headers={"Origin": "https://evil.example"},
                )[0],
                403,
            )
            # POST -> 405
            self.assertEqual(_req("POST", "/api/imperium/iron-vault-rescue")[0], 405)

            # Workstream 2 hardening checks across previously gapped routes
            st_hr_dup, hdrs_hr_dup, body_hr_dup = _req(
                "GET",
                "/api/imperium/historical-replay?as_of=2026-10-15&as_of=2025-01-01",
            )
            self.assertEqual(st_hr_dup, 400)
            self.assertEqual(hdrs_hr_dup.get("x-payload-sha256"), hashlib.sha256(body_hr_dup).hexdigest())
            st_hr_ok, hdrs_hr, body_hr = _req(
                "GET",
                "/api/imperium/historical-replay?as_of=2026-10-15",
            )
            self.assertIn(st_hr_ok, (200, 503))  # 503 DEPENDENCY_HOLD only when optional networkx is absent
            self.assertEqual(hdrs_hr.get("x-payload-sha256"), hashlib.sha256(body_hr).hexdigest())
            if st_hr_ok == 503:
                self.assertEqual(json.loads(body_hr.decode("utf-8"))["status"], "DEPENDENCY_HOLD")

            st_cont, hdrs_cont, body_cont = _req("GET", "/api/imperium/continuity-summary")
            self.assertEqual(st_cont, 200)
            self.assertEqual(hdrs_cont.get("x-payload-sha256"), hashlib.sha256(body_cont).hexdigest())

            st_mmd, hdrs_mmd, body_mmd = _req("GET", "/api/imperium/graph-projection?format=mermaid")
            self.assertIn(st_mmd, (200, 503))  # 503 DEPENDENCY_HOLD only when optional jsonschema is absent
            self.assertEqual(hdrs_mmd.get("x-payload-sha256"), hashlib.sha256(body_mmd).hexdigest())
            if st_mmd == 503:
                self.assertEqual(json.loads(body_mmd.decode("utf-8"))["status"], "DEPENDENCY_HOLD")

            st_obs_hpp, _, _ = _req(
                "GET",
                "/api/imperium/obsidian-mirror-export?dataset=&dataset=mesa_october",
            )
            self.assertEqual(st_obs_hpp, 400)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_08_full_system_self_rea_parity_js_and_hard_locks(self) -> None:
        # 1. aurex/ strictly 172/172 matching approved manifest
        manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
        approved = set(manifest["approved_modules"])
        actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py") if "__pycache__" not in p.parts}
        self.assertEqual(len(approved), 172)
        self.assertEqual(len(actual), 172)
        self.assertEqual(actual, approved)

        # 2. _DISPATER_WEB_ALLOWLIST strictly 3 keys
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertEqual(
            set(_DISPATER_WEB_ALLOWLIST),
            {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"},
        )

        # 3. Full-system Self-REA 172/172 COMPLETE
        report = run_full_system_self_rea(ROOT)
        self.assertEqual(report["coverage_ratio"], "172/172")
        self.assertEqual(report["coverage_status"], "COMPLETE")
        self.assertEqual(report["unreadable_count"], 0)
        self.assertTrue(report["cross_stack_routes"]["all_html_routes_verified"])
        self.assertEqual(report["cross_stack_routes"]["dead_route_count"], 0)

        # 4. 100% HTML <-> Python /api/* parity
        html = HTML_PATH.read_text("utf-8")
        all_py_routes = _GET_ONLY_ROUTES | _POST_ONLY_ROUTES | _XAELI_GET_ROUTES | _XAELI_POST_ROUTES
        html_routes = sorted(set(re.findall(r"/api/[a-z0-9_/-]+", html)))
        self.assertEqual([r for r in html_routes if r not in all_py_routes], [])

        # 5. HTML hard locks
        self.assertNotIn("innerHTML", html)
        self.assertEqual(re.findall(r"\b[56]D\b", html), [])
        self.assertIn("4D", html)
        self.assertIsNotNone(re.search(r'<section[^>]*id="monday-brief-panel"[^>]*hidden', html))
        xd_start = html.find('id="xaeli-drawer"')
        xd_end = html.find("</aside>", xd_start)
        bt_btn = html.find(">Brain Trust</button>")
        self.assertTrue(0 < xd_start < bt_btn < xd_end)
        # Zero external URLs (SVG XML namespaces excluded)
        self.assertEqual(re.findall(r"https?://(?!www\.w3\.org)", html), [])
        # Zero visible EMET text in HTML markup (strip comments and script tags)
        body_no_scripts = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.DOTALL | re.IGNORECASE)
        body_no_comments = re.sub(r"<!--.*?-->", "", body_no_scripts, flags=re.DOTALL)
        body_no_styles = re.sub(r"<style[^>]*>.*?</style>", "", body_no_comments, flags=re.DOTALL | re.IGNORECASE)
        self.assertNotIn("EMET", body_no_styles)

        # 6. node --check on inline script blocks & dispater-web/*.mjs
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.DOTALL | re.IGNORECASE)
        for sc in scripts:
            if not sc.strip():
                continue
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                tf.write(sc)
                tpath = tf.name
            try:
                proc = subprocess.run(["node", "--check", tpath], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            finally:
                Path(tpath).unlink(missing_ok=True)
        for mname in sorted(_DISPATER_WEB_ALLOWLIST):
            proc = subprocess.run(
                ["node", "--check", str(ROOT / "dispater-web" / mname)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
