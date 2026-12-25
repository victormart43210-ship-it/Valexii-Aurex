# Operation Northern Merlion (V45) — Agent Handoff

**Status:** `ADVISORY_ONLY` | `PRODUCTION=HOLD` | `FINANCIAL_AUTHORITY=NONE` | `COMPLIANCE_AUTHORITY=NONE` | `LIVE_INFERENCE=HOLD` | `MNEMOSYNE_TIER2=LOCKED` | `AUTO_APPLY_ALLOWED=False` | `AUTO_CLEAR_ALLOWED=False` | `RECOVERY=$0.00`  
**Commercial IP Safety:** Zero GPL/AGPL dependencies (`gpl_agpl_rejected=True`).  
**Scope Lock:** `aurex/` strictly **172/172** modules matching `docs/AUREX_APPROVED_MODULE_MANIFEST.json`; `_DISPATER_WEB_ALLOWLIST` strictly **3** keys; zero `git commit` or `git push`; zero `pip`/`npm` installs.

---

## 1. Workstream 1 — Adaptive Responsive Shell (`demo/dispater_surface_visual.html`)

Fixes viewport overcrowding on Windows high-DPI displays, laptops, and tablets so stacked chrome never crushes the 3D/4D canvas:

1. **Guaranteed 3-Row Canvas Viewport:**
   - Root `body` configured as `display: grid; grid-template-rows: auto minmax(0, 1fr) auto; grid-template-columns: minmax(0, 1fr);` with `height: 100vh; height: 100dvh; overflow: hidden;`.
   - `#stage` and `#stage-webgl` live inside `<main id="canvas-viewport">` (Grid Row 2, `min-height: 0; min-width: 0; position: relative; overflow: hidden;`), sized dynamically via `getCanvasViewportSize()` across `resize()`, `project3D()`, `toggleClarity4K()`, WebGL init, `render()`, and Canvas2D `hitTest()`.
   - Both canvases set `touch-action: none` for smooth tablet pinch-zoom and pan gestures.
2. **Single-Row Adaptive Top Bar:**
   - `#top-bar` stays `position: static; flex-wrap: nowrap; overflow-x: auto; overflow-y: hidden;` with `clamp()` responsive sizing on title, dataset selector, search box, and action buttons.
   - Secondary controls (`.topbar-secondary`) collapse behind `#btn-topbar-more` (`More ▾`) at `@media (max-width:1280px), (max-height:800px)`.
   - `#breadcrumb-bar` (`MACRO -> MESO -> MICRO`) auto-hides behind `#btn-crumb-toggle` (`Path ▾`) on short viewports (`@media (max-height:780px)`). Placed below the primary `#breadcrumb-bar{position:static;...}` rule for clean CSS cascade and V38 test compatibility.
   - `#uplot-telemetry-strip` hides at `@media (max-height:680px)` to preserve canvas height.
3. **Collapsible Single-Line Bottom Dock + Tablet Drawers:**
   - `#bottom-bar` defaults to `.hud-collapsed` (one compact transport row: `3D | 4D`, `Play`, stage pills, scrubber, time readout, `HUD ▾`).
   - Clicking `#btn-hud-toggle` (`HUD ▾`) expands/collapses `#dock-row-meta-strip` (legend `[OBS] [DRV] [HYP] [MISS] [QUAR]` + `CONTROL GATE` status strip), then calls `syncLayoutBoundaries()` and `resize()`.
   - `@media (max-width:900px)` widens drawers (`#context-nav`, `#inspector`, `#intake-drawer`, `#xaeli-drawer`, `#caplab-drawer`, `#monday-brief-panel`, `#nordic-xai-panel`, `#rea-brain-trust-panel`) to full-width slide-over panels.
   - Preserved hard locks: `3D | 4D` only, `#monday-brief-panel` `hidden` by default, `Brain Trust` strictly inside `#xaeli-drawer`, zero `innerHTML`, zero visible `EMET`, zero external URLs.

---

## 2. Workstream 2 — 5 Canada & Singapore University Engines

All 5 engines are pure-stdlib exact `Decimal` / integer implementations (zero floats, zero `NaN`/`Inf`, zero network calls) wired into `aurex/surface_visual_projection.py` and exposed via read-only `GET /api/imperium/canada-singapore-bridge` in `aurex/surface_visual_server.py`.

| # | Engine | Origin | License | Hook ID (`ABSENT_HOOK_ONLY` / `OPTIPLEX_ONLY`) | Stdlib Function | Key Guarantee |
|---|--------|--------|---------|----------------------------------------------|-----------------|---------------|
| 1 | **Cytoscape.js** | U of Toronto (Canada) | `MIT` | `cytoscape_js_utoronto` | `cytoscape_touch_graph` | Touch-ready (`touch_action="none"`) Cytoscape JSON projection with `desktop`/`tablet`/`compact_hidpi` layout hints and deterministic SHA-256 |
| 2 | **Pyserini** | U of Waterloo (Canada) | `Apache-2.0` | `pyserini_uwaterloo` | `pyserini_bm25_offline_search` | Exact `Decimal` BM25 scoring (using `Decimal.ln()`), deterministic tie-break, `network_calls=0`, rejects float/bool params |
| 3 | **simdjson** | UQAM (Canada) | `Apache-2.0/MIT` | `fastsimdjson_uqam` | `simdjson_strict_ndjson_audit` | Strict UTF-8 check, rejects `NaN`/`Infinity`, raw floats, duplicate keys, invalid decimal strings; reports byte throughput telemetry |
| 4 | **AnoGraph** | NUS (Singapore) | `Apache-2.0` | `anograph_nus` | `anograph_stream_edge_score` | Constant-memory higher-order count-min sketch (`3 * rows * width` counters) with exact `Decimal` submatrix density anomaly scores; `AUTO_CLEAR_ALLOWED=False` |
| 5 | **Privacy Meter** | NUS (Singapore) | `MIT` | `ml_privacy_meter_nus` | `privacy_meter_audit_isolation` | Zero-PII-echo SHA-256 prefix overlap audit with exact `Decimal` risk bounds; fails closed `CROSS_TENANT_LEAKAGE_HOLD` / `INSUFFICIENT_TENANT_EVIDENCE_HOLD` |

- **Server Route:** `GET /api/imperium/canada-singapore-bridge` added to `_GET_ONLY_ROUTES` and `do_GET` with `query` parsed at top of branch, loopback Origin `403`, HPP single-value `400` on `dataset` & `q`, `allow_nan=False`, `X-Payload-SHA256`, and `405` on `POST`.
- **OptiPlex-Only Requirements (`requirements-optiplex.txt`):** Appended `pyserini==0.43.0`, `fastsimdjson==0.2.0`, `privacy-meter==1.0.2`, plus OptiPlex-only comments for `cytoscape.js` and `AnoGraph`.

---

## 3. Verification Results (All Stdlib, Zero `openpyxl` Skips)

- `python3 tests/test_northern_merlion_v45.py`: **9/9 OK** (`node --check` passed; unconditional live loopback `ThreadingHTTPServer` verified `200`, `X-Payload-SHA256`, `400` HPP, `403` bad Origin, `405` POST; recursive zero-float check passed; `aurex/` 172/172; 3-key allowlist).
- `python3 tests/test_iron_vault_harden_v44.py`: **8/8 OK**.
- `python3 tests/test_aerospace_reana_v38.py`: **6/6 OK**.
- `python3 tests/test_symphony_ai_bridge_v43.py`: **8/8 OK**.
- `python3 tests/test_cordillera_llm_trust_v42.py`: **7/7 OK**.
- **Combined:** **38/38 OK**.
- Changed source paths ledger: [NORTHERN_MERLION_V45_CHANGED_SOURCE_PATHS.txt](file:///home/victormart43210/VALEXII_EXECUTIONS/ELITE_002_REA_APEX_tUswJ7Ax/DISPATER/docs/NORTHERN_MERLION_V45_CHANGED_SOURCE_PATHS.txt).
