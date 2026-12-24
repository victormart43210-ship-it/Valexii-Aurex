"""Tests for IMPERIUM offline visual upgrades, dual-profile CSP, vendor allowlist, and a11y."""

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

from aurex.surface_visual_server import _CSP, _CSP_LOCAL_VENDOR, create_visual_server

ROOT = Path(__file__).resolve().parents[1]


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


def _http(port: int, method: str, path: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_default_csp_preserved_and_canvas2d_default_honest() -> None:
    assert "'self'" not in _CSP.split("script-src", 1)[1].split(";", 1)[0]
    assert "unsafe-eval" not in _CSP
    assert "unsafe-eval" not in _CSP_LOCAL_VENDOR

    with _local_server() as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP

        code, hdrs, _ = _http(port, "GET", "/sax-os-3d-teardown")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP

        code, _, body = _http(port, "GET", "/api/health")
        assert code == 200
        health = json.loads(body)
        assert health["renderer"] == "CANVAS2D_ORTHOGRAPHIC"
        assert health["threejs_webgl_implemented"] is False
        assert health["optional_vendor_js_active"] is False
        assert health["csp_profile"] == "DEFAULT_INLINE_ONLY"


def test_continuity_summary_route_defaults_and_guards() -> None:
    with _local_server() as port:
        code, hdrs, body = _http(port, "GET", "/api/imperium/continuity-summary")
        assert code == 200
        assert hdrs["cache-control"] == "no-store"
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        data = json.loads(body)
        assert data["status"] == "NOT_INSTRUMENTED"
        assert data["quota_state"] == "UNKNOWN"
        assert data["handoff_policy"] == "HUMAN_APPROVAL_REQUIRED"
        assert data["paid_fallback"] == "OFF"
        assert data["production"] == "HOLD"
        assert data["authority"] == "NONE"
        assert data["financial_authority"] == "NONE"
        assert data["renderer_default"] == "CANVAS2D_ORTHOGRAPHIC"
        assert data["optional_vendor_status"] == "ABSENT_HOOK_ONLY"

        # Guards
        assert _http(port, "POST", "/api/imperium/continuity-summary")[0] == 405
        assert _http(port, "GET", "/api/imperium/continuity-summary", headers={"Host": "evil.example"})[0] == 403
        assert _http(port, "GET", "/api/imperium/continuity-summary", headers={"Origin": "http://evil.example"})[0] == 403


def test_vendor_route_allowlist_csp_profile_and_tamper_rejection(tmp_path: Path) -> None:
    # Default manifest must ship disabled with zero upstream integration claim
    default_manifest = json.loads((ROOT / "docs" / "surface" / "OPTIONAL_JS_MANIFEST.json").read_text("utf-8"))
    assert default_manifest["upstream_integrated"] is False
    assert default_manifest["cdn_allowed"] is False
    assert default_manifest["unsafe_eval_allowed"] is False
    assert all(e["enabled"] is False for e in default_manifest["entries"])

    # Default server denies arbitrary vendor lookups
    with _local_server() as port:
        assert _http(port, "GET", "/vendor/three.module.min.js")[0] == 404
        assert _http(port, "GET", "/vendor/../secret.js")[0] == 400
        assert _http(port, "POST", "/vendor/three.module.min.js")[0] == 405

    # Verified pinned vendor module enables LOCAL_VENDOR_SELF CSP only when explicitly mounted
    vdir = tmp_path / "vendor"
    vdir.mkdir()
    mod_file = vdir / "probe.mjs"
    content = b"export const PROBE_OK = true;\n"
    mod_file.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "cdn_allowed": False,
                "entries": [
                    {
                        "id": "probe",
                        "filename": "probe.mjs",
                        "sha256": digest,
                        "max_bytes": 1024,
                        "enabled": True,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with _local_server(vendor_dir=vdir, vendor_manifest_path=manifest_path) as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP_LOCAL_VENDOR
        assert "unsafe-eval" not in hdrs["content-security-policy"]

        code, vhdrs, vbody = _http(port, "GET", "/vendor/probe.mjs")
        assert code == 200
        assert "javascript" in vhdrs["content-type"]
        assert "PROBE_OK" in vbody
        assert _http(port, "GET", "/vendor/unlisted.mjs")[0] == 404

        # Tamper triggers 422
        mod_file.write_bytes(b"export const PROBE_OK = false;\n")
        assert _http(port, "GET", "/vendor/probe.mjs")[0] == 422


def test_html_accessibility_safety_and_node_syntax() -> None:
    from tests.test_gate_url_boundary import assert_no_external_urls

    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        html = (ROOT / rel).read_text(encoding="utf-8")
        assert 'class="skip-link"' in html
        assert "prefers-contrast:more" in html
        assert "forced-colors:active" in html
        assert "prefers-reduced-motion" in html
        assert 'id="caplab-continuity"' in html
        assert 'id="caplab-breadcrumb"' in html
        assert "/api/imperium/continuity-summary" in html
        assert "caplabTrapFocus" in html
        assert "innerHTML" not in html
        assert "outerHTML" not in html
        assert "insertAdjacentHTML" not in html
        assert "backdrop-filter" not in html
        assert "shadowBlur" not in html
        assert_no_external_urls(html, rel)

        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
        if shutil.which("node"):
            for sc in scripts:
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                    tf.write(sc)
                    tp = Path(tf.name)
                try:
                    proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                    assert proc.returncode == 0, f"{rel} JS syntax error: {proc.stderr}"
                finally:
                    tp.unlink(missing_ok=True)
