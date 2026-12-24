# OPERATION LEGACY REDUX, VISUAL HARMONY & DUAL-HAT HARDENING (V26)

## Scope, Anchor & Operating Locks
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67` (zero commits, merges, or pushes).
- **Module Lock**: `aurex/` strictly unchanged at **172/172** modules; `docs/AUREX_APPROVED_MODULE_MANIFEST.json` untouched.
- **Allowlist & Boundary Locks**: `_DISPATER_WEB_ALLOWLIST` strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`); zero `vendor/` edits; zero external URLs/fonts/network calls in HTML/CSS/JS (only the W3C SVG XML namespace literal `http://www.w3.org/2000/svg` is present in `demo/dispater_surface_visual.html`).
- **Operating Locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.

## Implemented Changes (Exact 7-File Delta)

### 1. Bug #1 — Self-REA Replay Scrubber Guard (`demo/dispater_surface_visual.html`)
- **Root Cause**: `build_sax_os_self_rea_scene()` emits `schema: "sax.os.rea_visual_scene.v1"` with `tandem_teardown_frames: 5` and **no** `transitions` or `stale_data_guard` keys. `setReplayStage()` and `updateHud()` previously dereferenced `transitions.replay_scrubber.steps` unguarded, throwing `TypeError: Cannot read properties of undefined (reading 'replay_scrubber')`.
- **Fix**: Added `getReplaySteps(scene)` returning `[]` when `transitions`, `replay_scrubber`, or `steps` is absent/non-array; wired it into `setReplayStage()` and `updateHud()`; cleanly disables `#replay-range` and shows `SELF_REA_FRAMES (N) · NO_SCRUBBER` (or `NO_REPLAY_STEPS · DERIVED_ONLY`); guarded `s.stale_data_guard`, `s.camera.presets`, and `s.governance`.
- **Verification**: Inline JS passed `node --check` (`node v22.24.0`), and the extracted `getReplaySteps` helper was executed in Node against the live `build_sax_os_self_rea_scene(Path("."))` payload plus null/malformed cases (`[0, 0, 0, 0, 0, 2, 0]`).

### 2. Visual Harmony, Dark Companion Palette & Label Decluttering (`demo/dispater_surface_visual.html`, `demo/sax_os_3d_teardown.html`, `scripts/export_cfo_audit_packet.py`)
- **Dark Companion Palette**: Unified obsidian ground `#070B12`, emerald `#22C55E` positives, crimson `#EF4444` errors, amber `#F59E0B` holds/quarantine, and cyan/slate ghost shells `#38BDF8` for amelioration overlays across `demo/dispater_surface_visual.html` (`:root`, workspace tokens, badges, ghost cards, canvas `CTX_FIELD`), `demo/sax_os_3d_teardown.html` (`:root`, latch pills, bucket chips, `BUCKET_META`), and a `@media (prefers-color-scheme: dark)` companion block inside `scripts/export_cfo_audit_packet.py` (preserving print-safe light default).
- **Label Decluttering**: Live Self-REA emits **47 / 102** entities labeled `CANDIDATE KEEP_DETERMINISTIC: <file>.py`. Re-enabled bounding-box overlap culling in `MICRO` view for non-selected entities (removed `&& zoomTier !== 'MICRO'`), capped non-selected `audit:hypothesis:amelioration:keep_deterministic:` labels to `MAX_KEEP_DET_LABELS = 6` (selected entity always wins), and rendered a single deterministic summary pill `+<N> KEEP_DETERMINISTIC [HYP · HOLD]` at the suppressed centroid.

### 3. Front-to-Back Route & White-Hat / Gray-Hat Hardening (`aurex/surface_visual_server.py`, `scripts/export_cfo_audit_packet.py`)
- **`aurex/surface_visual_server.py`** (`surface`, existing approved module; zero new `aurex/` modules):
  - `do_GET`: returns `405` (`Allow: POST`) instead of `404` when a `POST`-only route (`_POST_ONLY_ROUTES` / `_XAELI_POST_ROUTES`) is requested via `GET` (after loopback Origin check).
  - `GET /api/sax-os/self-rea?format=mse`: routes header/body writes through `_send_headers_safe` and `_write_response_bytes`.
  - HTTP Parameter Pollution (HPP) defenses: rejects duplicate single-value query params (`400`) on `GET /api/imperium/visual-routing` (`as_of`), `GET /api/imperium/unified-workspace` (`as_of`, `context`, `q`, `tenant`, `scope`), and `POST /api/intake/csv` (`text/csv` params `contract_kind`, `filename`, `authorize_read_only`).
  - `GET /api/health`: added explicit additive `"live_inference": "HOLD"` and `"mnemosyne_tier2": "LOCKED"` keys.
- **`scripts/export_cfo_audit_packet.py`** (`surface`):
  - Added `MAX_INPUT_JSON_BYTES = 16 MiB` bound on `--report-json` and `--records-json` CLI reads.
  - Added `_SAFE_TENANT_ID_RE` validation inside `_validate_forensic_report()` and CLI `--tenant-id`.
  - Explicitly locked `"LIVE_INFERENCE": "HOLD"` and `"MNEMOSYNE_TIER2": "LOCKED"` inside `source_manifest.json` `governance_locks`.
- **`aurex/surface_visual_routing.py` & `aurex/sax_os_rea_engine.py`**: audited read-only; no contract defects found and left untouched to preserve `scene_sha256` stability.

### 4. Fresh Scoped Self-REA Audit (Read-Only)
- `schema`: `valexii.audit.self_rea_scoped_report.v1`
- `report_sha256`: `a3deac13c3bd1ede4c2693929eff3bb4ff576e0b690bd76bbccda2895bfda1b8`
- `contains_secrets`: `false` | `contains_source_text`: `false`
- **Coverage**: `runtime`: **172/172** (`coverage: 1.0`, `deferred: 0`, `entities: 4605`, `truncated: false`); `frontend`: **7/7** (`coverage: 1.0`); `scripts`: **15/15** (`coverage: 1.0`); `tests`: **182/182** (`coverage: 1.0`).
- **Module Manifest Match**: **172/172** exact (`added: []`, `missing: []`).

### 5. Deliverables
- `tests/test_legacy_redux_v26.py`: stdlib-runnable + pytest-compatible suite covering Bug #1 (`node --check` + Node harness against real Self-REA payload), dark companion palette + external-URL ban + label decluttering, 172/172 manifest & 3-key allowlist locks, white-hat invariants & Decimal conservation, gray-hat hostile/oversized CSV & JSON + stale/expired/wrong-scope/rollback/cross-tenant receipt checks, and live loopback HTTP adversarial suite (`400/403/405/413`).
- `docs/LEGACY_REDUX_V26_AGENT_HANDOFF.md` (this document).
- `docs/LEGACY_REDUX_V26_CHANGED_SOURCE_PATHS.txt` (exact 7-file delta list).

## Measured Sandbox Verification Results (Python 3.13.5 stdlib-only, Node v22.24.0, `-W always`)
- `python3 -m py_compile aurex/surface_visual_server.py scripts/export_cfo_audit_packet.py tests/test_legacy_redux_v26.py`: **PASS** (exit 0).
- `python3 -W always tests/test_legacy_redux_v26.py`: **PASS 6/6 in 2.46s** (0 warnings).
  - Honest sandbox note: `V26_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE` (`openpyxl` absent in system stdlib Python; runs live on host `.venv-med`).
- `python3 -W always tests/test_seal_v25.py`: **PASS 4/4** (0 warnings; `SEAL_V25_ED25519_RUNTIME=UNAVAILABLE_ON_SANDBOX`).
- `python3 -W always tests/test_remediation_v22_1.py`: **PASS 7/7 in 0.72s** (0 warnings, `172/172` exact match).

## Host `.venv-med` Verification Commands (Dell OptiPlex Migration Gate)
```bash
# Run V26 suite with live loopback HTTP server adversarial checks (requires openpyxl)
pytest -q tests/test_legacy_redux_v26.py

# Re-verify V25 Ed25519 + OASIS SARIF schema validation and V22.1 manifest locks
pytest -q tests/test_seal_v25.py tests/test_remediation_v22_1.py

# Confirm exact V26 delta and frozen HEAD
git rev-parse --short HEAD && cat docs/LEGACY_REDUX_V26_CHANGED_SOURCE_PATHS.txt
```

## Remaining HOLDs & Boundaries
- Host `.venv-med` execution is required for live loopback HTTP server adversarial verification (`V26_LIVE_HTTP_SERVER=PASS`), live Ed25519 signing/verification, and live locked DuckDB execution.
- Manual browser visual sign-off on `127.0.0.1:8788` (`SAX.OS REA -> Self-REA (FAMIX/MSE)`) remains required (`OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_UNOBSERVED`).
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | INDEPENDENT_ACCEPTANCE=HOLD`.
- `THE SYSTEM MAY NEVER BE ITS OWN SOLE WITNESS.`
