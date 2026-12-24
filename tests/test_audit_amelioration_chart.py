"""Tests for Amelioration intelligence chart and IMPERIUM 3-scale visual endpoints."""

from __future__ import annotations

import http.client
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from aurex.audit_amelioration_chart import (
    AMELIORATION_CHART_SCHEMA,
    REQUIRED_CHART_DIMENSIONS,
    build_amelioration_chart,
    topological_repair_order,
)
from aurex.surface_visual_server import create_visual_server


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


def test_topological_repair_order_and_cycle_detection() -> None:
    order, has_cycle = topological_repair_order(
        ["A", "B", "C"],
        [("A", "B"), ("B", "C")],
    )
    assert has_cycle is False
    assert order == ["A", "B", "C"]

    _, has_cycle_2 = topological_repair_order(
        ["A", "B"],
        [("A", "B"), ("B", "A")],
    )
    assert has_cycle_2 is True


def test_amelioration_chart_contract_and_governance() -> None:
    chart = build_amelioration_chart()
    assert chart["schema"] == AMELIORATION_CHART_SCHEMA
    assert tuple(chart["nodes"].keys()) == REQUIRED_CHART_DIMENSIONS
    assert chart["nodes"]["dependencies"]["acyclic_verified"] is True
    assert chart["nodes"]["independent_acceptance"]["status"] == "HOLD"
    assert chart["nodes"]["independent_acceptance"]["self_witness_forbidden"] is True
    assert chart["deferred_commercial_workstreams"]["seo_and_advertising"]["status"] == "DEFERRED_OUT_OF_SCOPE"
    assert chart["deferred_commercial_workstreams"]["seo_and_advertising"]["initiated"] is False
    assert chart["governance"]["PRODUCTION"] == "HOLD"
    assert chart["governance"]["FINANCIAL_AUTHORITY"] == "NONE"
    assert chart["governance"]["PAID_FALLBACK"] == "OFF"
    assert len(chart["chart_sha256"]) == 64

    # Deterministic across repeated calls
    chart_2 = build_amelioration_chart()
    assert chart["chart_sha256"] == chart_2["chart_sha256"]


def test_visual_scales_and_amelioration_routes_and_guards() -> None:
    with _local_server() as port:
        code, hdrs, body = _http(port, "GET", "/api/imperium/visual-scales")
        assert code == 200
        assert hdrs["cache-control"] == "no-store"
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        data = json.loads(body)
        assert data["renderer_default"] == "CANVAS2D_ORTHOGRAPHIC"
        assert data["threejs_webgl_implemented"] is False
        assert data["actual_upstream_integrations"] == []
        assert data["cdn_allowed"] is False
        assert data["unsafe_eval_allowed"] is False
        assert set(data["scales"].keys()) == {"MACRO", "MESO", "MICRO"}
        asset_ids = {a["id"] for a in data["asset_matrix"]}
        assert {"equipment-models", "three", "cytoscape", "d3", "elkjs"}.issubset(asset_ids)
        assert data["external_asset_pipeline"]["blender"]["status"] == "HOLD_EXTERNAL_DELL_PIPELINE"
        assert _http(port, "POST", "/api/imperium/visual-scales")[0] == 405
        assert _http(port, "GET", "/api/imperium/visual-scales", headers={"Host": "evil.example"})[0] == 403

        code, hdrs, body = _http(port, "GET", "/api/audit/amelioration-chart")
        assert code == 200
        assert hdrs["cache-control"] == "no-store"
        chart = json.loads(body)
        assert chart["schema"] == AMELIORATION_CHART_SCHEMA
        assert chart["governance"]["INDEPENDENT_ACCEPTANCE"] == "HOLD"
        assert _http(port, "POST", "/api/audit/amelioration-chart")[0] == 405
        assert _http(port, "GET", "/api/audit/amelioration-chart", headers={"Origin": "http://evil.example"})[0] == 403


def test_html_demos_include_3_scale_and_amelioration_hooks() -> None:
    root = Path(__file__).resolve().parents[1]
    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        html = (root / rel).read_text(encoding="utf-8")
        assert 'id="caplab-scales"' in html
        assert 'id="caplab-amelioration"' in html
        assert "/api/imperium/visual-scales" in html
        assert "/api/audit/amelioration-chart" in html
        assert "scale-btn-macro" in html
        assert "scale-btn-meso" in html
        assert "scale-btn-micro" in html
