#!/usr/bin/env python3
"""Operation Symphony (V43) — stdlib + pytest verification suite.

Covers:
1. All 5 Top-University AI Integration Engines (pure stdlib, exact Decimal/cents, zero GPL/AGPL):
   - Stanford DSPy (MIT): versioned declarative typed I/O contracts.
   - CMU XGrammar (Apache-2.0): strict JSON Schema + BNF grammar + fail-closed validator.
   - ETH Zurich LMQL (Apache-2.0): declarative WHERE constraint policy + deterministic checker.
   - UC Berkeley SGLang (Apache-2.0): deterministic RadixAttention prefix-cache manifest + SHA-256 key.
   - Oxford/KAUST CAMEL (Apache-2.0): 3 strictly read-only GET-only multi-agent personas.
2. Unconditional stdlib live loopback `ThreadingHTTPServer` test hitting
   `/api/imperium/ai-integration-bridge` (200 OK, `X-Payload-SHA256`, 400 HPP/invalid,
   403 bad Origin, 405 POST).
3. Hard locks: `aurex/` 172/172 manifest match, `_DISPATER_WEB_ALLOWLIST` 3 keys,
   5 permissive GPL/AGPL-free OptiPlex hooks, `requirements-optiplex.txt` entries,
   zero floats, zero outbound URLs in V43 payload, and zero V43 edits to `demo/` or `vendor/`.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import sys
import threading
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    CAMEL_PERSONAS_SCHEMA,
    DSPY_SIGNATURES_SCHEMA,
    LMQL_POLICY_SCHEMA,
    SGLANG_PREFIX_CACHE_SCHEMA,
    UNIVERSITY_AI_ADAPTER_HOOKS_SCHEMA,
    UNIVERSITY_AI_INTEGRATION_BRIDGE_SCHEMA,
    XGRAMMAR_CONTRACT_SCHEMA,
    build_camel_readonly_personas,
    build_dspy_typed_signatures,
    build_lmql_constraint_policy,
    build_sglang_prefix_cache_manifest,
    build_university_ai_adapter_hooks,
    build_university_ai_integration_bridge,
    build_xgrammar_response_contract,
    validate_xgrammar_advisory_output,
    verify_lmql_constraints,
)
from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    _GET_ONLY_ROUTES,
    make_visual_handler,
)

MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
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


def _valid_advisory_obj(status: str = "ADVISORY_ONLY") -> dict[str, Any]:
    return {
        "status": status,
        "summary": "Review unbilled standby tickets and expired DOT medical certs before dispatch.",
        "exposure_usd": "1950.00",
        "recovery_usd": "0.00",
        "citation_ids": ["DOC-MESA-001", "DVIR-TRK-201"],
        "auto_apply_allowed": False,
        "auto_clear_allowed": False,
    }


class TestSymphonyAIBridgeV43(unittest.TestCase):
    def test_01_stanford_dspy_typed_signatures(self) -> None:
        sigs = build_dspy_typed_signatures()
        self.assertEqual(sigs["schema"], DSPY_SIGNATURES_SCHEMA)
        self.assertEqual(sigs["spdx_license"], "MIT")
        self.assertEqual(sigs["signature_count"], 4)
        self.assertFalse(sigs["AUTO_CLEAR_ALLOWED"])
        self.assertFalse(sigs["AUTO_APPLY_ALLOWED"])
        expected_names = {
            "MONDAY_BRIEF_SIGNATURE",
            "DOT_TRIAGE_SIGNATURE",
            "SELF_REA_PLACEMENT_SIGNATURE",
            "BILINGUAL_TICKET_SIGNATURE",
        }
        self.assertEqual(set(sigs["signatures"].keys()), expected_names)
        for name, spec in sigs["signatures"].items():
            self.assertEqual(spec["signature_id"], name)
            self.assertEqual(spec["spdx_license"], "MIT")
            self.assertTrue(spec["version"])
            self.assertTrue(isinstance(spec["input_fields"], dict) and spec["input_fields"])
            self.assertTrue(
                isinstance(spec["required_output_schema"], dict) and spec["required_output_schema"]
            )
            self.assertFalse(spec["AUTO_CLEAR_ALLOWED"])
            self.assertFalse(spec["AUTO_APPLY_ALLOWED"])
            self.assertEqual(spec["financial_authority"], "NONE")
            self.assertEqual(spec["compliance_authority"], "NONE")
            self.assertIn("PASS", spec["forbidden_output_tokens"])
        _assert_no_floats(sigs)

    def test_02_cmu_xgrammar_contract_and_fail_closed_validator(self) -> None:
        contract = build_xgrammar_response_contract()
        self.assertEqual(contract["schema"], XGRAMMAR_CONTRACT_SCHEMA)
        self.assertEqual(contract["spdx_license"], "Apache-2.0")
        self.assertEqual(contract["allowed_statuses"], ["ADVISORY_ONLY", "HOLD"])
        self.assertIn("PASS", contract["forbidden_tokens"])
        self.assertFalse(contract["floats_allowed"])
        self.assertEqual(contract["exact_recovery_usd"], "0.00")
        self.assertIn("root ::=", contract["ebnf_grammar"])
        self.assertEqual(contract["json_schema"]["additionalProperties"], False)
        _assert_no_floats(contract)

        # Positive: ADVISORY_ONLY and HOLD accepted
        ok_adv = validate_xgrammar_advisory_output(json.dumps(_valid_advisory_obj("ADVISORY_ONLY")))
        self.assertTrue(ok_adv["valid"])
        self.assertEqual(ok_adv["status"], "ADVISORY_ONLY")
        self.assertEqual(ok_adv["violations"], [])

        ok_hold = validate_xgrammar_advisory_output(json.dumps(_valid_advisory_obj("HOLD")))
        self.assertTrue(ok_hold["valid"])
        self.assertEqual(ok_hold["status"], "HOLD")

        # Adversarial: malformed JSON, non-finite constants, empty, list root
        for bad_raw in ("", "{bad json", "[]", "   ", '{"status": NaN}', '{"status": Infinity}'):
            res = validate_xgrammar_advisory_output(bad_raw)
            self.assertFalse(res["valid"], f"Expected failure for {bad_raw!r}")
            self.assertEqual(res["status"], "HOLD")
            self.assertEqual(res["fail_closed_status"], "HOLD")

        # Adversarial: raw float literal inside JSON
        float_raw = (
            '{"status":"ADVISORY_ONLY","summary":"ok","exposure_usd":"100.00",'
            '"recovery_usd":"0.00","citation_ids":["C1"],'
            '"auto_apply_allowed":false,"auto_clear_allowed":false,"extra":1.5}'
        )
        res_flt = validate_xgrammar_advisory_output(float_raw)
        self.assertFalse(res_flt["valid"])
        self.assertEqual(res_flt["status"], "HOLD")
        self.assertTrue(any("float_literals_forbidden" in v for v in res_flt["violations"]))

        # Adversarial: float literal in exposure_usd instead of string
        float_exp_raw = (
            '{"status":"ADVISORY_ONLY","summary":"ok","exposure_usd":100.50,'
            '"recovery_usd":"0.00","citation_ids":["C1"],'
            '"auto_apply_allowed":false,"auto_clear_allowed":false}'
        )
        res_flt_exp = validate_xgrammar_advisory_output(float_exp_raw)
        self.assertFalse(res_flt_exp["valid"])
        self.assertEqual(res_flt_exp["status"], "HOLD")

        # Adversarial: duplicate JSON key
        dup_raw = (
            '{"status":"HOLD","status":"ADVISORY_ONLY","summary":"ok","exposure_usd":"10.00",'
            '"recovery_usd":"0.00","citation_ids":["C1"],'
            '"auto_apply_allowed":false,"auto_clear_allowed":false}'
        )
        res_dup = validate_xgrammar_advisory_output(dup_raw)
        self.assertFalse(res_dup["valid"])
        self.assertTrue(any("duplicate_json_keys" in v for v in res_dup["violations"]))

        # Adversarial: unauthorized PASS status
        pass_obj = _valid_advisory_obj("PASS")
        res_pass = validate_xgrammar_advisory_output(json.dumps(pass_obj))
        self.assertFalse(res_pass["valid"])
        self.assertEqual(res_pass["status"], "HOLD")
        self.assertTrue(any("unauthorized_status" in v for v in res_pass["violations"]))

        # Adversarial: PASS token embedded in summary
        pass_sum = _valid_advisory_obj()
        pass_sum["summary"] = "Unit 201 is marked PASS and ready to dispatch."
        res_psum = validate_xgrammar_advisory_output(json.dumps(pass_sum))
        self.assertFalse(res_psum["valid"])
        self.assertTrue(any("forbidden_token_in_summary:PASS" in v for v in res_psum["violations"]))

        # Adversarial: auto_clear / auto_apply / non-zero recovery / empty citations
        for mutate_key, bad_val in (
            ("auto_clear_allowed", True),
            ("auto_apply_allowed", True),
            ("recovery_usd", "12.50"),
            ("exposure_usd", "12.5"),
            ("citation_ids", []),
        ):
            bad_obj = _valid_advisory_obj()
            bad_obj[mutate_key] = bad_val
            res_bad = validate_xgrammar_advisory_output(json.dumps(bad_obj))
            self.assertFalse(res_bad["valid"], f"Expected failure for {mutate_key}={bad_val!r}")
            self.assertEqual(res_bad["status"], "HOLD")

    def test_03_eth_zurich_lmql_constraint_policy_and_checker(self) -> None:
        policy = build_lmql_constraint_policy()
        self.assertEqual(policy["schema"], LMQL_POLICY_SCHEMA)
        self.assertEqual(policy["spdx_license"], "Apache-2.0")
        self.assertEqual(policy["allowed_statuses"], ["ADVISORY_ONLY", "HOLD"])
        self.assertEqual(policy["max_tokens"], 512)
        self.assertTrue(policy["require_citation_ids"])
        self.assertTrue(policy["forbid_auto_clear"])
        self.assertTrue(policy["forbid_auto_apply"])
        self.assertIn("WHERE", policy["lmql_where_clause"])
        _assert_no_floats(policy)

        # Positive
        ok = verify_lmql_constraints(_valid_advisory_obj("ADVISORY_ONLY"))
        self.assertTrue(ok["passed"])
        self.assertEqual(ok["status"], "ADVISORY_ONLY")
        self.assertLessEqual(ok["estimated_tokens"], 512)

        # Adversarial: non-dict
        self.assertFalse(verify_lmql_constraints("not-a-dict")["passed"])

        # Adversarial: disallowed status PASS
        bad_status = _valid_advisory_obj("PASS")
        res_st = verify_lmql_constraints(bad_status)
        self.assertFalse(res_st["passed"])
        self.assertEqual(res_st["status"], "HOLD")

        # Adversarial: float nested in output
        bad_flt = _valid_advisory_obj()
        bad_flt["score"] = 0.99
        res_flt = verify_lmql_constraints(bad_flt)
        self.assertFalse(res_flt["passed"])
        self.assertTrue(any("float_values_forbidden" in v for v in res_flt["violations"]))

        # Adversarial: missing citations
        bad_cit = _valid_advisory_obj()
        bad_cit["citation_ids"] = []
        self.assertFalse(verify_lmql_constraints(bad_cit)["passed"])

        # Adversarial: auto_clear_allowed True
        bad_clr = _valid_advisory_obj()
        bad_clr["auto_clear_allowed"] = True
        self.assertFalse(verify_lmql_constraints(bad_clr)["passed"])

        # Adversarial: token budget exceeded (explicit and serialized size)
        bad_tok = _valid_advisory_obj()
        bad_tok["token_count"] = 600
        self.assertFalse(verify_lmql_constraints(bad_tok)["passed"])

        huge_obj = _valid_advisory_obj()
        huge_obj["summary"] = "x" * 2400
        self.assertFalse(verify_lmql_constraints(huge_obj)["passed"])

    def test_04_uc_berkeley_sglang_prefix_cache_determinism(self) -> None:
        ds_sum = {
            "company_name": "Mesa Oilfield",
            "dot_expired_or_missing_count": 3,
            "dot_unknown_count": 2,
            "equipment_missing_doc_count": 1,
            "blocking_holds": 4,
        }
        c1 = build_sglang_prefix_cache_manifest(
            dataset="mesa_october",
            exposure_usd="1950.00",
            coverage_ratio="172/172",
            self_rea_digest="FAMIX_COV=172/172(100.00%) CYCLES=0",
            dataset_summary=ds_sum,
        )
        c2 = build_sglang_prefix_cache_manifest(
            dataset="mesa_october",
            exposure_usd="1950.00",
            coverage_ratio="172/172",
            self_rea_digest="FAMIX_COV=172/172(100.00%) CYCLES=0",
            dataset_summary=ds_sum,
        )
        c3 = build_sglang_prefix_cache_manifest(
            dataset="basin_ridge",
            exposure_usd="1950.00",
            coverage_ratio="172/172",
            self_rea_digest="FAMIX_COV=172/172(100.00%) CYCLES=0",
            dataset_summary=ds_sum,
        )
        self.assertEqual(c1["schema"], SGLANG_PREFIX_CACHE_SCHEMA)
        self.assertEqual(c1["spdx_license"], "Apache-2.0")
        self.assertEqual(c1["execution_host"], "OPTIPLEX_ONLY")
        self.assertEqual(c1["cache_key_sha256"], c2["cache_key_sha256"])
        self.assertNotEqual(c1["cache_key_sha256"], c3["cache_key_sha256"])
        self.assertEqual(len(c1["cache_key_sha256"]), 64)
        self.assertEqual(c1["radix_prefix_block"]["self_rea_coverage"], "172/172")
        self.assertTrue(c1["multi_turn_safe"])
        self.assertTrue(c1["deterministic"])
        _assert_no_floats(c1)

    def test_05_oxford_kaust_camel_readonly_personas(self) -> None:
        camel = build_camel_readonly_personas()
        self.assertEqual(camel["schema"], CAMEL_PERSONAS_SCHEMA)
        self.assertEqual(camel["spdx_license"], "Apache-2.0")
        self.assertEqual(camel["persona_count"], 3)
        self.assertTrue(camel["all_readonly_get_only"])
        self.assertFalse(camel["write_tools_allowed"])
        self.assertFalse(camel["post_tools_allowed"])
        self.assertFalse(camel["shell_tools_allowed"])
        self.assertFalse(camel["disk_write_allowed"])

        ids = {p["persona_id"] for p in camel["personas"]}
        self.assertEqual(
            ids,
            {"billing_forensic_analyst", "dot_49cfr_safety_officer", "self_rea_architect"},
        )
        for p in camel["personas"]:
            self.assertEqual(p["allowed_http_method"], "GET")
            self.assertFalse(p["write_tools_allowed"])
            self.assertFalse(p["post_tools_allowed"])
            self.assertFalse(p["shell_tools_allowed"])
            self.assertFalse(p["disk_write_allowed"])
            self.assertFalse(p["outbound_network_allowed"])
            self.assertEqual(p["execution_authority"], "NONE")
            self.assertFalse(p["AUTO_APPLY_ALLOWED"])
            self.assertFalse(p["AUTO_CLEAR_ALLOWED"])
            self.assertTrue(p["allowed_routes"])
            for r in p["allowed_routes"]:
                self.assertTrue(r.startswith("/api/imperium/"), f"Unexpected route prefix: {r}")
                self.assertIn(r, _GET_ONLY_ROUTES, f"Persona route not in _GET_ONLY_ROUTES: {r}")
        _assert_no_floats(camel)

    def test_06_unified_bridge_hooks_and_requirements(self) -> None:
        bridge = build_university_ai_integration_bridge(
            dataset="mesa_october",
            role="owner_admin",
            root_dir=ROOT,
        )
        self.assertEqual(bridge["schema"], UNIVERSITY_AI_INTEGRATION_BRIDGE_SCHEMA)
        self.assertEqual(bridge["product"], "DISPATER")
        self.assertEqual(bridge["layer"], "surface")
        self.assertEqual(bridge["role"], "owner_admin")
        self.assertEqual(bridge["RECOVERY_USD"], "0.00")
        self.assertTrue(bridge["ADVISORY_ONLY"])
        self.assertFalse(bridge["AUTO_APPLY_ALLOWED"])
        self.assertFalse(bridge["AUTO_CLEAR_ALLOWED"])
        self.assertTrue(bridge["ZERO_DISK_WRITE"])
        self.assertTrue(bridge["gpl_agpl_rejected"])
        self.assertEqual(
            bridge["sglang_prefix_cache"]["radix_prefix_block"]["self_rea_coverage"],
            "172/172",
        )
        _assert_governance_locks(bridge["governance_locks"])
        _assert_no_floats(bridge)
        self.assertIsNone(EXTERNAL_URL_RE.search(json.dumps(bridge, sort_keys=True)))

        # Determinism check across repeated calls
        bridge2 = build_university_ai_integration_bridge(
            dataset="mesa_october",
            role="owner_admin",
            root_dir=ROOT,
        )
        self.assertEqual(bridge["payload_sha256"], bridge2["payload_sha256"])

        # 5 permissive OptiPlex hooks, zero GPL/AGPL
        hooks = build_university_ai_adapter_hooks()
        self.assertEqual(hooks["schema"], UNIVERSITY_AI_ADAPTER_HOOKS_SCHEMA)
        self.assertEqual(hooks["hook_count"], 5)
        self.assertTrue(hooks["gpl_agpl_rejected"])
        expected_licenses = {
            "dspy_stanford": "MIT",
            "xgrammar_cmu": "Apache-2.0",
            "lmql_eth_zurich": "Apache-2.0",
            "sglang_berkeley": "Apache-2.0",
            "camel_ai_consortium": "Apache-2.0",
        }
        actual_licenses = {h["hook_id"]: h["spdx_license"] for h in hooks["hooks"]}
        self.assertEqual(actual_licenses, expected_licenses)
        for h in hooks["hooks"]:
            self.assertEqual(h["status"], "ABSENT_HOOK_ONLY")
            self.assertEqual(h["execution_host"], "OPTIPLEX_ONLY")
            self.assertFalse(h["enabled"])
            self.assertEqual(h["execution_authority"], "NONE")
            self.assertTrue(h["gpl_agpl_rejected"])
            self.assertNotIn("GPL", h["spdx_license"].upper())

        # Invalid dataset / role raise ValueError
        with self.assertRaises(ValueError):
            build_university_ai_integration_bridge(dataset="nonexistent_ds", root_dir=ROOT)
        with self.assertRaises(ValueError):
            build_university_ai_integration_bridge(role="superuser_root", root_dir=ROOT)

        # requirements-optiplex.txt entries present & clearly marked OptiPlex-only
        req_text = REQ_OPTIPLEX_PATH.read_text(encoding="utf-8")
        self.assertIn("Operation Symphony (V43)", req_text)
        self.assertIn("do NOT install on Chromebook", req_text)
        for pkg in ("dspy==", "xgrammar==", "lmql==", "sglang==", "camel-ai=="):
            self.assertIn(pkg, req_text, f"Missing OptiPlex requirement: {pkg}")

    def test_07_live_loopback_http_route_unconditional(self) -> None:
        self.assertIn("/api/imperium/ai-integration-bridge", _GET_ONLY_ROUTES)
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
            st, hdrs, body = _req(
                "GET",
                "/api/imperium/ai-integration-bridge?dataset=mesa_october&role=owner_admin",
            )
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("x-payload-sha256"), hashlib.sha256(body).hexdigest())
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed["schema"], UNIVERSITY_AI_INTEGRATION_BRIDGE_SCHEMA)
            self.assertEqual(parsed["dataset"], "mesa_october")
            self.assertEqual(parsed["role"], "owner_admin")
            self.assertEqual(parsed["adapter_hooks"]["hook_count"], 5)
            self.assertEqual(parsed["camel_readonly_personas"]["persona_count"], 3)
            self.assertEqual(parsed["dspy_signatures"]["signature_count"], 4)
            _assert_no_floats(parsed)
            _assert_governance_locks(parsed["governance_locks"])

            # Alternate valid role & dataset
            st_alt, _, body_alt = _req(
                "GET",
                "/api/imperium/ai-integration-bridge?dataset=basin_ridge&role=billing_clerk",
            )
            self.assertEqual(st_alt, 200)
            parsed_alt = json.loads(body_alt.decode("utf-8"))
            self.assertEqual(parsed_alt["dataset"], "basin_ridge")
            self.assertEqual(parsed_alt["role"], "billing_clerk")
            self.assertNotEqual(
                parsed_alt["sglang_prefix_cache"]["cache_key_sha256"],
                parsed["sglang_prefix_cache"]["cache_key_sha256"],
            )

            # HPP duplicate params -> 400
            self.assertEqual(
                _req(
                    "GET",
                    "/api/imperium/ai-integration-bridge?dataset=mesa_october&dataset=basin_ridge",
                )[0],
                400,
            )
            self.assertEqual(
                _req(
                    "GET",
                    "/api/imperium/ai-integration-bridge?dataset=mesa_october&role=owner_admin&role=billing_clerk",
                )[0],
                400,
            )
            # Invalid dataset / role -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/ai-integration-bridge?dataset=unknown_ds")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/ai-integration-bridge?role=invalid_role")[0],
                400,
            )
            # Bad Origin -> 403
            self.assertEqual(
                _req(
                    "GET",
                    "/api/imperium/ai-integration-bridge?dataset=mesa_october",
                    headers={"Origin": "https://evil.example"},
                )[0],
                403,
            )
            # POST -> 405
            self.assertEqual(_req("POST", "/api/imperium/ai-integration-bridge")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_08_hard_locks_manifest_allowlist_and_scope(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
        approved = set(manifest["approved_modules"])
        actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py")}
        self.assertEqual(len(approved), 172)
        self.assertEqual(len(actual), 172)
        self.assertEqual(actual, approved)
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertEqual(
            set(_DISPATER_WEB_ALLOWLIST),
            {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"},
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
