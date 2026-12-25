"""Operation Imperium: Visual Apex regression & qualification tests (stdlib + pytest compatible).

Verifies:
1. /api/imperium/graph-projection succeeds (200) in stdlib-only mode with explicit
   UNAVAILABLE_DEPENDENCY_HOLD on SARIF schema validation when jsonschema is absent.
2. /api/health and /api/imperium/visual-scales accurately report threejs_webgl_implemented
   (False with --no-vendor / vendor_dir=None, True when local vendor/three.module.min.js is mounted).
3. WebGL camera uses getCanvasViewportSize(), projected label & reticle overlay works in
   WebGL mode (#stage-webgl-overlay), mechanical sub-parts have pickable partName tags,
   and omnivision_elk / imperium_cytoscape views load local ELK/Cytoscape via imperium-graph-engine.mjs.
4. WCAG 2.2 AA / Anti-AI-Slop invariants in demo/dispater_surface_visual.html:
   - zero font-size < 10px
   - zero min-height < 24px
   - zero innerHTML / external URLs / visible EMET
   - node --check passes on all inline <script> blocks
5. Hard locks preserved: aurex/ strictly 172/172 matching manifest, _DISPATER_WEB_ALLOWLIST
   strictly 3 keys, PRODUCTION=HOLD, FINANCIAL_AUTHORITY=NONE.
"""

from __future__ import annotations

import http.client
import json
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import build_imperium_graph_projection, build_sarif_summary
from aurex.surface_visual_server import _DISPATER_WEB_ALLOWLIST, create_visual_server
VISUAL_HTML = ROOT / "demo" / "dispater_surface_visual.html"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
VENDOR_DIR = ROOT / "vendor"
VENDOR_MANIFEST = VENDOR_DIR / "VERIFIED_VENDOR_MANIFEST.json"
SVG_NS = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def _http_get(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request("GET", path, headers={"Origin": f"http://127.0.0.1:{port}"})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


class TestImperiumVisualApex(unittest.TestCase):
    def test_01_sarif_fail_closed_direct_and_graph_projection_fallback(self) -> None:
        proj = build_imperium_graph_projection(ROOT)
        self.assertEqual(proj["schema"], "valexii.imperium.graph_projection.v1")
        self.assertEqual(proj["governance_locks"]["FINANCIAL_AUTHORITY"], "NONE")
        self.assertEqual(proj["governance_locks"]["PRODUCTION"], "HOLD")
        self.assertIn("sarif_summary", proj)
        self.assertIn("schema_validation_status", proj["sarif_summary"])
        try:
            import jsonschema  # type: ignore  # noqa: F401
            self.assertTrue(proj["sarif_summary"]["schema_validated"])
            self.assertEqual(proj["sarif_summary"]["schema_validation_status"], "VALIDATED")
        except ModuleNotFoundError:
            self.assertFalse(proj["sarif_summary"]["schema_validated"])
            self.assertEqual(
                proj["sarif_summary"]["schema_validation_status"],
                "UNAVAILABLE_DEPENDENCY_HOLD:jsonschema",
            )
            with self.assertRaises(ModuleNotFoundError):
                build_sarif_summary(ROOT, validate_schema=True)

    def test_02_live_http_health_and_graph_projection_vendor_vs_novendor(self) -> None:
        # 1. Default server (vendor_dir=None) retains threejs_webgl_implemented=False
        srv_novendor = create_visual_server(port=0)
        port_nv = srv_novendor.server_address[1]
        t_nv = threading.Thread(target=srv_novendor.serve_forever, daemon=True)
        t_nv.start()
        try:
            st, _, body = _http_get(port_nv, "/api/health")
            self.assertEqual(st, 200)
            h_nv = json.loads(body.decode("utf-8"))
            self.assertFalse(h_nv["threejs_webgl_implemented"])
            self.assertFalse(h_nv["optional_vendor_js_active"])
            self.assertEqual(h_nv["renderer"], "CANVAS2D_ORTHOGRAPHIC")
        finally:
            srv_novendor.shutdown()
            srv_novendor.server_close()
            t_nv.join(timeout=5)

        # 2. Vendor-mounted server reports threejs_webgl_implemented=True and serves graph-projection 200
        srv_v = create_visual_server(port=0, vendor_dir=VENDOR_DIR, vendor_manifest_path=VENDOR_MANIFEST)
        port_v = srv_v.server_address[1]
        t_v = threading.Thread(target=srv_v.serve_forever, daemon=True)
        t_v.start()
        try:
            st_h, _, body_h = _http_get(port_v, "/api/health")
            self.assertEqual(st_h, 200)
            h_v = json.loads(body_h.decode("utf-8"))
            self.assertTrue(h_v["threejs_webgl_implemented"])
            self.assertTrue(h_v["optional_vendor_js_active"])
            self.assertEqual(h_v["renderer"], "THREEJS_WEBGL")

            st_vs, _, body_vs = _http_get(port_v, "/api/imperium/visual-scales")
            self.assertEqual(st_vs, 200)
            self.assertTrue(json.loads(body_vs.decode("utf-8"))["threejs_webgl_implemented"])

            st_gp, hdrs_gp, body_gp = _http_get(port_v, "/api/imperium/graph-projection")
            self.assertEqual(st_gp, 200)
            self.assertIn("x-payload-sha256", hdrs_gp)
            gp = json.loads(body_gp.decode("utf-8"))
            self.assertGreater(len(gp["nodes"]), 0)
        finally:
            srv_v.shutdown()
            srv_v.server_close()
            t_v.join(timeout=5)

    def test_03_html_webgl_overlay_graph_engines_wcag_and_locks(self) -> None:
        html = VISUAL_HTML.read_text("utf-8")

        # WebGL viewport camera parity & projected label overlay
        self.assertIn('id="stage-webgl-overlay"', html)
        self.assertIn("function renderProjectedLabelsAndReticle(", html)
        self.assertIn("renderProjectedLabelsAndReticle(webglOverlayCtx", html)
        cam_m = re.search(r"function updateWebGLCamera\(\)\s*\{(.*?)\n\}", html, re.S)
        self.assertIsNotNone(cam_m)
        self.assertIn("getCanvasViewportSize()", cam_m.group(1))
        self.assertNotIn("window.innerWidth", cam_m.group(1))

        # Mechanical sub-part picking & frac-tree / tow-truck geometry
        self.assertIn("equipmentArchetype", html)
        self.assertIn("handwheel_valve", html)
        self.assertIn("recovery_boom", html)
        self.assertIn("intersectObjects(candidates, true)", html)

        # Real ELK + Cytoscape wiring in renderUnifiedView
        self.assertIn("function ensureImperiumGraphEngines(", html)
        self.assertIn("import('/dispater-web/imperium-graph-engine.mjs')", html)
        self.assertIn("loadVendorScriptOnce('/vendor/cytoscape.min.js'", html)
        self.assertIn("loadVendorScriptOnce('/vendor/elk.bundled.js'", html)
        self.assertIn("function renderImperiumGraphStage(", html)

        # WCAG 2.2 AA typography & target-size floors
        small_fonts = [
            float(m.group(1))
            for m in re.finditer(r"font-size\s*:\s*([0-9.]+)px", html)
            if float(m.group(1)) < 10.0
        ]
        self.assertEqual(small_fonts, [], f"Sub-10px fonts remain: {small_fonts[:10]}")
        small_targets = [
            float(m.group(1))
            for m in re.finditer(r"min-height\s*:\s*([0-9.]+)px", html)
            if float(m.group(1)) < 24.0
        ]
        self.assertEqual(small_targets, [], f"Sub-24px touch/click targets remain: {small_targets[:10]}")

        # Hard locks: zero innerHTML, zero external URLs, zero visible EMET, node --check clean
        self.assertNotIn("innerHTML", html)
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS, "")))
        visible_text = re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)
        visible_text = re.sub(r"<style\b.*?</style>", "", visible_text, flags=re.S | re.I)
        visible_text = re.sub(r"<!--.*?-->", "", visible_text, flags=re.S)
        visible_text = re.sub(r"<[^>]+>", " ", visible_text)
        self.assertNotIn("EMET", visible_text)

        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I)
        self.assertGreaterEqual(len(scripts), 1)
        for idx, sc in enumerate(scripts):
            proc = subprocess.run(["node", "--check"], input=sc.encode("utf-8"), capture_output=True, check=False)
            self.assertEqual(proc.returncode, 0, f"JS syntax error in script {idx}: {proc.stderr.decode('utf-8', 'replace')}")

    def test_04_manifest_and_allowlist_locks(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
        approved = sorted(manifest["approved_modules"])
        actual = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
        self.assertEqual(len(approved), 172)
        self.assertEqual(actual, approved)
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)
        self.assertEqual(
            set(_DISPATER_WEB_ALLOWLIST),
            {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"},
        )


if __name__ == "__main__":
    unittest.main()
