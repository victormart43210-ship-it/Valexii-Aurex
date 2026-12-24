"""V27 Lite — Operation Obsidian Mirror verification suite (stdlib + pytest compatible).

Covers:
1. 4D Temporal Playback (demo/dispater_surface_visual.html): 3D/3.75D/4D toggle,
   Play button rewind to t0 -> 1.intake -> 2.audit -> 3.gate -> 4.surface with
   anchored camera (no applyPreset/skydive), Self-REA fail-closed guard, and node --check.
2. Convergence Hub (demo/dispater_surface_visual.html): single clickable hub grouping
   employee compliance, approaching-overtime, overtime totals, and pattern alerts using
   exact integer-hundredths math (no float accumulation, zero innerHTML).
3. Offline Adapter Hooks & JSON-Only Export Contract (aurex/surface_visual_projection.py):
   all 5 hooks disabled/ABSENT_HOOK_ONLY, strict Decimal strings, canonical SHA-256 seal,
   adversarial rejection of floats/bools/lock tampering/external URLs/UNKNOWN->VERIFIED.
4. Read-only HTTP endpoint (/api/imperium/obsidian-mirror-export): live loopback checks
   when openpyxl is available (cleanly skipped on stdlib-only sandbox, matching V26).
5. Repository & Governance Locks: frozen HEAD af90d67, aurex/ 172/172 manifest match,
   _DISPATER_WEB_ALLOWLIST 3 keys, CAPABILITY_SPECS 10 entries, zero external URLs/CDNs/fonts.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    OBSIDIAN_MIRROR_EXPORT_SCHEMA,
    OFFLINE_ADAPTER_HOOKS_SCHEMA,
    build_obsidian_mirror_export,
    build_offline_adapter_hooks,
    validate_obsidian_mirror_export,
)

HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
SERVER_PATH = ROOT / "aurex" / "surface_visual_server.py"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
CAP_PATH = ROOT / "aurex" / "audit_oss_capabilities.py"
SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Expected inline <script> block in demo/dispater_surface_visual.html"
    return m.group(1)


def _sample_scene() -> dict[str, Any]:
    return {
        "intake_reconstruction": {
            "employees": [
                {
                    "employee_id": "EMP-101",
                    "display_name": "SYNTHETIC_ONE",
                    "compliance_status": "EXPIRED_HOLD",
                    "total_regular_hours": "38.50",
                    "total_overtime_hours": "0.00",
                    "total_paid_hours": "38.50",
                    "total_paid_labor_usd": "1347.50",
                    "hold_flags": ["EXPIRED_HOLD"],
                },
                {
                    "employee_id": "EMP-102",
                    "display_name": "SYNTHETIC_TWO",
                    "compliance_status": "UNKNOWN_COMPLIANCE_HOLD",
                    "total_regular_hours": "40.00",
                    "total_overtime_hours": "6.25",
                    "total_paid_hours": "46.25",
                    "total_paid_labor_usd": "1975.13",
                    "hold_flags": [],
                },
            ],
            "equipment": [
                {
                    "asset_id": "EQ-DOT-01",
                    "asset_class": "TRUCK_DOT",
                    "compliance_status": "MISSING_EVIDENCE_HOLD",
                }
            ],
            "cross_csv_discrepancies": [
                {
                    "discrepancy_id": "DISC-01",
                    "subject_id": "EMP-102",
                    "code": "HOURS_MISMATCH_HOLD",
                }
            ],
        }
    }


def test_v27_html_4d_playback_and_node_harness() -> None:
    html = HTML_PATH.read_text("utf-8")
    for token in (
        'id="obsidian-mode-group"',
        'data-obsidian-mode="3D"',
        'data-obsidian-mode="3.75D"',
        'data-obsidian-mode="4D"',
        'id="btn-obsidian-play"',
        'id="obsidian-time-readout"',
        "OBSIDIAN_MIRROR_4D",
        "startObsidianPlayback",
        "stopObsidianPlayback",
        "applyObsidianStep",
        "setObsidianViewMode",
    ):
        assert token in html, f"Missing V27 4D token: {token}"

    # Ensure zero external URLs/CDNs/fonts (only W3C SVG XML namespace literal permitted).
    scrubbed = html.replace(SVG_NS_LITERAL, "")
    assert not EXTERNAL_URL_RE.search(scrubbed), "External URL found in demo/dispater_surface_visual.html"
    assert "innerHTML" not in html[html.find("OBSIDIAN_LAYER_SEQUENCE") : html.find("function getReplaySteps(")]

    node = shutil.which("node")
    assert node is not None, "node is required to validate inline JavaScript"
    js = _extract_inline_script(html)
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write(js)
        js_path = Path(tf.name)
    try:
        chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, f"node --check failed:\n{chk.stderr}"
    finally:
        js_path.unlink(missing_ok=True)

    # Extract pure V27 helpers and execute behavioral harness in Node.
    start_marker = "const OBSIDIAN_LAYER_SEQUENCE = Object.freeze("
    end_marker = "function getReplaySteps(scene)"
    s_idx = js.index(start_marker)
    e_idx = js.index(end_marker)
    snippet = js[s_idx:e_idx]
    replay_fn_start = js.index("function getReplaySteps(scene)")
    replay_fn_end = js.index("function setReplayStage(idx)")
    replay_snippet = js[replay_fn_start:replay_fn_end]

    harness = f"""
const elements = new Map();
function mkEl(id) {{
  if (!elements.has(id)) {{
    const attrs = new Map();
    const classes = new Set();
    elements.set(id, {{
      id,
      value: '3',
      disabled: false,
      textContent: '',
      dataset: {{}},
      setAttribute(k, v) {{ attrs.set(k, String(v)); }},
      getAttribute(k) {{ return attrs.get(k); }},
      classList: {{
        toggle(c, on) {{ if (on) classes.add(c); else classes.delete(c); }},
        contains(c) {{ return classes.has(c); }}
      }}
    }});
  }}
  return elements.get(id);
}}
const modeBtns = ['3D', '3.75D', '4D'].map(m => {{
  const b = mkEl('mode-' + m);
  b.dataset.obsidianMode = m;
  return b;
}});
const stageBtns = [0, 1, 2, 3].map(i => {{
  const b = mkEl('stage-' + i);
  b.dataset.step = String(i);
  return b;
}});
global.document = {{
  hidden: false,
  getElementById: (id) => mkEl(id),
  querySelectorAll: (sel) => {{
    if (sel.includes('obsidian-mode-group')) return modeBtns;
    if (sel.includes('stage-btns')) return stageBtns;
    return [];
  }}
}};
let presetCalls = 0;
global.applyPreset = () => {{ presetCalls += 1; }};
global.prefersReducedMotion = () => true;
global.scheduleRender = () => {{}};
global.state = {{
  scene: {{ transitions: {{ replay_scrubber: {{ steps: [{{index:0}},{{index:1}},{{index:2}},{{index:3}}] }} }} }},
  obsidianMode: '3D',
  obsidianPlaying: false,
  obsidianTimer: null,
  obsidianStepIdx: 3,
  obsidianAnchorCamera: null,
  stageIndex: 3,
  activeLayers: new Set(['intake', 'audit', 'gate', 'surface']),
  yaw: 0.5, pitch: 0.4, zoom: 1.5, target: [1, 2, 3], panX: 12, panY: -8,
  dirty: false
}};
{replay_snippet}
{snippet}

// 1. Toggle modes 3D -> 3.75D -> 4D without moving camera
setObsidianViewMode('3.75D');
if (state.obsidianMode !== '3.75D') throw new Error('3.75D mode failed');
setObsidianViewMode('4D');
if (state.obsidianMode !== '4D') throw new Error('4D mode failed');

// 2. Step t0 -> t1 -> t2 -> t3 with anchored camera (zero applyPreset calls)
state.obsidianAnchorCamera = {{ yaw: 0.5, pitch: 0.4, zoom: 1.5, target: [1, 2, 3], panX: 12, panY: -8 }};
const observed = [];
for (let i = 0; i < 4; i++) {{
  applyObsidianStep(i);
  observed.push([...state.activeLayers].join(','));
  if (state.zoom !== 1.5 || state.panX !== 12 || state.panY !== -8 || state.target[0] !== 1) {{
    throw new Error('Camera drifted during obsidian step ' + i);
  }}
}}
if (presetCalls !== 0) throw new Error('applyPreset must never be called during 4D playback');

// 3. Convergence Hub exact integer-hundredths math (no float rounding drift)
const hub = computeConvergenceHubSummary({json.dumps(_sample_scene()["intake_reconstruction"])});
if (hub.totals.regularHours !== '78.50') throw new Error('regHours=' + hub.totals.regularHours);
if (hub.totals.overtimeHours !== '6.25') throw new Error('otHours=' + hub.totals.overtimeHours);
if (hub.totals.paidHours !== '84.75') throw new Error('paidHours=' + hub.totals.paidHours);
if (hub.totals.paidLaborUsd !== '3322.63') throw new Error('paidUsd=' + hub.totals.paidLaborUsd);
if (hub.approachingOt.length !== 1 || hub.approachingOt[0].employee_id !== 'EMP-101') {{
  throw new Error('approachingOt mismatch');
}}
if (hub.alerts.length !== 3) throw new Error('alerts=' + hub.alerts.length);
if (parseExactHundredths(12.34) !== null || parseExactHundredths(true) !== null) {{
  throw new Error('float/bool must be rejected by parseExactHundredths');
}}

// 4. Fail-closed on Self-REA scene (no replay_scrubber)
state.scene = {{ schema: 'sax.os.rea_visual_scene.v1', tandem_teardown_frames: [1,2,3,4,5] }};
startObsidianPlayback();
if (state.obsidianPlaying !== false) throw new Error('Play must stay stopped on Self-REA without scrubber');
if (mkEl('btn-obsidian-play').disabled !== true) throw new Error('Play button must be disabled without scrubber');

console.log(JSON.stringify({{ ok: true, observed, presetCalls, totals: hub.totals }}));
"""
    res = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"Node V27 harness failed:\n{res.stderr}\n{res.stdout}"
    data = json.loads(res.stdout.strip())
    assert data["ok"] is True
    assert data["presetCalls"] == 0
    assert data["observed"] == [
        "intake",
        "intake,audit",
        "intake,audit,gate",
        "intake,audit,gate,surface",
    ]


def test_v27_convergence_hub_dom_structure() -> None:
    html = HTML_PATH.read_text("utf-8")
    for token in (
        "v27-hub",
        "btn-export-obsidian-json",
        "obsidian-export-status",
        "Convergence Hub",
        "Approaching OT",
        "Overtime / Paid Totals",
        "Pattern & HOLD Alerts",
        "HEURISTIC_ADVISORY_ONLY",
        "/api/imperium/obsidian-mirror-export",
    ):
        assert token in html, f"Missing Convergence Hub token: {token}"


def test_v27_offline_adapter_hooks_contract() -> None:
    hooks = build_offline_adapter_hooks()
    assert hooks["schema"] == OFFLINE_ADAPTER_HOOKS_SCHEMA
    assert hooks["upstream_integrated"] is False
    assert hooks["cdn_allowed"] is False
    assert hooks["execution_authority"] == "NONE"
    by_id = {item["id"]: item for item in hooks["adapters"]}
    expected_ids = {"graphology_sigma", "3d_force_graph", "ruptures", "stumpy", "outlines"}
    assert set(by_id.keys()) == expected_ids
    for aid, item in by_id.items():
        assert item["enabled"] is False, aid
        assert item["status"] == "ABSENT_HOOK_ONLY", aid
        assert item["upstream_integrated"] is False, aid
        assert item["install_on_chromebook"] is False, aid
        assert item["cdn_allowed"] is False, aid
        assert item["execution_authority"] == "NONE", aid
        assert item["layer"] in ("intake", "audit", "gate", "surface"), aid
    assert by_id["outlines"]["live_inference"] == "HOLD"


def test_v27_json_only_export_schema_and_adversarial_validation() -> None:
    payload = build_obsidian_mirror_export(
        _sample_scene(),
        dataset="mesa_october",
        as_of_date="2026-10-15",
        selected_id="intake:employee:EMP-101",
        view_mode="4D",
    )
    ok, errs = validate_obsidian_mirror_export(payload)
    assert ok is True, f"Expected valid export, got errors: {errs}"
    assert payload["schema"] == OBSIDIAN_MIRROR_EXPORT_SCHEMA
    assert payload["contract_mode"] == "JSON_ONLY_HANDOFF"
    assert payload["active_view_mode"] == "4D"
    assert payload["governance_locks"]["PRODUCTION"] == "HOLD"
    assert payload["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
    assert payload["governance_locks"]["LIVE_INFERENCE"] == "HOLD"
    assert payload["governance_locks"]["MNEMOSYNE_TIER2"] == "LOCKED"
    assert payload["governance_locks"]["STATUS"] == "ADVISORY_ONLY"

    hub = payload["convergence_hub"]
    assert hub["pii_display_names_omitted"] is True
    for row in hub["employee_compliance"]["rows"]:
        assert "display_name" not in row
    assert "SYNTHETIC_ONE" not in json.dumps(hub)
    assert "SYNTHETIC_TWO" not in json.dumps(hub)
    assert hub["overtime_totals"]["total_regular_hours"] == "78.50"
    assert hub["overtime_totals"]["total_overtime_hours"] == "6.25"
    assert hub["overtime_totals"]["total_paid_hours"] == "84.75"
    assert hub["overtime_totals"]["total_paid_labor_usd"] == "3322.63"
    assert hub["approaching_overtime"]["count"] == 1
    assert hub["approaching_overtime"]["rows"][0]["employee_id"] == "EMP-101"
    assert hub["approaching_overtime"]["rows"][0]["headroom_to_40_hours"] == "1.50"
    assert hub["employee_compliance"]["hold_count"] == 1
    assert hub["employee_compliance"]["unknown_count"] == 1
    assert hub["pattern_alerts"]["count"] == 3

    # Adversarial cases: every tamper must fail closed.
    bad_float = copy.deepcopy(payload)
    bad_float["convergence_hub"]["overtime_totals"]["total_paid_labor_usd"] = 3322.63
    ok_f, errs_f = validate_obsidian_mirror_export(bad_float)
    assert ok_f is False and any("invalid_decimal_string" in e for e in errs_f)

    bad_bool = copy.deepcopy(payload)
    bad_bool["convergence_hub"]["overtime_totals"]["total_overtime_hours"] = True
    ok_b, errs_b = validate_obsidian_mirror_export(bad_bool)
    assert ok_b is False and any("invalid_decimal_string" in e for e in errs_b)

    bad_lock = copy.deepcopy(payload)
    bad_lock["governance_locks"]["LIVE_INFERENCE"] = "ACTIVE"
    ok_l, errs_l = validate_obsidian_mirror_export(bad_lock)
    assert ok_l is False and "lock_violation:LIVE_INFERENCE" in errs_l

    bad_tier2 = copy.deepcopy(payload)
    bad_tier2["governance_locks"]["MNEMOSYNE_TIER2"] = "UNLOCKED"
    ok_t, errs_t = validate_obsidian_mirror_export(bad_tier2)
    assert ok_t is False and "lock_violation:MNEMOSYNE_TIER2" in errs_t

    bad_url = copy.deepcopy(payload)
    bad_url["selected_id"] = "https://evil.example/payload"
    ok_u, errs_u = validate_obsidian_mirror_export(bad_url)
    assert ok_u is False and "external_url_forbidden" in errs_u

    bad_sha = copy.deepcopy(payload)
    bad_sha["dataset"] = "tampered"
    ok_s, errs_s = validate_obsidian_mirror_export(bad_sha)
    assert ok_s is False and "export_sha256_mismatch" in errs_s

    bad_unknown = copy.deepcopy(payload)
    bad_unknown["convergence_hub"]["employee_compliance"]["rows"][1]["evidence_state"] = "VERIFIED"
    ok_k, errs_k = validate_obsidian_mirror_export(bad_unknown)
    assert ok_k is False and any("unknown_promoted_to_verified" in e for e in errs_k)

    bad_adapter = copy.deepcopy(payload)
    bad_adapter["adapter_hooks"]["adapters"][0]["enabled"] = True
    ok_a, errs_a = validate_obsidian_mirror_export(bad_adapter)
    assert ok_a is False and any("adapter_must_be_disabled" in e for e in errs_a)


def test_v27_locks_manifest_allowlist_and_capabilities() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
    approved = set(manifest["approved_modules"])
    actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py")}
    assert len(approved) == 172
    assert len(actual) == 172
    assert actual == approved, f"added={sorted(actual - approved)} missing={sorted(approved - actual)}"

    # _DISPATER_WEB_ALLOWLIST strictly 3 keys
    srv_tree = ast.parse(SERVER_PATH.read_text("utf-8"))
    allowlist_keys: set[str] | None = None
    for node in ast.walk(srv_tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            if isinstance(node.value, ast.Call) and node.value.args and isinstance(node.value.args[0], ast.Set):
                allowlist_keys = {ast.literal_eval(e) for e in node.value.args[0].elts}
    assert allowlist_keys == {
        "scene-contract.mjs",
        "imperium-graph-engine.mjs",
        "renderer-adapter.mjs",
    }

    # CAPABILITY_SPECS strictly 10 entries
    cap_tree = ast.parse(CAP_PATH.read_text("utf-8"))
    cap_count: int | None = None
    for node in ast.walk(cap_tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "CAPABILITY_SPECS":
            if isinstance(node.value, ast.Tuple):
                cap_count = len(node.value.elts)
    assert cap_count == 10

    # Frozen HEAD check
    head = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert head == "af90d67", f"Expected frozen HEAD af90d67, got {head}"


def test_v27_live_loopback_http_export_route() -> None:
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        print("V27_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE")
        return

    from http.server import ThreadingHTTPServer
    from aurex.surface_visual_server import make_visual_handler

    handler_cls = make_visual_handler(target_root=ROOT)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        time.sleep(0.05)
        url = f"http://127.0.0.1:{port}/api/imperium/obsidian-mirror-export?dataset=mesa_october&view_mode=4D"
        with urllib.request.urlopen(url, timeout=10) as resp:
            assert resp.status == 200
            raw = resp.read().decode("utf-8")
            sha_hdr = resp.headers.get("X-Export-SHA256")
        data = json.loads(raw)
        ok, errs = validate_obsidian_mirror_export(data)
        assert ok is True, errs
        assert sha_hdr == data["export_sha256"]

        # POST must return 405
        req = urllib.request.Request(url, data=b"{}", method="POST")
        try:
            urllib.request.urlopen(req, timeout=10)
            raise AssertionError("Expected 405 on POST")
        except urllib.error.HTTPError as exc:
            assert exc.code == 405

        # Invalid view_mode must return 400
        bad_url = f"http://127.0.0.1:{port}/api/imperium/obsidian-mirror-export?view_mode=9D"
        try:
            urllib.request.urlopen(bad_url, timeout=10)
            raise AssertionError("Expected 400 on invalid view_mode")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # scene-contract must advertise disabled obsidian_mirror_adapters
        sc_url = f"http://127.0.0.1:{port}/api/imperium/scene-contract"
        with urllib.request.urlopen(sc_url, timeout=10) as resp:
            sc = json.loads(resp.read().decode("utf-8"))
        assert sc["obsidian_mirror_adapters"]["enabled"] is False
        assert len(sc["obsidian_mirror_adapters"]["ids"]) == 5
        print("V27_LIVE_HTTP_SERVER=PASS")
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    tests = [
        test_v27_html_4d_playback_and_node_harness,
        test_v27_convergence_hub_dom_structure,
        test_v27_offline_adapter_hooks_contract,
        test_v27_json_only_export_schema_and_adversarial_validation,
        test_v27_locks_manifest_allowlist_and_capabilities,
        test_v27_live_loopback_http_export_route,
    ]
    start = time.monotonic()
    for fn in tests:
        fn()
    elapsed = time.monotonic() - start
    print(f"V27_OBSIDIAN_MIRROR_SUITE=PASS {len(tests)}/{len(tests)} in {elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
