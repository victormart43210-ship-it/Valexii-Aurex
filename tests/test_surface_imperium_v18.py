"""V18 Operation Imperium — Visual intelligence, security, fallback & a11y test suite.

Follows ARCHITECTURE.md 4-layer naming (`intake`, `audit`, `gate`, `surface`).
100% visual scope; preserves FINANCIAL_AUTHORITY=NONE | PRODUCTION=HOLD | LIVE_INFERENCE=HOLD.
"""

from __future__ import annotations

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

from aurex.surface_visual_server import _CSP, _CSP_LOCAL_VENDOR, create_visual_server
from tests.test_gate_url_boundary import assert_no_external_urls

ROOT = Path(__file__).resolve().parents[1]
MAIN_HTML = ROOT / "demo" / "dispater_surface_visual.html"
TEARDOWN_HTML = ROOT / "demo" / "sax_os_3d_teardown.html"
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


def _http(port: int, method: str, path: str) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_v18_node_canonical_scene_contract_benchmarks_and_guards() -> None:
    if not shutil.which("node"):
        pytest.skip("node unavailable")
    proc = subprocess.run(
        ["node", str(ROOT / "scripts" / "verify_imperium_v18.mjs")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"V18 Node harness failed:\n{proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["all_checks_passed"] is True
    assert data["browser_status"] == "BROWSER_UNOBSERVED"
    assert all(data["checks"].values()), f"Failed checks: {data['checks']}"
    assert data["canonical_spec"]["hard_budgets"]["max_visible_nodes_incl_groups"] == 500
    assert data["canonical_spec"]["hard_budgets"]["max_visible_edges"] == 1500
    assert data["canonical_spec"]["hard_budgets"]["max_dpr"] == 2
    assert data["canonical_spec"]["hard_budgets"]["idle_raf_allowed"] is False
    assert data["benchmarks"]["50_150"]["cytoscape_nodes"] <= 50
    assert data["benchmarks"]["150_450"]["cytoscape_nodes"] <= 150
    assert data["benchmarks"]["500_1500"]["cytoscape_nodes"] <= 500
    assert data["benchmarks"]["500_1500"]["cytoscape_edges"] <= 1500


def test_v18_html_visual_upgrades_safe_dom_no_idle_raf_and_syntax() -> None:
    html = MAIN_HTML.read_text(encoding="utf-8")
    # V18 structural visual upgrades present
    for marker in (
        "imp-ctx-chip-bar",
        "imp-crosswalk-chip",
        "zoom-tier-badge",
        "imp-hierarchy-strip",
        "imp-replay-slider",
        "imp-delta-seal",
        "imp-model-grid",
        "impSvgEl",
        "setImperiumContext",
        "syncCrosswalkSelected",
        "contextlost",
        "activeTouchPointers",
        "placedLabelBoxes",
        "FINANCIAL LEDGER PLANE",
        "MODEL PATHWAY LATTICE",
        "GOVERNANCE HOLD PERIMETER",
        "AMELIORATION GHOST DECK",
        "Qwen3 Q8",
        "ReasonGraph Q4",
        "Router LoRA",
        "TLDR LoRA",
    ):
        assert marker in html, f"Missing V18 visual marker: {marker}"

    # All 6 contexts wired
    for ctx in ("business", "financial", "rea", "model", "governance", "amelioration"):
        assert f'data-ctx="{ctx}"' in html
        assert f'data-context="{ctx}"' in html

    # Strict security / CSP / performance invariants preserved
    for path in (MAIN_HTML, TEARDOWN_HTML):
        text = path.read_text(encoding="utf-8")
        assert "innerHTML" not in text
        assert "outerHTML" not in text
        assert "insertAdjacentHTML" not in text
        assert "backdrop-filter" not in text
        assert "shadowBlur" not in text
        assert_no_external_urls(text, path.name)
        assert "eval(" not in text
        assert "new Function(" not in text
        assert "prefers-reduced-motion" in text
        assert "prefers-contrast:more" in text
        assert "forced-colors:active" in text

        scripts = re.findall(r"<script[^>]*>(.*?)</script>", text, re.S | re.I)
        assert scripts
        if shutil.which("node"):
            for sc in scripts:
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                    tf.write(sc)
                    tp = Path(tf.name)
                try:
                    proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                    assert proc.returncode == 0, f"{path.name} JS syntax error: {proc.stderr}"
                finally:
                    tp.unlink(missing_ok=True)


def test_v18_loopback_http_visual_endpoints_preserve_authority_and_ghost_zero() -> None:
    with _local_server() as port:
        code, hdrs, body = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP
        assert "zoom-tier-badge" in body

        mm = json.loads(_http(port, "GET", "/api/imperium/mind-map")[2])
        assert len(mm["branches"]) == 9
        assert mm["financial_authority"] == "NONE"

        rep_early = json.loads(_http(port, "GET", "/api/imperium/historical-replay?as_of=2026-10-15")[2])
        rep_late = json.loads(_http(port, "GET", "/api/imperium/historical-replay?as_of=2026-11-30")[2])
        assert rep_early["bitemporal_enforced"] is True
        assert rep_early["late_ingested_not_yet_known_count"] > 0
        assert rep_late["visible_event_count"] >= rep_early["visible_event_count"]

        gh = json.loads(_http(port, "GET", "/api/imperium/predictive-amelioration")[2])
        assert gh["ghost_financial_delta_usd"] == "0.00"
        assert gh["confirmed_recovery_usd"] == "0.00"
        assert gh["financial_authority"] == "NONE"

        mi = json.loads(_http(port, "GET", "/api/imperium/model-intelligence")[2])
        assert mi["idle_animation"] is False
        assert mi["counts"]["models_executing_genuine_inference"] == 0
        assert mi["live_inference"] == "HOLD"

    with _local_server(vendor_dir=VENDOR_DIR, vendor_manifest_path=VERIFIED_MANIFEST) as port:
        code, hdrs, _ = _http(port, "GET", "/")
        assert code == 200
        assert hdrs["content-security-policy"] == _CSP_LOCAL_VENDOR
        assert "unsafe-eval" not in hdrs["content-security-policy"]
