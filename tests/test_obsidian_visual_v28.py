"""V28 Lite — Operation Obsidian Visual Polish verification suite (stdlib + pytest compatible).

Covers:
1. Inline JS syntax validation (node --check) for both demo/dispater_surface_visual.html
   and demo/sax_os_3d_teardown.html.
2. Zero external URLs/CDNs/fonts (only W3C SVG XML namespace literal permitted) and zero
   decorative CSS gradients/floating pill buttons.
3. 2-row CSS Grid #bottom-bar dock invariants (Row 1 transport + horizontal stage track;
   Row 2 legend + EMET governance strip) synchronized across both surfaces.
4. Docked #xaeli-orb-btn inside <header id="top-bar"> and constrained #slice-inset
   (zero hardcoded bottom:56px clipping, preserved opening tag).
5. Matte obsidian design system tokens (#070B12, #0D131F, #162032, #1F2D45), strict
   5-state semantic color mapping (#22C55E, #F59E0B, #EF4444, #38BDF8, #64748B),
   tabular-nums enforcement, and unified shell parity.
6. Preserved V26/V27 IDs & JS hooks, frozen HEAD af90d67, and aurex/ 172/172 manifest lock.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VISUAL_HTML = ROOT / "demo" / "dispater_surface_visual.html"
TEARDOWN_HTML = ROOT / "demo" / "sax_os_3d_teardown.html"
MANIFEST_PATH = ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"

SVG_NS_LITERAL = "http://www.w3.org/2000/svg"
EXTERNAL_URL_RE = re.compile(r"(?i)\b(?:https?|wss?|ftp)://")
GRADIENT_RE = re.compile(r"(?i)(?:linear|radial|conic)-gradient\s*\(")

OBSIDIAN_TIERS = ("#070B12", "#0D131F", "#162032", "#1F2D45")
SEMANTIC_COLORS = ("#22C55E", "#F59E0B", "#EF4444", "#38BDF8", "#64748B")


def _extract_inline_script(html: str, label: str) -> str:
    m = re.search(r"<script>\s*(.*?)\s*</script>", html, flags=re.DOTALL)
    assert m is not None, f"Expected inline <script> block in {label}"
    return m.group(1)


def _extract_css_block(html: str, selector: str, label: str) -> str:
    pattern = re.escape(selector) + r"\s*\{([^}]*)\}"
    m = re.search(pattern, html, flags=re.DOTALL)
    assert m is not None, f"Missing CSS block for {selector} in {label}"
    return m.group(1)


def _extract_element(html: str, tag: str, elem_id: str, label: str) -> str:
    pattern = rf"<{tag}\b[^>]*\bid=\"{re.escape(elem_id)}\"[^>]*>.*?</{tag}>"
    m = re.search(pattern, html, flags=re.DOTALL)
    assert m is not None, f"Missing <{tag} id=\"{elem_id}\"> element in {label}"
    return m.group(0)


def test_v28_node_check_both_surfaces() -> None:
    node = shutil.which("node")
    assert node is not None, "node is required to validate inline JavaScript"
    for path in (VISUAL_HTML, TEARDOWN_HTML):
        html = path.read_text("utf-8")
        js = _extract_inline_script(html, path.name)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(js)
            js_path = Path(tf.name)
        try:
            chk = subprocess.run([node, "--check", str(js_path)], capture_output=True, text=True, check=False)
            assert chk.returncode == 0, f"node --check failed for {path.name}:\n{chk.stderr}"
        finally:
            js_path.unlink(missing_ok=True)


def test_v28_zero_external_urls_and_no_slop_gradients() -> None:
    for path in (VISUAL_HTML, TEARDOWN_HTML):
        html = path.read_text("utf-8")
        scrubbed = html.replace(SVG_NS_LITERAL, "")
        assert not EXTERNAL_URL_RE.search(scrubbed), f"External URL found in {path.name}"
        assert not GRADIENT_RE.search(html), f"Decorative CSS gradient found in {path.name}"
        assert "border-radius:999px" not in html, f"Floating pill border-radius:999px found in {path.name}"


def test_v28_two_row_bottom_dock_both_surfaces() -> None:
    # Main DISPATER surface
    v_html = VISUAL_HTML.read_text("utf-8")
    v_bot_css = _extract_css_block(v_html, "#bottom-bar", VISUAL_HTML.name)
    assert "display:grid" in v_bot_css
    assert "grid-template-rows:auto auto" in v_bot_css

    v_stage_css = _extract_css_block(v_html, ".stage-btns", VISUAL_HTML.name)
    assert "flex-wrap:nowrap" in v_stage_css
    assert "white-space:nowrap" in v_stage_css

    v_footer = _extract_element(v_html, "footer", "bottom-bar", VISUAL_HTML.name)
    row1_idx = v_footer.index('class="dock-row-transport"')
    row2_idx = v_footer.index('class="dock-row-meta"')
    assert row1_idx < row2_idx
    row1 = v_footer[row1_idx:row2_idx]
    row2 = v_footer[row2_idx:]

    for tok in (
        'id="obsidian-mode-group"',
        'data-obsidian-mode="3D"',
        'data-obsidian-mode="3.75D"',
        'data-obsidian-mode="4D"',
        'id="btn-obsidian-play"',
        'id="stage-btns"',
        'id="replay-range"',
        'id="obsidian-time-readout"',
    ):
        assert tok in row1, f"Missing Row 1 transport token: {tok}"

    assert "'->'" in v_html and "stage-sep" in v_html, "Expected horizontal '->' stage track separators"

    legend_idx = row2.index('id="stage-legend"')
    gov_idx = row2.index('id="emet-gov-bar"')
    assert legend_idx < gov_idx, "Expected legend on left and EMET governance strip on right"
    for tok in ("[OBS]", "[DRV]", "[HYP]", "[MISS]", "[QUAR]"):
        assert tok in row2[legend_idx:gov_idx], f"Missing legend token: {tok}"
    for tok in ("EMET", "PROD=", "HOLD", "FIN_AUTH=", "NONE", "COMP_AUTH=", "EFFECT=", "RECOVERY=", "$0.00"):
        assert tok in row2[gov_idx:], f"Missing governance token: {tok}"

    # 3D Teardown surface parity
    t_html = TEARDOWN_HTML.read_text("utf-8")
    t_bot_css = _extract_css_block(t_html, "#bottom-bar", TEARDOWN_HTML.name)
    assert "display:grid" in t_bot_css
    assert "grid-template-rows:auto auto" in t_bot_css

    t_footer = _extract_element(t_html, "footer", "bottom-bar", TEARDOWN_HTML.name)
    tr1_idx = t_footer.index('class="dock-row-transport"')
    tr2_idx = t_footer.index('class="dock-row-meta"')
    assert tr1_idx < tr2_idx
    t_row2 = t_footer[tr2_idx:]
    t_legend_idx = t_row2.index('id="stage-legend"')
    t_gov_idx = t_row2.index('id="emet-gov-bar"')
    assert t_legend_idx < t_gov_idx
    for tok in ("[OBS]", "[DRV]", "[HYP]", "[MISS]", "[QUAR]"):
        assert tok in t_row2[t_legend_idx:t_gov_idx]
    for tok in ("EMET", "PROD=", "HOLD", "FIN_AUTH=", "NONE", "COMP_AUTH=", "EFFECT=", "ZERO_EXEC"):
        assert tok in t_row2[t_gov_idx:]


def test_v28_docked_xaeli_and_constrained_slice_inset() -> None:
    html = VISUAL_HTML.read_text("utf-8")

    # XAELI control must live strictly inside <header id="top-bar">, never floating fixed
    header = _extract_element(html, "header", "top-bar", VISUAL_HTML.name)
    assert 'id="xaeli-orb-btn"' in header
    assert 'id="xaeli-orb-label"' in header
    assert 'id="xaeli-orb-dot"' in header
    assert html.count('id="xaeli-orb-btn"') == 1

    xaeli_btn_css = _extract_css_block(html, "#xaeli-orb-btn", VISUAL_HTML.name)
    assert "position:fixed" not in xaeli_btn_css
    assert "border-radius:999" not in xaeli_btn_css

    xaeli_drawer_css = _extract_css_block(html, "#xaeli-drawer", VISUAL_HTML.name)
    assert "bottom:calc(var(--bottombar-h) + 16px)" in xaeli_drawer_css

    # 2D slice inset must preserve required tag and dynamically clear #bottom-bar
    assert '<section id="slice-inset" class="hud bar"' in html
    slice_css = _extract_css_block(html, "#slice-inset", VISUAL_HTML.name)
    assert "bottom:56px" not in slice_css
    assert "bottom:calc(var(--bottombar-h) + 16px)" in slice_css
    assert "max-height:calc(100vh - var(--topbar-h) - var(--crumb-h) - var(--bottombar-h)" in slice_css


def test_v28_matte_tokens_semantic_colors_tabular_nums_and_parity() -> None:
    for path in (VISUAL_HTML, TEARDOWN_HTML):
        html = path.read_text("utf-8")
        for token in OBSIDIAN_TIERS:
            assert token in html, f"Missing obsidian tier token {token} in {path.name}"
        for color in SEMANTIC_COLORS:
            assert color in html, f"Missing semantic color {color} in {path.name}"

        top_css = _extract_css_block(html, "#top-bar", path.name)
        assert "padding:5px 10px" in top_css
        assert "min-height:40px" in top_css
        assert "border-top:2px solid" in top_css

        gov_css = _extract_css_block(html, "#emet-gov-bar", path.name)
        assert "font-variant-numeric:tabular-nums" in gov_css

        kv_dd_css = _extract_css_block(html, ".kv dd", path.name)
        assert "font-variant-numeric:tabular-nums" in kv_dd_css

        # Verify synchronized legend swatches use strict V28 semantic colors
        legend_html = _extract_element(html, "div", "stage-legend", path.name)
        assert "#22C55E" in legend_html  # [OBS]
        assert "#38BDF8" in legend_html  # [DRV]
        assert "#F59E0B" in legend_html  # [HYP] / [QUAR]
        assert "#64748B" in legend_html  # [MISS]
        for legacy_hex in ("#3e8392", "#4f81c2", "#2d5c70", "#473068", "#6c499e", "#bda6ed"):
            assert legacy_hex not in legend_html, f"Legacy legend color {legacy_hex} remained in {path.name}"

    v_html = VISUAL_HTML.read_text("utf-8")
    for selector in (".v27-time-pill", ".v27-hub-kpi b", ".metrics-inline", ".imp-fin-pos", ".imp-fin-neg"):
        blk = _extract_css_block(v_html, selector, VISUAL_HTML.name)
        assert "font-variant-numeric:tabular-nums" in blk, f"Missing tabular-nums on {selector}"


def test_v28_preserved_hooks_and_repo_locks() -> None:
    html = VISUAL_HTML.read_text("utf-8")
    for hook in (
        'id="btn-flow"',
        "btn-export-obsidian-json",
        'id="obsidian-mode-group"',
        'id="btn-obsidian-play"',
        'id="obsidian-time-readout"',
        'id="xaeli-orb-btn"',
        'id="xaeli-drawer"',
        'id="xaeli-model-sel"',
        'id="emet-gov-bar"',
        'id="slice-inset"',
        "v27-hub",
        "startObsidianPlayback",
        "applyObsidianStep",
        "setObsidianViewMode",
        "openOwnerFlowInspector",
    ):
        assert hook in html, f"Missing preserved hook: {hook}"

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
    manifest = json.loads(MANIFEST_PATH.read_text("utf-8"))
    approved = set(manifest["approved_modules"])
    actual = {p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py")}
    assert len(approved) == 172
    assert len(actual) == 172
    assert actual == approved, f"added={sorted(actual - approved)} missing={sorted(approved - actual)}"


def main() -> int:
    tests = [
        test_v28_node_check_both_surfaces,
        test_v28_zero_external_urls_and_no_slop_gradients,
        test_v28_two_row_bottom_dock_both_surfaces,
        test_v28_docked_xaeli_and_constrained_slice_inset,
        test_v28_matte_tokens_semantic_colors_tabular_nums_and_parity,
        test_v28_preserved_hooks_and_repo_locks,
    ]
    start = time.monotonic()
    for fn in tests:
        fn()
    elapsed = time.monotonic() - start
    print(f"V28_OBSIDIAN_VISUAL_SUITE=PASS {len(tests)}/{len(tests)} in {elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
