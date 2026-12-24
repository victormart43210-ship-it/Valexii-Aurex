# OPERATION OBSIDIAN APEX (V29) — AGENT HANDOFF

## Scope, Locks & Frozen Anchor
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67` (zero commits, merges, or pushes executed inside sandbox).
- **Module & Allowlist Locks**:
  - `aurex/`: strictly **172/172** modules (no `.py` added, renamed, or deleted).
  - `_DISPATER_WEB_ALLOWLIST`: strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`).
- **Operating Locks**: `PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | PERMITTED_EFFECT=NONE | STATUS=ADVISORY_ONLY | PAID_FALLBACK=OFF | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.
- **Zero External Network URLs**: HTML/CSS/JS load ONLY local `/vendor/` routes (no CDNs, fonts, or external endpoints). Only the W3C SVG XML namespace literal `http://www.w3.org/2000/svg` remains in `demo/dispater_surface_visual.html`.

## Vendored Assets & Exact SHA-256 Digests (`vendor/VERIFIED_VENDOR_MANIFEST.json`)
| ID | File | Version | License | Bytes | SHA-256 | `eval` / `new Function` |
| --- | --- | --- | --- | --- | --- | --- |
| `cytoscape` | `vendor/cytoscape.min.js` | `3.35.1` | MIT | `443591` | `01f8eb13651e2ab576d59b3757006707a916e460828707de37a34b40b7a0ff06` | `0 / 0` |
| `elkjs` | `vendor/elk.bundled.js` | `0.12.2` | EPL-2.0 OR GPL-3.0-or-later | `1649276` | `f17e0d78eb2b7262907c4503376399f75a4c6e78cfbc6ad677c94a3def5cd54c` | `0 / 0` |
| `three` | `vendor/three.module.min.js` | `0.168.0` | MIT | `685408` | `ee08b04912b21d9bf71f13658a65da65c113827601377076663e710c0b1772d0` | `0 / 0` |
| `echarts` | `vendor/echarts.min.js` | `6.1.0` | Apache-2.0 | `1121883` | `b66b25aeb4df84e33199dc21694014d336d222cbd9deb0e5a7c14bd6aa0d0fd0` | `0 / 1` (unused legacy GeoJSON `JSON.parse` fallback) |
| `uplot-js` | `vendor/uPlot.iife.min.js` | `1.6.32` | MIT | `51081` | `19c8d4c6ad88929a79f4ae49d6f7161566dfd0ba3d15cc495e974f787eb78f1f` | `0 / 0` |
| `uplot-css` | `vendor/uPlot.min.css` | `1.6.32` | MIT | `1857` | `df630c6a8d6f8eeaff264b50f73ce5b114f646ffd9a0bb74f049b0a00135fa04` | `0 / 0` |

## Implemented Changes (Exact 6-File Delta)
1. **`vendor/VERIFIED_VENDOR_MANIFEST.json`**: Pinned `three`, `echarts`, `uplot-js`, and `uplot-css` alongside `cytoscape` and `elkjs` with exact byte sizes, SHA-256 digests, licenses, `cdn_allowed: false`, and `unsafe_eval_allowed: false`.
2. **`aurex/surface_visual_server.py`**:
   - Widened `_CSP_LOCAL_VENDOR` to `style-src 'unsafe-inline' 'self';` (no CDN, no `unsafe-eval`).
   - Added `_DISPATER_WEB_FILENAME_RE` to keep `/dispater-web/` restricted to `.js|.mjs` while extending `_VENDOR_FILENAME_RE` to `.js|.mjs|.css` with `text/css; charset=utf-8` for `.css`, strict no-traversal checks, and SHA-256 tamper rejection (`422`).
   - Preserved `create_visual_server()` default (`vendor_dir=None`, `DEFAULT_INLINE_ONLY`) so existing security tests remain unchanged; updated `main()` to mount local `vendor/` + `VERIFIED_VENDOR_MANIFEST.json` by default (`--no-vendor` reverts to `DEFAULT_INLINE_ONLY`).
3. **`demo/dispater_surface_visual.html`**:
   - **Three.js WebGL Viewport**: Added sibling `<canvas id="stage-webgl">` + `#renderer-toggle-group` (`#btn-render-webgl` / `#btn-render-canvas2d`), defaulting to WebGL when available with automatic fail-safe fallback to preserved Canvas2D (`#stage`) on load error, missing context, or `webglcontextlost`. Renders lit obsidian architectural prisms (`MeshStandardMaterial` + chamfered cap plate + `EdgesGeometry` wireframes + subtle ground `GridHelper` lattice on `#070B12`), curved filament curves, strict 5-state semantic colors (`#22C55E`, `#F59E0B`, `#EF4444`, `#38BDF8` ghost shell in `3.75D`/`4D`, `#64748B`), raycast hover/click picking, and strictly anchored camera during 4D Play stepping.
   - **Apache ECharts 6.1**: Inside Flow/DOT (`.v27-hub` Convergence Hub), renders matte-obsidian `#echarts-sankey` (`Intake -> Verified / Held / Disputed -> Confirmed Recovery $0.00`) and `#echarts-ot-bar` (exact Decimal-derived Regular/Overtime hours and compliance/alert counts), disposed cleanly on re-render/close.
   - **uPlot 4D Temporal Telemetry Strip**: Compact `#uplot-telemetry-strip` centered above `#bottom-bar` (no overlap with `#slice-inset` or `#xaeli-drawer`), plotting `dispute / overtime / hold` pulses across `t0..t3` synchronized with `state.obsidianStepIdx` and `#replay-range`.
   - **AbortController Fetch Guard**: Added `isAbortLikeError()` and `fetchSceneJson()` checking `signal.aborted || isStaleFetch(seq)` before and after both `fetch()` and `res.json()`, with a single bounded transient retry on non-aborted `TypeError` only. Applied to `loadDataset`, `loadReaSelf`, `loadScenario`, and `loadLens` so rapid dataset switches (e.g., `mesa_revised`) never leave a stale red `ERROR: Failed to fetch` banner.
   - Preserved all V26/V27/V28 DOM IDs, 2-row bottom dock, docked XAELI header button, Convergence Hub tabs, matte obsidian palette, zero gradients, and zero pills.
4. **`tests/test_apex_visual_v29.py`**: Stdlib + pytest verification suite for V29.
5. **`docs/OBSIDIAN_APEX_V29_AGENT_HANDOFF.md`**: This handoff summary.
6. **`docs/OBSIDIAN_APEX_V29_CHANGED_SOURCE_PATHS.txt`**: Exact 6-file delta list.

## OptiPlex-Staged Adapters (Not Bundled on Chromebook)
The following heavy GPU/WASM adapters are documented strictly as **OptiPlex-staged future adapters** (NOT vendored, NOT mounted, NOT enabled in `vendor/VERIFIED_VENDOR_MANIFEST.json`, `enabled: false`):
- **FINOS Perspective** (`@finos/perspective`, **Apache-2.0**): WebAssembly/Apache Arrow streaming virtual pivot/datagrid for multi-million-row ticket, invoice, and payroll reconciliation tables on the OptiPlex workstation (high RAM/WASM footprint; staged off-Chromebook).
- **deck.gl v9.4** (`deck.gl`, **MIT**): High-throughput WebGL2/WebGPU instanced geospatial & large-graph layer stack for multi-site field basin routes and 100k+ filament audit graphs on discrete GPU hardware (staged off-Chromebook).

## Verification Results (Python 3.13.5 stdlib-only, Node, `-W always`)
- `python3 -m py_compile aurex/surface_visual_server.py tests/test_apex_visual_v29.py`: **PASS** (exit 0).
- `python3 -W always tests/test_apex_visual_v29.py`: **PASS 5/5 in 0.73s** (`V29_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`; 0 warnings).
- `python3 -W always tests/test_obsidian_visual_v28.py`: **PASS 6/6 in 0.32s** (0 warnings).
- `python3 -W always tests/test_obsidian_mirror_v27.py`: **PASS 6/6 in 0.62s** (`V27_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`; 0 warnings).
- `python3 -W always tests/test_legacy_redux_v26.py`: **PASS 6/6 in 2.58s** (`V26_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`; 0 warnings).
- `node --check vendor/echarts.min.js && node --check vendor/uPlot.iife.min.js` + ES module export check on `vendor/three.module.min.js`: **PASS** (`THREE_EXPORTS_OK function function function function`).
- `git rev-parse --short HEAD`: `af90d67` (frozen; zero commits/pushes).
- `find aurex -name '*.py' | wc -l`: **172** (exact match to approved manifest).

## Compatibility Note on Prior Wave-1 Manifest Test
- `tests/test_surface_visual_wave1.py::test_b1_pinned_vendor_assets_hashes_licenses_and_no_eval` asserts the historical Wave-1 snapshot of `len(VERIFIED_VENDOR_MANIFEST["entries"]) == 2` (`cytoscape`, `elkjs`). V29 intentionally expands the verified manifest to 6 entries per operation scope without modifying prior test files.

## Owner Verification & Next Steps
- Live browser visual acceptance at `http://127.0.0.1:8788/` (`1366x768`) verifying Three.js WebGL prisms, `WebGL`/`2D` toggle, ECharts Sankey + OT bar inside Cash & Compliance, uPlot `t0..t3` pulse strip, and rapid `mesa_october` <-> `mesa_revised` switching remains required (`OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_UNOBSERVED`).
- Owner executes gated branch commit/push after host verification (no `git commit` or `git push` performed in sandbox).
