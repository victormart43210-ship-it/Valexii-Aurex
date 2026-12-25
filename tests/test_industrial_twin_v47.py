"""V47 Industrial Digital Twin regression & qualification suite (stdlib + pytest compatible).

Covers:
1. Workbook-backed financial hydration in stdlib-only mode (mesa_october, mesa_revised,
   leakage-discovery, explain-workbench, sarif-summary, scene-contract) with exact
   Decimal totals, zero floats, and zero silent generic-REA substitution.
2. Industrial twin contract & ontology distinction (PHYSICAL_ASSET vs
   CONCEPTUAL_BUSINESS_ASSEMBLY, financial availability states ZERO_CONFIRMED /
   NOT_AVAILABLE / NOT_CALCULATED / NOT_AUTHORIZED, 9 assembly families).
3. Behavioral Node verification of 3-level visual disclosure (Level 1 Overview,
   Level 2 Operational, Level 3 Engineering), zero Python filenames in Level 1/2
   labels, aggregated Level 1 corridors, and orthogonal Manhattan corridor points.
4. CLARITAS V20 primary navigation, WCAG 2.2 AA typography & 44px touch breakpoints,
   ISA-101 muted palette, and preserved governance/manifest/allowlist locks.
"""

from __future__ import annotations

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

from aurex.surface_visual_projection import build_industrial_scene_contract
from aurex.surface_visual_server import _DISPATER_WEB_ALLOWLIST, create_visual_server

VISUAL_HTML = ROOT / "demo" / "dispater_surface_visual.html"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
VENDOR_DIR = ROOT / "vendor"
VENDOR_MANIFEST = VENDOR_DIR / "VERIFIED_VENDOR_MANIFEST.json"
SVG_NS = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"https?://[^\s\"'<>]+")


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        raise AssertionError(f"Float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, v in enumerate(obj):
            _assert_no_floats(v, f"{path}[{idx}]")


def _http_get(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.request("GET", path, headers={"Origin": f"http://127.0.0.1:{port}"})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


class TestIndustrialTwinV47(unittest.TestCase):
    def test_01_industrial_contract_zero_float_and_ontology(self) -> None:
        contract = build_industrial_scene_contract()
        _assert_no_floats(contract)
        self.assertEqual(contract["schema"], "valexii.surface.industrial_twin_contract.v1")
        self.assertEqual(len(contract["assembly_families"]), 9)
        self.assertEqual(len(contract["disclosure_levels"]), 3)
        self.assertEqual(
            set(contract["ontology_classes"]),
            {
                "PHYSICAL_ASSET",
                "CONCEPTUAL_BUSINESS_ASSEMBLY",
                "OBSERVED_RELATIONSHIP",
                "DERIVED_RELATIONSHIP",
                "HYPOTHESIS",
                "UNKNOWN",
            },
        )
        self.assertEqual(
            set(contract["financial_availability_states"]),
            {"ZERO_CONFIRMED", "NOT_AVAILABLE", "NOT_CALCULATED", "NOT_AUTHORIZED"},
        )
        self.assertEqual(contract["governance_locks"]["PRODUCTION"], "HOLD")
        self.assertEqual(contract["governance_locks"]["FINANCIAL_AUTHORITY"], "NONE")
        self.assertEqual(contract["governance_locks"]["CONFIRMED_RECOVERY_USD"], "0.00")

    def test_02_workbook_routes_restored_and_no_crash_on_sarif(self) -> None:
        srv = create_visual_server(port=0, vendor_dir=VENDOR_DIR, vendor_manifest_path=VENDOR_MANIFEST)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            st_oct, _, b_oct = _http_get(port, "/api/scene?dataset=mesa_october")
            self.assertEqual(st_oct, 200)
            oct_scene = json.loads(b_oct.decode("utf-8"))
            self.assertEqual(oct_scene["financial_summary"]["identified_exposure_usd"], "18375.25")
            self.assertEqual(oct_scene["financial_summary"]["confirmed_recovery_usd"], "0.00")
            self.assertIn("industrial_twin", oct_scene)
            self.assertEqual(
                oct_scene["industrial_twin"]["financial_availability"]["confirmed_recovery_usd"],
                "ZERO_CONFIRMED",
            )
            self.assertGreater(len(oct_scene["industrial_twin"]["aggregated_corridors"]), 0)

            st_rev, _, b_rev = _http_get(port, "/api/scene?dataset=mesa_revised")
            self.assertEqual(st_rev, 200)
            rev_scene = json.loads(b_rev.decode("utf-8"))
            self.assertEqual(rev_scene["financial_summary"]["identified_exposure_usd"], "18361.40")
            self.assertEqual(rev_scene["financial_summary"]["confirmed_recovery_usd"], "0.00")

            st_ld, _, _ = _http_get(port, "/api/imperium/leakage-discovery?dataset=mesa_october")
            self.assertEqual(st_ld, 200)

            st_ew, _, _ = _http_get(port, "/api/imperium/explain-workbench?dataset=mesa_october")
            self.assertEqual(st_ew, 200)

            st_sf, _, b_sf = _http_get(port, "/api/imperium/sarif-summary")
            self.assertEqual(st_sf, 200)
            sf = json.loads(b_sf.decode("utf-8"))
            self.assertIn("schema_validation_status", sf)

            st_sc, _, b_sc = _http_get(port, "/api/imperium/scene-contract")
            self.assertEqual(st_sc, 200)
            sc = json.loads(b_sc.decode("utf-8"))
            self.assertIn("industrial_scene_contract", sc)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=5)

    def test_03_behavioral_disclosure_labels_and_orthogonal_routing(self) -> None:
        srv = create_visual_server(port=0, vendor_dir=VENDOR_DIR, vendor_manifest_path=VENDOR_MANIFEST)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            st, _, raw_scene = _http_get(port, "/api/scene?dataset=mesa_october")
            self.assertEqual(st, 200)
            scene_json = raw_scene.decode("utf-8")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=5)

        html = VISUAL_HTML.read_text("utf-8")
        m_start = html.index("/* ===== V47 Industrial Digital Twin")
        m_end = html.index("function classifySemanticEntityModel")
        v47_helpers = html[m_start:m_end]

        node_script = f"""
const window = {{}};
const scene = {scene_json};
const state = {{
  scene,
  workspace: 'dispater',
  dataset: 'mesa_october',
  selectedId: null,
  hoverId: null,
  dirty: false
}};
const document = {{
  querySelectorAll: () => [],
  getElementById: () => null
}};
function scheduleRender() {{}}
function isCandidateHypothesis(o) {{
  return o && (o.telemetry_class === 'CANDIDATE_HYPOTHESIS' || String(o.id || '').includes('hypothesis'));
}}
function sanitizeVisibleGateText(s) {{
  return String(s || '').replace(/\\bEMET\\b/g, 'CONTROL GATE');
}}
{v47_helpers}
const ents = scene.entities;
const fils = scene.filaments;
setDisclosureLevel(1);
const l1Ents = ents.filter(isEntityVisibleInDisclosure);
const l1Fils = fils.filter(f => isFilamentVisibleInDisclosure(f, new Set()));
const l1Labels = l1Ents.map(e => ownerDisplayLabelFor(e, 1));
const hasPyInL1 = l1Labels.some(lbl => /\\.py\\b/i.test(lbl));
setDisclosureLevel(2);
const l2Ents = ents.filter(isEntityVisibleInDisclosure);
setDisclosureLevel(3);
const l3Ents = ents.filter(isEntityVisibleInDisclosure);
const ortho = computeOrthogonalCorridorPoints([-8, 0, -2], [2, 1, 4], fils[0] || {{ kind: 'PROVENANCE_FILAMENT' }});
const orthoSegmentsValid = ortho.slice(1).every((pt, idx) => {{
  const prev = ortho[idx];
  const changes = (pt[0] !== prev[0] ? 1 : 0) + (pt[1] !== prev[1] ? 1 : 0) + (pt[2] !== prev[2] ? 1 : 0);
  return changes <= 1;
}});
const chassisOnto = ownerOntologyTag(ents.find(e => e.id === 'intake:chassis'));
console.log(JSON.stringify({{
  totalEnts: ents.length,
  l1Count: l1Ents.length,
  l2Count: l2Ents.length,
  l3Count: l3Ents.length,
  totalFils: fils.length,
  l1FilsCount: l1Fils.length,
  hasPyInL1,
  orthoLen: ortho.length,
  orthoSegmentsValid,
  chassisOnto,
  l1Labels
}}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", encoding="utf-8", delete=False) as tf:
            tf.write(node_script)
            tmp_path = Path(tf.name)
        try:
            proc = subprocess.run(["node", str(tmp_path)], capture_output=True, text=True, check=True)
            res = json.loads(proc.stdout.strip())
        finally:
            tmp_path.unlink(missing_ok=True)

        self.assertLess(res["l1Count"], res["l2Count"])
        self.assertLessEqual(res["l2Count"], res["l3Count"])
        self.assertEqual(res["l3Count"], res["totalEnts"])
        self.assertLess(res["l1FilsCount"], res["totalFils"])
        self.assertFalse(res["hasPyInL1"], f"Python filename leaked into Level 1 labels: {res['l1Labels']}")
        self.assertTrue(res["orthoSegmentsValid"], "Corridor segments must be strictly axis-aligned orthogonal")
        self.assertEqual(res["chassisOnto"], "CONCEPTUAL_BUSINESS_ASSEMBLY")

    def test_04_claritas_nav_no_silent_rea_fallback_wcag_and_locks(self) -> None:
        html = VISUAL_HTML.read_text("utf-8")

        # CLARITAS V20 primary owner navigation
        for nav_label in (
            "Overview",
            "Finances",
            "Operations",
            "Business History",
            "Evidence",
            "Improvements",
            "Intelligence",
            "Ask XAELI",
        ):
            self.assertIn(nav_label, html)
        self.assertIn('id="claritas-owner-nav"', html)
        self.assertIn('id="disclosure-level-group"', html)
        self.assertIn('id="dataset-recovery-banner"', html)
        self.assertIn('id="btn-return-overview"', html)
        self.assertIn("function buildIndustrialFacilityModel(", html)
        self.assertIn("function showDatasetHydrationFailure(", html)

        # Ensure loadDataset & loadScenario never silently fetch rea-scene?lens=generic on 422
        ld_m = re.search(r"async function loadDataset\([\s\S]*?\n\}\n", html)
        self.assertIsNotNone(ld_m)
        self.assertNotIn("rea-scene?lens=generic", ld_m.group(0))
        ls_m = re.search(r"async function loadScenario\([\s\S]*?\n\}\n", html)
        self.assertIsNotNone(ls_m)
        self.assertNotIn("rea-scene?lens=generic", ls_m.group(0))

        # Typography & touch targets
        self.assertIn("font:14px/1.45 var(--font)", html)
        self.assertIn("min-height:44px", html)

        # Hard locks: zero innerHTML, zero external URLs, zero visible EMET, node --check, 172/172, 3 allowlist
        self.assertNotIn("innerHTML", html)
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS, "")))
        visible_text = re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)
        visible_text = re.sub(r"<style\b.*?</style>", "", visible_text, flags=re.S | re.I)
        visible_text = re.sub(r"<!--.*?-->", "", visible_text, flags=re.S)
        visible_text = re.sub(r"<[^>]+>", " ", visible_text)
        self.assertNotIn("EMET", visible_text)

        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I)
        for idx, sc in enumerate(scripts):
            chk = subprocess.run(["node", "--check"], input=sc.encode("utf-8"), capture_output=True, check=False)
            self.assertEqual(chk.returncode, 0, f"JS syntax error in script {idx}: {chk.stderr.decode('utf-8', 'replace')}")

        manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
        approved = sorted(manifest["approved_modules"])
        actual = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
        self.assertEqual(len(approved), 172)
        self.assertEqual(actual, approved)
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)


if __name__ == "__main__":
    unittest.main()
