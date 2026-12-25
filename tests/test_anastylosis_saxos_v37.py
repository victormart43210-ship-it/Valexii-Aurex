#!/usr/bin/env python3
"""Operation Anastylosis (V37) — comprehensive stdlib + pytest verification suite.

Covers:
1. Pure 3D | 4D visible toggle inside #obsidian-mode-group (zero 3.75D / 2.75D buttons),
   while JS setObsidianViewMode('3.75D') safely aliases to '4D' and backend API keeps
   accepting '3.75D'.
2. Decluttered max-2-row #top-bar with CAD & View / Ops popovers preserving required
   V26-V36 DOM IDs, zero innerHTML in V37 JS, zero external URLs/CDNs/fonts, zero
   CSS gradients, matte obsidian tokens, tabular-nums, and node --check syntax validation.
3. Deterministic SAX.OS Adaptive Morphology across all 4 topologies (exact Decimal
   weights summing to 1.0000, zero floats, AUTO_CLEAR_ALLOWED=False, distinct dataset
   signatures for basin_ridge vs mesa_october vs mesa_revised vs iron_ledger_clean).
4. Pure-stdlib ASCII DXF blueprint round-trip (export -> parse back layers/entities)
   plus adversarial fail-closed rejection (oversized, non-ASCII, null byte, missing EOF,
   missing required section, malformed line pairing, unsupported entity).
5. Unconditional stdlib live loopback ThreadingHTTPServer tests for
   GET /api/imperium/adaptive-morphology (format=json & format=dxf, 200 OK,
   X-Payload-SHA256, 400 HPP dup param, 400 bad dataset/format, 403 bad Origin, 405 POST).
6. Hard locks: aurex/ 172/172 manifest match, _DISPATER_WEB_ALLOWLIST 3 keys,
   5 permissive GPL/AGPL-free OptiPlex hooks (gpl_agpl_rejected=True).
"""

from __future__ import annotations

import ast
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
    ADAPTIVE_MORPHOLOGY_SCHEMA,
    ANASTYLOSIS_ADAPTER_HOOKS_SCHEMA,
    DXF_BLUEPRINT_SUMMARY_SCHEMA,
    build_adaptive_morphology_profile,
    build_anastylosis_adapter_hooks,
    export_morphology_dxf_blueprint,
    parse_dxf_blueprint_summary,
)
from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    _GET_ONLY_ROUTES,
    make_visual_handler,
)

HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
SERVER_PATH = ROOT / "aurex" / "surface_visual_server.py"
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


class TestAnastylosisSaxosV37(unittest.TestCase):
    def test_01_visible_mode_toggle_is_3d_4d_only_and_legacy_alias_safe(self) -> None:
        html = HTML_PATH.read_text("utf-8")
        mode_group = _extract_element(html, "div", "obsidian-mode-group")
        modes = re.findall(r'data-obsidian-mode="([^"]+)"', mode_group)
        self.assertEqual(modes, ["3D", "4D"], f"Expected strictly 3D|4D buttons, got {modes}")
        self.assertNotIn("3.75D", mode_group)
        self.assertNotIn("2.75D", mode_group)

        # Backend legacy alias remains intact on /api/imperium/obsidian-mirror-export
        server_src = SERVER_PATH.read_text("utf-8")
        self.assertIn('if view_mode not in ("3D", "3.75D", "4D"):', server_src)

        # Node behavioral check: setObsidianViewMode('3.75D') & '2.75D' alias safely to '4D'
        node = shutil.which("node")
        self.assertIsNotNone(node, "node required for JS syntax and alias verification")
        js = _extract_inline_script(html)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed:\n{chk.stderr}")
        finally:
            js_path.unlink(missing_ok=True)

        s_idx = js.index("const OBSIDIAN_LAYER_SEQUENCE = Object.freeze(")
        e_idx = js.index("function getReplaySteps(scene)")
        snippet = js[s_idx:e_idx]
        harness = f"""
global.document = {{
  getElementById: () => ({{ disabled: false, textContent: '', classList: {{ toggle() {{}} }}, setAttribute() {{}} }}),
  querySelectorAll: () => []
}};
global.getReplaySteps = () => [];
global.scheduleRender = () => {{}};
global.state = {{ scene: {{}}, obsidianMode: '3D', obsidianPlaying: false, obsidianTimer: null, obsidianStepIdx: 3, dirty: false }};
{snippet}
setObsidianViewMode('3.75D');
if (state.obsidianMode !== '4D') throw new Error('3.75D did not alias to 4D: ' + state.obsidianMode);
setObsidianViewMode('2.75D');
if (state.obsidianMode !== '4D') throw new Error('2.75D did not alias to 4D: ' + state.obsidianMode);
setObsidianViewMode('3D');
if (state.obsidianMode !== '3D') throw new Error('3D failed');
console.log('ALIAS_OK');
"""
        res = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, f"Alias harness failed:\n{res.stderr}\n{res.stdout}")
        self.assertIn("ALIAS_OK", res.stdout)

    def test_02_decluttered_header_popovers_preserved_ids_and_zero_innerhtml(self) -> None:
        html = HTML_PATH.read_text("utf-8")

        # Zero external URLs (only W3C SVG XML namespace literal permitted), zero gradients, zero floating pills
        scrubbed = html.replace(SVG_NS_LITERAL, "")
        self.assertIsNone(EXTERNAL_URL_RE.search(scrubbed))
        self.assertIsNone(GRADIENT_RE.search(html))
        self.assertNotIn("border-radius:999px", html)

        # Matte obsidian design tokens & tabular-nums
        for tok in ("#070B12", "#0D131F", "#162032", "#1F2D45", "tabular-nums"):
            self.assertIn(tok, html)

        # Header preserves docked XAELI, morphology badge, search, primary triggers, popovers & gov badge
        header = _extract_element(html, "header", "top-bar")
        for tok in (
            'id="ws-btn-dispater"',
            'id="ws-btn-rea"',
            "DISPATER | SAX.OS",
            'id="saxos-morphology-badge"',
            'id="dataset-sel"',
            'id="search-input"',
            'id="btn-ctx-nav"',
            'id="btn-flow"',
            'id="link-sax-teardown"',
            'id="btn-cad-view-popover"',
            'id="btn-ops-popover"',
            'id="xaeli-orb-btn"',
            'id="xaeli-orb-label"',
            'id="xaeli-orb-dot"',
            'id="gov-badge"',
        ):
            self.assertIn(tok, header, f"Missing header token: {tok}")
        self.assertEqual(html.count('id="xaeli-orb-btn"'), 1)

        # CAD & View popover houses Voyager / Potree / OpenSeadragon / DXF / Viewport controls
        cad_pop = _extract_element(html, "section", "cad-view-popover")
        for tok in (
            'id="anastylosis-render-group"',
            'data-anastylosis-mode="solid"',
            'data-anastylosis-mode="xray"',
            'data-anastylosis-mode="blueprint"',
            'data-cad-layer="EXTANT_VERIFIED"',
            'data-cad-layer="HOLD_DEFECT"',
            'data-cad-layer="AMELIORATION_SHELL"',
            'data-cad-layer="GRID_AXES"',
            'id="anastylosis-clip-range"',
            'id="anastylosis-curtain-range"',
            'id="btn-export-dxf"',
            'id="btn-clarity-4k"',
            'id="btn-slice"',
            'id="btn-explode"',
            'id="teardown-stage"',
            'id="teardown-range"',
            'id="btn-zoom-in"',
            'id="btn-zoom-out"',
            'id="btn-reset"',
        ):
            self.assertIn(tok, cad_pop, f"Missing CAD & View popover token: {tok}")

        # Ops popover preserves secondary controls & original IDs
        ops_pop = _extract_element(html, "section", "ops-popover")
        for tok in (
            'id="lens-sel"',
            'id="preset-bar"',
            'id="btn-intake"',
            'id="btn-caplab"',
            'id="ops-btn-adapters"',
            'id="ops-btn-audit-core"',
            'id="ops-btn-gate-interlock"',
            'id="ops-btn-intake-lock"',
            'id="btn-render-webgl"',
            'id="btn-render-canvas2d"',
            'id="live-metrics"',
            'id="lens-sig-row"',
        ):
            self.assertIn(tok, ops_pop, f"Missing Ops popover token: {tok}")

        # V37 JS uses zero innerHTML and enables Three.js localClippingEnabled
        v37_start = html.index("/* ===== V37 Operation Anastylosis:")
        v37_js = html[v37_start:]
        self.assertNotIn("innerHTML", v37_js)
        self.assertIn("renderer.localClippingEnabled = true", html)
        self.assertIn("/api/imperium/adaptive-morphology", v37_js)

        # Bottom bar preserves V28 2-row dock + EMET strip
        footer = _extract_element(html, "footer", "bottom-bar")
        for tok in (
            'id="obsidian-mode-group"',
            'id="btn-obsidian-play"',
            'id="stage-btns"',
            'id="replay-range"',
            'id="obsidian-time-readout"',
            'id="stage-legend"',
            'id="emet-gov-bar"',
        ):
            self.assertIn(tok, footer)

    def test_03_adaptive_morphology_all_four_topologies_and_exact_decimal(self) -> None:
        # Real dataset signatures
        basin = build_adaptive_morphology_profile(dataset="basin_ridge", root_dir=ROOT)
        mesa_oct = build_adaptive_morphology_profile(dataset="mesa_october", root_dir=ROOT)
        mesa_rev = build_adaptive_morphology_profile(dataset="mesa_revised", root_dir=ROOT)
        clean = build_adaptive_morphology_profile(dataset="iron_ledger_clean", root_dir=ROOT)

        for prof in (basin, mesa_oct, mesa_rev, clean):
            self.assertEqual(prof["schema"], ADAPTIVE_MORPHOLOGY_SCHEMA)
            _assert_no_floats(prof)
            _assert_governance_locks(prof["governance_locks"])
            w = prof["domain_weights"]
            w_sum = sum(Decimal(v) for v in w.values())
            self.assertEqual(w_sum, Decimal("1.0000"), f"Weights must sum to 1.0000, got {w_sum}")
            seq = prof["temporal_reconstruction_sequence"]
            self.assertEqual(seq["direction"], "BIDIRECTIONAL")
            self.assertEqual(seq["forward_path"], ["PAST_RUIN", "PRESENT_AUDIT", "AMELIORATED_BLUEPRINT"])
            self.assertEqual(seq["reverse_path"], ["AMELIORATED_BLUEPRINT", "PRESENT_AUDIT", "PAST_RUIN"])
            for sh in seq["reconstruction_shells"]:
                self.assertFalse(sh["auto_clear_allowed"])
                self.assertTrue(sh["action_id"].startswith("AML-PLAY-"))

        self.assertEqual(basin["morphology_class"], "FLEET_DOT_DOMINANT")
        self.assertEqual(basin["architectural_topology"], "LINEAR_CORRIDOR_SPINE")
        self.assertEqual(mesa_oct["morphology_class"], "LEAKAGE_DISPUTE_DOMINANT")
        self.assertEqual(mesa_oct["architectural_topology"], "TERRACED_STRATIGRAPHY")
        self.assertNotEqual(mesa_oct["domain_weights"], mesa_rev["domain_weights"])
        self.assertNotEqual(mesa_oct["morphology_sha256"], mesa_rev["morphology_sha256"])

        # Deterministic coverage of remaining topologies via explicit domain signal override
        labor_prof = build_adaptive_morphology_profile(
            dataset="basin_ridge",
            root_dir=ROOT,
            domain_signal_override={"financial_leakage": "1", "dot_safety_holds": "1", "equipment_docs": "1", "labor_overtime": "7"},
        )
        self.assertEqual(labor_prof["morphology_class"], "LABOR_OVERTIME_DOMINANT")
        self.assertEqual(labor_prof["architectural_topology"], "RADIAL_COURTYARD")
        _assert_no_floats(labor_prof)

        bal_prof = build_adaptive_morphology_profile(
            dataset="basin_ridge",
            root_dir=ROOT,
            domain_signal_override={"financial_leakage": "5", "dot_safety_holds": "5", "equipment_docs": "5", "labor_overtime": "5"},
        )
        self.assertEqual(bal_prof["morphology_class"], "BALANCED_INDUSTRIAL")
        self.assertEqual(bal_prof["architectural_topology"], "TWIN_WING_COMPOUND")
        _assert_no_floats(bal_prof)

    def test_04_pure_stdlib_dxf_blueprint_roundtrip_and_adversarial_rejects(self) -> None:
        prof = build_adaptive_morphology_profile(dataset="mesa_october", root_dir=ROOT)
        dxf_text = export_morphology_dxf_blueprint(prof)
        self.assertTrue(dxf_text.startswith("0\nSECTION\n2\nHEADER\n"))
        self.assertTrue(dxf_text.rstrip().endswith("0\nEOF"))

        summary = parse_dxf_blueprint_summary(dxf_text)
        self.assertEqual(summary["schema"], DXF_BLUEPRINT_SUMMARY_SCHEMA)
        self.assertEqual(summary["acad_version"], "AC1024")
        self.assertEqual(
            set(summary["defined_layers"]),
            {"EXTANT_VERIFIED", "HOLD_DEFECT", "AMELIORATION_SHELL", "GRID_AXES"},
        )
        self.assertGreaterEqual(summary["entity_count"], 7)
        self.assertIn("LWPOLYLINE", summary["entity_counts_by_type"])
        self.assertIn("LINE", summary["entity_counts_by_type"])
        self.assertIn("TEXT", summary["entity_counts_by_type"])
        _assert_no_floats(summary)
        _assert_governance_locks(summary["governance_locks"])

        # Adversarial fail-closed rejections
        bad_cases = [
            ("", "empty"),
            ("0\nSECTION\n2\nHEADER\n0\nENDSEC\n", "missing EOF"),
            ("0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nEOF\n", "missing required sections"),
            ("BAD\nSECTION\n0\nEOF\n", "invalid group code"),
            ("0\nSECTION\n2\nENTITIES\n0\nEOF\n", "missing HEADER/TABLES"),
            ("0\nSECTION\n2\nHEADER\n0\nENDSEC\n0\nSECTION\n2\nTABLES\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n0\nEVIL_ENTITY\n0\nENDSEC\n0\nEOF\n", "unsupported entity"),
            ("0\nSECTION\n2\nHEADER\n" + "\x00" + "0\nEOF\n", "null byte"),
            ("0\nSECTION\n2\nHEADER\n1\ncaf\u00e9\n0\nEOF\n", "non-ASCII"),
            ("0\nSECTION\n2\nHEADER\n", "odd/missing EOF"),
        ]
        for bad_dxf, label in bad_cases:
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {label}"):
                parse_dxf_blueprint_summary(bad_dxf)

        with self.assertRaises(ValueError):
            parse_dxf_blueprint_summary(dxf_text, max_bytes=32)

    def test_05_live_loopback_http_adaptive_morphology_unconditional(self) -> None:
        self.assertIn("/api/imperium/adaptive-morphology", _GET_ONLY_ROUTES)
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

            # 1. JSON 200 OK + SHA-256 + zero floats + locks
            code, hdrs, body = _req("GET", "/api/imperium/adaptive-morphology?dataset=mesa_october&format=json")
            self.assertEqual(code, 200)
            self.assertIn("application/json", hdrs["content-type"])
            self.assertEqual(hdrs["x-payload-sha256"], hashlib.sha256(body).hexdigest())
            self.assertEqual(hdrs["x-content-type-options"], "nosniff")
            payload = json.loads(body.decode("utf-8"))
            self.assertEqual(payload["schema"], ADAPTIVE_MORPHOLOGY_SCHEMA)
            self.assertEqual(payload["morphology_class"], "LEAKAGE_DISPUTE_DOMINANT")
            _assert_no_floats(payload)
            _assert_governance_locks(payload["governance_locks"])

            # 2. DXF 200 OK + SHA-256 + round-trip parse
            code, hdrs, body = _req("GET", "/api/imperium/adaptive-morphology?dataset=basin_ridge&format=dxf")
            self.assertEqual(code, 200)
            self.assertIn("application/dxf", hdrs["content-type"])
            self.assertEqual(hdrs["x-payload-sha256"], hashlib.sha256(body).hexdigest())
            self.assertIn("anastylosis_basin_ridge.dxf", hdrs.get("content-disposition", ""))
            parsed_dxf = parse_dxf_blueprint_summary(body)
            self.assertEqual(parsed_dxf["acad_version"], "AC1024")

            # 3. Adversarial HTTP checks: 400 HPP duplicate param, 400 bad dataset, 400 bad format, 403 bad Origin, 405 POST
            self.assertEqual(_req("GET", "/api/imperium/adaptive-morphology?dataset=basin_ridge&dataset=mesa_october")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/adaptive-morphology?format=json&format=dxf")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/adaptive-morphology?dataset=nonexistent")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/adaptive-morphology?format=obj")[0], 400)
            self.assertEqual(
                _req("GET", "/api/imperium/adaptive-morphology?dataset=basin_ridge", headers={"Origin": "https://evil.example"})[0],
                403,
            )
            self.assertEqual(_req("POST", "/api/imperium/adaptive-morphology")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_06_hard_locks_manifest_allowlist_and_permissive_hooks(self) -> None:
        # aurex/ strictly 172/172 manifest match
        manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
        approved = set(manifest["approved_modules"])
        actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py")}
        self.assertEqual(len(approved), 172)
        self.assertEqual(len(actual), 172)
        self.assertEqual(actual, approved)

        # _DISPATER_WEB_ALLOWLIST strictly 3 keys
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertEqual(
            set(_DISPATER_WEB_ALLOWLIST),
            {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"},
        )

        # 5 permissive OptiPlex hooks, zero GPL/AGPL
        hooks = build_anastylosis_adapter_hooks()
        self.assertEqual(hooks["schema"], ANASTYLOSIS_ADAPTER_HOOKS_SCHEMA)
        self.assertFalse(hooks["upstream_integrated"])
        self.assertFalse(hooks["cdn_allowed"])
        self.assertTrue(hooks["gpl_agpl_rejected"])
        self.assertEqual(hooks["execution_authority"], "NONE")
        self.assertEqual(set(hooks["rejected_copyleft_packages"]), {"3dhop", "meshlab", "xeokit"})
        by_id = {a["id"]: a for a in hooks["adapters"]}
        expected_licenses = {
            "potree": "BSD-2-Clause",
            "smithsonian_voyager": "Apache-2.0",
            "openseadragon": "BSD-3-Clause",
            "ezdxf": "MIT",
            "dxf_parser": "MIT",
        }
        self.assertEqual(set(by_id.keys()), set(expected_licenses.keys()))
        for aid, lic in expected_licenses.items():
            item = by_id[aid]
            self.assertEqual(item["spdx_license"], lic)
            self.assertFalse(item["enabled"])
            self.assertEqual(item["status"], "ABSENT_HOOK_ONLY")
            self.assertFalse(item["install_on_chromebook"])
            self.assertTrue(item["gpl_agpl_rejected"])
            self.assertNotIn("GPL", item["spdx_license"].upper())


if __name__ == "__main__":
    unittest.main(verbosity=2)
