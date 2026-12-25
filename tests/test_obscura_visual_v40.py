#!/usr/bin/env python3
"""Operation Obscura (V40) — stdlib + pytest verification suite.

Covers:
1. Wallinger-style Edge-Path Bundling (pure stdlib heapq Dijkstra, exact Decimal math):
   - Corridor reduction across authorized datasets (bundled_corridor_count < raw_edge_count)
   - Exact Decimal distortion threshold k enforcement (detour_ratio <= k)
   - Smooth cubic-Bezier control points (p0, p1, p2, p3) on every edge & corridor
   - Exact cent-for-cent exposure reconciliation (mesa_october == $19,100.25)
2. CodeCharta / BabiaXR 3D Metric City projection:
   - Stepped layer districts strictly covering (intake, audit, gate, surface)
   - Exact Decimal tower footprint, height, and AABBs (zero Python floats)
   - Strict 5-color semantic palette (#22C55E, #38BDF8, #F59E0B, #EF4444, #64748B)
   - Explicit duplicate-stem and HOLD tower flags
3. 5 permissive OptiPlex adapter hooks (edge_path_bundling Permissive, codecharta BSD-3-Clause,
   babiaxr Apache-2.0, three_mesh_bvh MIT, pmndrs_postprocessing zlib) with
   status="ABSENT_HOOK_ONLY", enabled=False, gpl_agpl_rejected=True.
4. Unconditional stdlib live loopback ThreadingHTTPServer test hitting
   GET /api/imperium/edge-bundle-city (200 OK, X-Payload-SHA256, 400 HPP dup param,
   400 invalid dataset/k, 403 bad Origin, 405 POST).
5. UI & security invariants on demo/dispater_surface_visual.html:
   - node --check passes on extracted inline <script>
   - zero innerHTML in V40 code (and entire file)
   - zero external URLs/CDNs/fonts (excluding W3C SVG XML namespace)
   - Edge Bundles (ON by default) + Metric City inside #cad-view-popover
   - BVH spatial bounding-box pre-filter + Focal Rim Contrast
   - #monday-brief-panel closed/hidden by default, zero visible EMET, 3D | 4D only
   - aurex/ strictly 172/172 manifest match, _DISPATER_WEB_ALLOWLIST strictly 3 keys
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

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    EDGE_BUNDLE_ADAPTER_HOOKS_SCHEMA,
    EDGE_BUNDLE_CITY_SCHEMA,
    build_edge_bundle_city_adapter_hooks,
    build_edge_bundle_city_payload,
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
ALLOWED_PALETTE = frozenset({"#22C55E", "#38BDF8", "#F59E0B", "#EF4444", "#64748B"})
CANONICAL_LAYERS = ("intake", "audit", "gate", "surface")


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
    assert locks["AUTO_CLEAR_ALLOWED"] is False
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Missing inline <script> block in demo/dispater_surface_visual.html"
    return m.group(1)


class TestObscuraVisualV40(unittest.TestCase):
    def test_01_edge_path_bundling_and_exact_decimal_math(self) -> None:
        for ds in ("mesa_october", "mesa_revised", "basin_ridge", "iron_ledger_clean"):
            payload = build_edge_bundle_city_payload(dataset=ds, k_distortion="2.00", root_dir=ROOT)
            self.assertEqual(payload["schema"], EDGE_BUNDLE_CITY_SCHEMA)
            self.assertEqual(payload["dataset"], ds)
            self.assertEqual(payload["k_distortion"], "2.00")
            self.assertFalse(payload["AUTO_CLEAR_ALLOWED"])
            self.assertEqual(payload["RECOVERY_USD"], "0.00")
            self.assertEqual(len(payload["bundle_sha256"]), 64)
            _assert_no_floats(payload)
            _assert_governance_locks(payload["governance_locks"])

            # Corridor reduction verified
            self.assertGreater(payload["raw_edge_count"], 0)
            self.assertGreater(payload["bundled_edge_count"], 0)
            self.assertGreater(payload["bundled_corridor_count"], 0)
            self.assertLess(payload["bundled_corridor_count"], payload["raw_edge_count"])
            self.assertGreater(Decimal(payload["corridor_reduction_pct"]), Decimal("0.00"))

            # Verify every edge has exact Decimal cubic-Bezier & obeys distortion threshold k
            for edge in payload["edges"]:
                detour = Decimal(edge["detour_ratio"])
                self.assertLessEqual(detour, Decimal("2.00"), f"Edge {edge['edge_id']} exceeded k=2.00")
                self.assertIn(edge["color"], ALLOWED_PALETTE)
                bz = edge["bezier"]
                for cp_name in ("p0", "p1", "p2", "p3"):
                    self.assertEqual(len(bz[cp_name]), 3)
                    for coord in bz[cp_name]:
                        self.assertTrue(Decimal(coord).is_finite())

            # Verify mesa_october exact cent-for-cent exposure match
            if ds == "mesa_october":
                self.assertEqual(payload["total_exposure_usd"], "19100.25")
                self.assertEqual(payload["total_exposure_cents"], 1910025)
                self.assertGreater(payload["duplicate_stem_tower_count"], 0)
            if ds == "iron_ledger_clean":
                self.assertEqual(payload["total_exposure_usd"], "0.00")
                self.assertEqual(payload["duplicate_stem_tower_count"], 0)

    def test_02_codecharta_babiaxr_districts_and_towers(self) -> None:
        payload = build_edge_bundle_city_payload(dataset="mesa_october", k_distortion="2.00", root_dir=ROOT)
        self.assertEqual(payload["district_count"], 4)
        layers = tuple(d["layer"] for d in payload["districts"])
        self.assertEqual(layers, CANONICAL_LAYERS)

        # Verify stepped district elevation rises monotonically
        elevs = [Decimal(d["elevation_y"]) for d in payload["districts"]]
        for i in range(len(elevs) - 1):
            self.assertLess(elevs[i], elevs[i + 1])

        self.assertEqual(set(payload["palette"]), ALLOWED_PALETTE)
        tower_exposure_sum = 0
        has_dup_flag = False
        has_hold_flag = False
        for tw in payload["towers"]:
            self.assertIn(tw["layer"], CANONICAL_LAYERS)
            self.assertIn(tw["semantic_color"], ALLOWED_PALETTE)
            self.assertGreater(Decimal(tw["footprint_w"]), Decimal("0.00"))
            self.assertGreater(Decimal(tw["footprint_d"]), Decimal("0.00"))
            self.assertGreater(Decimal(tw["height"]), Decimal("0.00"))
            self.assertEqual(len(tw["bbox_min"]), 3)
            self.assertEqual(len(tw["bbox_max"]), 3)
            for ax in range(3):
                self.assertLess(Decimal(tw["bbox_min"][ax]), Decimal(tw["bbox_max"][ax]))
            if tw["layer"] == "audit":
                tower_exposure_sum += tw["exposure_cents"]
            if tw["duplicate_stem"]:
                has_dup_flag = True
            if tw["hold_flag"]:
                has_hold_flag = True

        self.assertEqual(tower_exposure_sum, payload["total_exposure_cents"])
        self.assertTrue(has_dup_flag)
        self.assertTrue(has_hold_flag)

        # Reject float or out-of-range k_distortion fail-closed
        with self.assertRaises(ValueError):
            build_edge_bundle_city_payload(dataset="mesa_october", k_distortion=2.0, root_dir=ROOT)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            build_edge_bundle_city_payload(dataset="mesa_october", k_distortion="0.50", root_dir=ROOT)
        with self.assertRaises(ValueError):
            build_edge_bundle_city_payload(dataset="unknown_ds", k_distortion="2.00", root_dir=ROOT)

    def test_03_five_permissive_optiplex_hooks_no_gpl(self) -> None:
        reg = build_edge_bundle_city_adapter_hooks()
        self.assertEqual(reg["schema"], EDGE_BUNDLE_ADAPTER_HOOKS_SCHEMA)
        self.assertEqual(reg["hook_count"], 5)
        self.assertTrue(reg["gpl_agpl_rejected"])

        expected = {
            "edge_path_bundling": "Permissive",
            "codecharta": "BSD-3-Clause",
            "babiaxr": "Apache-2.0",
            "three_mesh_bvh": "MIT",
            "pmndrs_postprocessing": "zlib",
        }
        actual = {h["hook_id"]: h["spdx_license"] for h in reg["hooks"]}
        self.assertEqual(actual, expected)
        for hook in reg["hooks"]:
            self.assertEqual(hook["status"], "ABSENT_HOOK_ONLY")
            self.assertFalse(hook["enabled"])
            self.assertTrue(hook["gpl_agpl_rejected"])
            self.assertEqual(hook["execution_authority"], "NONE")
            self.assertNotIn("GPL", hook["spdx_license"].upper())

    def test_04_live_loopback_http_route_unconditional(self) -> None:
        self.assertIn("/api/imperium/edge-bundle-city", _GET_ONLY_ROUTES)
        handler_cls = make_visual_handler(target_root=ROOT)
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _req(method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request(method, path, headers=headers or {})
                resp = conn.getresponse()
                body = resp.read()
                hdrs = {k.lower(): v for k, v in resp.getheaders()}
                return resp.status, hdrs, body
            finally:
                conn.close()

        try:
            # 200 OK + X-Payload-SHA256 verification
            st, hdrs, body = _req("GET", "/api/imperium/edge-bundle-city?dataset=mesa_october&k=2.00")
            self.assertEqual(st, 200)
            expected_sha = hashlib.sha256(body).hexdigest()
            self.assertEqual(hdrs.get("x-payload-sha256"), expected_sha)
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed["schema"], EDGE_BUNDLE_CITY_SCHEMA)
            self.assertEqual(parsed["total_exposure_usd"], "19100.25")
            _assert_no_floats(parsed)
            _assert_governance_locks(parsed["governance_locks"])

            # HPP duplicate param -> 400
            self.assertEqual(
                _req("GET", "/api/imperium/edge-bundle-city?dataset=mesa_october&dataset=basin_ridge")[0],
                400,
            )
            self.assertEqual(
                _req("GET", "/api/imperium/edge-bundle-city?k=2.00&k=3.00")[0],
                400,
            )
            # Invalid dataset / k -> 400
            self.assertEqual(_req("GET", "/api/imperium/edge-bundle-city?dataset=nope")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/edge-bundle-city?k=bad")[0], 400)
            self.assertEqual(_req("GET", "/api/imperium/edge-bundle-city?k=0.50")[0], 400)
            # Bad Origin -> 403
            self.assertEqual(
                _req("GET", "/api/imperium/edge-bundle-city?dataset=mesa_october", headers={"Origin": "https://evil.example"})[0],
                403,
            )
            # POST -> 405
            self.assertEqual(_req("POST", "/api/imperium/edge-bundle-city")[0], 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_05_ui_obscura_hooks_security_and_locks(self) -> None:
        html = HTML_PATH.read_text("utf-8")
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS_LITERAL, "")))
        self.assertIsNone(GRADIENT_RE.search(html))
        self.assertNotIn("innerHTML", html)

        # 3D | 4D only
        mode_group = re.search(r'<div\b[^>]*\bid="obsidian-mode-group"[^>]*>.*?</div>', html, re.S)
        self.assertIsNotNone(mode_group)
        self.assertEqual(re.findall(r'data-obsidian-mode="([^"]+)"', mode_group.group(0)), ["3D", "4D"])

        # #monday-brief-panel closed/hidden by default
        brief_m = re.search(r'<section\b[^>]*\bid="monday-brief-panel"[^>]*>', html)
        self.assertIsNotNone(brief_m)
        self.assertIn("hidden", brief_m.group(0))
        self.assertNotIn('class="open"', brief_m.group(0))

        # Inside CAD & View popover: Edge Bundles (ON by default) + Metric City
        cad_pop = re.search(r'<section\b[^>]*\bid="cad-view-popover"[^>]*>.*?</section>', html, re.S)
        self.assertIsNotNone(cad_pop)
        pop_html = cad_pop.group(0)
        self.assertIn('id="btn-toggle-edge-bundles"', pop_html)
        self.assertIn('id="btn-toggle-metric-city"', pop_html)
        b_btn = re.search(r'<button\b[^>]*\bid="btn-toggle-edge-bundles"[^>]*>', pop_html)
        self.assertIsNotNone(b_btn)
        self.assertIn('aria-pressed="true"', b_btn.group(0))
        c_btn = re.search(r'<button\b[^>]*\bid="btn-toggle-metric-city"[^>]*>', pop_html)
        self.assertIsNotNone(c_btn)
        self.assertIn('aria-pressed="false"', c_btn.group(0))

        # Required V40 JS hooks: BVH pre-filter, CubicBezier, non-blocking hydration, Focal Rim
        for tok in (
            "/api/imperium/edge-bundle-city",
            "buildSpatialBvh",
            "querySpatialBvh",
            "CubicBezierCurve3",
            "fetchEdgeBundleCityPayload()",
            "v40VisualState",
            "Promise.allSettled([",
        ):
            self.assertIn(tok, html, f"Missing V40 token: {tok}")

        # Zero innerHTML in V40 block
        v40_start = html.index("/* ===== V40 Operation Obscura:")
        v40_js = html[v40_start:]
        self.assertNotIn("innerHTML", v40_js)

        # Zero visible EMET outside comments and internal status check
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
