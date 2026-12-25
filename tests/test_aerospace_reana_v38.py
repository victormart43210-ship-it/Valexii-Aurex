#!/usr/bin/env python3
"""Operation Aerospace REANA (V38) — comprehensive stdlib + pytest verification suite.

Covers:
1. CERN REANA (MIT) offline declarative reana.yaml generation (version, inputs,
   workflow.type="serial", steps: intake -> reconcile -> dot_readiness -> monday_brief,
   outputs, SHA-256 provenance digest).
2. NASA Open MCT (Apache-2.0) mission-control limit-state telemetry channels
   (NOMINAL | WARNING | CRITICAL) across Financial Leakage, DOT 49 CFR Readiness,
   Equipment Docs, and Gate Holds (exact Decimal / integer-cents, zero floats).
3. DARPA LineUp (MIT) deterministic multi-attribute priority scoring (exact Decimal
   0.00..100.00, DOT shutdown risks -> financial exposure -> missing OEM manuals)
   with trace_node_id pointing back to the 3D/4D entity.
4. 5 permissive OptiPlex adapter hooks (reana MIT, phoenix Apache-2.0, openmct
   Apache-2.0, lineup MIT, vega BSD-3-Clause) with status="ABSENT_HOOK_ONLY" and
   gpl_agpl_rejected=True.
5. Unconditional stdlib live loopback ThreadingHTTPServer tests for
   GET /api/imperium/reana-telemetry (format=json & format=reana_yaml, 200 OK,
   X-Payload-SHA256, 400 HPP dup param, 400 invalid dataset/format, 403 bad Origin,
   405 POST).
6. Purple-Hat UI Remediation & Aerospace Clarity checks on demo/dispater_surface_visual.html:
   - Zero user-visible "EMET" strings while #emet-gov-bar & #emet-ws-lock IDs remain intact
   - Bottom governance bar reads CONTROL GATE · PROD=HOLD FIN_AUTH=NONE COMP_AUTH=NONE EFFECT=NONE RECOVERY=$0.00
   - 3D node label reads CONTROL GATE (HOLD) and inspector uses Verification Seal
   - CERN Phoenix bounding-box label collision culling with leader ticks exists
   - Monday-Morning Brief panel + Trace in 3D/4D + Export REANA YAML + 4D PULSE Open MCT upgrade
   - node --check passes, zero innerHTML in V38 JS, zero external URLs/CDNs/fonts, 3D|4D only
7. Hard locks: aurex/ strictly 172/172 manifest match, _DISPATER_WEB_ALLOWLIST strictly 3 keys.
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
import time
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    OPENMCT_LIMIT_STATES,
    REANA_ADAPTER_HOOKS_SCHEMA,
    REANA_TELEMETRY_SCHEMA,
    build_reana_adapter_hooks,
    build_reana_telemetry_bundle,
    export_reana_yaml,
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
    assert locks["AUTO_CLEAR_ALLOWED"] is False
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Missing inline <script> block in demo/dispater_surface_visual.html"
    return m.group(1)


def _extract_element(html: str, tag: str, elem_id: str) -> str:
    pattern = rf"<{tag}\b[^>]*\bid=\"{re.escape(elem_id)}\"[^>]*>.*?</{tag}>"
    m = re.search(pattern, html, flags=re.DOTALL)
    assert m is not None, f'Missing <{tag} id="{elem_id}"> element'
    return m.group(0)


def _visible_text(fragment: str) -> str:
    txt = re.sub(r"</?b>", "", fragment)
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


class TestAerospaceReanaV38(unittest.TestCase):
    def test_01_reana_yaml_manifest_and_provenance(self) -> None:
        for ds in ("basin_ridge", "mesa_october", "mesa_revised", "iron_ledger_clean"):
            bundle = build_reana_telemetry_bundle(ds, as_of_date="2026-10-15", root_dir=ROOT)
            self.assertEqual(bundle["schema"], REANA_TELEMETRY_SCHEMA)
            _assert_no_floats(bundle)
            _assert_governance_locks(bundle["governance_locks"])

            manifest = bundle["reana_manifest"]
            self.assertEqual(manifest["workflow"]["type"], "serial")
            steps = manifest["workflow"]["specification"]["steps"]
            self.assertEqual(
                [s["name"] for s in steps],
                ["intake", "reconcile", "dot_readiness", "monday_brief"],
            )
            self.assertTrue(all(len(s["step_sha256"]) == 64 for s in steps))
            self.assertEqual(len(bundle["provenance_sha256"]), 64)
            self.assertTrue(len(manifest["inputs"]["files"]) >= 1)
            self.assertTrue(len(manifest["outputs"]["files"]) >= 1)

            yaml_text = export_reana_yaml(bundle)
            self.assertEqual(yaml_text, bundle["reana_yaml"])
            self.assertEqual(hashlib.sha256(yaml_text.encode("utf-8")).hexdigest(), bundle["reana_yaml_sha256"])
            for tok in (
                "version:",
                "inputs:",
                "workflow:",
                "type: serial",
                '"intake"',
                '"reconcile"',
                '"dot_readiness"',
                '"monday_brief"',
                "outputs:",
                f'sha256_digest: "{bundle["provenance_sha256"]}"',
                'financial_authority: "NONE"',
                'production: "HOLD"',
            ):
                self.assertIn(tok, yaml_text, f"Missing YAML token {tok} for {ds}")

    def test_02_openmct_limit_states_and_lineup_exact_decimal_ranking(self) -> None:
        basin = build_reana_telemetry_bundle("basin_ridge", root_dir=ROOT)
        mesa_oct = build_reana_telemetry_bundle("mesa_october", root_dir=ROOT)
        clean = build_reana_telemetry_bundle("iron_ledger_clean", root_dir=ROOT)

        # Open MCT channels present and strictly typed across datasets
        for b in (basin, mesa_oct, clean):
            ch_ids = [c["channel_id"] for c in b["telemetry_channels"]]
            self.assertEqual(
                ch_ids,
                ["financial_leakage", "dot_49cfr_readiness", "equipment_docs", "gate_holds"],
            )
            self.assertIn(b["overall_limit_state"], OPENMCT_LIMIT_STATES)
            for c in b["telemetry_channels"]:
                self.assertIn(c["limit_state"], OPENMCT_LIMIT_STATES)
                self.assertTrue(c["focus_node_id"].startswith(("intake:", "audit:", "gate:", "surface:")))

        clean_ch = {c["channel_id"]: c for c in clean["telemetry_channels"]}
        self.assertEqual(clean_ch["financial_leakage"]["limit_state"], "NOMINAL")
        self.assertEqual(clean_ch["dot_49cfr_readiness"]["limit_state"], "NOMINAL")
        self.assertEqual(clean_ch["equipment_docs"]["limit_state"], "CRITICAL")

        # LineUp weights sum to exactly 1.0000
        w_sum = sum(Decimal(v) for v in basin["lineup_weights"].values())
        self.assertEqual(w_sum, Decimal("1.0000"))

        # Strict deterministic ordering: DOT -> Financial Exposure -> Equipment OEM Docs
        actions = basin["ranked_actions"]
        self.assertGreaterEqual(len(actions), 10)
        cat_order = {"DOT_SHUTDOWN_RISK": 0, "FINANCIAL_EXPOSURE": 1, "EQUIPMENT_OEM_DOC": 2, "GOVERNANCE_HOLD": 3}
        prev_score = Decimal("100.01")
        prev_cat_rank = -1
        for expected_rank, act in enumerate(actions, start=1):
            self.assertEqual(act["rank"], expected_rank)
            score = Decimal(act["priority_score"])
            self.assertGreaterEqual(score, Decimal("0.00"))
            self.assertLessEqual(score, Decimal("100.00"))
            self.assertLessEqual(score, prev_score)
            prev_score = score
            cat_rank = cat_order[act["category"]]
            self.assertGreaterEqual(cat_rank, prev_cat_rank)
            prev_cat_rank = cat_rank
            self.assertTrue(act["trace_node_id"].startswith(("intake:", "audit:", "gate:", "surface:")))
            self.assertIn(act["reana_step"], ("intake", "reconcile", "dot_readiness", "monday_brief"))
            self.assertFalse(act["auto_clear_allowed"])
            Decimal(act["exposure_usd"])

        self.assertEqual(actions[0]["category"], "DOT_SHUTDOWN_RISK")
        self.assertTrue(any(a["category"] == "FINANCIAL_EXPOSURE" and Decimal(a["exposure_usd"]) > 0 for a in actions))
        self.assertTrue(any(a["category"] == "EQUIPMENT_OEM_DOC" for a in actions))
        self.assertNotEqual(mesa_oct["provenance_sha256"], basin["provenance_sha256"])

    def test_03_permissive_optiplex_hooks_zero_gpl_agpl(self) -> None:
        hooks = build_reana_adapter_hooks()
        self.assertEqual(hooks["schema"], REANA_ADAPTER_HOOKS_SCHEMA)
        self.assertFalse(hooks["upstream_integrated"])
        self.assertFalse(hooks["cdn_allowed"])
        self.assertTrue(hooks["gpl_agpl_rejected"])
        self.assertEqual(hooks["execution_authority"], "NONE")
        by_id = {a["id"]: a for a in hooks["adapters"]}
        expected = {
            "reana": "MIT",
            "phoenix": "Apache-2.0",
            "openmct": "Apache-2.0",
            "lineup": "MIT",
            "vega": "BSD-3-Clause",
        }
        self.assertEqual(set(by_id.keys()), set(expected.keys()))
        for aid, lic in expected.items():
            item = by_id[aid]
            self.assertEqual(item["spdx_license"], lic)
            self.assertEqual(item["status"], "ABSENT_HOOK_ONLY")
            self.assertFalse(item["enabled"])
            self.assertFalse(item["install_on_chromebook"])
            self.assertFalse(item["cdn_allowed"])
            self.assertTrue(item["gpl_agpl_rejected"])
            self.assertNotIn("GPL", item["spdx_license"].upper())

    def test_04_live_loopback_http_reana_telemetry_unconditional(self) -> None:
        self.assertIn("/api/imperium/reana-telemetry", _GET_ONLY_ROUTES)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), make_visual_handler(target_root=ROOT))
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            time.sleep(0.05)

            def _req(method: str, path: str, headers: dict[str, str] | None = None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                try:
                    conn.request(method, path, body=(b"{}" if method == "POST" else None), headers=headers or {})
                    resp = conn.getresponse()
                    raw = resp.read()
                    return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
                finally:
                    conn.close()

            # 1. JSON 200 OK + X-Payload-SHA256 + zero floats + locks
            code, hdrs, body = _req("GET", "/api/imperium/reana-telemetry?dataset=mesa_october&format=json")
            self.assertEqual(code, 200)
            self.assertIn("application/json", hdrs["content-type"])
            self.assertEqual(hdrs["x-payload-sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual(hdrs["x-content-type-options"], "nosniff")
            payload = json.loads(body.decode("utf-8"))
            self.assertEqual(payload["schema"], REANA_TELEMETRY_SCHEMA)
            self.assertEqual(payload["dataset"], "mesa_october")
            _assert_no_floats(payload)
            _assert_governance_locks(payload["governance_locks"])

            # 2. REANA YAML 200 OK + X-Payload-SHA256 + attachment filename
            code, hdrs, body = _req("GET", "/api/imperium/reana-telemetry?dataset=basin_ridge&format=reana_yaml")
            self.assertEqual(code, 200)
            self.assertIn("yaml", hdrs["content-type"])
            self.assertEqual(hdrs["x-payload-sha256"], hashlib.sha256(body).hexdigest())
            self.assertIn("reana_basin_ridge.yaml", hdrs.get("content-disposition", ""))
            yaml_str = body.decode("utf-8")
            self.assertIn("type: serial", yaml_str)
            self.assertIn('"monday_brief"', yaml_str)

            # 3. Security & HPP adversarial checks
            self.assertEqual(_req("GET", "/api/imperium/reana-telemetry?dataset=basin_ridge&dataset=mesa_october")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/reana-telemetry?format=json&format=reana_yaml")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/reana-telemetry?dataset=bogus")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/reana-telemetry?format=xml")[0], 400)
            self.assertEqual(
                _req("GET", "/api/imperium/reana-telemetry?dataset=basin_ridge", headers={"Origin": "https://evil.example"})[0],
                403,
            )
            self.assertEqual(_req("POST", "/api/imperium/reana-telemetry")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_05_ui_debranding_phoenix_culling_brief_and_openmct_pulse(self) -> None:
        html = HTML_PATH.read_text("utf-8")
        scrubbed = html.replace(SVG_NS_LITERAL, "")
        self.assertIsNone(EXTERNAL_URL_RE.search(scrubbed))
        self.assertIsNone(GRADIENT_RE.search(html))

        # Preserve 3D | 4D only and required V26-V37 DOM IDs
        mode_group = _extract_element(html, "div", "obsidian-mode-group")
        self.assertEqual(re.findall(r'data-obsidian-mode="([^"]+)"', mode_group), ["3D", "4D"])
        self.assertIn('id="xaeli-orb-btn"', html)
        self.assertIn('id="emet-gov-bar"', html)
        self.assertIn('id="emet-ws-lock"', html)

        # De-brand EMET from visible UI text while keeping internal IDs intact
        gov_bar = _extract_element(html, "div", "emet-gov-bar")
        gov_text = _visible_text(gov_bar)
        self.assertEqual(
            gov_text,
            "CONTROL GATE · PROD=HOLD FIN_AUTH=NONE COMP_AUTH=NONE EFFECT=NONE RECOVERY=$0.00",
        )
        self.assertNotIn("EMET", gov_bar)
        self.assertIn("text = 'CONTROL GATE (HOLD)';", html)
        self.assertIn("Verification Seal Ledger Projection (Read-Only)", html)
        self.assertIn("Verification Seal", html)
        self.assertIn("VERIFICATION_SEAL_REPLAY", html)

        # No visible EMET string outside comments and internal backend status check
        for line_no, line in enumerate(html.splitlines(), start=1):
            if "EMET" in line:
                is_comment = line.lstrip().startswith("//")
                is_internal_check = "lp.status === 'EMET_LEDGER_REPLAY'" in line
                self.assertTrue(
                    is_comment or is_internal_check,
                    f"Unexpected visible EMET reference at line {line_no}: {line.strip()}",
                )

        # CERN Phoenix label collision culling + leader ticks
        self.assertIn("V38 CERN Phoenix-style 3D label collision culling", html)
        self.assertIn("state.lastLabelStats = { shown: labelsShown, culled: labelsCulled, tier: zoomTier };", html)
        self.assertIn("placedLabelBoxes", html)
        self.assertIn("ctx.moveTo(anchor.x, anchor.y);", html)

        # V38.1: Canvas-first landing — #monday-brief-panel MUST be closed/hidden by default
        header = _extract_element(html, "header", "top-bar")
        self.assertIn('id="btn-monday-brief"', header)
        brief_btn_m = re.search(r'<button\b[^>]*\bid="btn-monday-brief"[^>]*>', header)
        self.assertIsNotNone(brief_btn_m)
        self.assertIn('aria-expanded="false"', brief_btn_m.group(0))
        brief_open_m = re.search(r'<section\b[^>]*\bid="monday-brief-panel"[^>]*>', html)
        self.assertIsNotNone(brief_open_m)
        self.assertIn("hidden", brief_open_m.group(0))
        self.assertNotIn('class="open"', brief_open_m.group(0))
        self.assertIn("open: false,", html[html.index("const reanaTelemetryState"):html.index("function setMondayBriefOpen")])
        brief_css_m = re.search(r"#monday-brief-panel\{([^}]*)\}", html)
        self.assertIsNotNone(brief_css_m)
        self.assertIn("right:8px", brief_css_m.group(1))
        self.assertIn("if (ev.key === 'Escape' && reanaTelemetryState.open) setMondayBriefOpen(false);", html)

        # V38.1: Top-bar + breadcrumb live in flex-column #hud-top-stack (no max-height:76px clip)
        self.assertIn('id="hud-top-stack"', html)
        top_css_m = re.search(r"#top-bar\{([^}]*)\}", html)
        self.assertIsNotNone(top_css_m)
        self.assertNotIn("max-height:76px", top_css_m.group(1))
        self.assertIn("position:static", top_css_m.group(1))
        crumb_css_m = re.search(r"#breadcrumb-bar\{([^}]*)\}", html)
        self.assertIsNotNone(crumb_css_m)
        self.assertIn("position:static", crumb_css_m.group(1))

        # V38.1: Purple-Hat Finding 1 — gate:hold_interlock and setStageLayers completely gone
        proj_src = (ROOT / "aurex" / "surface_visual_projection.py").read_text("utf-8")
        self.assertNotIn("gate:hold_interlock", proj_src)
        self.assertNotIn("gate:hold_interlock", html)
        self.assertNotIn("setStageLayers", html)
        self.assertIn("function focusLayerOrEntity(", html)

        # V38.1: Purple-Hat Finding 2 — inspector label aliasing, runtime sanitizer & teardown de-branding
        self.assertIn("emet_claim_state: 'Control Gate Claim State'", html)
        self.assertIn("emet_evidence_state: 'Control Gate Evidence State'", html)
        self.assertIn("sanitizeVisibleGateText(", html)
        teardown_html = (ROOT / "demo" / "sax_os_3d_teardown.html").read_text("utf-8")
        t_gov = _extract_element(teardown_html, "div", "emet-gov-bar")
        self.assertNotIn("EMET", t_gov)
        self.assertIn("CONTROL GATE · PROD=HOLD", _visible_text(t_gov))

        # V38.1: Purple-Hat Finding 3 — off-screen viewport clipping & hover/selected anti-overlap
        self.assertIn("if (box.r < 0 || box.l > vw || box.b < 0 || box.t > vh)", html)
        self.assertIn("if (isSelEnt && hitsPlaced(box))", html)

        # Monday-Morning Brief + 1-click Trace-Back + Export REANA YAML
        brief = _extract_element(html, "section", "monday-brief-panel")
        for tok in (
            "Monday-Morning Brief",
            'id="brief-openmct-grid"',
            'id="brief-reana-chain"',
            'id="brief-ranked-list"',
            'id="btn-export-reana-yaml"',
        ):
            self.assertIn(tok, brief)
        self.assertIn("Trace in 3D/4D", html)
        self.assertIn("traceReanaActionInViewport", html)

        # NASA Open MCT telemetry upgrade on 4D Pulse (keeps exact height:44px)
        pulse = _extract_element(html, "section", "uplot-telemetry-strip")
        self.assertIn('id="openmct-state-badge"', pulse)
        self.assertIn('id="openmct-channel-dots"', pulse)
        self.assertIn("height:44px;", html)

        # Zero innerHTML in V38 code
        v38_start = html.index("/* ===== V38 Operation Aerospace REANA:")
        v38_js = html[v38_start:]
        self.assertNotIn("innerHTML", v38_js)
        self.assertIn("/api/imperium/reana-telemetry", v38_js)

        # JS syntax check with node --check
        node = shutil.which("node")
        self.assertIsNotNone(node, "node required for JS syntax check")
        js = _extract_inline_script(html)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed:\n{chk.stderr}")
        finally:
            js_path.unlink(missing_ok=True)

    def test_06_hard_locks_manifest_and_allowlist(self) -> None:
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
