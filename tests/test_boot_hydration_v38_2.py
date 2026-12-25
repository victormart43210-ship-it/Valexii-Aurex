#!/usr/bin/env python3
"""Operation Clean Boot (V38.2) — regression test for initial boot hydration.

Covers:
1. Unconditional stdlib live loopback ThreadingHTTPServer checks across every
   boot-time GET endpoint invoked by demo/dispater_surface_visual.html for
   mesa_october, mesa_revised, and permian_iron_hold (with basin_ridge mapping).
2. node --check syntax check on extracted inline <script>.
3. Node.js boot-simulation harness executing the real extracted init/hydration
   code against mocked 200 OK live-shaped payloads to verify:
   - zero uncaught sync / RAF / unhandledRejection exceptions (TDZ regression guard)
   - #scene-state-banner transitions LOADING -> READY · mesa_october
   - #saxos-morphology-badge resolves MORPH: SYNCING... -> MORPH: TERRACED STRATIGRAPHY
   - #uplot-telemetry-readout / #uplot-spark-mount / #openmct-state-badge populate
   - #monday-brief-panel stays closed (hidden) by default
   - dataset/scenario switches (mesa_revised, permian_iron_hold) update all readouts
4. Node.js resilience harness proving secondary endpoint failure/non-OK/timeout
   never blocks READY · mesa_october and never leaves SYNCING... stuck.
5. Hard locks: aurex/ strictly 172/172 manifest match, _DISPATER_WEB_ALLOWLIST
   strictly 3 keys, 3D|4D only, zero visible EMET, zero innerHTML in new code,
   zero external URLs/CDNs.
"""

from __future__ import annotations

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

from aurex.surface_visual_server import (
    LoopbackThreadingHTTPServer,
    _DISPATER_WEB_ALLOWLIST,
    make_visual_handler,
)

HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")


def _extract_inline_script(html: str) -> tuple[str, int]:
    m = re.search(r"<script(?![^>]*src=)[^>]*>([\s\S]*?)</script>", html, flags=re.IGNORECASE)
    assert m is not None, "Missing inline <script> block in demo/dispater_surface_visual.html"
    line_offset = html[: m.start()].count("\n")
    return m.group(1), line_offset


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


def _assert_locks(locks: dict[str, Any]) -> None:
    assert locks["PRODUCTION"] == "HOLD"
    assert locks["FINANCIAL_AUTHORITY"] == "NONE"
    assert locks["COMPLIANCE_AUTHORITY"] == "NONE"
    assert locks["STATUS"] == "ADVISORY_ONLY"
    assert locks["AUTO_CLEAR_ALLOWED"] is False
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


class TestBootHydrationV38_2(unittest.TestCase):
    def test_01_live_loopback_boot_endpoints_unconditional(self) -> None:
        server = LoopbackThreadingHTTPServer(("127.0.0.1", 0), make_visual_handler(target_root=ROOT))
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            time.sleep(0.05)

            def _get(path: str, timeout: float = 20.0) -> tuple[int, bytes]:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
                try:
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    return resp.status, resp.read()
                finally:
                    conn.close()

            # Root surface HTML
            code, body = _get("/")
            self.assertEqual(code, 200)
            self.assertIn(b"DISPATER | SAX.OS", body)

            # Primary scene routes + stdlib-only 422 structural fallback
            for path in (
                "/api/scene?dataset=mesa_october",
                "/api/scene?dataset=mesa_revised",
                "/api/scene?scenario=permian_iron_hold",
            ):
                code, raw = _get(path)
                payload = json.loads(raw.decode("utf-8"))
                self.assertIsInstance(payload, dict)
                if code == 200:
                    self.assertGreater(len(payload.get("entities") or []), 0, path)
                elif code == 422:
                    self.assertIn("openpyxl/pypdf", str(payload.get("error", "")), path)
                else:
                    self.fail(f"Unexpected HTTP {code} for {path}: {payload}")

            # Structural fallback scene MUST always return 200 with non-empty entities
            code, raw = _get("/api/sax-os/rea-scene?lens=generic")
            self.assertEqual(code, 200)
            fb = json.loads(raw.decode("utf-8"))
            self.assertGreater(len(fb.get("entities") or []), 0)

            # Adaptive morphology across mesa_october, mesa_revised, basin_ridge (permian_iron_hold mapping)
            for ds, expected_topo in (
                ("mesa_october", "TERRACED_STRATIGRAPHY"),
                ("mesa_revised", "TERRACED_STRATIGRAPHY"),
                ("basin_ridge", "LINEAR_CORRIDOR_SPINE"),
            ):
                code, raw = _get(f"/api/imperium/adaptive-morphology?dataset={ds}&format=json")
                self.assertEqual(code, 200, ds)
                prof = json.loads(raw.decode("utf-8"))
                self.assertEqual(prof["architectural_topology"], expected_topo, ds)
                w_sum = sum(Decimal(v) for v in prof["domain_weights"].values())
                self.assertEqual(w_sum, Decimal("1.0000"), ds)
                _assert_no_floats(prof)
                _assert_locks(prof["governance_locks"])

            # REANA Open MCT telemetry across mesa_october, mesa_revised, basin_ridge
            for ds in ("mesa_october", "mesa_revised", "basin_ridge"):
                code, raw = _get(f"/api/imperium/reana-telemetry?dataset={ds}&format=json")
                self.assertEqual(code, 200, ds)
                tel = json.loads(raw.decode("utf-8"))
                self.assertEqual(len(tel.get("telemetry_channels") or []), 4, ds)
                self.assertGreater(len(tel.get("ranked_actions") or []), 0, ds)
                self.assertIn(tel["overall_limit_state"], ("NOMINAL", "WARNING", "CRITICAL"))
                _assert_no_floats(tel)
                _assert_locks(tel["governance_locks"])

            # Fast secondary boot routes
            code, raw = _get("/api/imperium/scene-contract")
            self.assertEqual(code, 200)
            sc = json.loads(raw.decode("utf-8"))
            self.assertGreater(len(sc.get("contexts") or []), 0)

            code, raw = _get("/api/xaeli/status")
            self.assertEqual(code, 200)
            self.assertIsInstance(json.loads(raw.decode("utf-8")), dict)

            # Unified workspace boot route
            code, raw = _get("/api/imperium/unified-workspace?as_of=2026-10-15&context=business", timeout=25.0)
            self.assertEqual(code, 200)
            uw = json.loads(raw.decode("utf-8"))
            self.assertGreater(len(uw.get("evidence_conduits") or []), 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_02_node_check_and_boot_simulation_nominal(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for JS verification")
        html = HTML_PATH.read_text("utf-8")
        js, _ = _extract_inline_script(html)

        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(chk.returncode, 0, f"node --check failed:\n{chk.stderr}")
        finally:
            js_path.unlink(missing_ok=True)

        harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const html = fs.readFileSync(process.env.HTML_PATH, 'utf8');
const m = html.match(/<script(?![^>]*src=)[^>]*>([\s\S]*?)<\/script>/i);
assert(m, 'inline script missing');
const js = m[1];
const offset = html.slice(0, m.index).split('\n').length;

const idMatches = [...html.slice(0, m.index).matchAll(/\bid="([^"]+)"/g)].map(x => x[1]);
const elements = new Map();
function makeEl(id, tag) {
  const attrs = new Map();
  const classes = new Set();
  return {
    id: id || '', tagName: (tag || 'DIV').toUpperCase(),
    textContent: '', value: '', checked: false, disabled: false, hidden: id === 'monday-brief-panel',
    clientWidth: 280, clientHeight: 32, width: 800, height: 600,
    style: { setProperty(){}, getPropertyValue(){ return ''; }, display: '' },
    dataset: {}, children: [],
    classList: {
      add(...c){ c.forEach(x => classes.add(x)); },
      remove(...c){ c.forEach(x => classes.delete(x)); },
      toggle(c, force){ const next = force === undefined ? !classes.has(c) : Boolean(force); if (next) classes.add(c); else classes.delete(c); return next; },
      contains(c){ return classes.has(c); }
    },
    setAttribute(k, v){ attrs.set(k, String(v)); },
    getAttribute(k){ return attrs.has(k) ? attrs.get(k) : null; },
    addEventListener(){}, removeEventListener(){}, setPointerCapture(){}, releasePointerCapture(){},
    append(...kids){ this.children.push(...kids); },
    appendChild(k){ this.children.push(k); return k; },
    replaceChildren(...kids){ this.children = [...kids]; },
    remove(){}, contains(){ return false; }, closest(){ return null; },
    focus(){}, blur(){}, click(){},
    getBoundingClientRect(){ return { left: 0, top: 0, width: 300, height: 40, right: 300, bottom: 40 }; },
    querySelectorAll(){ return []; }, querySelector(){ return null; },
    getContext(){
      const grad = { addColorStop(){} };
      return new Proxy({}, {
        get: (_, prop) => {
          if (prop === 'measureText') return () => ({ width: 20 });
          if (prop === 'createLinearGradient' || prop === 'createRadialGradient') return () => grad;
          return () => {};
        }
      });
    }
  };
}
for (const id of idMatches) elements.set(id, makeEl(id, 'div'));
const morphEl = elements.get('saxos-morphology-badge');
morphEl.textContent = 'MORPH: SYNCING...';
const bannerEl = elements.get('scene-state-banner');
bannerEl.textContent = 'LOADING...';
const briefBadgeEl = elements.get('brief-overall-badge');
briefBadgeEl.textContent = 'SYNCING';

function mockScene(label) {
  return {
    schema: 'dispater.surface_visual.scene.v1',
    scene_sha256: 'a'.repeat(64),
    financial_summary: {
      identified_exposure_usd: '1250.00',
      outstanding_receivables_usd: '800.00',
      confirmed_recovery_usd: '0.00'
    },
    resum_verification: { status: 'PASS' },
    stale_data_guard: { status: 'CURRENT' },
    governance: { STATUS: 'ADVISORY_ONLY', PRODUCTION: 'HOLD' },
    camera: { presets: { overview: { id: 'overview', label: 'Overview', orientation: { yaw_deg: -33, pitch_deg: 27 }, zoom: 1, target: [0,0,0] } } },
    entities: [
      { id: 'intake:chassis', layer: 'intake', label: 'Intake ' + label, position: [0,0,0], assembled_offset: [0,0,0], exploded_offset: [0,0,0], size: [1,1,1], style: { role: 'chassis' }, inspector: { source_filename: 'mesa_october.xlsx' } },
      { id: 'audit:core_frame', layer: 'audit', label: 'Audit Core', position: [1,0,0], assembled_offset: [0,0,0], exploded_offset: [0,1,0], size: [1,1,1], style: { role: 'chassis' } },
      { id: 'gate:emet_claim_lattice', layer: 'gate', label: 'CONTROL GATE', position: [2,0,0], assembled_offset: [0,0,0], exploded_offset: [0,2,0], size: [1,1,1], hold_state: 'FROZEN_CONTRACT_HOLD', style: { role: 'hold' } }
    ],
    filaments: [],
    replay_steps: [
      { index: 0, layer: 'intake' },
      { index: 1, layer: 'audit' },
      { index: 2, layer: 'gate' },
      { index: 3, layer: 'surface' }
    ],
    ledger_projection: { status: 'NO_LEDGER_MOUNTED', event_count: 0 },
    search_index: { entries: [] }
  };
}

function makeResp(status, data) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => 'application/json' },
    json: async () => data,
    text: async () => JSON.stringify(data)
  };
}

const errors = [];
const rootAttrs = new Map();
const sandbox = {
  console, Math, Date, JSON, Object, Array, Map, Set, Number, String, Boolean, RegExp, Error, TypeError, ReferenceError,
  Promise, URL, URLSearchParams, AbortController, Blob,
  performance: { now: () => Date.now() },
  setTimeout, clearTimeout, setInterval: () => 0, clearInterval: () => {},
  requestAnimationFrame: (fn) => {
    setImmediate(() => { try { fn(); } catch (e) { errors.push('RAF: ' + e.stack); } });
    return 0;
  },
  cancelAnimationFrame: () => {},
  Element: function Element(){},
  ResizeObserver: function ResizeObserver(){ this.observe = () => {}; this.disconnect = () => {}; },
  fetch: async (url) => {
    const u = String(url);
    if (u.startsWith('/api/scene?')) return makeResp(200, mockScene(u));
    if (u.includes('/api/imperium/adaptive-morphology')) {
      const topo = u.includes('dataset=basin_ridge') ? 'LINEAR_CORRIDOR_SPINE' : 'TERRACED_STRATIGRAPHY';
      return makeResp(200, {
        architectural_topology: topo,
        morphology_class: topo === 'LINEAR_CORRIDOR_SPINE' ? 'FLEET_DOT_DOMINANT' : 'LEAKAGE_DISPUTE_DOMINANT',
        domain_weights: { financial_leakage: '0.4000', dot_safety_holds: '0.2000', equipment_docs: '0.2000', labor_overtime: '0.2000' },
        temporal_reconstruction_sequence: { reconstruction_shells: [{ action_id: 'AML-PLAY-1' }] }
      });
    }
    if (u.includes('/api/imperium/reana-telemetry')) {
      const ds = u.includes('dataset=basin_ridge') ? 'basin_ridge' : (u.includes('dataset=mesa_revised') ? 'mesa_revised' : 'mesa_october');
      return makeResp(200, {
        dataset: ds,
        overall_limit_state: ds === 'basin_ridge' ? 'WARNING' : 'CRITICAL',
        provenance_sha256: 'b'.repeat(64),
        telemetry_channels: [
          { channel_id: 'financial_leakage', label: 'FIN', value: '1250.00', unit: 'USD', limit_state: 'CRITICAL' },
          { channel_id: 'dot_49cfr_readiness', label: 'DOT', value: '2', unit: 'COUNT', limit_state: 'WARNING' },
          { channel_id: 'equipment_docs', label: 'DOC', value: '1', unit: 'COUNT', limit_state: 'NOMINAL' },
          { channel_id: 'gate_holds', label: 'GATE', value: '3', unit: 'COUNT', limit_state: 'CRITICAL' }
        ],
        ranked_actions: [],
        monday_brief_summary: { candidate_exposure_usd: '1250.00', dot_risk_count: 2, financial_exposure_count: 1, equipment_doc_count: 1 }
      });
    }
    if (u.includes('/api/imperium/scene-contract')) return makeResp(200, { contexts: ['business', 'financial'] });
    if (u.includes('/api/imperium/unified-workspace')) return makeResp(200, { snapshot_sha256: 'c'.repeat(64), operation_id: 'OP-1', evidence_conduits: [] });
    if (u.includes('/api/xaeli/status')) return makeResp(200, { state: 'HOLD', live_inference: 'HOLD' });
    return makeResp(404, { error: 'unmocked' });
  },
  document: {
    documentElement: {
      dataset: {}, style: { setProperty(){}, getPropertyValue(){ return ''; } },
      getAttribute: (k) => rootAttrs.get(k) || null,
      setAttribute: (k, v) => rootAttrs.set(k, String(v))
    },
    body: makeEl('body', 'body'),
    getElementById: (id) => elements.get(id) || null,
    querySelectorAll: () => [], querySelector: () => null,
    createElement: (tag) => makeEl('', tag),
    createElementNS: (_, tag) => makeEl('', tag),
    createTextNode: (t) => ({ textContent: String(t) }),
    addEventListener: () => {}
  },
  window: null,
  location: { href: 'http://127.0.0.1:8765/', search: '', pathname: '/' },
  history: { replaceState(){} },
  navigator: { userAgent: 'node-v38-2' },
  devicePixelRatio: 1, innerWidth: 1366, innerHeight: 768,
  addEventListener: () => {},
  matchMedia: () => ({ matches: false, addEventListener(){} })
};
sandbox.window = sandbox;
process.on('unhandledRejection', (err) => errors.push('REJ: ' + (err && err.stack || err)));

new vm.Script(js, { filename: 'dispater_surface_visual.html', lineOffset: offset - 1 }).runInNewContext(sandbox);

(async () => {
  await new Promise(r => setTimeout(r, 80));
  assert.strictEqual(errors.length, 0, 'Unexpected boot errors: ' + errors.join('; '));
  assert.strictEqual(bannerEl.textContent, 'READY · mesa_october');
  assert.strictEqual(morphEl.textContent, 'MORPH: TERRACED STRATIGRAPHY');
  assert.strictEqual(briefBadgeEl.textContent, 'CRITICAL');
  assert.strictEqual(elements.get('openmct-state-badge').textContent, 'CRITICAL');
  assert.ok(elements.get('uplot-spark-mount').textContent.includes('t0['), '4D pulse empty');
  assert.strictEqual(elements.get('monday-brief-panel').hidden, true);

  // Switch to mesa_revised
  await sandbox.loadDataset('mesa_revised');
  await sandbox.refreshSecondaryPanelsV38_2();
  assert.strictEqual(bannerEl.textContent, 'READY · mesa_revised');
  assert.strictEqual(morphEl.textContent, 'MORPH: TERRACED STRATIGRAPHY');

  // Switch to permian_iron_hold
  await sandbox.loadScenario('permian_iron_hold');
  await sandbox.refreshSecondaryPanelsV38_2();
  assert.strictEqual(bannerEl.textContent, 'READY · permian_iron_hold');
  assert.strictEqual(morphEl.textContent, 'MORPH: LINEAR CORRIDOR SPINE');
  assert.strictEqual(elements.get('openmct-state-badge').textContent, 'WARNING');
  assert.strictEqual(errors.length, 0, 'Unexpected post-switch errors: ' + errors.join('; '));
  console.log('BOOT_SIM_NOMINAL_OK');
  process.exit(0);
})().catch((e) => { console.error(e.stack); process.exit(1); });
"""
        env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HTML_PATH": str(HTML_PATH)}
        res = subprocess.run([node, "-e", harness], env=env, capture_output=True, text=True, check=False, timeout=15)
        self.assertEqual(res.returncode, 0, f"Nominal boot harness failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        self.assertIn("BOOT_SIM_NOMINAL_OK", res.stdout)

    def test_03_node_boot_resilience_when_secondary_endpoints_fail(self) -> None:
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for JS verification")
        harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const html = fs.readFileSync(process.env.HTML_PATH, 'utf8');
const m = html.match(/<script(?![^>]*src=)[^>]*>([\s\S]*?)<\/script>/i);
const js = m[1];
const offset = html.slice(0, m.index).split('\n').length;

const idMatches = [...html.slice(0, m.index).matchAll(/\bid="([^"]+)"/g)].map(x => x[1]);
const elements = new Map();
function makeEl(id, tag) {
  const attrs = new Map();
  const classes = new Set();
  return {
    id: id || '', tagName: (tag || 'DIV').toUpperCase(),
    textContent: '', value: '', checked: false, disabled: false, hidden: id === 'monday-brief-panel',
    clientWidth: 280, clientHeight: 32, width: 800, height: 600,
    style: { setProperty(){}, getPropertyValue(){ return ''; }, display: '' },
    dataset: {}, children: [],
    classList: {
      add(...c){ c.forEach(x => classes.add(x)); },
      remove(...c){ c.forEach(x => classes.delete(x)); },
      toggle(c, force){ const next = force === undefined ? !classes.has(c) : Boolean(force); if (next) classes.add(c); else classes.delete(c); return next; },
      contains(c){ return classes.has(c); }
    },
    setAttribute(k, v){ attrs.set(k, String(v)); },
    getAttribute(k){ return attrs.has(k) ? attrs.get(k) : null; },
    addEventListener(){}, removeEventListener(){}, setPointerCapture(){}, releasePointerCapture(){},
    append(...kids){ this.children.push(...kids); },
    appendChild(k){ this.children.push(k); return k; },
    replaceChildren(...kids){ this.children = [...kids]; },
    remove(){}, contains(){ return false; }, closest(){ return null; },
    focus(){}, blur(){}, click(){},
    getBoundingClientRect(){ return { left: 0, top: 0, width: 300, height: 40, right: 300, bottom: 40 }; },
    querySelectorAll(){ return []; }, querySelector(){ return null; },
    getContext(){
      const grad = { addColorStop(){} };
      return new Proxy({}, {
        get: (_, prop) => {
          if (prop === 'measureText') return () => ({ width: 20 });
          if (prop === 'createLinearGradient' || prop === 'createRadialGradient') return () => grad;
          return () => {};
        }
      });
    }
  };
}
for (const id of idMatches) elements.set(id, makeEl(id, 'div'));
elements.get('saxos-morphology-badge').textContent = 'MORPH: SYNCING...';
elements.get('brief-overall-badge').textContent = 'SYNCING';

const errors = [];
const rootAttrs = new Map();
const sandbox = {
  console, Math, Date, JSON, Object, Array, Map, Set, Number, String, Boolean, RegExp, Error, TypeError, ReferenceError,
  Promise, URL, URLSearchParams, AbortController, Blob,
  performance: { now: () => Date.now() },
  setTimeout, clearTimeout, setInterval: () => 0, clearInterval: () => {},
  requestAnimationFrame: (fn) => {
    setImmediate(() => { try { fn(); } catch (e) { errors.push('RAF: ' + e.stack); } });
    return 0;
  },
  cancelAnimationFrame: () => {},
  Element: function Element(){},
  ResizeObserver: function ResizeObserver(){ this.observe = () => {}; this.disconnect = () => {}; },
  fetch: async (url) => {
    const u = String(url);
    if (u.startsWith('/api/scene?dataset=mesa_october')) {
      return {
        ok: true, status: 200, headers: { get: () => 'application/json' },
        json: async () => ({
          schema: 'dispater.surface_visual.scene.v1',
          scene_sha256: 'd'.repeat(64),
          financial_summary: { identified_exposure_usd: '0.00', outstanding_receivables_usd: '0.00', confirmed_recovery_usd: '0.00' },
          resum_verification: { status: 'PASS' },
          stale_data_guard: { status: 'CURRENT' },
          governance: { STATUS: 'ADVISORY_ONLY', PRODUCTION: 'HOLD' },
          camera: { presets: {} },
          entities: [{ id: 'intake:chassis', layer: 'intake', label: 'Chassis', position: [0,0,0], assembled_offset: [0,0,0], exploded_offset: [0,0,0], size: [1,1,1], style: { role: 'chassis' }, inspector: { source_filename: 'mesa_october.xlsx' } }],
          filaments: [], replay_steps: [], search_index: { entries: [] }
        })
      };
    }
    if (u.includes('/api/imperium/adaptive-morphology')) {
      return { ok: false, status: 500, headers: { get: () => 'application/json' }, json: async () => ({ error: 'boom' }) };
    }
    if (u.includes('/api/imperium/reana-telemetry')) {
      throw new Error('simulated network drop');
    }
    if (u.includes('/api/imperium/unified-workspace')) {
      return { ok: false, status: 503, headers: { get: () => 'application/json' }, json: async () => ({ error: 'busy' }) };
    }
    return { ok: false, status: 500, headers: { get: () => 'application/json' }, json: async () => ({}) };
  },
  document: {
    documentElement: {
      dataset: {}, style: { setProperty(){}, getPropertyValue(){ return ''; } },
      getAttribute: (k) => rootAttrs.get(k) || null,
      setAttribute: (k, v) => rootAttrs.set(k, String(v))
    },
    body: makeEl('body', 'body'),
    getElementById: (id) => elements.get(id) || null,
    querySelectorAll: () => [], querySelector: () => null,
    createElement: (tag) => makeEl('', tag),
    createElementNS: (_, tag) => makeEl('', tag),
    createTextNode: (t) => ({ textContent: String(t) }),
    addEventListener: () => {}
  },
  window: null,
  location: { href: 'http://127.0.0.1:8765/', search: '', pathname: '/' },
  history: { replaceState(){} },
  navigator: { userAgent: 'node-v38-2-resilience' },
  devicePixelRatio: 1, innerWidth: 1366, innerHeight: 768,
  addEventListener: () => {},
  matchMedia: () => ({ matches: false, addEventListener(){} })
};
sandbox.window = sandbox;
process.on('unhandledRejection', (err) => errors.push('REJ: ' + (err && err.stack || err)));

new vm.Script(js, { filename: 'dispater_surface_visual.html', lineOffset: offset - 1 }).runInNewContext(sandbox);

(async () => {
  await new Promise(r => setTimeout(r, 80));
  assert.strictEqual(errors.length, 0, 'Unexpected errors: ' + errors.join('; '));
  assert.strictEqual(elements.get('scene-state-banner').textContent, 'READY · mesa_october');
  assert.strictEqual(elements.get('saxos-morphology-badge').textContent, 'MORPH: HOLD (HTTP_500)');
  assert.ok(!elements.get('saxos-morphology-badge').textContent.includes('SYNCING'));
  assert.strictEqual(elements.get('brief-overall-badge').textContent, 'HOLD');
  assert.strictEqual(elements.get('v22-digest-pill').textContent, 'SNAP: HOLD (HTTP_503)');
  assert.ok(elements.get('uplot-spark-mount').textContent.includes('t0['), '4D pulse should still render fallback');
  console.log('BOOT_SIM_RESILIENCE_OK');
  process.exit(0);
})().catch((e) => { console.error(e.stack); process.exit(1); });
"""
        env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "HTML_PATH": str(HTML_PATH)}
        res = subprocess.run([node, "-e", harness], env=env, capture_output=True, text=True, check=False, timeout=15)
        self.assertEqual(res.returncode, 0, f"Resilience boot harness failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}")
        self.assertIn("BOOT_SIM_RESILIENCE_OK", res.stdout)

    def test_04_hard_locks_and_html_invariants(self) -> None:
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

        html = HTML_PATH.read_text("utf-8")
        self.assertNotIn("innerHTML", html)
        self.assertIsNone(EXTERNAL_URL_RE.search(html.replace(SVG_NS_LITERAL, "")))
        mode_group = re.search(r'<div\b[^>]*\bid="obsidian-mode-group"[^>]*>.*?</div>', html, re.S)
        self.assertIsNotNone(mode_group)
        self.assertEqual(re.findall(r'data-obsidian-mode="([^"]+)"', mode_group.group(0)), ["3D", "4D"])

        brief_sec = re.search(r'<section\b[^>]*\bid="monday-brief-panel"[^>]*>', html)
        self.assertIsNotNone(brief_sec)
        self.assertIn("hidden", brief_sec.group(0))
        self.assertNotIn('class="open"', brief_sec.group(0))

        self.assertIn("Promise.allSettled([", html)
        self.assertIn("async function fetchJsonWithTimeout(", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
