"""V29 — Operation Obsidian Apex verification suite (stdlib + pytest compatible).

Covers:
1. vendor/VERIFIED_VENDOR_MANIFEST.json exact SHA-256 digests, byte sizes, licenses,
   cdn_allowed=false, unsafe_eval_allowed=false, and presence of all 6 local assets.
2. Local /vendor/ HTTP serving on loopback with strict allowlist, CSS & JS content types,
   CSP style-src/script-src 'self' (zero unsafe-eval, zero CDN), traversal rejection (400),
   unlisted rejection (404), method guard (405), and SHA-256 tamper rejection (422).
3. Zero external CDN/network URLs (only W3C SVG XML namespace literal permitted), zero
   decorative CSS gradients, zero floating pill buttons, and valid inline JS syntax
   (node --check) on demo/dispater_surface_visual.html.
4. Three.js WebGL viewport + Canvas2D fallback toggle + semantic materials + raycast
   picking + anchored 4D camera, Apache ECharts 6.1 Sankey & OT/compliance bar hooks,
   uPlot 4D temporal telemetry strip, and AbortController fetch guard hooks.
5. Preserved V26/V27/V28 DOM IDs and contracts, _DISPATER_WEB_ALLOWLIST strictly 3 keys,
   governance locks (PRODUCTION=HOLD, FINANCIAL_AUTHORITY=NONE, COMPLIANCE_AUTHORITY=NONE,
   LIVE_INFERENCE=HOLD, MNEMOSYNE_TIER2=LOCKED), frozen HEAD af90d67, and aurex/ 172/172 lock.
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
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

VENDOR_DIR = ROOT / "vendor"
VERIFIED_MANIFEST = VENDOR_DIR / "VERIFIED_VENDOR_MANIFEST.json"
VISUAL_HTML = ROOT / "demo" / "dispater_surface_visual.html"
SERVER_PY = ROOT / "aurex" / "surface_visual_server.py"
AUREX_MANIFEST = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"

SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")
GRADIENT_RE = re.compile(r"(?i)(?:linear|radial|conic)-gradient\s*\(")

EXPECTED_VENDOR_IDS = {"cytoscape", "elkjs", "three", "echarts", "uplot-js", "uplot-css"}
EXPECTED_WEB_ALLOWLIST = {
    "scene-contract.mjs",
    "imperium-graph-engine.mjs",
    "renderer-adapter.mjs",
}


def _try_import_server():
    try:
        from aurex import surface_visual_server as mod
        return mod
    except ModuleNotFoundError as exc:
        if exc.name == "openpyxl":
            return None
        raise


@contextmanager
def _local_server(server_mod: Any, **kwargs: Any):
    server = server_mod.create_visual_server(port=0, **kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _http(port: int, method: str, path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _extract_inline_script(html: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, "Expected inline <script> block in demo/dispater_surface_visual.html"
    return m.group(1)


def test_v29_vendor_manifest_hashes_and_constraints() -> None:
    manifest = json.loads(VERIFIED_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["cdn_allowed"] is False
    assert manifest["unsafe_eval_allowed"] is False
    entries = manifest["entries"]
    assert isinstance(entries, list)
    ids = {e["id"] for e in entries}
    assert ids == EXPECTED_VENDOR_IDS, f"Unexpected vendor ids: {sorted(ids)}"

    for entry in entries:
        assert entry["enabled"] is True
        assert entry["runtime_dependencies"] == {}
        assert entry["eval_count"] == 0
        if entry["id"] == "echarts":
            assert entry["new_function_count"] == 1
        else:
            assert entry["new_function_count"] == 0
        asset = VENDOR_DIR / entry["filename"]
        assert asset.is_file() and not asset.is_symlink(), f"Missing vendor file: {asset}"
        raw = asset.read_bytes()
        assert len(raw) == entry["bytes"] <= entry["max_bytes"]
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"], f"SHA-256 mismatch for {entry['filename']}"


def test_v29_local_vendor_http_serving_and_security() -> None:
    src = SERVER_PY.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(SERVER_PY))
    allowlist_keys: set[str] | None = None
    csp_local: str | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            assert isinstance(node.value, ast.Call) and len(node.value.args) == 1
            val = ast.literal_eval(node.value.args[0])
            allowlist_keys = set(val)
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "_CSP_LOCAL_VENDOR":
                    csp_local = ast.literal_eval(node.value)
    assert allowlist_keys == EXPECTED_WEB_ALLOWLIST, f"Unexpected _DISPATER_WEB_ALLOWLIST: {allowlist_keys}"
    assert len(allowlist_keys) == 3
    assert csp_local is not None
    assert "script-src 'unsafe-inline' 'self'" in csp_local
    assert "style-src 'unsafe-inline' 'self'" in csp_local
    assert "unsafe-eval" not in csp_local
    assert "http://" not in csp_local and "https://" not in csp_local
    assert 'text/css; charset=utf-8' in src
    assert '_DISPATER_WEB_FILENAME_RE' in src
    assert 'js|mjs|css' in src

    srv = _try_import_server()
    if srv is None:
        print("V29_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE")
        return

    # Default create_visual_server() stays DEFAULT_INLINE_ONLY
    with _local_server(srv) as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == srv._CSP
        assert _http(port, "GET", "/vendor/three.module.min.js")[0] == 404
        assert _http(port, "GET", "/vendor/uPlot.min.css")[0] == 404

    # Mounted verified local vendor serves JS & CSS safely with strict CSP
    with _local_server(srv, vendor_dir=VENDOR_DIR, vendor_manifest_path=VERIFIED_MANIFEST) as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        csp = hdrs["content-security-policy"]
        assert csp == srv._CSP_LOCAL_VENDOR
        assert "script-src 'unsafe-inline' 'self'" in csp
        assert "style-src 'unsafe-inline' 'self'" in csp
        assert "unsafe-eval" not in csp
        assert "http://" not in csp and "https://" not in csp

        for fname, expected_ct, expected_len in (
            ("three.module.min.js", "application/javascript", 685408),
            ("echarts.min.js", "application/javascript", 1121883),
            ("uPlot.iife.min.js", "application/javascript", 51081),
            ("uPlot.min.css", "text/css", 1857),
        ):
            code, vhdrs, body = _http(port, "GET", f"/vendor/{fname}")
            assert code == 200, f"GET /vendor/{fname} returned {code}"
            assert expected_ct in vhdrs["content-type"], f"Bad Content-Type for {fname}: {vhdrs['content-type']}"
            assert vhdrs["x-content-type-options"] == "nosniff"
            assert vhdrs["cache-control"] == "no-store"
            assert len(body) == expected_len

        # Traversal, unlisted, and method guards
        assert _http(port, "GET", "/vendor/../pyproject.toml")[0] == 400
        assert _http(port, "GET", "/vendor/%2e%2e/pyproject.toml")[0] == 400
        assert _http(port, "GET", "/vendor/not_allowlisted.js")[0] == 404
        assert _http(port, "GET", "/vendor/not_allowlisted.css")[0] == 404
        assert _http(port, "POST", "/vendor/uPlot.min.css")[0] == 405
        # /dispater-web/ must still reject CSS filenames
        assert _http(port, "GET", "/dispater-web/uPlot.min.css")[0] == 400

    # Tampered vendor CSS triggers 422
    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        orig = (VENDOR_DIR / "uPlot.min.css").read_bytes()
        (tdir / "uPlot.min.css").write_bytes(orig + b"\n/* tampered */\n")
        with _local_server(srv, vendor_dir=tdir, vendor_manifest_path=VERIFIED_MANIFEST) as port:
            assert _http(port, "GET", "/vendor/uPlot.min.css")[0] == 422


def test_v29_zero_external_urls_and_node_check() -> None:
    html = VISUAL_HTML.read_text(encoding="utf-8")
    scrubbed = html.replace(SVG_NS_LITERAL, "")
    assert not EXTERNAL_URL_RE.search(scrubbed), "External URL detected in dispater_surface_visual.html"
    assert not GRADIENT_RE.search(html), "Decorative CSS gradient detected in dispater_surface_visual.html"
    assert "border-radius:999px" not in html, "Floating pill border-radius detected"

    # Only local /vendor/ refs are loaded
    for ref in (
        'href="/vendor/uPlot.min.css"',
        'src="/vendor/echarts.min.js"',
        'src="/vendor/uPlot.iife.min.js"',
        "import('/vendor/three.module.min.js')",
    ):
        assert ref in html, f"Missing local vendor reference: {ref}"

    node = shutil.which("node")
    assert node is not None, "node is required for inline JS syntax verification"
    js = _extract_inline_script(html)
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write(js)
        js_path = Path(tf.name)
    try:
        chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, f"node --check failed:\n{chk.stderr}"
    finally:
        js_path.unlink(missing_ok=True)


def test_v29_threejs_echarts_uplot_and_fetch_guard_hooks() -> None:
    html = VISUAL_HTML.read_text(encoding="utf-8")
    for hook in (
        'id="stage-webgl"',
        'id="stage"',
        'id="renderer-toggle-group"',
        'id="btn-render-webgl"',
        'id="btn-render-canvas2d"',
        "initWebGLRenderer",
        "fallbackToCanvas2D",
        "webglcontextlost",
        "MeshStandardMaterial",
        "EdgesGeometry",
        "GridHelper",
        "webglRaycastPick",
        "0x22c55e",
        "0xf59e0b",
        "0xef4444",
        "0x38bdf8",
        "0x64748b",
        "sankeyBox.id = 'echarts-sankey'",
        "otBarBox.id = 'echarts-ot-bar'",
        "renderConvergenceECharts",
        "disposeConvergenceECharts",
        "type: 'sankey'",
        "id=\"uplot-telemetry-strip\"",
        "id=\"uplot-spark-mount\"",
        "computeTemporalTelemetrySeries",
        "renderUPlotTelemetryStrip",
        "isAbortLikeError",
        "fetchSceneJson",
        "signal.aborted",
    ):
        assert hook in html, f"Missing V29 hook: {hook}"


def test_v29_preserved_v26_v28_contracts_and_repo_locks() -> None:
    html = VISUAL_HTML.read_text(encoding="utf-8")
    for hook in (
        'id="obsidian-mode-group"',
        'id="btn-obsidian-play"',
        'id="obsidian-time-readout"',
        'id="stage-btns"',
        'id="replay-range"',
        'id="stage-legend"',
        'id="emet-gov-bar"',
        'id="xaeli-orb-btn"',
        'id="xaeli-drawer"',
        'id="xaeli-model-sel"',
        'id="slice-inset"',
        'id="btn-flow"',
        "btn-export-obsidian-json",
        "v27-hub",
        "startObsidianPlayback",
        "applyObsidianStep",
        "setObsidianViewMode",
        "openOwnerFlowInspector",
    ):
        assert hook in html, f"Missing preserved V26-V28 hook: {hook}"

    # Governance locks intact in server health source (and live /api/health when openpyxl exists)
    server_src = SERVER_PY.read_text(encoding="utf-8")
    for lock_tok in (
        '"production": "HOLD"',
        '"financial_authority": "NONE"',
        '"compliance_authority": "NONE"',
        '"live_inference": "HOLD"',
        '"mnemosyne_tier2": "LOCKED"',
    ):
        assert lock_tok in server_src, f"Missing governance lock in server: {lock_tok}"

    srv = _try_import_server()
    if srv is not None:
        assert len(srv._DISPATER_WEB_ALLOWLIST) == 3
        assert set(srv._DISPATER_WEB_ALLOWLIST) == EXPECTED_WEB_ALLOWLIST
        with _local_server(srv) as port:
            code, _, body = _http(port, "GET", "/api/health")
            assert code == 200
            health = json.loads(body)
            assert health["production"] == "HOLD"
            assert health["financial_authority"] == "NONE"
            assert health["compliance_authority"] == "NONE"
            assert health["live_inference"] == "HOLD"
            assert health["mnemosyne_tier2"] == "LOCKED"

    # Frozen HEAD af90d67
    head = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert head == "af90d67", f"Expected frozen HEAD af90d67, got {head}"

    # aurex/ strictly 172/172 manifest match
    manifest = json.loads(AUREX_MANIFEST.read_text(encoding="utf-8"))
    approved = set(manifest["approved_modules"])
    actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py")}
    assert len(approved) == 172
    assert len(actual) == 172
    assert actual == approved, f"added={sorted(actual - approved)} missing={sorted(approved - actual)}"


def main() -> int:
    tests = [
        test_v29_vendor_manifest_hashes_and_constraints,
        test_v29_local_vendor_http_serving_and_security,
        test_v29_zero_external_urls_and_node_check,
        test_v29_threejs_echarts_uplot_and_fetch_guard_hooks,
        test_v29_preserved_v26_v28_contracts_and_repo_locks,
    ]
    start = time.monotonic()
    for fn in tests:
        fn()
    elapsed = time.monotonic() - start
    print(f"V29_OBSIDIAN_APEX_SUITE=PASS {len(tests)}/{len(tests)} in {elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
