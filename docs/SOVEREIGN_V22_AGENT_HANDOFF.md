# SOVEREIGN CONVERGENCE V22 — Agent & Owner Handoff

## Scope, Ancestry & Operating Locks
- **Product**: `DISPATER` (within `VALEXII`, core package `aurex/`, 4 layers: `intake`, `audit`, `gate`, `surface`).
- **Base commit**: `af90d67abc01b72ae56230dae8d9a6837a563757` (`master`), built atop verified V21 (`dbf0283ad9f10a0fcd2ef31222b4877c014791b77afb117fb64ff226f95ce6af`, `463/463` preserved exact test IDs).
- **Allowlist lock**: `_DISPATER_WEB_ALLOWLIST` in `aurex/surface_visual_server.py` remains strictly 3 keys (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`). No 4th module added.
- **V21 `module_count_aurex == 172` preservation**: During verification, introducing a separate `aurex/surface_unified_workspace.py` increased `module_count_aurex` to `173` and broke two preserved assertions in `tests/test_mnemosyne_v21.py` (`test_v21_a1_self_rea_inventory_excludes_vendor_includes_mjs` and `test_v21_a1_resumable_48_module_chunk_scan_and_cold_warm_parity`). The unified workspace implementation was folded cleanly into existing pure-stdlib `aurex/surface_visual_routing.py`, keeping `aurex/` at exact `172` modules and all `463` V21 test IDs unchanged.
- **Operating locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.
- **Sandbox runtime & resources**: Python `3.13.5` (`/usr/bin/python3`, stdlib-only), Node `v22.24.0`, `MemAvailable` `621–754 MiB` / `2747 MiB` total, disk `4.2 GiB` avail. Host-only packages (`pytest`, `duckdb`, `openpyxl`, `jsonschema`) absent in sandbox.

## Track A — Unified Operating Spine, Warning Hygiene & Dell Readiness

### A1 — Atomic Unified Workspace Contract (`aurex/surface_visual_routing.py` + `aurex/surface_visual_server.py`)
- Added `GET /api/imperium/unified-workspace` (optional `?as_of=YYYY-MM-DD&context=<ctx>&tour=<id>&q=<query>&tenant=<id>&scope=<id>`, strict `_API_CSP`, loopback origin guard, `400` on invalid params, `405` with `Allow: GET` on `POST`).
- Schema `valexii.surface.unified_workspace.v1` binds all 5 subsystems under ONE `operation_id`, `diagnostic_ref`, `admitted_records_sha256`, `source_snapshot_sha256`, `snapshot_sha256`, and bitemporal `as_of`:
  1. `business_reconstruction`: pure-stdlib exact `Decimal`/cents accounting (`invoiced_revenue_usd`, `cash_receipts_usd`, `accounts_receivable_usd`, `potential_unbilled_revenue_usd`, `disputed_amounts_usd`, `rate_variance_usd`, per-invoice balances, disputes, rate variances, `confirmed_recovery_usd="0.00"`, `financial_authority="NONE"`).
  2. `graph_projection`: canonical projection (`build_imperium_graph_projection` when host `jsonschema` is present; pure-stdlib fallback preserving exact node/edge/attention contract when absent) + Focus/Attention filter + deterministic Mermaid SHA-256 digest.
  3. `guided_visual_intelligence`: V20 6 tours, 10 typed `READ_ONLY` actions, `workspace_state` bound to the same `operation_id`/`diagnostic_ref`/`as_of`.
  4. `system_knowledge`: V21 read-only pre-ranking broker (`answer_xaeli_knowledge_query` + held records when durable SQLite exists; never creates or mutates DB on read), plus deterministic corpus lesson anchors with `NOW / CHANGED / NEXT / WHY / PROOF`.
  5. `amelioration_and_runtime`: `$0.00` ghost-delta proposed improvements, capability status map derived without competing registry, and 4 dormant/HOLD local model states.
- Deterministic 5-stage `evidence_conduits`: `intake -> math -> governance -> knowledge -> visual` carrying exact 64-hex stage SHA-256 digests.
- Zero cross-call caching; two isolated synthetic companies and live single-record mutation propagate atomically across totals, digests, tours, and knowledge anchors.

### A2 — First-Party Warning & Runtime Hygiene Sweep
- Sandbox audit across `aurex/`:
  - `0` `SyntaxWarning`s (`python3 -W error::SyntaxWarning`).
  - `0` `datetime.utcnow()` / `utcfromtimestamp()` / `warnings.warn()` calls.
  - `0` import warnings across `120` stdlib-importable modules (`52` require host optional deps).
- Root-cause SQLite handle-leak fixes applied cleanly (no warnings suppressed, no tests weakened):
  1. `aurex/database.py::get_db` — closes `conn` if DDL raises.
  2. `aurex/auesklis.py::_open` — closes `conn` if DDL raises.
  3. `aurex/gate_knowledge_convergence.py::_probe_fts5` — closes `con` in `finally:`; `_connect_ledger` closes `conn` if DDL/FTS5 setup raises.
  4. `aurex/relationships/store.py::connect` — closes `conn` if DDL raises.
  5. `aurex/gate_quota_continuity.py::TaskContinuationLedger` — closes `self._conn` if init raises and adds `__enter__` / `__exit__`.
- Honest note on the `1,240` host pytest warnings reported in V21: `pytest` and host third-party packages (`pydantic` used in 23 `aurex/` modules, `duckdb`, `openpyxl`, etc.) are absent in sandbox. Host `.venv-med` must be re-run to measure exact before/after pytest warning counts.

### A3 — Turnkey Dell Qualification Bridge (`scripts/sovereign_dell_preflight.py`)
- Pure-stdlib standalone runner auto-detecting RAM, CPU flags (`AVX2`/`SSE4.2`), free disk, authorized browsers (`chromium`, `chromium-browser`, `google-chrome`, `google-chrome-stable`), and pinned USB assets (`Qwen3-0.6B-Q8_0.gguf`, `qwen3-0.6b-multitask-Q4_K_M.gguf`, `router-lora-f16.gguf`, `Qwen3-0.6B-tldr-lora-f16.gguf`, `llama-b13665-bin-ubuntu-x64.tar.gz`).
- Fixes all V15 runner traps in code: `--single-turn` + `stdin=subprocess.DEVNULL`, explicit Qwen3 `/no_think` + `--no-display-prompt` + `<think>` rejection, XAELI ungrounded dollar rejection, SHA-256 verification BEFORE extracting `llama-b13665` into a local executable directory (bypassing FAT32/exFAT `noexec` USB mounts), tar traversal/symlink/device guards, and emits schema-valid `MODEL_EXECUTION_RECEIPTS.json` compatible with AUESKLIS F5 receipt verification.
- Measured Chromebook run (`python3 scripts/sovereign_dell_preflight.py`):
  - `execution_mode`: `CHROMEBOOK_FAIL_CLOSED_DRY_CONTRACT`
  - `mem_available_mib`: `754` (< `1280` MiB gate)
  - `has_avx2`: `false`, `has_sse4_2`: `true`, `authorized_browsers`: `[]`, `trident_dir_found`: `false`
  - `execution_status`: `RESOURCE_HOLD_FOR_DELL`, `models_loaded`: `0`, `live_inference`: `HOLD`.

## Track B — Industrial 2.75D Visual World & Synchronized Surface

### B1 — `dispater-web/scene-contract.mjs` & `dispater-web/renderer-adapter.mjs`
- Added 5 non-color accessible `EVIDENCE_STATE_VISUALS` with distinct geometric silhouettes & badges (WCAG AA >= 4.5:1 verified against `#0b121b`):
  - `VERIFIED`: `octagon_solid` / `[VERIFIED]`
  - `OBSERVED_DEFECT`: `triangle_hazard` / `[DISPUTED]`
  - `OWNER_APPROVAL_REQUIRED`: `diamond_split` / `[HOLD]`
  - `UNKNOWN_EVIDENCE`: `square_dashed_hollow` / `[MISSING]`
  - `PROPOSED_GHOST`: `circle_ghost_outline` / `[PROPOSED]`
- Added `DETERMINISTIC_CONDUIT_STAGES` (`intake -> math -> governance -> knowledge -> visual`), exact algebraic `screenToWorld()` inverse of `worldToScreen()`, and `computeViewportFrustumBounds()`.
- Upgraded `buildIndustrialWorldGeometry()` with exploded assembly evidence-chain ports (`Field Ticket -> Invoice -> Payment -> Rate Card -> Knowledge Lesson`) scaled across `MACRO`/`MESO`/`MICRO`, and deterministic `evidence_conduits` illuminated ONLY by verified 64-hex SHA-256 digests (`fake_llm_pulse: false`).
- Upgraded `projectOverviewMiniMap()` with live frustum bounds, district density markers, and `invertMiniMapPointToCamera()` sharing the exact projection transform (verified across resize, zoom, pan, explode, and `DPR <= 2`).

### B2 — `demo/dispater_surface_visual.html`
- Added unified `#v22-command-rail` hydrated from `/api/imperium/unified-workspace` via `v22WorkspaceStore` with monotonic stale-response guard (`v22NextSeq`/`v22IsCurrentSeq`) and `!r.ok` fail-closed error handling.
- Added interactive 5-stage conduit strip (`#v22-conduit-strip`), Business History scrub slider (`#v22-history-slider`), collapsible Evidence/Knowledge/Proposals dock (`#v22-sync-dock`), and interactive Overview Mini-Map (`#v22-minimap-canvas`) with distinct geometric silhouettes and live frustum box.
- Synchronizes clicks, Guided Tours (`syncV22FromTourStep`), System Knowledge anchors, context chips, and Business History scrub in lockstep while preserving 100% of V12–V21 DOM IDs/labels, literal `http://www.w3.org/2000/svg` namespace, zero `innerHTML`/`outerHTML`/`eval`/`backdrop-filter`/`shadowBlur`/idle `requestAnimationFrame`, focus rings, `prefers-reduced-motion`, manual-control-always-wins interruption, and honest `AI=HOLD` / `BROWSER_UNOBSERVED` badges.

## Measured Sandbox Verification Results
- `python3 -W always tests/test_mnemosyne_v21.py`: **PASS 11/11** (`12.33s`, 0 warnings; host HTTP test requires `openpyxl`+`pytest`).
- `python3 -W always tests/test_sovereign_v22.py`: **PASS 6/6** (`99.05s`, 0 warnings; host HTTP test requires `openpyxl`+`pytest`), executing sequentially:
  - `node scripts/verify_sovereign_v22.mjs` — PASS (`BROWSER_UNOBSERVED`)
  - `node scripts/verify_claritas_v20.mjs` — PASS (`BROWSER_UNOBSERVED`)
  - `node scripts/verify_surface_v19.mjs` — PASS (`BROWSER_UNOBSERVED`)
  - `node scripts/verify_imperium_v18.mjs` — PASS (`BROWSER_UNOBSERVED`)
- `python3 -m py_compile` on all modified/added Python files — PASS (exit 0).
- `python3 scripts/sovereign_dell_preflight.py` — PASS (`RESOURCE_HOLD_FOR_DELL`, `models_loaded: 0`, `live_inference: HOLD`).

## Host Verification, Dell & ChromeOS Walkthrough Commands
```bash
# 1. Host .venv-med regression (463 preserved IDs + all 7 V22 test IDs)
pytest -q tests/test_sovereign_v22.py
# Measure exact warning counts before/after in host .venv-med:
pytest -q tests/test_mnemosyne_v21.py tests/test_sovereign_v22.py

# 2. Isolated replay check against base commit af90d67
git diff af90d67abc01b72ae56230dae8d9a6837a563757 -- $(cat docs/SOVEREIGN_V22_CHANGED_SOURCE_PATHS.txt) > /tmp/v22.patch

# 3. ChromeOS / Host browser owner visual inspection (BROWSER_UNOBSERVED until owner inspects)
python -m aurex.surface_visual_server --port 8788
# Open http://127.0.0.1:8788/ and verify Command Rail, conduits, mini-map, tours, and System Knowledge.

# 4. Dell OptiPlex preflight & bounded local qualification (with USB mounted)
python3 scripts/sovereign_dell_preflight.py --out-dir ./dell_qual_out
# Only when RAM >= 1280 MiB, disk >= 2.5 GiB, and hashes verified:
python3 scripts/sovereign_dell_preflight.py --extract-runtime --execute-live --out-dir ./dell_qual_out
```

## Remaining Limitations & Honest HOLDs
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.
- Host-only HTTP route test (`test_v22_host_only_unified_workspace_http_route_and_guards`) and the 1,240 historical pytest warning count require host `.venv-med` (`pytest`, `openpyxl`, `duckdb`, `jsonschema`).
- Live local LLM inference remains `HOLD` on Chromebook (`MemAvailable < 1280 MiB`).
