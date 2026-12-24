# OPERATION OBSIDIAN VISUAL POLISH (V28 LITE)

## Scope, Anchor & Operating Locks
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67` (zero commits, merges, or pushes).
- **Module & Asset Locks**: `aurex/` strictly untouched at **172/172** modules; `vendor/` untouched; `dispater-web/` untouched; zero external URLs/CDNs/fonts (only the W3C SVG XML namespace literal `http://www.w3.org/2000/svg` in `demo/dispater_surface_visual.html`); zero pip/npm installs.
- **Operating Locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | STATUS=ADVISORY_ONLY | PERMITTED_EFFECT=NONE | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.

## Implemented Changes (Exact 5-File Delta)

### 1. 2-Row Dedicated Bottom Dock (`demo/dispater_surface_visual.html` + `demo/sax_os_3d_teardown.html`)
- Refactored `#bottom-bar` on both surfaces from a single wrapping flex row into a matte 2-row CSS Grid dock (`display:grid; grid-template-rows:auto auto; row-gap:5px; bottom:8px; left:8px; right:8px;`) tuned for 1366×768 Chromebook viewports:
  - **`demo/dispater_surface_visual.html`**:
    - **Row 1 (`.dock-row-transport`)**: `3D` / `3.75D` / `4D` segmented toggle (`#obsidian-mode-group`), `Play`/`Pause` (`#btn-obsidian-play`), horizontal `1.intake -> 2.audit -> 3.gate -> 4.surface` track (`#stage-btns` with `flex-wrap:nowrap` and `span.stage-sep` `->` connectors), scrubber slider (`#replay-range`), `#obsidian-time-readout` (`t0..t3 · ANCHORED`), and `#replay-badge`.
    - **Row 2 (`.dock-row-meta`)**: `#stage-legend` (`[OBS]`/`[DRV]`/`[HYP]`/`[MISS]`/`[QUAR]`) on left; `#emet-gov-bar` (`EMET PROD=HOLD FIN_AUTH=NONE COMP_AUTH=NONE EFFECT=NONE RECOVERY=$0.00`) on right.
  - **`demo/sax_os_3d_teardown.html`**:
    - **Row 1 (`.dock-row-transport`)**: Tandem disassembly controls (`Play`, `<`, `#frame-range`, `>`, `#frame-readout`), `Explode`, and `Axis Clip`.
    - **Row 2 (`.dock-row-meta`)**: Synchronized `#stage-legend` on left; `#emet-gov-bar` (`EMET PROD=HOLD FIN_AUTH=NONE COMP_AUTH=NONE EFFECT=NONE EXEC=ZERO_EXEC`) on right.
- Narrow viewports (`@media (max-width:768px)`) safely re-enable row wrapping.

### 2. Docked XAELI Control & Constrained 2D Slice Panel (`demo/dispater_surface_visual.html`)
- Moved `#xaeli-orb-btn` out of its `position:fixed` bottom-right pill overlay into `<header id="top-bar">` `.ctrl-cluster` (right before `#gov-badge`), styled as a rectangular matte `#162032` button with `1px solid #F59E0B` border. Zero overlap with `OWNER FINANCIAL FLOW & COMPLIANCE/DOT`, `.v27-hub` Convergence Hub, `#xaeli-drawer`, or `#caplab-drawer`. All XAELI IDs and JS hooks (`xaeli-orb-btn`, `xaeli-orb-label`, `xaeli-orb-dot`, `aria-expanded`, `aria-controls="xaeli-drawer"`) remain intact.
- Aligned `#xaeli-drawer` `bottom` to `calc(var(--bottombar-h) + 16px)`.
- Replaced `#slice-inset`'s hardcoded `bottom:56px` with `bottom:calc(var(--bottombar-h) + 16px); max-height:calc(100vh - var(--topbar-h) - var(--crumb-h) - var(--bottombar-h) - 32px); overflow-y:auto` and responsive `#slice-canvas` sizing (`width:100%; max-width:260px; height:auto`), preserving `<section id="slice-inset" class="hud bar"`.

### 3. Anti-AI-Slop Matte Obsidian System & Unified Instrument Shell
- Synchronized `:root` tokens across both surfaces: `--bg:#070B12`, `--panel:#0D131F`, `--panel-elev:#162032`, `--hairline:#1F2D45`, `--hairline-hi:#334155`, `--radius:2px`, `--bottombar-h:68px`.
- Removed decorative gradient on `.v22-rail` and replaced translucent drawer/panel fills with matte `#0D131F`.
- Synchronized `#top-bar` (`padding:5px 10px; min-height:40px; border-top:2px solid ...`), button/select geometry (`min-height:24px; padding:3px 7px; font-size:10px; border-radius:2px`), and `font-variant-numeric:tabular-nums` across financial, hour, timestamp, and governance readouts.
- Enforced strict 5-state semantic color mapping across legend swatches, status banners, context tags, badges, and dots:
  - `#22C55E`: Verified / Observed
  - `#F59E0B`: Hold / Quarantine / Approaching OT
  - `#EF4444`: Error / Dispute / Compliance Breach
  - `#38BDF8`: Derived / Ghost Shell / Amelioration
  - `#64748B`: Missing / Inactive

### 4. Deliverables
- `tests/test_obsidian_visual_v28.py` — stdlib-runnable + pytest-compatible V28 verification suite.
- `docs/OBSIDIAN_VISUAL_V28_AGENT_HANDOFF.md` — this handoff summary.
- `docs/OBSIDIAN_VISUAL_V28_CHANGED_SOURCE_PATHS.txt` — exact 5-file delta list.

## Verification Results (Python 3.13.5 stdlib-only, Node v22.24.0, `-W always`)
- `python3 -m py_compile tests/test_obsidian_visual_v28.py`: **PASS** (exit 0).
- `python3 -W always tests/test_obsidian_visual_v28.py`: **PASS 6/6 in 0.51s** (0 warnings).
  - Covers `node --check` on both HTML inline scripts, zero external URLs/CDNs/fonts, zero gradients/floating pill CSS, 2-row CSS Grid `#bottom-bar` dock on both surfaces, docked `#xaeli-orb-btn` inside `<header id="top-bar">`, constrained `#slice-inset`, matte obsidian tokens + strict 5-state semantic colors + `tabular-nums`, preserved V26/V27 hooks, `af90d67` HEAD lock, and `aurex/` 172/172 manifest match.
- `python3 -W always tests/test_obsidian_mirror_v27.py`: **PASS 6/6 in 0.62s** (0 warnings; `V27_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`).
- `python3 -W always tests/test_legacy_redux_v26.py`: **PASS 6/6 in 2.41s** (0 warnings; `V26_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`).
- Additional HTML contract check (`<section id="slice-inset" class="hud bar"`, `id="emet-gov-bar"`, `EMET_LEDGER_REPLAY`, `DETACHED RECEIVABLE CHAMBER (SEPARATED · RECOVERY=$0.00)`, `xaeli-orb-btn`, `xaeli-drawer`, `xaeli-model-sel`): **PASS** (`EXTRA_CONTRACT_CHECKS=PASS`).
- `git rev-parse --short HEAD`: `af90d67` (frozen).
- `vendor/` & `aurex/`: untouched by V28 (`aurex/` 172/172 exact manifest match).
- V28 line delta: `demo/dispater_surface_visual.html` (`+168/-141`), `demo/sax_os_3d_teardown.html` (`+125/-102`), plus 3 new deliverables. (Note: `git diff --stat` vs `af90d67` also reflects prior unstaged V20–V27 changes.)

## Remaining HOLDs & Boundaries
- Manual browser visual verification on `127.0.0.1:8788` at `1366x768` (checking rendered 2-row `#bottom-bar`, horizontal stage track, docked XAELI control, `#slice-inset` clearance, and both DISPATER & 3D Teardown shells) remains required (`OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_UNOBSERVED`).
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | INDEPENDENT_ACCEPTANCE=HOLD`.
