# MNEMOSYNE ELITE_002 — OPERATION CLARITY ENGINE (V32) — AGENT HANDOFF

## Scope, Locks & Frozen Anchor
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Git Discipline**: Zero `git commit`, merge, or `git push` executed inside the sandbox.
- **Module & Allowlist Locks**:
  - `aurex/`: strictly **172/172** modules (exact match to `docs/AUREX_APPROVED_MODULE_MANIFEST.json`; zero added/renamed/deleted `.py` files).
  - `_DISPATER_WEB_ALLOWLIST`: strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`).
  - `vendor/VERIFIED_VENDOR_MANIFEST.json`: **7/7** pinned local assets (added `redux-toolkit` / `redux-toolkit.umd.min.js` v1.9.7, MIT, `43093` bytes, SHA-256 `41ee4300c27775de11f96ecdaa825c7d73ff77440313692ea036e8dc4c531335`, `eval_count: 0`, `new_function_count: 0`, exposes `window.RTK`).
- **Operating Locks**: `PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | PERMITTED_EFFECT=NONE | STATUS=ADVISORY_ONLY | EXPOSURE_LABEL=CANDIDATE_EXPOSURE | RECOVERY=$0.00`.
- **Zero External Network URLs / Zero Installs**: Only W3C SVG XML namespace literal `http://www.w3.org/2000/svg` remains in `demo/dispater_surface_visual.html`. Zero `pip`/`npm` installs performed on Chromebook. (Upstream minified `vendor/redux-toolkit.umd.min.js` contains two inert error-message string URLs; zero network calls.)

## Implemented Changes (Exact 8-File Delta)
1. **`vendor/VERIFIED_VENDOR_MANIFEST.json`**:
   - Added `redux-toolkit` (`redux-toolkit.umd.min.js`, v1.9.7, MIT, `43093` bytes, SHA-256 `41ee4300c27775de11f96ecdaa825c7d73ff77440313692ea036e8dc4c531335`, `eval_count: 0`, `new_function_count: 0`, `enabled: true`).
2. **`aurex/surface_visual_projection.py`** (`surface` layer — existing approved module):
   - Added pure stdlib + integer-cents/`Decimal` (zero Python `float`) builders for all 5 university comprehension models plus `build_comprehension_adapter_hooks()` (5 disabled-by-default OptiPlex hooks: `souffle`, `prov_dm`, `bupar`, `zeno`, `vega_lite`):
     - `build_souffle_proof_trees(...)` — Souffle-style (Univ. of Sydney) 3-level plain-English derivation proof trees explaining why each HOLD/finding fired.
     - `build_prov_dm_lineage(...)` — W3C PROV-DM (Univ. of Southampton) `Entity -> Activity -> Agent` provenance chains tying each finding back to source file, rule ID, and SHA-256.
     - `build_bupar_process_map(...)` — bupaR-style (Hasselt Univ.) Directly-Follows process map across `intake -> audit -> gate -> surface`, flagging `STALLED_HOLD`, `NO_OBSERVED_EDGE`, and `BYPASSED_PATH`.
     - `build_zeno_cohort_slices(...)` — Zeno-style (CMU) cohort slicer grouped by `hold_reason`, `entity_type`, and `severity` with exact integer-cents / `Decimal` candidate exposure totals.
     - `build_vegalite_exposure_spec(...)` — Vega-Lite (Univ. of Washington) self-describing v5 JSON spec using local schema ID `local://schemas/vega-lite-v5.json` (`external_schema_url: None`, zero external URLs).
   - Added `build_explain_workbench(...)` with optional lazy in-memory DuckDB cross-check (`duckdb_executed: False` when absent), locked governance block, `confirmed_recovery_usd: "0.00"`, and canonical `workbench_sha256`.
3. **`aurex/surface_visual_server.py`** (`surface` layer):
   - Registered `/api/imperium/explain-workbench` in `_GET_ONLY_ROUTES` (`405` on POST/PUT/DELETE/PATCH/OPTIONS/HEAD).
   - Added read-only `GET /api/imperium/explain-workbench` with `_valid_loopback_origin()`, HPP single-value checks (`dataset`, `as_of_date`), `allow_nan=False`, and `X-Export-SHA256` header.
   - Added additive `comprehension_adapters` summary inside `GET /api/imperium/scene-contract` while preserving `_DISPATER_WEB_ALLOWLIST` at strictly 3 keys.
   - Documented `/vendor/redux-toolkit.umd.min.js` admission strictly through `_load_verified_vendor_allowlist()` (SHA-256 + byte-size + non-symlink validation).
4. **`scripts/dispater_explain_unix.py`** (executable):
   - Unix-composable CLI supporting `--dataset <name>`, `--as-of-date <YYYY-MM-DD>`, `--scene-json <path|->` (offline stdin/file mode), and `--format json|jsonl|summary`.
   - Clean stdout data only; diagnostics on stderr.
   - POSIX exit codes: `0` (clean), `2` (`candidate_hold_present`), `1` (error).
5. **`demo/dispater_surface_visual.html`** (`surface` layer):
   - Loaded `<script src="/vendor/redux-toolkit.umd.min.js" defer></script>` locally in `<head>` (preserving the single inline `<script>` block).
   - Wired real `window.RTK.configureStore` via `createDispaterRtkStore()` (with fail-safe fallback store if unavailable) with 3 slices:
     - `timelineSlice` (`viewMode`, `stageIndex`, `playing`, `cameraAnchored: true`, `actionLog` capped at 30 entries via middleware).
     - `explainSlice` (`selectedFindingId`, `activeSliceFilter`, `workbenchPayload`).
     - `workspaceSlice` (`dataset`, `loading`, `error`, clean reset on switch).
   - Mirrored UI transitions (`setObsidianViewMode`, `applyObsidianStep`, `startObsidianPlayback`, `stopObsidianPlayback`, `loadDataset`, `setSceneStatus`, `selectById`) into RTK dispatches while preserving camera-anchored 4D playback and all V26–V31 IDs, 2-row bottom dock, and docked XAELI button.
   - Added matte-obsidian `#v32-explain-card` (**"Explain This · 5-Model Clarity Drawer"**) inside `.v27-hub` (`openOwnerFlowInspector()`), backed by read-only `GET /api/imperium/explain-workbench?dataset=...` with `AbortController` and deterministic scene fallback. Displays: (1) Proof Tree ("Why is this on HOLD?"), (2) W3C PROV-DM Causal Lineage, (3) Process Bottleneck Summary, (4) Zeno Cohort Slice buttons, and (5) Live Redux Action Trace (last 10 actions). Zero `.innerHTML`, zero CSS gradients, zero `border-radius:999px`.
6. **`tests/test_comprehension_rtk_v32.py`**: Stdlib-runnable + pytest-compatible V32 verification suite.
7. **`docs/COMPREHENSION_RTK_V32_AGENT_HANDOFF.md`**: This handoff summary.
8. **`docs/COMPREHENSION_RTK_V32_CHANGED_SOURCE_PATHS.txt`**: Exact 8-file delta list.

## Verification Results (Python 3.13.5, Node, `-W always`)
- `python3 -m py_compile aurex/surface_visual_projection.py aurex/surface_visual_server.py scripts/dispater_explain_unix.py tests/test_comprehension_rtk_v32.py`: **PASS** (exit 0).
- `python3 -W always tests/test_comprehension_rtk_v32.py`: **PASS 6/6** (`V32_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`; includes `node --check` and Node VM harness `RTK_HARNESS_PASS:RTK_1_9_7:log=30`).
- `python3 -W always tests/test_optiplex_bridge_v31.py`: **PASS 7/7 in 2.64s** (`V31_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`).
- `find aurex -name "*.py" | wc -l`: **172**.

## Known Vendor-Count Assertion Drift (Unmodified per AGENTS.md Rule 7)
Two prior regression suites pin the pre-V32 count of 6 vendor manifest entries and fail solely because V32 adds `redux-toolkit` as the 7th entry:
- `tests/test_leakage_rea_v30.py:382` (`assert len(vm["entries"]) == 6` -> actual `7`).
- `tests/test_apex_visual_v29.py:106` (`EXPECTED_VENDOR_IDS` missing `'redux-toolkit'`).
Both files were left unmodified pending explicit owner approval to update their expected manifest contract to 7 entries.

## OptiPlex / Host Next Steps
- On Dell OptiPlex `.venv-optiplex` (with `openpyxl` + `duckdb`), run:
  - `pytest -q tests/test_comprehension_rtk_v32.py` (verifies `V32_LIVE_HTTP_SERVER=PASS` and live DuckDB cross-check).
  - `python3 scripts/dispater_explain_unix.py --dataset mesa_october --format summary`
- Visual browser check of `#v32-explain-card` inside `.v27-hub` at `http://127.0.0.1:8788/` (`OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_UNOBSERVED`).
- No `git commit` or `git push` performed inside the sandbox.
