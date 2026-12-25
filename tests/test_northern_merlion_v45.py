"""Operation Northern Merlion (V45) verification suite.

Stdlib unittest + pytest compatible. Runs unconditional live loopback
ThreadingHTTPServer tests with zero openpyxl skips and verifies:
1. All 5 Canada & Singapore university engines (Cytoscape.js, Pyserini BM25,
   simdjson strict NDJSON, AnoGraph count-min sketch, Privacy Meter isolation).
2. Read-only GET /api/imperium/canada-singapore-bridge (200 OK, X-Payload-SHA256,
   400 HPP/unknown dataset, 403 bad Origin, 405 POST).
3. V45 adaptive responsive shell CSS/HTML/JS invariants (100dvh, minmax(0,1fr),
   touch-action:none, single-row top bar + dock HUD toggle, tablet/high-DPI media
   queries, node --check).
4. Hard locks: aurex/ 172/172 modules, 3-key _DISPATER_WEB_ALLOWLIST, 3D | 4D only,
   #monday-brief-panel closed by default, Brain Trust inside #xaeli-drawer,
   zero innerHTML, zero visible EMET, zero external URLs, zero floats.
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

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    anograph_stream_edge_score,
    build_canada_singapore_adapter_hooks,
    build_canada_singapore_bridge,
    cytoscape_touch_graph,
    privacy_meter_audit_isolation,
    pyserini_bm25_offline_search,
    simdjson_strict_ndjson_audit,
)
from aurex.surface_visual_server import _DISPATER_WEB_ALLOWLIST, _GET_ONLY_ROUTES, create_visual_server

VISUAL_HTML = ROOT / "demo" / "dispater_surface_visual.html"
REQ_OPTIPLEX = ROOT / "requirements-optiplex.txt"
APPROVED_MANIFEST = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
SVG_NS = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"https?://(?!127\.0\.0\.1|localhost)", re.IGNORECASE)


def _assert_no_floats(obj: Any, path: str = "root") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Float value forbidden at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, v in enumerate(obj):
            _assert_no_floats(v, f"{path}[{idx}]")


class TestNorthernMerlionV45Engines(unittest.TestCase):
    def test_cytoscape_touch_graph_profiles_and_determinism(self) -> None:
        nodes = [
            {"id": "n2", "label": "Invoice", "group": "invoice", "amount_usd": "1250.50"},
            {"id": "n1", "label": "Ticket", "group": "ticket", "amount_usd": "1250.50"},
        ]
        edges = [{"id": "e1", "source": "n1", "target": "n2", "relation": "bills", "weight_decimal": "1.0000"}]
        desktop = cytoscape_touch_graph(nodes, edges, viewport_profile="desktop")
        tablet = cytoscape_touch_graph(nodes, edges, viewport_profile="tablet")
        hidpi = cytoscape_touch_graph(nodes, edges, viewport_profile="compact_hidpi")
        _assert_no_floats(desktop)
        self.assertEqual(desktop["node_count"], 2)
        self.assertEqual(desktop["edge_count"], 1)
        self.assertEqual(desktop["elements"]["nodes"][0]["data"]["id"], "n1")
        self.assertEqual(desktop["touch_action"], "none")
        self.assertTrue(desktop["touch_ready"])
        self.assertGreater(tablet["layout_hints"]["node_tap_padding_px"], desktop["layout_hints"]["node_tap_padding_px"])
        self.assertEqual(hidpi["layout_hints"]["preferred_breakpoint"], "max-height:800px")
        self.assertEqual(desktop["graph_sha256"], cytoscape_touch_graph(list(reversed(nodes)), edges, viewport_profile="desktop")["graph_sha256"])
        with self.assertRaises(ValueError):
            cytoscape_touch_graph(nodes, edges, viewport_profile="vr_headset")
        with self.assertRaises(ValueError):
            cytoscape_touch_graph([{"id": "nf", "amount_usd": 12.34}], edges)

    def test_pyserini_bm25_offline_search_exact_decimal(self) -> None:
        docs = [
            {"doc_id": "D-001", "record_type": "ticket", "text": "standby hours standby crew overtime ticket"},
            {"doc_id": "D-002", "record_type": "invoice", "text": "routine fuel surcharge invoice"},
            {"doc_id": "D-003", "record_type": "ticket", "text": "standby pump mobilization ticket"},
        ]
        res = pyserini_bm25_offline_search(docs, "standby overtime", top_k=5)
        _assert_no_floats(res)
        self.assertEqual(res["network_calls"], 0)
        self.assertTrue(res["zero_float"])
        self.assertEqual(res["returned_count"], 2)
        self.assertEqual(res["results"][0]["doc_id"], "D-001")
        self.assertGreater(Decimal(res["results"][0]["score_decimal"]), Decimal(res["results"][1]["score_decimal"]))
        empty = pyserini_bm25_offline_search(docs, "", top_k=5)
        self.assertEqual(empty["hit_count"], 0)
        with self.assertRaises(ValueError):
            pyserini_bm25_offline_search(docs, "standby", k1=1.2)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            pyserini_bm25_offline_search(docs, "standby", b=True)  # type: ignore[arg-type]

    def test_simdjson_strict_ndjson_audit_rejects_bad_inputs(self) -> None:
        good = '\n'.join([
            '{"doc_id":"T1","amount_usd":"100.25","count":2}',
            '{"doc_id":"T2","amount_usd":"250.00","count":1}',
        ])
        res_ok = simdjson_strict_ndjson_audit(good)
        _assert_no_floats(res_ok)
        self.assertEqual(res_ok["status"], "STRICT_NDJSON_VALID_ADVISORY")
        self.assertTrue(res_ok["utf8_valid"])
        self.assertEqual(res_ok["valid_line_count"], 2)
        self.assertEqual(res_ok["rejected_line_count"], 0)
        self.assertGreaterEqual(res_ok["throughput_bytes_per_sec"], 0)

        for bad_line, expected_code in (
            ('{"doc_id":"T3","x":NaN}', "NON_FINITE_CONSTANT_REJECTED"),
            ('{"doc_id":"T4","x":Infinity}', "NON_FINITE_CONSTANT_REJECTED"),
            ('{"doc_id":"T5","amount_usd":12.34}', "RAW_FLOAT_REJECTED"),
            ('{"doc_id":"T6","amount_usd":"not_a_num"}', "EXACT_DECIMAL_STRING_REQUIRED"),
            ('{"doc_id":"T7","doc_id":"DUP"}', "DUPLICATE_KEY_REJECTED"),
        ):
            r = simdjson_strict_ndjson_audit(bad_line)
            self.assertEqual(r["status"], "STRICT_NDJSON_REJECTED_HOLD")
            self.assertEqual(r["errors"][0]["code"], expected_code)

        bad_utf8 = simdjson_strict_ndjson_audit(b"\xff\xfe\x00invalid")
        self.assertEqual(bad_utf8["status"], "INVALID_UTF8_HOLD")
        self.assertFalse(bad_utf8["utf8_valid"])

    def test_anograph_constant_memory_sketch_scoring(self) -> None:
        edges = [
            {"source": "vendor:normal", "target": "inv:1", "relation": "bills", "weight": 1},
            {"source": "vendor:b", "target": "inv:2", "relation": "bills", "weight": 1},
            {"source": "vendor:c", "target": "inv:3", "relation": "bills", "weight": 1},
            {"source": "vendor:burst", "target": "inv:9", "relation": "burst", "weight": 1},
            {"source": "vendor:burst", "target": "inv:9", "relation": "burst", "weight": 1},
            {"source": "vendor:burst", "target": "inv:9", "relation": "burst", "weight": 1},
            {"source": "vendor:burst", "target": "inv:9", "relation": "burst", "weight": 1},
            {"source": "vendor:burst", "target": "inv:9", "relation": "burst", "weight": 1},
            {"source": "vendor:burst", "target": "inv:9", "relation": "burst", "weight": 1},
        ]
        res = anograph_stream_edge_score(edges, rows=4, width=64, anomaly_threshold="2.0000")
        _assert_no_floats(res)
        self.assertFalse(res["AUTO_CLEAR_ALLOWED"])
        self.assertEqual(res["memory_model"], "CONSTANT_COUNT_MIN_SKETCH")
        self.assertEqual(res["constant_memory_cells"], 3 * 4 * 64)
        self.assertEqual(res["status"], "ANOMALY_REVIEW_HOLD")
        self.assertEqual(res["scored_edges"][0]["source"], "vendor:burst")
        self.assertTrue(res["scored_edges"][0]["flagged"])
        sparse = [e for e in res["scored_edges"] if e["source"] == "vendor:normal"][0]
        self.assertGreater(
            Decimal(res["scored_edges"][0]["density_anomaly_score_decimal"]),
            Decimal(sparse["density_anomaly_score_decimal"]),
        )
        # Constant memory cell count stays identical for larger streams
        big = anograph_stream_edge_score(edges * 10, rows=4, width=64)
        self.assertEqual(big["constant_memory_cells"], res["constant_memory_cells"])
        with self.assertRaises(ValueError):
            anograph_stream_edge_score([("a", "b", 1.5)])

    def test_privacy_meter_isolation_and_leakage_hold(self) -> None:
        clean = privacy_meter_audit_isolation(
            {
                "client_a": [{"ticket_id": "A-1", "tax_or_dot_id": "TX-A-01"}],
                "client_b": [{"ticket_id": "B-1", "tax_or_dot_id": "TX-B-01"}],
            },
            expected_tenant="client_a",
        )
        _assert_no_floats(clean)
        self.assertEqual(clean["status"], "ISOLATION_VERIFIED_ADVISORY")
        self.assertTrue(clean["isolation_verified"])
        self.assertFalse(clean["hold_required"])
        self.assertEqual(clean["overlap_ratio_decimal"], "0.0000")

        leaked = privacy_meter_audit_isolation(
            {
                "client_a": [{"ticket_id": "A-1", "tax_or_dot_id": "SECRET-DOT-99"}],
                "client_b": [{"ticket_id": "B-1", "tax_or_dot_id": "SECRET-DOT-99"}],
            }
        )
        self.assertEqual(leaked["status"], "CROSS_TENANT_LEAKAGE_HOLD")
        self.assertFalse(leaked["isolation_verified"])
        self.assertTrue(leaked["hold_required"])
        self.assertEqual(leaked["overlap_count"], 1)
        self.assertNotIn("SECRET-DOT-99", json.dumps(leaked))

        empty = privacy_meter_audit_isolation({})
        self.assertEqual(empty["status"], "INSUFFICIENT_TENANT_EVIDENCE_HOLD")
        self.assertTrue(empty["hold_required"])

        unassigned = privacy_meter_audit_isolation([{"ticket_id": "X-1"}])
        self.assertEqual(unassigned["status"], "TENANT_BOUNDARY_MISSING_HOLD")
        self.assertTrue(unassigned["hold_required"])

    def test_bridge_bundle_hooks_and_governance_locks(self) -> None:
        hooks = build_canada_singapore_adapter_hooks()
        self.assertEqual(hooks["hook_count"], 5)
        hook_ids = {h["hook_id"] for h in hooks["hooks"]}
        self.assertEqual(
            hook_ids,
            {
                "cytoscape_js_utoronto",
                "pyserini_uwaterloo",
                "fastsimdjson_uqam",
                "anograph_nus",
                "ml_privacy_meter_nus",
            },
        )
        self.assertTrue(hooks["all_absent_hook_only"])
        self.assertTrue(hooks["all_optiplex_only"])
        self.assertTrue(hooks["all_disabled"])
        self.assertTrue(hooks["gpl_agpl_rejected"])

        bundle = build_canada_singapore_bridge(dataset="mesa_october", query_text="unbilled standby")
        _assert_no_floats(bundle)
        self.assertEqual(bundle["schema"], "valexii.surface.canada_singapore_bridge.v1")
        self.assertEqual(bundle["dataset"], "mesa_october")
        self.assertEqual(bundle["RECOVERY_USD"], "0.00")
        self.assertTrue(bundle["ADVISORY_ONLY"])
        self.assertFalse(bundle["AUTO_APPLY_ALLOWED"])
        self.assertFalse(bundle["AUTO_CLEAR_ALLOWED"])
        self.assertTrue(bundle["gpl_agpl_rejected"])
        locks = bundle["governance_locks"]
        self.assertEqual(locks["PRODUCTION"], "HOLD")
        self.assertEqual(locks["FINANCIAL_AUTHORITY"], "NONE")
        self.assertEqual(locks["COMPLIANCE_AUTHORITY"], "NONE")
        self.assertEqual(locks["LIVE_INFERENCE"], "HOLD")
        self.assertEqual(locks["MNEMOSYNE_TIER2"], "LOCKED")
        self.assertEqual(locks["CONFIRMED_RECOVERY_USD"], "0.00")


class TestNorthernMerlionV45LiveServer(unittest.TestCase):
    def test_live_loopback_canada_singapore_bridge_unconditional(self) -> None:
        self.assertIn("/api/imperium/canada-singapore-bridge", _GET_ONLY_ROUTES)
        server = create_visual_server(port=0)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. 200 OK with X-Payload-SHA256 verification
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("GET", "/api/imperium/canada-singapore-bridge?dataset=mesa_october&q=standby")
            resp = conn.getresponse()
            raw = resp.read()
            hdr_sha = resp.getheader("X-Payload-SHA256")
            conn.close()
            self.assertEqual(resp.status, 200)
            self.assertEqual(hdr_sha, hashlib.sha256(raw).hexdigest())
            payload = json.loads(raw.decode("utf-8"))
            _assert_no_floats(payload)
            self.assertEqual(payload["dataset"], "mesa_october")
            self.assertEqual(payload["adapter_hooks"]["hook_count"], 5)
            self.assertEqual(payload["governance_locks"]["FINANCIAL_AUTHORITY"], "NONE")

            # 2. 400 HPP duplicate dataset & blank duplicate dataset & duplicate q
            for path in (
                "/api/imperium/canada-singapore-bridge?dataset=mesa_october&dataset=mesa_revised",
                "/api/imperium/canada-singapore-bridge?dataset=&dataset=mesa_october",
                "/api/imperium/canada-singapore-bridge?q=a&q=b",
                "/api/imperium/canada-singapore-bridge?dataset=unknown_ds",
            ):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("GET", path)
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 400, f"Expected 400 for {path}")

            # 3. 403 bad Origin
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request(
                "GET",
                "/api/imperium/canada-singapore-bridge?dataset=mesa_october",
                headers={"Origin": "https://evil.example"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 403)

            # 4. 405 POST
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request(
                "POST",
                "/api/imperium/canada-singapore-bridge",
                body=b"{}",
                headers={"Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            resp.read()
            conn.close()
            self.assertEqual(resp.status, 405)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class TestNorthernMerlionV45ResponsiveShellAndLocks(unittest.TestCase):
    def test_responsive_shell_css_html_and_node_check(self) -> None:
        html = VISUAL_HTML.read_text("utf-8")
        # 3-row root layout & guaranteed canvas viewport
        self.assertIn("height:100dvh", html)
        self.assertIn("grid-template-rows:auto minmax(0,1fr) auto", html)
        self.assertIn('id="canvas-viewport"', html)
        self.assertIn("touch-action:none", html)
        # Single-row adaptive top bar + collapsible breadcrumb + dock HUD toggle
        top_css_m = re.search(r"#top-bar\{([^}]*)\}", html)
        self.assertIsNotNone(top_css_m)
        self.assertIn("flex-wrap:nowrap", top_css_m.group(1))
        self.assertIn("position:static", top_css_m.group(1))
        self.assertIn("clamp(", html)
        self.assertIn('id="btn-topbar-more"', html)
        self.assertIn('id="btn-crumb-toggle"', html)
        self.assertIn('id="btn-hud-toggle"', html)
        self.assertIn('class="hud bar hud-collapsed"', html)
        self.assertIn("max-width:1280px", html)
        self.assertIn("max-height:800px", html)
        self.assertIn("max-height:780px", html)
        self.assertIn("max-width:900px", html)

        # Hard locks on HTML
        self.assertNotIn("innerHTML", html)
        self.assertNotIn('data-obsidian-mode="3.75D"', html)
        self.assertIn('data-obsidian-mode="3D"', html)
        self.assertIn('data-obsidian-mode="4D"', html)
        brief_m = re.search(r'<section\b[^>]*\bid="monday-brief-panel"[^>]*>', html)
        self.assertIsNotNone(brief_m)
        self.assertIn("hidden", brief_m.group(0))
        top_bar_m = re.search(r'<header\b[^>]*\bid="top-bar"[^>]*>.*?</header>', html, re.S)
        self.assertIsNotNone(top_bar_m)
        self.assertNotIn("Brain Trust", top_bar_m.group(0))
        xaeli_m = re.search(r'<aside\b[^>]*\bid="xaeli-drawer"[^>]*>.*?</aside>', html, re.S)
        self.assertIsNotNone(xaeli_m)
        self.assertIn("Brain Trust", xaeli_m.group(0))
        # Zero external URLs (ignoring SVG XML namespace)
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS, "")))
        # Zero visible EMET in rendered tags (excluding JS comments/internal equality checks)
        visible_text = re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)
        visible_text = re.sub(r"<style\b.*?</style>", "", visible_text, flags=re.S | re.I)
        visible_text = re.sub(r"<!--.*?-->", "", visible_text, flags=re.S)
        visible_text = re.sub(r"<[^>]+>", " ", visible_text)
        self.assertNotIn("EMET", visible_text)

        # Inline script syntax verification with node --check
        scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I)
        self.assertGreaterEqual(len(scripts), 1)
        for idx, script in enumerate(scripts):
            proc = subprocess.run(
                ["node", "--check"],
                input=script.encode("utf-8"),
                capture_output=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"node --check failed for inline script {idx}: {proc.stderr.decode('utf-8', 'replace')}")

    def test_module_count_allowlist_and_optiplex_requirements(self) -> None:
        # aurex/ strictly 172/172 modules matching approved manifest
        actual = sorted(str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "aurex").rglob("*.py"))
        self.assertEqual(len(actual), 172)
        if APPROVED_MANIFEST.is_file():
            manifest = json.loads(APPROVED_MANIFEST.read_text("utf-8"))
            approved_list = manifest.get("approved_modules") or manifest.get("modules") or []
            if approved_list:
                self.assertEqual(len(approved_list), 172)
                self.assertEqual(sorted(approved_list), actual)

        # _DISPATER_WEB_ALLOWLIST strictly 3 keys
        self.assertEqual(len(_DISPATER_WEB_ALLOWLIST), 3)

        # requirements-optiplex.txt entries clearly marked OptiPlex-only
        req_text = REQ_OPTIPLEX.read_text("utf-8")
        self.assertIn("Northern Merlion (V45)", req_text)
        for tok in ("pyserini==", "fastsimdjson==", "privacy-meter==", "cytoscape.js", "AnoGraph"):
            self.assertIn(tok, req_text)


if __name__ == "__main__":
    unittest.main()
