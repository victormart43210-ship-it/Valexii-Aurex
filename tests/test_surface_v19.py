"""Surface V19 (Aether) — Canonical contract, adapter, layout cache & server hardening tests.

Follows ARCHITECTURE.md 4-layer naming (`intake`, `audit`, `gate`, `surface`).
Preserves FINANCIAL_AUTHORITY=NONE | PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | BROWSER_UNOBSERVED.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from aurex.surface_visual_server import _API_CSP, _CSP, _HANDLER_SOCKET_TIMEOUT_SECONDS, create_visual_server
from tests.test_gate_url_boundary import SVG_XML_NAMESPACE, assert_no_external_urls

ROOT = Path(__file__).resolve().parents[1]
MAIN_HTML = ROOT / "demo" / "dispater_surface_visual.html"
TEARDOWN_HTML = ROOT / "demo" / "sax_os_3d_teardown.html"


@contextmanager
def _local_server(**kwargs: Any):
    server = create_visual_server(port=0, **kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _http(port: int, method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_v19_node_adapter_world_cache_and_html_parity() -> None:
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    proc = subprocess.run(
        ["node", str(ROOT / "scripts" / "verify_surface_v19.mjs")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"V19 Node harness failed:\n{proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["all_checks_passed"] is True
    assert data["browser_status"] == "BROWSER_UNOBSERVED"
    assert data["threejs_status"] == "RESOURCE_HOLD_FOR_DELL"
    assert all(data["checks"].values())
    assert data["cache_benchmark_50_150"]["warm_cache_ms"] < data["cache_benchmark_50_150"]["cold_elk_ms"]


def test_v19_html_clean_svg_namespace_and_js_syntax() -> None:
    for path in (MAIN_HTML, TEARDOWN_HTML):
        text = path.read_text(encoding="utf-8")
        assert_no_external_urls(text, path.name)
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function(", "backdrop-filter", "shadowBlur"):
            assert bad not in text, f"Forbidden token {bad!r} in {path.name}"
        if shutil.which("node"):
            for sc in re.findall(r"<script[^>]*>(.*?)</script>", text, re.S | re.I):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                    tf.write(sc)
                    tp = Path(tf.name)
                try:
                    proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                    assert proc.returncode == 0, f"{path.name} JS syntax error: {proc.stderr}"
                finally:
                    tp.unlink(missing_ok=True)
    main_html = MAIN_HTML.read_text(encoding="utf-8")
    assert SVG_XML_NAMESPACE in main_html
    assert "/api/imperium/scene-contract" in main_html
    assert "imp-exploded-toggle" in main_html
    assert "imp-district-search" in main_html
    assert "imp-renderer-chip" in main_html


def test_v19_scene_contract_endpoint_and_allowlisted_modules() -> None:
    assert _HANDLER_SOCKET_TIMEOUT_SECONDS > 0
    with _local_server() as port:
        # Default HTML CSP remains strict and unchanged
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP

        # Canonical scene contract endpoint
        code, hdrs, body = _http(port, "GET", "/api/imperium/scene-contract")
        assert code == 200
        assert hdrs["content-security-policy"] == _API_CSP
        spec = json.loads(body)
        assert spec["schema"] == "valexii.surface.canonical_scene_contract.v1"
        assert len(spec["contexts"]) == 6
        assert len(spec["districts"]) == 9
        assert spec["renderer_profiles"]["THREEJS_WEBGL2"] == "RESOURCE_HOLD_FOR_DELL"
        assert spec["governance_locks"]["financial_authority"] == "NONE"
        assert spec["governance_locks"]["live_inference"] == "HOLD"
        assert spec["browser_status"] == "BROWSER_UNOBSERVED"
        assert spec["cdn_allowed"] is False
        assert spec["unsafe_eval_allowed"] is False
        assert spec["excluded_modules"]["equipment-models.mjs"] == "EXCLUDED_ABSENT_THREE_DEP"
        assert set(spec["modules"].keys()) == {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"}

        # POST rejected with 405
        code, hdrs, _ = _http(port, "POST", "/api/imperium/scene-contract")
        assert code == 405
        assert hdrs.get("allow") == "GET"

        # Allowlisted module served with exact SHA-256 header
        for mname, meta in spec["modules"].items():
            code, hdrs, mbody = _http(port, "GET", f"/dispater-web/{mname}")
            assert code == 200
            assert hdrs["content-security-policy"] == _API_CSP
            actual_sha = hashlib.sha256(mbody.encode("utf-8")).hexdigest()
            assert hdrs["x-module-sha256"] == meta["sha256"] == actual_sha

        # Excluded module and traversal attempts blocked
        assert _http(port, "GET", "/dispater-web/equipment-models.mjs")[0] == 404
        assert _http(port, "GET", "/dispater-web/..%2fpyproject.toml")[0] == 400
        assert _http(port, "GET", "/dispater-web/unknown.mjs")[0] == 404
        assert _http(port, "POST", "/dispater-web/scene-contract.mjs")[0] == 405
