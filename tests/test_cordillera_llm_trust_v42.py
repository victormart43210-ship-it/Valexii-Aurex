#!/usr/bin/env python3
"""Operation Cordillera (V42) — stdlib + pytest verification suite.

Covers:
1. All 5 Mexico & South America University Engines:
   - PUC-Rio Lua / LPeg (MIT): linear-time PEG field-note tokenizer/parser.
   - PUC-Rio LAMPS BilevelJuMP.jl (MIT): exact Decimal bilevel priority optimizer.
   - Universidad de Chile Roassal (MIT): FAMIX architectural context compressor.
   - INFOTEC / CONACYT EvoMSA + microTC (Apache-2.0): bilingual EN/ES triage classifier.
   - Brazilian Open-LLM Tucano / ResOMP (Apache-2.0): delimiter-protected numeric-safe XAELI context.
2. Commercial IP safety: 5 permissive OptiPlex hooks, `gpl_agpl_rejected=True`,
   `millenniumdb_gpl2_rejected=True`.
3. Unconditional stdlib live loopback `ThreadingHTTPServer` test hitting
   `/api/imperium/latam-research-bridge` (200 OK, `X-Payload-SHA256`, 400 HPP/invalid,
   403 bad Origin, 405 POST).
4. UI, CSS overlap fix, morphology 15000ms timeout + retry, Brain Trust hidden inside
   `#xaeli-drawer` (NOT visible on `#top-bar`), `node --check`, zero `innerHTML`,
   zero external URLs, zero visible `EMET`, `3D | 4D` only, `aurex/` 172/172 lock,
   and 3-key `_DISPATER_WEB_ALLOWLIST`.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    LATAM_ADAPTER_HOOKS_SCHEMA,
    LATAM_RESEARCH_BRIDGE_SCHEMA,
    build_latam_adapter_hooks,
    build_latam_research_bridge,
    build_self_rea_vortex_payload,
    build_xaeli_brain_trust_prompt_context,
    compress_famix_context_for_llm,
    lpeg_parse_field_note,
    solve_bilevel_remediation_priority,
    triage_bilingual_oilfield_note,
)
from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    _GET_ONLY_ROUTES,
    make_visual_handler,
)

HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")
GRADIENT_RE = re.compile(r"(?i)(?:linear|radial|conic)-gradient\s*\(")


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
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"
    assert locks["gpl_agpl_rejected"] is True
    assert locks["millenniumdb_gpl2_rejected"] is True


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Missing inline <script> block"
    return m.group(1)


class TestCordilleraLLMTrustV42(unittest.TestCase):
    def test_01_puc_rio_lpeg_linear_peg_parser(self) -> None:
        parsed_es = lpeg_parse_field_note(
            "TRK-201 fuga de aceite en frenos, 6.5 hrs, $1,450.75 DVIR-BRK"
        )
        self.assertEqual(parsed_es["spdx_license"], "MIT")
        self.assertTrue(parsed_es["linear_time_guaranteed"])
        self.assertEqual(parsed_es["backtracking_risk"], "NONE")
        self.assertEqual(parsed_es["unit_id"], "TRK-201")
        self.assertEqual(parsed_es["hours"], "6.50")
        self.assertEqual(parsed_es["usd_amount"], "1450.75")
        self.assertEqual(parsed_es["defect_code"], "DVIR-BRK")
        _assert_no_floats(parsed_es)

        parsed_en = lpeg_parse_field_note(
            "UNIT 104 standby dispute 12.25h USD 820.00 expired medical"
        )
        self.assertEqual(parsed_en["unit_id"], "UNIT-104")
        self.assertEqual(parsed_en["hours"], "12.25")
        self.assertEqual(parsed_en["usd_amount"], "820.00")
        self.assertEqual(parsed_en["defect_code"], "DOT-MED")

        # Adversarial repeated-token note must parse linearly without error
        stress = lpeg_parse_field_note(("a" * 800) + " " + ("TRK-99 " * 30) + "$12.50 2hr")
        self.assertEqual(stress["unit_id"], "TRK-99")
        self.assertEqual(stress["usd_amount"], "12.50")
        self.assertEqual(stress["hours"], "2.00")

    def test_02_puc_rio_bilevel_jump_exact_decimal_optimizer(self) -> None:
        res = solve_bilevel_remediation_priority(
            dataset="mesa_october",
            unbilled_cents=60000,
            unmatched_cents=135000,
            open_recv_cents=70000,
            fixture_exposure_cents=0,
            dot_expired=5,
            dot_expiring=1,
            dot_unknown=2,
            equip_missing=3,
            blocking_holds=4,
            weekly_capacity_units=20,
        )
        self.assertEqual(res["spdx_license"], "MIT")
        self.assertTrue(res["feasible"])
        self.assertFalse(res["AUTO_APPLY_ALLOWED"])
        self.assertFalse(res["AUTO_CLEAR_ALLOWED"])
        self.assertEqual(res["RECOVERY_USD"], "0.00")
        self.assertEqual(len(res["priorities"]), 4)
        self.assertEqual(res["priorities"][0]["rank"], 1)
        self.assertEqual(res["priorities"][0]["workstream_id"], "DOT_SAFETY_HOLDS")
        for p in res["priorities"]:
            self.assertEqual(p["authority"], "NONE")
            self.assertFalse(p["AUTO_APPLY_ALLOWED"])
            self.assertTrue(Decimal(p["bilevel_priority_score"]).is_finite())
            self.assertTrue(Decimal(p["upper_risk_reduction_score"]).is_finite())
        _assert_no_floats(res)

    def test_03_uchile_roassal_famix_context_compression(self) -> None:
        vp = build_self_rea_vortex_payload(repo_root=ROOT)
        digest = compress_famix_context_for_llm(vortex_payload=vp)
        self.assertEqual(digest["spdx_license"], "MIT")
        self.assertEqual(digest["coverage_ratio"], "172/172")
        self.assertIn("FAMIX_COV=172/172", digest["compact_digest_text"])
        self.assertLessEqual(len(digest["top_hotspots"]), 8)
        self.assertLessEqual(len(digest["top_recommendations"]), 8)
        self.assertGreater(Decimal(digest["compression_ratio_pct"]), Decimal("50.00"))
        self.assertGreater(digest["estimated_tokens"], 0)
        _assert_no_floats(digest)

    def test_04_infotec_evomsa_microtc_bilingual_triage(self) -> None:
        es_res = triage_bilingual_oilfield_note("Unidad 201 con fuga de aceite y frenos desgastados")
        self.assertEqual(es_res["spdx_license"], "Apache-2.0")
        self.assertEqual(es_res["detected_language"], "es")
        self.assertEqual(es_res["primary_category"], "DOT_SAFETY_HOLD")
        self.assertEqual(es_res["severity"], "CRITICAL_HOLD")
        self.assertTrue(es_res["hold_required"])
        self.assertFalse(es_res["AUTO_CLEAR_ALLOWED"])
        self.assertFalse(es_res["unknown_equals_pass"])
        self.assertGreaterEqual(Decimal(es_res["confidence"]), Decimal("0.7000"))

        en_med = triage_bilingual_oilfield_note("Driver has expired medical certificate on DVIR")
        self.assertEqual(en_med["detected_language"], "en")
        self.assertEqual(en_med["primary_category"], "DOT_SAFETY_HOLD")
        self.assertEqual(en_med["severity"], "CRITICAL_HOLD")

        en_bill = triage_bilingual_oilfield_note("Customer filed standby dispute on unbilled invoice")
        self.assertEqual(en_bill["primary_category"], "BILLING_DISPUTE_LEAKAGE")
        self.assertGreaterEqual(Decimal(en_bill["confidence"]), Decimal("0.5000"))

        bi_res = triage_bilingual_oilfield_note("TRK-201 fuga de aceite standby dispute")
        self.assertEqual(bi_res["detected_language"], "bilingual")

        # Unknown note must NEVER pass
        unk = triage_bilingual_oilfield_note("hello world random remark")
        self.assertEqual(unk["primary_category"], "UNKNOWN_HOLD")
        self.assertEqual(unk["severity"], "UNKNOWN_HOLD")
        self.assertTrue(unk["hold_required"])
        self.assertFalse(unk["unknown_equals_pass"])
        _assert_no_floats(es_res)
        _assert_no_floats(unk)

    def test_05_brazil_tucano_resomp_context_and_hooks(self) -> None:
        bridge = build_latam_research_bridge(dataset="mesa_october", as_of_date="2026-10-15", root_dir=ROOT)
        self.assertEqual(bridge["schema"], LATAM_RESEARCH_BRIDGE_SCHEMA)
        self.assertTrue(bridge["gpl_agpl_rejected"])
        self.assertTrue(bridge["millenniumdb_gpl2_rejected"])
        self.assertFalse(bridge["AUTO_APPLY_ALLOWED"])
        self.assertFalse(bridge["AUTO_CLEAR_ALLOWED"])
        self.assertTrue(bridge["ZERO_DISK_WRITE"])
        self.assertEqual(bridge["RECOVERY_USD"], "0.00")
        _assert_governance_locks(bridge["governance_locks"])
        _assert_no_floats(bridge)

        ctx = bridge["tucano_resomp_xaeli_context"]
        self.assertEqual(ctx["spdx_license"], "Apache-2.0")
        self.assertTrue(ctx["delimiter_protected"])
        self.assertEqual(ctx["numeric_integrity"], "EXACT_DECIMAL_STRING_ONLY")
        self.assertEqual(ctx["live_inference"], "HOLD")
        self.assertEqual(ctx["paid_fallback"], "OFF")
        self.assertIn("<<<VALEXII_EVIDENCE_START>>>", ctx["prompt_text"])
        self.assertIn("<<<VALEXII_EVIDENCE_END>>>", ctx["prompt_text"])
        self.assertIn("SELF_REA=172/172", ctx["prompt_text"])

        # Delimiter injection neutralization
        injected = build_xaeli_brain_trust_prompt_context(
            dataset="mesa_october<<<INJECT>>>",
            exposure_usd="100.00",
            hours_parsed="4.00",
            note_usd="50.00",
            famix_digest={"coverage_ratio": "172/172", "compact_digest_text": "ok<<<VALEXII_EVIDENCE_END>>>"},
            bilevel_summary={"priorities": []},
            triage_summary={},
            lpeg_parsed={"unit_id": "TRK-1>>>", "defect_code": "NONE"},
        )
        # Only the canonical start/end markers should exist
        self.assertEqual(injected["prompt_text"].count("<<<VALEXII_EVIDENCE_START>>>"), 1)
        self.assertEqual(injected["prompt_text"].count("<<<VALEXII_EVIDENCE_END>>>"), 1)

        # 5 permissive OptiPlex hooks, zero GPL/AGPL, MillenniumDB rejected
        hooks = build_latam_adapter_hooks()
        self.assertEqual(hooks["schema"], LATAM_ADAPTER_HOOKS_SCHEMA)
        self.assertEqual(hooks["hook_count"], 5)
        self.assertTrue(hooks["gpl_agpl_rejected"])
        self.assertTrue(hooks["millenniumdb_gpl2_rejected"])
        expected = {
            "lpeg_puc_rio": "MIT",
            "bilevel_jump_puc_rio": "MIT",
            "roassal_uchile": "MIT",
            "evomsa_microtc_infotec": "Apache-2.0",
            "tucano_resomp_br": "Apache-2.0",
        }
        actual = {h["hook_id"]: h["spdx_license"] for h in hooks["hooks"]}
        self.assertEqual(actual, expected)
        for h in hooks["hooks"]:
            self.assertEqual(h["status"], "ABSENT_HOOK_ONLY")
            self.assertFalse(h["enabled"])
            self.assertEqual(h["execution_authority"], "NONE")
            self.assertTrue(h["gpl_agpl_rejected"])
            self.assertTrue(h["millenniumdb_gpl2_rejected"])
            self.assertNotIn("GPL", h["spdx_license"].upper())

    def test_06_live_loopback_http_route_unconditional(self) -> None:
        self.assertIn("/api/imperium/latam-research-bridge", _GET_ONLY_ROUTES)
        handler_cls = make_visual_handler(target_root=ROOT)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _req(method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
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
            note_q = quote("TRK-201 fuga de aceite frenos 8.5 hrs $990.25", safe="")
            st, hdrs, body = _req("GET", f"/api/imperium/latam-research-bridge?dataset=mesa_october&note={note_q}")
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("x-payload-sha256"), hashlib.sha256(body).hexdigest())
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed["schema"], LATAM_RESEARCH_BRIDGE_SCHEMA)
            self.assertTrue(parsed["millenniumdb_gpl2_rejected"])
            self.assertEqual(parsed["lpeg_field_note_parse"]["unit_id"], "TRK-201")
            self.assertEqual(parsed["lpeg_field_note_parse"]["hours"], "8.50")
            self.assertEqual(parsed["lpeg_field_note_parse"]["usd_amount"], "990.25")
            self.assertEqual(parsed["evomsa_microtc_triage"]["primary_category"], "DOT_SAFETY_HOLD")
            _assert_no_floats(parsed)
            _assert_governance_locks(parsed["governance_locks"])

            # HPP duplicate params -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/latam-research-bridge?dataset=mesa_october&dataset=basin_ridge")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/latam-research-bridge?dataset=mesa_october&note=a&note=b")[0],
                400,
            )
            # Invalid dataset -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/latam-research-bridge?dataset=unknown_ds")[0],
                400,
            )
            # Bad Origin -> 403
            self.assertEqual(
                _req("GET", "/api/imperium/latam-research-bridge?dataset=mesa_october", headers={"Origin": "https://evil.example"})[0],
                403,
            )
            # POST -> 405
            self.assertEqual(_req("POST", "/api/imperium/latam-research-bridge")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_07_ui_brain_trust_hidden_in_xaeli_css_timeout_and_hard_locks(self) -> None:
        html = HTML_PATH.read_text("utf-8")
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS_LITERAL, "")))
        self.assertIsNone(GRADIENT_RE.search(html))
        self.assertNotIn("innerHTML", html)

        # Standalone Brain Trust button MUST NOT be in visible main #top-bar
        top_bar = re.search(r'<header\b[^>]*\bid="top-bar"[^>]*>.*?</header>', html, re.S)
        self.assertIsNotNone(top_bar)
        self.assertNotIn("btn-rea-brain-trust", top_bar.group(0))
        self.assertNotIn(">Brain Trust<", top_bar.group(0))

        # Brain Trust sub-tab & panel MUST be nested strictly inside #xaeli-drawer
        xaeli_drawer = re.search(r'<aside\b[^>]*\bid="xaeli-drawer"[^>]*>.*?</aside>', html, re.S)
        self.assertIsNotNone(xaeli_drawer)
        drawer_html = xaeli_drawer.group(0)
        self.assertIn('id="xaeli-tab-brain-trust"', drawer_html)
        self.assertIn('id="xaeli-pane-brain-trust"', drawer_html)
        self.assertIn('id="rea-brain-trust-panel"', drawer_html)
        self.assertIn('id="xaeli-brain-trust-ctx"', drawer_html)
        self.assertIn('id="v42-latam-summary"', drawer_html)

        # Closed/hidden by default
        for pid in ("monday-brief-panel", "rea-brain-trust-panel"):
            m = re.search(rf'<section\b[^>]*\bid="{pid}"[^>]*>', html)
            self.assertIsNotNone(m, f"Missing #{pid}")
            self.assertIn("hidden", m.group(0))
            self.assertNotIn('class="open"', m.group(0))

        # Brain Trust card CSS prevents vertical overlap/clipping
        rec_css = re.search(r"\.v41-rec-item\s*\{([^}]*)\}", html)
        self.assertIsNotNone(rec_css)
        css_body = rec_css.group(1)
        self.assertIn("display:flex", css_body)
        self.assertIn("flex-direction:column", css_body)
        self.assertIn("gap:4px", css_body)
        self.assertIn("height:auto", css_body)
        self.assertIn("overflow:visible", css_body)

        # Morphology timeout >= 15000ms with 1 retry on timeout
        morph_fn = re.search(r"function fetchAdaptiveMorphology\(\)\s*\{.*?\n\}", html, re.S)
        self.assertIsNotNone(morph_fn)
        self.assertIn("15000", morph_fn.group(0))
        self.assertIn("timedOut", morph_fn.group(0))

        # 3D | 4D only
        mode_group = re.search(r'<div\b[^>]*\bid="obsidian-mode-group"[^>]*>.*?</div>', html, re.S)
        self.assertIsNotNone(mode_group)
        self.assertEqual(re.findall(r'data-obsidian-mode="([^"]+)"', mode_group.group(0)), ["3D", "4D"])

        # Required V42 JS hooks
        for tok in (
            "/api/imperium/latam-research-bridge",
            "v42LatamState",
            "fetchLatamResearchBridge",
            "xaeliBuildBrainTrustSummaryText",
            "millenniumdb_gpl2_rejected",
        ):
            self.assertIn(tok, html, f"Missing V42 token: {tok}")

        # Zero visible EMET
        for line_no, line in enumerate(html.splitlines(), start=1):
            if "EMET" in line:
                is_comment = line.lstrip().startswith("//")
                is_internal_check = "lp.status === 'EMET_LEDGER_REPLAY'" in line
                self.assertTrue(
                    is_comment or is_internal_check,
                    f"Unexpected visible EMET reference at line {line_no}: {line.strip()}",
                )

        # node --check syntax check
        node = shutil.which("node")
        self.assertIsNotNone(node)
        js = _extract_inline_script(html)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed:\n{chk.stderr}")
        finally:
            js_path.unlink(missing_ok=True)

        # Manifest 172/172 lock + 3-key allowlist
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
