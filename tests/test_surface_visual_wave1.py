"""Track B Wave I visual intelligence qualification tests (B1-B5)."""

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

from aurex.surface_otel import LocalOTelCollector
from aurex.surface_visual_projection import build_imperium_graph_projection
from aurex.surface_visual_server import _CSP, _CSP_LOCAL_VENDOR, create_visual_server

ROOT = Path(__file__).resolve().parents[1]
VENDOR_DIR = ROOT / "vendor"
VERIFIED_MANIFEST = VENDOR_DIR / "VERIFIED_VENDOR_MANIFEST.json"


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


def _http(port: int, method: str, path: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_b1_pinned_vendor_assets_hashes_licenses_and_no_eval() -> None:
    manifest = json.loads(VERIFIED_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["cdn_allowed"] is False
    assert manifest["unsafe_eval_allowed"] is False
    assert len(manifest["entries"]) == 2
    ids = {e["id"] for e in manifest["entries"]}
    assert ids == {"cytoscape", "elkjs"}
    for entry in manifest["entries"]:
        asset_path = VENDOR_DIR / entry["filename"]
        assert asset_path.is_file() and not asset_path.is_symlink()
        raw = asset_path.read_bytes()
        assert len(raw) == entry["bytes"] <= entry["max_bytes"]
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
        assert entry["runtime_dependencies"] == {}
        lic_path = ROOT / entry["license_file"]
        assert lic_path.is_file()
        text = raw.decode("utf-8", errors="ignore")
        assert len(re.findall(r"\beval\s*\(", text)) == 0
        assert len(re.findall(r"\bnew\s+Function\s*\(", text)) == 0


def test_b1_opt_in_vendor_serving_csp_and_tamper_rejection(tmp_path: Path) -> None:
    # Default server stays DEFAULT_INLINE_ONLY without vendor assets
    with _local_server() as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP
        assert _http(port, "GET", "/vendor/cytoscape.min.js")[0] == 404

    # Opt-in verified vendor mount enables _CSP_LOCAL_VENDOR (no unsafe-eval, no CDN)
    with _local_server(vendor_dir=VENDOR_DIR, vendor_manifest_path=VERIFIED_MANIFEST) as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP_LOCAL_VENDOR
        assert "unsafe-eval" not in hdrs["content-security-policy"]

        code, vhdrs, body = _http(port, "GET", "/vendor/cytoscape.min.js")
        assert code == 200
        assert "javascript" in vhdrs["content-type"]
        assert len(body) == 443591

        code, vhdrs, body = _http(port, "GET", "/vendor/elk.bundled.js")
        assert code == 200
        assert "javascript" in vhdrs["content-type"]
        assert len(body) == 1649276

        assert _http(port, "GET", "/vendor/../pyproject.toml")[0] == 400
        assert _http(port, "GET", "/vendor/unlisted.js")[0] == 404

    # Tampered copy triggers 422
    tdir = tmp_path / "vendor"
    tdir.mkdir()
    src_copy = tdir / "cytoscape.min.js"
    orig = (VENDOR_DIR / "cytoscape.min.js").read_bytes()
    src_copy.write_bytes(orig[:-1] + (b"X" if orig[-1:] != b"X" else b"Y"))
    with _local_server(vendor_dir=tdir, vendor_manifest_path=VERIFIED_MANIFEST) as port:
        assert _http(port, "GET", "/vendor/cytoscape.min.js")[0] == 422


def test_b2_b3_b5_real_node_elk_and_cytoscape_execution_on_live_projection(tmp_path: Path) -> None:
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    collector = LocalOTelCollector()
    with collector.span(
        "synthetic.ok",
        attributes={
            "component": "auesklis",
            "layer": "gate",
            "product": "VALEXII",
            "operation": "synthetic.ok",
            "status": "OK",
            "synthetic": True,
        },
    ):
        pass
    proj = build_imperium_graph_projection(ROOT, otel_collector=collector)
    collector.shutdown()

    assert proj["telemetry_summary"]["span_count"] == 1
    assert proj["financial_subgraph_meta"]["synthetic_only"] is True
    assert proj["financial_subgraph_meta"]["financial_authority"] == "NONE"
    assert set(proj["financial_subgraph_meta"]["datasets_loaded"]) == {"mesa_october", "mesa_revised"}
    assert proj["sarif_summary"]["schema_validated"] is True
    assert proj["sarif_summary"]["confirmed_vulnerability_count"] == 0
    assert proj["assurance_summary"]["compliance_claimed"] is False

    proj_file = tmp_path / "graph_projection.json"
    proj_file.write_text(json.dumps(proj), encoding="utf-8")

    proc = subprocess.run(
        ["node", str(ROOT / "scripts/verify_visual_wave1.mjs"), str(proj_file)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness failed: {proc.stderr}\n{proc.stdout}"
    receipt = json.loads(proc.stdout)
    assert receipt["elkjs"]["upstream_executed"] is True
    assert receipt["elkjs"]["deterministic_match"] is True
    assert receipt["elkjs"]["fallback_engine"] == "CANVAS2D_FALLBACK"
    assert receipt["elkjs"]["collapsed_positioned_count"] < receipt["elkjs"]["positioned_count"]
    assert receipt["cytoscape"]["upstream_executed"] is True
    assert receipt["cytoscape"]["version"] == "3.35.1"
    assert receipt["cytoscape"]["observed_edges"] > 0
    assert receipt["cytoscape"]["inferred_edges"] > 0
    assert receipt["cytoscape"]["fallback_engine"] == "CANVAS2D_FALLBACK"
    assert "BROWSER_UNOBSERVED" in receipt["qualification_labels"]


def test_b4_live_wave1_http_routes_and_guards() -> None:
    collector = LocalOTelCollector()
    with collector.span(
        "synthetic.ok",
        attributes={
            "component": "dispater",
            "layer": "audit",
            "product": "DISPATER",
            "operation": "dispater.reconcile",
            "status": "RECONCILED_EXACT_CENTS",
            "reconciled": True,
            "synthetic": True,
        },
    ):
        pass
    try:
        with _local_server(otel_collector=collector) as port:
            for route in (
                "/api/imperium/sarif-summary",
                "/api/imperium/assurance-summary",
                "/api/imperium/graph-projection",
            ):
                code, hdrs, body = _http(port, "GET", route)
                assert code == 200, f"{route} returned {code}: {body!r}"
                assert hdrs["cache-control"] == "no-store"
                assert hdrs["x-content-type-options"] == "nosniff"
                assert hdrs["x-frame-options"] == "DENY"
                assert "default-src 'none'" in hdrs["content-security-policy"]
                assert _http(port, "POST", route)[0] == 405
                assert _http(port, "GET", route, headers={"Host": "evil.example"})[0] == 403

            proj = json.loads(_http(port, "GET", "/api/imperium/graph-projection")[2].decode("utf-8"))
            assert proj["renderer_default"] == "CANVAS2D_ORTHOGRAPHIC"
            assert proj["telemetry_summary"]["span_count"] == 1
            assert proj["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
            assert proj["governance_locks"]["INDEPENDENT_ACCEPTANCE"] == "HOLD"
    finally:
        collector.shutdown()


def test_b5_html_surfaces_wave1_hooks_safe_dom_and_node_syntax() -> None:
    from tests.test_gate_url_boundary import assert_no_external_urls

    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        html = (ROOT / rel).read_text(encoding="utf-8")
        assert "/api/imperium/otel-summary" in html
        assert "/api/imperium/sarif-summary" in html
        assert "/api/imperium/assurance-summary" in html
        assert "caplab-wave1-telemetry" in html
        assert "innerHTML" not in html
        assert "outerHTML" not in html
        assert "insertAdjacentHTML" not in html
        assert "backdrop-filter" not in html
        assert "shadowBlur" not in html
        assert_no_external_urls(html, rel)
        assert "prefers-reduced-motion" in html
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
        for sc in scripts:
            with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                tf.write(sc)
                tp = Path(tf.name)
            try:
                proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                assert proc.returncode == 0, f"{rel} JS syntax error: {proc.stderr}"
            finally:
                tp.unlink(missing_ok=True)
