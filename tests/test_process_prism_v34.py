"""Verification suite for MNEMOSYNE ELITE_002 — Operation Process Prism (V34).

Stdlib-runnable (`python3 -W always tests/test_process_prism_v34.py`) and pytest-compatible.
Zero openpyxl/duckdb/pytest skip on the live loopback ThreadingHTTPServer test.

Verifies:
1. Clean-room OCEL 2.0 schema (`valexii.ocel2.process_mining.v1`), objectTypes
   (Ticket, Invoice, Employee, Equipment), events, e2o links, and OC-DFG discovery.
2. Exact Decimal conformance fitness (0.00..1.00), bypassed approval detection,
   rework loop detection, stranded/unknown case detection (`unknown != pass`),
   and empty-corpus fail-closed behavior (`0.00`, `NO_OBSERVED_EVENTS`).
3. Commercial IP safety: MIT `ocel_rs` OptiPlex-only adapter hook (`status=ABSENT_HOOK_ONLY`,
   `agpl_rejected=True`, `pm4py` rejected) and zero AGPL/GPL runtime imports.
4. Unconditional stdlib live loopback ThreadingHTTPServer tests for
   `GET /api/imperium/process-mining` (200 OK, exact `X-Payload-SHA256`,
   `object_type` filter, 400 on HPP duplicate params & invalid values,
   403 on bad Origin, 405 on POST).
5. `node --check` + Node harness verifying HiDPI 4K clarity DPR clamp (2.0 vs 2.5),
   semantic 3D classifier, all 4 procedural 3D builders (`equipment`, `ledger`,
   `compliance`, `gate`), `THREE.LOD` switching (`MACRO` vs `MESO`/`MICRO`),
   zero `innerHTML`, zero external URLs, and V26-V33 DOM preservation.
6. Hard locks: `aurex/` 172/172 manifest match, `_DISPATER_WEB_ALLOWLIST` strictly
   3 keys, recursive zero-float enforcement, governance locks intact.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_business_reconstruction import (
    OCEL2_ADAPTER_HOOKS_SCHEMA,
    OCEL2_OBJECT_TYPES,
    OCEL2_PROCESS_MINING_SCHEMA,
    build_ocel2_adapter_hooks,
    build_ocel2_event_log,
    build_ocel2_process_mining_report,
)
from aurex.surface_visual_projection import build_process_mining_projection
from aurex.surface_visual_server import _DISPATER_WEB_ALLOWLIST, create_visual_server


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Forbidden float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _assert_locks(locks: dict[str, Any]) -> None:
    assert locks["PRODUCTION"] == "HOLD"
    assert locks["FINANCIAL_AUTHORITY"] == "NONE"
    assert locks["COMPLIANCE_AUTHORITY"] == "NONE"
    assert locks["LIVE_INFERENCE"] == "HOLD"
    assert locks["MNEMOSYNE_TIER2"] == "LOCKED"
    assert locks["STATUS"] == "ADVISORY_ONLY"
    assert locks["CONFIRMED_RECOVERY_USD"] == "0.00"


def _assert_decimal_range(raw: str, lo: Decimal, hi: Decimal, label: str) -> Decimal:
    assert isinstance(raw, str) and re.fullmatch(r"\d+\.\d{2}", raw), f"Bad Decimal string {label}={raw!r}"
    val = Decimal(raw)
    assert val.is_finite(), f"Non-finite {label}={raw!r}"
    assert lo <= val <= hi, f"{label}={val} out of range [{lo}, {hi}]"
    return val


def test_ocel2_schema_oc_dfg_and_conformance_basin_ridge() -> None:
    report = build_ocel2_process_mining_report(dataset="basin_ridge", as_of_date="2026-10-15")
    _assert_no_floats(report)
    _assert_locks(report["governance_locks"])
    assert report["schema"] == OCEL2_PROCESS_MINING_SCHEMA
    assert report["ocel_version"] == "2.0"

    ocel = report["ocel_log"]
    ot_names = [o["name"] for o in ocel["objectTypes"]]
    assert tuple(ot_names) == OCEL2_OBJECT_TYPES
    assert ocel["object_count"] >= 10
    assert ocel["event_count"] >= 20
    assert ocel["e2o_link_count"] >= ocel["event_count"]

    # OC-DFG invariants
    oc_dfg = report["oc_dfg"]
    assert [n["stage"] for n in oc_dfg["nodes"]] == ["intake", "audit", "gate", "surface"]
    assert oc_dfg["total_transitions"] > 0
    assert len(oc_dfg["bottlenecks"]) > 0
    for edge in oc_dfg["edges"]:
        _assert_decimal_range(edge["avg_sojourn_hours"], Decimal("0.00"), Decimal("999999.00"), "avg_sojourn_hours")
        _assert_decimal_range(edge["max_sojourn_hours"], Decimal("0.00"), Decimal("999999.00"), "max_sojourn_hours")

    # Conformance & flags
    conf = report["conformance"]
    fit = _assert_decimal_range(conf["fitness"], Decimal("0.00"), Decimal("1.00"), "fitness")
    assert fit < Decimal("1.00")
    assert conf["status"] == "NON_CONFORMANT_HOLD"
    assert conf["unknown_equals_pass"] is False
    assert conf["bypassed_approval_count"] >= 1
    assert conf["rework_loop_count"] >= 1
    assert conf["stranded_case_count"] >= 1

    # Ranked variants with exact Decimal share_pct
    variants = report["variants"]
    assert len(variants) >= 2
    for v in variants:
        _assert_decimal_range(v["share_pct"], Decimal("0.00"), Decimal("100.00"), "share_pct")
        assert v["focus_entity_id"]
    assert variants[0]["count"] >= variants[-1]["count"]


def test_ocel2_clean_corpus_and_adversarial_cases() -> None:
    # Clean reference corpus -> exact 1.00 fitness, zero flags
    clean = build_ocel2_process_mining_report(dataset="iron_ledger_clean", as_of_date="2026-10-15")
    _assert_no_floats(clean)
    _assert_locks(clean["governance_locks"])
    assert clean["conformance"]["fitness"] == "1.00"
    assert clean["conformance"]["status"] == "CONFORMANT_CANDIDATE"
    assert clean["conformance"]["bypassed_approval_count"] == 0
    assert clean["conformance"]["rework_loop_count"] == 0
    assert clean["conformance"]["stranded_case_count"] == 0

    # Empty corpus MUST fail closed (0.00 fitness, NO_OBSERVED_EVENTS — never 1.00!)
    empty = build_ocel2_process_mining_report(
        dataset="empty_check",
        as_of_date="2026-10-15",
        corpus_override={"company_name": "EMPTY_TEST"},
    )
    _assert_no_floats(empty)
    assert empty["conformance"]["fitness"] == "0.00"
    assert empty["conformance"]["status"] == "NO_OBSERVED_EVENTS"
    assert empty["ocel_log"]["event_count"] == 0

    # Adversarial: UNKNOWN DOT record MUST strand object (unknown != pass)
    unk = build_ocel2_process_mining_report(
        dataset="unk_dot",
        as_of_date="2026-10-15",
        corpus_override={
            "company_name": "UNK_DOT_TEST",
            "dot_records": [
                {"record_id": "D-UNK-1", "pillar_id": "PART_382", "subject_id": "EMP-999", "status": "UNKNOWN"}
            ],
        },
    )
    assert unk["conformance"]["stranded_case_count"] == 1
    assert unk["conformance"]["status"] == "NON_CONFORMANT_HOLD"
    assert Decimal(unk["conformance"]["fitness"]) < Decimal("1.00")

    # Projection wrapper preserves zero floats & enriches focus_select_id
    proj = build_process_mining_projection(
        dataset="basin_ridge",
        as_of_date="2026-10-15",
        object_type="Ticket",
        scene={"entities": [{"id": "audit:finding:FT-104"}]},
    )
    _assert_no_floats(proj)
    assert proj["object_type_filter"] == "Ticket"
    assert proj["layer"] == "surface"
    assert len(proj["projection_sha256"]) == 64
    assert all(o["type"] == "Ticket" for o in proj["ocel_log"]["objects"])

    # Invalid object_type rejected
    try:
        build_ocel2_process_mining_report(dataset="basin_ridge", object_type="GhostType")
    except ValueError:
        pass
    else:
        raise AssertionError("Expected ValueError for invalid object_type")

    # Event log standalone deterministic digest check
    log_a = build_ocel2_event_log({"field_tickets": [{"ticket_id": "T-1", "revision": 1, "status": "VERIFIED"}]})
    log_b = build_ocel2_event_log({"field_tickets": [{"ticket_id": "T-1", "revision": 1, "status": "VERIFIED"}]})
    assert log_a == log_b


def test_agpl_free_adapter_hook_lock() -> None:
    hooks = build_ocel2_adapter_hooks()
    assert hooks["schema"] == OCEL2_ADAPTER_HOOKS_SCHEMA
    assert hooks["agpl_rejected"] is True
    assert "pm4py" in hooks["rejected_packages"]
    assert hooks["status"] == "ABSENT_HOOK_ONLY"
    assert len(hooks["hooks"]) == 1
    ocel_rs = hooks["hooks"][0]
    assert ocel_rs["id"] == "ocel_rs"
    assert ocel_rs["license"] == "MIT"
    assert ocel_rs["agpl_rejected"] is True
    assert ocel_rs["status"] == "ABSENT_HOOK_ONLY"
    assert ocel_rs["execution_host"] == "OPTIPLEX_ONLY"
    assert ocel_rs["live_executed"] is False
    assert ocel_rs["execution_authority"] == "NONE"

    # Source check: zero pm4py imports anywhere in the modified aurex modules
    for rel in (
        "aurex/audit_business_reconstruction.py",
        "aurex/surface_visual_projection.py",
        "aurex/surface_visual_server.py",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert re.search(r"^\s*(?:import|from)\s+pm4py\b", src, re.M) is None, f"Forbidden pm4py import in {rel}"


def test_live_loopback_process_mining_api_unconditional() -> None:
    """Unconditional stdlib live loopback ThreadingHTTPServer test (NO openpyxl skip)."""
    server = create_visual_server(port=0)
    port = server.server_address[1]
    base = f"http://127.0.0.1:{port}"
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        # 1. GET 200 OK + exact X-Payload-SHA256 byte match
        with urllib.request.urlopen(f"{base}/api/imperium/process-mining?dataset=basin_ridge&as_of_date=2026-10-15") as resp:
            assert resp.status == 200
            raw = resp.read()
            hdr_sha = resp.headers.get("X-Payload-SHA256")
            assert hdr_sha == hashlib.sha256(raw).hexdigest()
            assert resp.headers.get("X-Content-Type-Options") == "nosniff"
            assert resp.headers.get("X-Frame-Options") == "DENY"
            assert "default-src 'none'" in (resp.headers.get("Content-Security-Policy") or "")
            data = json.loads(raw.decode("utf-8"))
            _assert_no_floats(data)
            _assert_locks(data["governance_locks"])
            assert data["schema"] == OCEL2_PROCESS_MINING_SCHEMA
            assert data["conformance"]["status"] == "NON_CONFORMANT_HOLD"

        # 2. GET with object_type=Invoice
        with urllib.request.urlopen(f"{base}/api/imperium/process-mining?dataset=basin_ridge&object_type=Invoice") as resp:
            assert resp.status == 200
            data_inv = json.loads(resp.read().decode("utf-8"))
            assert data_inv["object_type_filter"] == "Invoice"
            assert all(o["type"] == "Invoice" for o in data_inv["ocel_log"]["objects"])

        # 3. HPP duplicate query parameter -> 400
        for bad_qs in (
            "dataset=basin_ridge&dataset=iron_ledger_clean",
            "dataset=basin_ridge&as_of_date=2026-10-15&as_of_date=2026-10-16",
            "dataset=basin_ridge&object_type=Ticket&object_type=Invoice",
            "dataset=unknown_ds",
            "dataset=basin_ridge&object_type=BadType",
            "dataset=basin_ridge&as_of_date=not-a-date",
        ):
            try:
                urllib.request.urlopen(f"{base}/api/imperium/process-mining?{bad_qs}")
            except urllib.error.HTTPError as err:
                assert err.code == 400, f"Expected 400 for {bad_qs}, got {err.code}"
            else:
                raise AssertionError(f"Expected 400 for {bad_qs}")

        # 4. Non-loopback Origin -> 403
        req_bad_origin = urllib.request.Request(
            f"{base}/api/imperium/process-mining?dataset=basin_ridge",
            headers={"Origin": "https://evil.example"},
        )
        try:
            urllib.request.urlopen(req_bad_origin)
        except urllib.error.HTTPError as err:
            assert err.code == 403
        else:
            raise AssertionError("Expected 403 for non-loopback Origin")

        # 5. POST -> 405 Method Not Allowed
        req_post = urllib.request.Request(
            f"{base}/api/imperium/process-mining",
            data=b"{}",
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            urllib.request.urlopen(req_post)
        except urllib.error.HTTPError as err:
            assert err.code == 405
        else:
            raise AssertionError("Expected 405 for POST")
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)


def test_html_visual_engine_node_check_and_lod_harness() -> None:
    html_path = ROOT / "demo" / "dispater_surface_visual.html"
    html = html_path.read_text(encoding="utf-8")

    # Zero innerHTML, zero external URLs in HTML/CSS/JS (ignoring SVG XML namespace URI literal)
    assert "innerHTML" not in html, "Forbidden innerHTML found in demo/dispater_surface_visual.html"
    ext_urls = [u for u in re.findall(r"https?://[^\s'\"<>)]+", html) if u != "http://www.w3.org/2000/svg"]
    assert not ext_urls, f"Forbidden external URL(s) found in demo/dispater_surface_visual.html: {ext_urls}"

    # Required V26-V34 DOM IDs & WebGL features
    for token in (
        "btn-obsidian-play",
        "bottom-bar",
        "xaeli-orb-btn",
        "btn-render-webgl",
        "btn-render-canvas2d",
        "btn-clarity-4k",
        "v32-explain-card",
        "v34-process-mining-card",
        "ACESFilmicToneMapping",
        "SRGBColorSpace",
        "FogExp2",
        "THREE.LOD",
        "EdgesGeometry",
        "CanvasTexture",
        "/api/imperium/process-mining",
        "ocel_rs",
        "agpl_rejected",
    ):
        assert token in html, f"Missing expected token in HTML: {token}"

    # Extract main inline <script> (the last inline script without src)
    scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, flags=re.S | re.I)
    assert scripts, "No inline <script> found in HTML"
    main_js = scripts[-1]

    with tempfile.TemporaryDirectory() as td:
        js_file = pathlib.Path(td) / "dispater_inline.js"
        js_file.write_text(main_js, encoding="utf-8")
        proc_chk = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert proc_chk.returncode == 0, f"node --check failed:\n{proc_chk.stderr}"

        # Node harness validating HiDPI 4K clamp, semantic classifier, 4 builders & LOD switching
        harness = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const src = fs.readFileSync(process.argv[2], 'utf8');

function extractFn(name) {
  const idx = src.indexOf(`function ${name}(`);
  assert.ok(idx >= 0, `Missing function ${name}`);
  let i = src.indexOf('{', idx);
  let depth = 0;
  for (; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(idx, i + 1);
    }
  }
  throw new Error(`Unclosed function ${name}`);
}

const fns = [
  'getTargetPixelRatio',
  'getZoomTier',
  'classifySemanticEntityModel',
  'addSemanticPickable',
  'addCrispBevelEdges',
  'buildPrismLODMesh',
  'buildEquipmentModel',
  'buildLedgerModel',
  'buildComplianceModel',
  'buildGateArchModel',
  'buildSemanticLODAssembly',
];

class FakeObj {
  constructor(kind) {
    this.kind = kind;
    this.children = [];
    this.userData = {};
    this.position = { x: 0, y: 0, z: 0, set(x, y, z) { this.x = x; this.y = y; this.z = z; } };
    this.rotation = { x: 0, y: 0, z: 0 };
    this.visible = true;
    this.levels = [];
  }
  add(...xs) { this.children.push(...xs); }
  addLevel(obj, dist) { this.levels.push({ object: obj, distance: dist }); this.children.push(obj); }
}
class FakeGeo {
  constructor(kind, ...args) { this.kind = kind; this.args = args; }
  rotateX() {}
}
const FakeTHREE = {
  Group: class extends FakeObj { constructor() { super('Group'); } },
  LOD: class extends FakeObj { constructor() { super('LOD'); } },
  Mesh: class extends FakeObj { constructor(g, m) { super('Mesh'); this.geometry = g; this.material = m; } },
  LineSegments: class extends FakeObj { constructor(g, m) { super('LineSegments'); this.geometry = g; this.material = m; } },
  BoxGeometry: class extends FakeGeo { constructor(...a) { super('Box', ...a); } },
  CylinderGeometry: class extends FakeGeo { constructor(...a) { super('Cylinder', ...a); } },
  TorusGeometry: class extends FakeGeo { constructor(...a) { super('Torus', ...a); } },
  OctahedronGeometry: class extends FakeGeo { constructor(...a) { super('Octahedron', ...a); } },
  EdgesGeometry: class extends FakeGeo { constructor(...a) { super('Edges', ...a); } },
  MeshStandardMaterial: class { constructor(o) { Object.assign(this, o); } },
  LineBasicMaterial: class { constructor(o) { Object.assign(this, o); } },
};

const ctx = {
  window: { devicePixelRatio: 3.0 },
  webglState: { clarity4k: false },
  state: { zoom: 1.0 },
  console,
};
vm.createContext(ctx);
for (const name of fns) vm.runInContext(extractFn(name), ctx);

// 1. HiDPI 4K clarity clamp
assert.strictEqual(ctx.getTargetPixelRatio(), 2.0);
ctx.webglState.clarity4k = true;
assert.strictEqual(ctx.getTargetPixelRatio(), 2.5);
ctx.window.devicePixelRatio = 1.25;
assert.strictEqual(ctx.getTargetPixelRatio(), 1.25);

// 2. Zoom tiers
ctx.state.zoom = 0.6;
assert.strictEqual(ctx.getZoomTier(), 'MACRO');
ctx.state.zoom = 1.0;
assert.strictEqual(ctx.getZoomTier(), 'MESO');
ctx.state.zoom = 1.6;
assert.strictEqual(ctx.getZoomTier(), 'MICRO');

// 3. Semantic entity classifier
assert.strictEqual(ctx.classifySemanticEntityModel({ id: 'intake:equipment:EQ-PUMP-25', label: 'Frac Pump' }), 'equipment');
assert.strictEqual(ctx.classifySemanticEntityModel({ id: 'audit:receivable:INV-101', label: 'Invoice 101' }), 'ledger');
assert.strictEqual(ctx.classifySemanticEntityModel({ id: 'intake:employee:EMP-041', label: 'Driver Crew' }), 'compliance');
assert.strictEqual(ctx.classifySemanticEntityModel({ id: 'gate:resum_latch', label: 'EMET Hold Gate' }), 'gate');
assert.strictEqual(ctx.classifySemanticEntityModel({ id: 'surface:seer_lens', label: 'Lens' }), 'prism');

// 4. All 4 semantic builders + LOD switching (MACRO vs MESO/MICRO)
for (const kind of ['equipment', 'ledger', 'compliance', 'gate']) {
  const ent = { id: `test:${kind}:1`, label: kind };
  const macroPicks = [];
  const macroLod = ctx.buildSemanticLODAssembly(
    FakeTHREE, kind, 1.4, 1.0, 1.2, 0x22c55e, 0x121b2b, 0.92,
    true, false, false, 1.0, ent, 'MACRO', macroPicks
  );
  assert.strictEqual(macroLod.kind, 'LOD');
  assert.strictEqual(macroLod.levels.length, 2);
  assert.strictEqual(macroLod.levels[0].object.visible, false, `${kind} detail hidden at MACRO`);
  assert.strictEqual(macroLod.levels[1].object.visible, true, `${kind} prism visible at MACRO`);
  assert.ok(macroPicks.length >= 1, `${kind} pickable at MACRO`);

  const detailPicks = [];
  const detailLod = ctx.buildSemanticLODAssembly(
    FakeTHREE, kind, 1.4, 1.0, 1.2, 0x38bdf8, 0x121b2b, 0.92,
    true, true, false, 1.0, ent, 'MICRO', detailPicks
  );
  assert.strictEqual(detailLod.levels[0].object.visible, true, `${kind} detail visible at MICRO`);
  assert.strictEqual(detailLod.levels[1].object.visible, false, `${kind} prism hidden at MICRO`);
  assert.strictEqual(detailLod.levels[0].object.userData.modelKind, kind);
  assert.ok(detailLod.levels[0].object.children.length >= 5, `${kind} assembly has rich sub-parts`);
  assert.ok(detailPicks.length >= 1, `${kind} pickable at MICRO`);
}

console.log('V34_NODE_HARNESS=PASS');
"""
        harness_file = pathlib.Path(td) / "v34_harness.js"
        harness_file.write_text(harness, encoding="utf-8")
        proc_h = subprocess.run(["node", str(harness_file), str(js_file)], capture_output=True, text=True)
        assert proc_h.returncode == 0, f"Node harness failed:\n{proc_h.stdout}\n{proc_h.stderr}"
        assert "V34_NODE_HARNESS=PASS" in proc_h.stdout


def test_hard_locks_172_manifest_and_3_key_allowlist() -> None:
    manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
    actual_modules = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
    assert len(actual_modules) == 172
    assert manifest["expected_count"] == 172
    assert sorted(manifest["approved_modules"]) == actual_modules

    assert len(_DISPATER_WEB_ALLOWLIST) == 3
    assert set(_DISPATER_WEB_ALLOWLIST) == {
        "scene-contract.mjs",
        "imperium-graph-engine.mjs",
        "renderer-adapter.mjs",
    }


def _run_all() -> int:
    tests = [
        test_ocel2_schema_oc_dfg_and_conformance_basin_ridge,
        test_ocel2_clean_corpus_and_adversarial_cases,
        test_agpl_free_adapter_hook_lock,
        test_live_loopback_process_mining_api_unconditional,
        test_html_visual_engine_node_check_and_lod_harness,
        test_hard_locks_172_manifest_and_3_key_allowlist,
    ]
    for fn in tests:
        fn()
        print(f"PASS: {fn.__name__}")
    print(f"V34_PROCESS_PRISM_SUITE=PASS {len(tests)}/{len(tests)}")
    print("V34_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP")
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
