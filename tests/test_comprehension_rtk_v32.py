"""Verification suite for MNEMOSYNE ELITE_002 — Operation Clarity Engine (V32).

Stdlib-runnable (`python3 -W always tests/test_comprehension_rtk_v32.py`) and pytest-compatible.
Verifies:
- All 5 university comprehension models:
  a) Souffle-style (Univ. of Sydney) Minimal Proof Trees
  b) W3C PROV-DM (Univ. of Southampton) Causal Lineage
  c) bupaR-style (Hasselt Univ.) Directly-Follows Process Map
  d) Zeno-style (CMU) Cohort Slicer with exact Decimal candidate exposure totals
  e) Vega-Lite v5 (Univ. of Washington) Declarative Chart Spec with ZERO external URLs
- Pure Decimal / integer-cents arithmetic (recursive zero-float enforcement)
- Governance locks: PRODUCTION=HOLD, FINANCIAL_AUTHORITY=NONE, COMPLIANCE_AUTHORITY=NONE,
  LIVE_INFERENCE=HOLD, MNEMOSYNE_TIER2=LOCKED, ADVISORY_ONLY, RECOVERY=$0.00
- Unix CLI `scripts/dispater_explain_unix.py` formats (json|jsonl|summary), stderr diagnostics,
  and POSIX exit codes (0=clean, 2=candidate_hold_present, 1=error)
- `/api/imperium/explain-workbench` route (AST security checks + live loopback HTTP test skipping
  cleanly when openpyxl is absent)
- Vendor SHA-256 parity for `vendor/redux-toolkit.umd.min.js` (@reduxjs/toolkit 1.9.7, MIT)
- `node --check` on the single inline `<script>` block + Node VM harness verifying real
  `window.RTK.configureStore`, 3 slices, 30-entry `actionLog` ring-buffer cap, and clean reset
- Zero external URLs in HTML/CSS/JS, zero `.innerHTML`, 172/172 `aurex/` lock, 3-key allowlist
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    COMPREHENSION_ADAPTER_HOOKS_SCHEMA,
    EXPLAIN_WORKBENCH_SCHEMA,
    VEGA_LITE_LOCAL_SCHEMA_ID,
    build_comprehension_adapter_hooks,
    build_explain_workbench,
)

EXTERNAL_URL_RE = re.compile(r"https?://[^\s\"'<>)]+")
GRADIENT_RE = re.compile(r"(?:linear|radial|conic)-gradient\s*\(", re.I)
SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
RTK_FILENAME = "redux-toolkit.umd.min.js"
RTK_EXPECTED_SHA256 = "41ee4300c27775de11f96ecdaa825c7d73ff77440313692ea036e8dc4c531335"
RTK_EXPECTED_BYTES = 43093


def _assert_no_floats(obj: Any, path: str = "$") -> None:
    if isinstance(obj, float):
        raise AssertionError(f"Forbidden float detected at {path}: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_no_floats(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_floats(item, f"{path}[{idx}]")


def _sample_scene() -> dict[str, Any]:
    return {
        "source_filename": "mesa_october.xlsx",
        "scene_sha256": "a" * 64,
        "entities": [
            {
                "id": "intake:ticket:FT-4208",
                "layer": "intake",
                "entity_type": "TICKET",
                "label": "FT-4208",
            },
            {
                "id": "audit:finding:F-UNBILLED-1",
                "layer": "intake",
                "entity_type": "FINDING",
                "inspector": {
                    "subject": "Unbilled Ticket FT-4208",
                    "code": "UNBILLED_JOB",
                    "exposure_class": "UNBILLED",
                    "exposure_usd": "4500.00",
                    "rule_id": "RULE:UNBILLED_JOB_V1",
                    "source_filename": "mesa_october.xlsx",
                    "source_sha256": "b" * 64,
                    "cell_ref": "Tickets!D12",
                    "hold_state": "HOLD",
                },
            },
            {
                "id": "audit:finding:F-DUP-1",
                "layer": "audit",
                "entity_type": "FINDING",
                "inspector": {
                    "subject": "Disguised Duplicate INV-8001-B",
                    "code": "DISGUISED_DUPLICATE",
                    "exposure_class": "DUPLICATE",
                    "exposure_usd": "6200.00",
                    "rule_id": "RULE:DUP_BLOCK_V1",
                    "source_filename": "mesa_october.xlsx",
                    "source_sha256": "c" * 64,
                    "cell_ref": "Invoices!F9",
                    "hold_state": "HOLD",
                },
            },
            {
                "id": "audit:finding:F-RATE-1",
                "layer": "audit",
                "entity_type": "FINDING",
                "inspector": {
                    "subject": "Rate Creep Line L-7",
                    "code": "RATE_CREEP",
                    "exposure_class": "OVERBILL",
                    "exposure_usd": "625.25",
                    "rule_id": "RULE:RATE_CREEP_V1",
                    "source_filename": "mesa_october.xlsx",
                    "source_sha256": "d" * 64,
                    "cell_ref": "Lines!G7",
                    "hold_state": "HOLD",
                },
            },
            {
                "id": "gate:hold:SPLIT-1",
                "layer": "gate",
                "entity_type": "GATE_HOLD",
                "hold_state": "HOLD",
                "inspector": {
                    "subject": "Threshold Split Cluster PO-555",
                    "code": "THRESHOLD_SPLIT",
                    "exposure_usd": "4850.00",
                    "rule_id": "RULE:SPLIT_CAP_V1",
                    "source_filename": "mesa_october.xlsx",
                    "source_sha256": "e" * 64,
                    "cell_ref": "Invoices!F18",
                    "hold_state": "HOLD",
                },
            },
            {
                "id": "surface:view:EXEC",
                "layer": "surface",
                "entity_type": "VIEW",
            },
        ],
        "filaments": [
            {"from": "intake:ticket:FT-4208", "to": "audit:finding:F-DUP-1"},
            {"from": "audit:finding:F-DUP-1", "to": "gate:hold:SPLIT-1"},
            {"from": "gate:hold:SPLIT-1", "to": "surface:view:EXEC"},
            # Deliberate bypass edge (intake -> gate)
            {"from": "intake:ticket:FT-4208", "to": "gate:hold:SPLIT-1"},
        ],
    }


def _clean_scene() -> dict[str, Any]:
    return {
        "source_filename": "clean_scene.xlsx",
        "scene_sha256": "1" * 64,
        "entities": [
            {"id": "intake:ticket:T-1", "layer": "intake", "entity_type": "TICKET"},
            {"id": "audit:check:A-1", "layer": "audit", "entity_type": "CHECK"},
            {"id": "gate:pass:G-1", "layer": "gate", "entity_type": "GATE"},
            {"id": "surface:view:S-1", "layer": "surface", "entity_type": "VIEW"},
        ],
        "filaments": [
            {"from": "intake:ticket:T-1", "to": "audit:check:A-1"},
            {"from": "audit:check:A-1", "to": "gate:pass:G-1"},
            {"from": "gate:pass:G-1", "to": "surface:view:S-1"},
        ],
    }


def test_v32_five_university_models_and_locks() -> None:
    wb = build_explain_workbench(_sample_scene(), dataset="mesa_october", as_of_date="2026-10-15")
    _assert_no_floats(wb)
    assert wb["schema"] == EXPLAIN_WORKBENCH_SCHEMA
    assert wb["status"] == "ADVISORY_ONLY"
    assert wb["hold_state"] == "HOLD"
    assert wb["candidate_hold_present"] is True
    assert wb["confirmed_recovery_usd"] == "0.00"
    assert wb["finding_count"] == 4
    # Exact integer cents: 4500.00 + 6200.00 + 625.25 + 4850.00 = 16175.25
    assert wb["total_candidate_exposure_cents"] == 1_617_525
    assert wb["total_candidate_exposure_usd"] == "16175.25"
    assert len(wb["workbench_sha256"]) == 64

    locks = wb["governance_locks"]
    assert locks["PRODUCTION"] == "HOLD"
    assert locks["FINANCIAL_AUTHORITY"] == "NONE"
    assert locks["COMPLIANCE_AUTHORITY"] == "NONE"
    assert locks["LIVE_INFERENCE"] == "HOLD"
    assert locks["MNEMOSYNE_TIER2"] == "LOCKED"
    assert locks["PERMITTED_EFFECT"] == "NONE"
    assert locks["STATUS"] == "ADVISORY_ONLY"

    # (a) Souffle-style Proof Trees
    trees = wb["models"]["souffle_proof_trees"]
    assert len(trees) == 4
    for t in trees:
        assert t["depth"] == 3
        assert t["root"]["kind"] == "DERIVED_HOLD"
        assert t["root"]["children"][0]["kind"] == "RULE_PREDICATE"
        assert t["root"]["children"][0]["children"][0]["kind"] == "EVIDENCE_FACT"
        assert "HOLD" in t["root"]["statement"]

    # (b) W3C PROV-DM Lineage
    prov = wb["models"]["prov_dm_lineage"]
    assert prov["model"] == "W3C_PROV_DM"
    assert prov["institution"] == "Univ. of Southampton"
    assert len(prov["chains"]) == 4
    for ch in prov["chains"]:
        assert len(ch["source_sha256"]) == 64
        rel_types = {r["type"] for r in ch["relations"]}
        assert {"prov:used", "prov:wasGeneratedBy", "prov:wasAssociatedWith", "prov:wasAttributedTo"} == rel_types

    # (c) bupaR-style Directly-Follows Process Map
    proc = wb["models"]["bupar_process_map"]
    assert proc["model"] == "BUPAR_DFG"
    assert proc["total_observed_transitions"] == 4
    statuses = {(b["path"], b["status"]) for b in proc["bottlenecks"]}
    assert ("intake -> gate", "BYPASSED_PATH") in statuses
    assert ("intake -> audit", "STALLED_HOLD") in statuses

    # (d) Zeno-style Cohort Slicer
    zeno = wb["models"]["zeno_cohort_slices"]
    assert zeno["total_candidate_exposure_cents"] == 1_617_525
    assert sum(s["candidate_exposure_cents"] for s in zeno["by_hold_reason"]) == 1_617_525
    assert sum(s["candidate_exposure_cents"] for s in zeno["by_entity_type"]) == 1_617_525
    assert sum(s["candidate_exposure_cents"] for s in zeno["by_severity"]) == 1_617_525
    assert {s["key"] for s in zeno["by_hold_reason"]} == {
        "unbilled_jobs",
        "disguised_duplicates",
        "rate_creep",
        "threshold_splits",
    }

    # (e) Vega-Lite v5 Declarative Spec (zero external URLs)
    vl = wb["models"]["vega_lite_spec"]
    assert vl["$schema"] == VEGA_LITE_LOCAL_SCHEMA_ID
    assert vl["schema_version"] == "v5"
    assert vl["external_schema_url"] is None
    assert vl["cdn_allowed"] is False
    assert vl["mark"]["type"] == "bar"
    assert len(vl["data"]["values"]) == 4
    assert not EXTERNAL_URL_RE.search(json.dumps(vl))

    # Offline adapter hooks (all disabled)
    hooks = build_comprehension_adapter_hooks()
    assert hooks["schema"] == COMPREHENSION_ADAPTER_HOOKS_SCHEMA
    assert hooks["enabled"] is False
    assert hooks["cdn_allowed"] is False
    assert [h["id"] for h in hooks["hooks"]] == ["souffle", "prov_dm", "bupar", "zeno", "vega_lite"]
    assert all(h["enabled"] is False and h["status"] == "ABSENT_HOOK_ONLY" for h in hooks["hooks"])

    # Clean scene produces zero holds
    wb_clean = build_explain_workbench(_clean_scene(), dataset="mesa_october")
    assert wb_clean["candidate_hold_present"] is False
    assert wb_clean["finding_count"] == 0
    assert wb_clean["total_candidate_exposure_cents"] == 0


def test_v32_unix_cli_formats_and_exit_codes() -> None:
    cli = ROOT / "scripts" / "dispater_explain_unix.py"
    assert cli.is_file()

    # Exit code 2 (candidate_hold_present) with json, jsonl, summary via stdin
    hold_json = json.dumps(_sample_scene())
    p_json = subprocess.run(
        [sys.executable, str(cli), "--dataset", "mesa_october", "--scene-json", "-", "--format", "json"],
        input=hold_json,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_json.returncode == 2, f"Expected exit 2, got {p_json.returncode}: {p_json.stderr}"
    parsed = json.loads(p_json.stdout)
    assert parsed["total_candidate_exposure_usd"] == "16175.25"
    assert "dispater-explain:" in p_json.stderr

    p_jsonl = subprocess.run(
        [sys.executable, str(cli), "--dataset", "mesa_october", "--scene-json", "-", "--format", "jsonl"],
        input=hold_json,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_jsonl.returncode == 2
    lines = [json.loads(line) for line in p_jsonl.stdout.splitlines() if line.strip()]
    rtypes = {row["record_type"] for row in lines}
    assert {"workbench_header", "souffle_proof_tree", "prov_dm_chain", "bupar_transition", "zeno_slice", "vega_lite_spec"}.issubset(rtypes)

    p_sum = subprocess.run(
        [sys.executable, str(cli), "--dataset", "mesa_october", "--scene-json", "-", "--format", "summary"],
        input=hold_json,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_sum.returncode == 2
    assert "Candidate Exposure: $16175.25" in p_sum.stdout
    assert "PRODUCTION=HOLD" in p_sum.stdout

    # Exit code 0 (clean)
    p_clean = subprocess.run(
        [sys.executable, str(cli), "--dataset", "mesa_october", "--scene-json", "-", "--format", "json"],
        input=json.dumps(_clean_scene()),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_clean.returncode == 0, f"Expected exit 0, got {p_clean.returncode}: {p_clean.stderr}"

    # Exit code 1 (error on invalid JSON / missing file)
    p_err = subprocess.run(
        [sys.executable, str(cli), "--scene-json", "-", "--format", "json"],
        input="{not valid json",
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert p_err.returncode == 1
    assert p_err.stdout == ""
    assert "failed to load scene" in p_err.stderr


def test_v32_vendor_rtk_manifest_and_server_route() -> None:
    rtk_path = ROOT / "vendor" / RTK_FILENAME
    assert rtk_path.is_file() and not rtk_path.is_symlink()
    raw = rtk_path.read_bytes()
    assert len(raw) == RTK_EXPECTED_BYTES
    assert hashlib.sha256(raw).hexdigest() == RTK_EXPECTED_SHA256

    vm = json.loads((ROOT / "vendor" / "VERIFIED_VENDOR_MANIFEST.json").read_text(encoding="utf-8"))
    assert vm["cdn_allowed"] is False
    assert vm["unsafe_eval_allowed"] is False
    matches = [e for e in vm["entries"] if e["id"] == "redux-toolkit"]
    assert len(matches) == 1
    entry = matches[0]
    assert entry["filename"] == RTK_FILENAME
    assert entry["version"] == "1.9.7"
    assert entry["spdx_license"] == "MIT"
    assert entry["sha256"] == RTK_EXPECTED_SHA256
    assert entry["bytes"] == RTK_EXPECTED_BYTES
    assert entry["eval_count"] == 0
    assert entry["new_function_count"] == 0
    assert entry["enabled"] is True

    # Verify _load_verified_vendor_allowlist admits redux-toolkit.umd.min.js (live import when openpyxl present)
    if importlib.util.find_spec("openpyxl") is not None:
        from aurex.surface_visual_server import _load_verified_vendor_allowlist

        allow = _load_verified_vendor_allowlist(ROOT / "vendor", ROOT / "vendor" / "VERIFIED_VENDOR_MANIFEST.json")
        assert RTK_FILENAME in allow
        assert allow[RTK_FILENAME]["sha256"] == RTK_EXPECTED_SHA256

    # Static AST checks on /api/imperium/explain-workbench route & locks
    srv_src = (ROOT / "aurex" / "surface_visual_server.py").read_text(encoding="utf-8")
    tree = ast.parse(srv_src)
    assert '"/api/imperium/explain-workbench"' in srv_src
    assert "build_explain_workbench" in srv_src
    assert "X-Export-SHA256" in srv_src
    assert "allow_nan=False" in srv_src
    assert "redux-toolkit.umd.min.js" in srv_src
    assert "comprehension_adapters" in srv_src
    # Confirm _VENDOR_FILENAME_RE accepts redux-toolkit.umd.min.js
    m_re = re.search(r'_VENDOR_FILENAME_RE\s*=\s*re\.compile\(r"([^"]+)"\)', srv_src)
    assert m_re is not None and re.fullmatch(m_re.group(1), RTK_FILENAME) is not None
    # Confirm route is inside _GET_ONLY_ROUTES (ensures 405 on POST/PUT/DELETE/PATCH/OPTIONS/HEAD)
    get_only_routes: set[str] | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_GET_ONLY_ROUTES":
            assert isinstance(node.value, ast.Call) and len(node.value.args) == 1
            get_only_routes = {elt.value for elt in node.value.args[0].elts if isinstance(elt, ast.Constant)}
    assert get_only_routes is not None and "/api/imperium/explain-workbench" in get_only_routes

    # Verify _DISPATER_WEB_ALLOWLIST strictly 3 keys
    allowlist_keys: set[str] | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            assert isinstance(node.value, ast.Call) and len(node.value.args) == 1
            allowlist_keys = {elt.value for elt in node.value.args[0].elts if isinstance(elt, ast.Constant)}
    assert allowlist_keys == {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"}


def test_v32_html_rtk_harness_zero_external_urls_and_node_check() -> None:
    html_path = ROOT / "demo" / "dispater_surface_visual.html"
    html = html_path.read_text(encoding="utf-8")

    # Zero external URLs (only W3C SVG XML namespace literal permitted)
    urls = sorted(set(EXTERNAL_URL_RE.findall(html)))
    assert urls == [SVG_NS_LITERAL], f"Unexpected URLs: {urls}"
    assert not GRADIENT_RE.search(html), "Decorative gradient detected"
    assert "border-radius:999px" not in html
    assert ".innerHTML" not in html
    assert 'src="/vendor/redux-toolkit.umd.min.js"' in html

    for token in (
        "v32-explain-card",
        "Explain This · 5-Model Clarity Drawer",
        "createDispaterRtkStore",
        "timelineSlice",
        "explainSlice",
        "workspaceSlice",
        "RTK_ACTION_LOG_LIMIT = 30",
        "/api/imperium/explain-workbench",
        "v32-rtk-trace-list",
        "Why is this on HOLD?",
        "W3C PROV-DM Causal Lineage",
        "Process Bottleneck Summary",
        "Zeno Cohort Slices",
        "Live Redux Action Trace",
    ):
        assert token in html, f"Missing HTML token: {token}"

    # Single inline <script> block + node --check
    scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    inline_js = scripts[0]
    node = shutil.which("node")
    assert node is not None, "node is required"
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write(inline_js)
        tmp_js = pathlib.Path(tf.name)
    try:
        chk = subprocess.run([node, "--check", str(tmp_js)], capture_output=True, text=True, timeout=15)
        assert chk.returncode == 0, f"node --check failed:\n{chk.stderr}"
    finally:
        tmp_js.unlink(missing_ok=True)

    # Extract createDispaterRtkStore and execute with REAL vendor/redux-toolkit.umd.min.js in Node VM
    start_marker = "const RTK_ACTION_LOG_LIMIT = 30;"
    end_marker = "const dispaterRtk = createDispaterRtkStore("
    s_idx = inline_js.index(start_marker)
    e_idx = inline_js.index(end_marker)
    rtk_factory_src = inline_js[s_idx:e_idx]
    vendor_rtk_path = (ROOT / "vendor" / RTK_FILENAME).as_posix()

    harness = f"""
const fs = require('fs');
const vm = require('vm');
const rtkCode = fs.readFileSync({json.dumps(vendor_rtk_path)}, 'utf8');
const ctx = {{ console, Date, Number, String, Boolean, Array, Object, Math, setTimeout, clearTimeout }};
ctx.globalThis = ctx;
ctx.self = ctx;
ctx.window = ctx;
vm.runInNewContext(rtkCode, ctx);
if (!ctx.RTK || typeof ctx.RTK.configureStore !== 'function') {{
  throw new Error('window.RTK.configureStore missing');
}}
vm.runInNewContext({json.dumps(rtk_factory_src)}, ctx);
const bundle = ctx.createDispaterRtkStore(ctx.RTK);
if (bundle.engine !== 'RTK_1_9_7') throw new Error('Expected RTK_1_9_7, got ' + bundle.engine);

const st0 = bundle.store.getState();
if (st0.timeline.cameraAnchored !== true) throw new Error('cameraAnchored must default true');
if (st0.workspace.dataset !== 'mesa_october') throw new Error('default dataset mismatch');

bundle.store.dispatch(bundle.actions.timeline.setViewMode('4D'));
bundle.store.dispatch(bundle.actions.timeline.setPlaying(true));
bundle.store.dispatch(bundle.actions.explain.selectFinding('audit:finding:F-1'));
bundle.store.dispatch(bundle.actions.explain.setSliceFilter('hold_reason:unbilled_jobs'));
bundle.store.dispatch(bundle.actions.workspace.setError('boom'));
bundle.store.dispatch(bundle.actions.workspace.switchDataset('mesa_revised'));
bundle.store.dispatch(bundle.actions.explain.resetExplain());

const st1 = bundle.store.getState();
if (st1.timeline.viewMode !== '4D' || !st1.timeline.playing || !st1.timeline.cameraAnchored) {{
  throw new Error('timelineSlice transition failed');
}}
if (st1.workspace.dataset !== 'mesa_revised' || st1.workspace.error !== null || !st1.workspace.loading) {{
  throw new Error('workspaceSlice reset on switch failed');
}}
if (st1.explain.selectedFindingId !== null || st1.explain.activeSliceFilter !== 'all') {{
  throw new Error('explainSlice reset failed');
}}

for (let i = 0; i < 45; i++) {{
  bundle.store.dispatch(bundle.actions.timeline.setStageIndex(i % 4));
}}
const st2 = bundle.store.getState();
if (st2.timeline.actionLog.length !== 30) {{
  throw new Error('Expected actionLog cap of 30, got ' + st2.timeline.actionLog.length);
}}
console.log('RTK_HARNESS_PASS:' + bundle.engine + ':log=' + st2.timeline.actionLog.length);
"""
    res = subprocess.run([node, "-e", harness], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, f"RTK Node harness failed:\n{res.stderr}\n{res.stdout}"
    assert "RTK_HARNESS_PASS:RTK_1_9_7:log=30" in res.stdout


def test_v32_aurex_172_module_lock() -> None:
    manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
    actual = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
    assert len(actual) == 172
    assert actual == sorted(manifest["approved_modules"])


def test_v32_live_loopback_http_explain_workbench() -> None:
    if importlib.util.find_spec("openpyxl") is None:
        print("V32_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE")
        return

    from aurex.surface_visual_server import create_visual_server

    server = create_visual_server(
        port=0,
        vendor_dir=ROOT / "vendor",
        vendor_manifest_path=ROOT / "vendor" / "VERIFIED_VENDOR_MANIFEST.json",
    )
    port = server.server_port
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        # GET /api/imperium/explain-workbench
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/imperium/explain-workbench?dataset=mesa_october", timeout=10) as resp:
            assert resp.status == 200
            assert len(resp.headers.get("X-Export-SHA256", "")) == 64
            body = json.loads(resp.read().decode("utf-8"))
            assert body["schema"] == EXPLAIN_WORKBENCH_SCHEMA
            assert body["confirmed_recovery_usd"] == "0.00"
            assert not EXTERNAL_URL_RE.search(json.dumps(body["models"]["vega_lite_spec"]))

        # GET /vendor/redux-toolkit.umd.min.js
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/vendor/{RTK_FILENAME}", timeout=10) as resp:
            assert resp.status == 200
            data = resp.read()
            assert hashlib.sha256(data).hexdigest() == RTK_EXPECTED_SHA256

        # HPP duplicate dataset param -> 400
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/imperium/explain-workbench?dataset=mesa_october&dataset=mesa_revised", timeout=10)
            raise AssertionError("Expected HTTP 400 on HPP")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # POST -> 405
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/imperium/explain-workbench", method="POST", data=b"{}")
        try:
            urllib.request.urlopen(req, timeout=10)
            raise AssertionError("Expected HTTP 405 on POST")
        except urllib.error.HTTPError as exc:
            assert exc.code == 405

        print("V32_LIVE_HTTP_SERVER=PASS")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    tests = [
        test_v32_five_university_models_and_locks,
        test_v32_unix_cli_formats_and_exit_codes,
        test_v32_vendor_rtk_manifest_and_server_route,
        test_v32_html_rtk_harness_zero_external_urls_and_node_check,
        test_v32_aurex_172_module_lock,
        test_v32_live_loopback_http_explain_workbench,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"ALL V32 TESTS PASSED: {len(tests)}/{len(tests)}")
