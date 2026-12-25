# Purple-Hat Adversarial Audit — Operation Northern Merlion (V45)

**VERDICT: PASS**  
**Scope:** Read-only audit of `tests/test_northern_merlion_v45.py`, `demo/dispater_surface_visual.html`, `aurex/surface_visual_projection.py`, `aurex/surface_visual_server.py`, and `requirements-optiplex.txt` (`PRODUCTION=HOLD`, `FINANCIAL_AUTHORITY=NONE`, `AUTO_APPLY_ALLOWED=False`, `AUTO_CLEAR_ALLOWED=False`).

---

## 1. Adaptive Responsive CSS/JS & Tablet Touch (V44 Locks Preserved)
- **3-Row Grid & Canvas Viewport (`demo/dispater_surface_visual.html:149-184`):** `html,body` enforces `height:100dvh;overflow:hidden` with `grid-template-rows:auto minmax(0,1fr) auto`; `#canvas-viewport` (`grid-row:2`, `touch-action:none`) guarantees Row-2 canvas height (`>=68%+`), while `#stage` and `#stage-webgl` inherit `touch-action:none` and measure `#canvas-viewport.getBoundingClientRect()` via `getCanvasViewportSize()` (`:1837-1860`).
- **Adaptive Top Bar, Breadcrumb & Collapsible Dock HUD (`demo/dispater_surface_visual.html:238-262,705-712,1557,9581-9635`):** `#top-bar` is single-row (`flex-wrap:nowrap;position:static`) with `clamp()` fluid sizing; `@media (max-width:1280px), (max-height:800px)` collapses `.topbar-secondary` behind `#btn-topbar-more`, `#btn-crumb-toggle` toggles `#breadcrumb-bar`, and `#bottom-bar` defaults to `hud-collapsed` (`#btn-hud-toggle`), calling `syncLayoutBoundaries()` + `resize()`.
- **Tablet Touch (`demo/dispater_surface_visual.html:8310-8365`):** Two-pointer pinch-zoom and pointer pan handlers (`e.pointerType === 'touch'`) are wired on both `#stage` and `#stage-webgl`.
- **V44 Locks Preserved:** `3D | 4D` only (`3.75D` absent), `#monday-brief-panel` has `hidden`, `Brain Trust` lives inside `#xaeli-drawer` (absent from `#top-bar`), zero external URLs (excluding `SVG_NS`), and `node --check` passes on all inline `<script>` blocks.

## 2. Exact `Decimal` Math & Fail-Closed `HOLD` Across All 5 Canada/Singapore Engines
- **Strict Decimal Guard (`aurex/surface_visual_projection.py:10845-10865`):** `_v45_to_decimal` rejects `bool`, `float`, and empty/invalid/non-finite strings.
- **Cytoscape.js (`:10958-11036`):** Deterministic sorted nodes/edges, `Decimal.quantize` for `amount_usd`/`weight_decimal`, rejects unknown `viewport_profile` and float inputs, `AUTO_APPLY_ALLOWED=False`, `financial_authority="NONE"`.
- **Pyserini BM25 (`:11039-11144`):** Pure-`Decimal` BM25 (`Decimal.ln()`), `network_calls=0`, `zero_float=True`, rejects `float`/`bool` `k1`/`b` and non-positive/non-int `top_k`.
- **simdjson Strict NDJSON (`:11147-11292`):** Enforces UTF-8, rejects `NaN`/`Infinity`/`-Infinity` (`NON_FINITE_CONSTANT_REJECTED`), duplicate keys (`DUPLICATE_KEY_REJECTED`), raw floats (`RAW_FLOAT_REJECTED`), and non-decimal strings (`EXACT_DECIMAL_STRING_REQUIRED`), failing closed to `INVALID_UTF8_HOLD` / `STRICT_NDJSON_REJECTED_HOLD`.
- **AnoGraph (`:11295-11405`):** Constant-memory `3 * rows * width` count-min sketch with `Decimal.sqrt()` scoring, `AUTO_CLEAR_ALLOWED=False`, failing closed to `ANOMALY_REVIEW_HOLD` when `flagged_count > 0`.
- **Privacy Meter (`:11408-11536`):** Emits truncated SHA-256 fingerprints only (zero raw secret leakage), computes exact `Decimal` overlap ratio & advantage bound, and fails closed to `INSUFFICIENT_TENANT_EVIDENCE_HOLD`, `CROSS_TENANT_LEAKAGE_HOLD`, or `TENANT_BOUNDARY_MISSING_HOLD`.
- **Bridge (`:11539-11649`):** `RECOVERY_USD="0.00"`, `ADVISORY_ONLY=True`, `PRODUCTION="HOLD"`, `FINANCIAL_AUTHORITY="NONE"`.

## 3. `/api/imperium/canada-singapore-bridge` Hardening
- **Route & Method (`aurex/surface_visual_server.py:185,2692-2745`):** Registered in `_GET_ONLY_ROUTES` (`POST` -> `405`).
- **HPP / Origin / `allow_nan` / SHA256:** Enforces `_valid_loopback_origin()` (`403` on bad `Origin`), `parse_qs(parsed.query, keep_blank_values=True)` with single-value HPP rejection (`400` on duplicate `dataset` or `q`), `IRON_LEDGER_ALLOWED_DATASETS` and `len(q) <= 240` validation (`400`), `json.dumps(..., sort_keys=True, allow_nan=False)`, and `X-Payload-SHA256: sha256_bytes(encoded)`.

## 4. Zero Visible `EMET` & Zero `innerHTML`
- **`innerHTML`:** `0` occurrences in `demo/dispater_surface_visual.html`.
- **`EMET`:** `0` visible UI occurrences in `demo/dispater_surface_visual.html` (only JS comments at lines `3010`, `3032`, `4790`, `5949` and internal status check `lp.status === 'EMET_LEDGER_REPLAY'` at line `8002`).

## 5. `172/172` `aurex/` Modules & Zero GPL/AGPL
- **`aurex/` Manifest:** `172/172` `.py` files match `docs/AUREX_APPROVED_MODULE_MANIFEST.json` (`diff: set()`). `_DISPATER_WEB_ALLOWLIST` has strictly `3` keys (`aurex/surface_visual_server.py:137`).
- **Zero GPL/AGPL:** `requirements-optiplex.txt:49-58` and `build_canada_singapore_adapter_hooks()` (`aurex/surface_visual_projection.py:10872-10955`) include only permissive licenses (`pyserini` `Apache-2.0`, `fastsimdjson` `Apache-2.0/MIT`, `privacy-meter` `MIT`, `cytoscape.js` `MIT`, `AnoGraph` `Apache-2.0`); `gpl_agpl_rejected=True`.

## 6. Live Verification
- `python3 tests/test_northern_merlion_v45.py -v`: **9/9 OK** (`0.843s`, exit code `0`), including live loopback `ThreadingHTTPServer` (`200` + `X-Payload-SHA256`, `400` HPP/unknown dataset, `403` bad `Origin`, `405` `POST`) and `node --check`.
