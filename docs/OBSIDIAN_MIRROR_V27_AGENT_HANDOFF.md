# OPERATION OBSIDIAN MIRROR (V27 LITE)

## Scope, Anchor & Operating Locks
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67` (zero commits, merges, or pushes).
- **Module Lock**: `aurex/` strictly unchanged at **172/172** modules; `docs/AUREX_APPROVED_MODULE_MANIFEST.json` untouched.
- **Allowlist & Boundary Locks**: `_DISPATER_WEB_ALLOWLIST` strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`); `CAPABILITY_SPECS` strictly **10 entries**; `docs/surface/OPTIONAL_JS_MANIFEST.json` untouched; zero `vendor/` edits; zero external URLs/CDNs/fonts/network calls (only the W3C SVG XML namespace literal `http://www.w3.org/2000/svg` is present in `demo/dispater_surface_visual.html`).
- **Operating Locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | STATUS=ADVISORY_ONLY | PERMITTED_EFFECT=NONE | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.

## Implemented Changes (Exact 6-File Delta)

### 1. 4D Temporal Playback (`demo/dispater_surface_visual.html`)
- Added compact `3D` / `3.75D` / `4D` view-mode toggle group (`#obsidian-mode-group`) in `#bottom-bar` with `aria-pressed` state:
  - `3D`: default orthographic assembly render.
  - `3.75D`: translucent dashed cyan (`#38BDF8`) ghost-shell target envelopes rendered in `render()` without changing financial totals or camera.
  - `4D`: Obsidian Mirror timeline mode (`OBSIDIAN_MIRROR_4D · t0..t3`) highlighting entities on the active layer (`1.intake -> 2.audit -> 3.gate -> 4.surface`).
- Added `Play` / `Pause` button (`#btn-obsidian-play`) and live readout (`#obsidian-time-readout`):
  - Snapshots the camera anchor (`yaw`, `pitch`, `zoom`, `target`, `panX`, `panY`), rewinds to `t0` (`1.intake`), and steps `1.intake -> 2.audit -> 3.gate -> 4.surface` with camera **strictly anchored** (never calls `applyPreset()` — no skydive).
  - Honors `prefers-reduced-motion: reduce`, `document.hidden` (`visibilitychange`), manual scrub, `Reset`, and scene reloads (`applyScenePayload`).
  - Stays fail-closed/disabled when `getReplaySteps(scene)` returns `[]` (e.g., Self-REA scenes without `replay_scrubber`).

### 2. Convergence Hub (`demo/dispater_surface_visual.html`)
- Replaced the three scattered bottom sections inside `openOwnerFlowInspector()` (keeping `#btn-flow`, exact Decimal USD financial flow rows, and SHA-256 audit packet export buttons intact) with **one clickable Convergence Hub** (`.v27-hub`) with interactive filter chips (`All`, `Compliance`, `Approaching OT`, `Overtime`, `Alerts`):
  1. **Employee Compliance** — `V / H / U` summary counts + clickable employee rows (`selectById('intake:employee:...')`).
  2. **Approaching-Overtime** — exact integer-hundredths check (`32.00 <= reg_hours <= 39.99`, `ot_hours == 0.00`), labeled `HEURISTIC_ADVISORY_ONLY`.
  3. **Overtime Totals** — exact integer-hundredths/cents sums (`regularHours`, `overtimeHours`, `paidHours`, `paidLaborUsd`; zero float accumulation; rejects `float`/`bool`).
  4. **Pattern Alerts** — cross-CSV discrepancies, employee `hold_flags`, and non-verified equipment/DOT/pressure-iron holds with click-to-focus.
- Added `Export Obsidian JSON` button (`#btn-export-obsidian-json`) wired to read-only `GET /api/imperium/obsidian-mirror-export` with live `X-Export-SHA256` readout. Safe `el()` DOM creation only; zero `innerHTML`.

### 3. Static Offline Adapter Hooks & JSON-Only Export Contract (`aurex/surface_visual_projection.py`, `aurex/surface_visual_server.py`)
- **`aurex/surface_visual_projection.py`** (`surface`, existing approved module; zero new `aurex/` files):
  - `build_offline_adapter_hooks()` (`valexii.obsidian_mirror.adapter_hooks.v1`): declares disabled-by-default (`enabled: False`, `status: "ABSENT_HOOK_ONLY"`, `upstream_integrated: False`, `install_on_chromebook: False`, `cdn_allowed: False`, `execution_authority: "NONE"`) hooks for:
    - `graphology_sigma` (`surface` — Graphology / Sigma.js)
    - `3d_force_graph` (`surface` — 3d-force-graph)
    - `ruptures` (`audit` — changepoint detection)
    - `stumpy` (`audit` — matrix-profile motif/anomaly alerts)
    - `outlines` (`gate` — constrained JSON-schema decoding contract; `live_inference: "HOLD"`)
  - `build_obsidian_mirror_export()` (`valexii.obsidian_mirror.export.v1`): strict JSON-only timeline + Convergence Hub export for quantized LLM -> Portable OS handoff (`pii_display_names_omitted: True`, exact 2-dp `Decimal` strings, canonical `export_sha256`, anchored 4-layer timeline, `ADVISORY_ONLY` / `NONE` / `HOLD` / `LOCKED` governance locks).
  - `validate_obsidian_mirror_export()`: fail-closed validator rejecting floats/bools in Decimal fields, `UNKNOWN -> VERIFIED` promotion, weakened governance locks, `LIVE_INFERENCE != HOLD`, `MNEMOSYNE_TIER2 != LOCKED`, enabled adapters, external URLs, and tampered `export_sha256`.
- **`aurex/surface_visual_server.py`** (`surface`, existing approved module):
  - Registered read-only `GET /api/imperium/obsidian-mirror-export` in `_GET_ONLY_ROUTES` and `do_GET` (loopback Origin check, HPP single-value param validation for `dataset`, `as_of_date`, `view_mode`, `selected_id`, `405` on POST, `X-Export-SHA256` header, `allow_nan=False`).
  - Added additive `obsidian_mirror_adapters` summary inside `GET /api/imperium/scene-contract` without altering any existing key or `_DISPATER_WEB_ALLOWLIST`.

### 4. Deliverables
- `tests/test_obsidian_mirror_v27.py`: stdlib-runnable + pytest-compatible verification suite.
- `docs/OBSIDIAN_MIRROR_V27_AGENT_HANDOFF.md` (this document).
- `docs/OBSIDIAN_MIRROR_V27_CHANGED_SOURCE_PATHS.txt` (exact 6-file delta list).

## Measured Sandbox Verification Results (Python 3.13.5 stdlib-only, Node v22.24.0, `-W always`)
- `python3 -m py_compile aurex/surface_visual_projection.py aurex/surface_visual_server.py tests/test_obsidian_mirror_v27.py`: **PASS** (exit 0).
- `python3 -W always tests/test_obsidian_mirror_v27.py`: **PASS 6/6 in 0.71s** (0 warnings).
  - Honest sandbox note: `V27_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE` (`openpyxl` absent in system stdlib Python; runs live on host `.venv-med`).
- `python3 -W always tests/test_legacy_redux_v26.py`: **PASS 6/6 in 2.22s** (0 warnings; `V26_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`).
- `python3 -W always tests/test_remediation_v22_1.py`: **PASS 7/7 in 0.65s** (0 warnings; `172/172` exact match, `_DISPATER_WEB_ALLOWLIST` strictly 3 keys).

## Host `.venv-med` Verification Commands (Dell OptiPlex Migration Gate)
```bash
# Run V27 suite with live loopback HTTP /api/imperium/obsidian-mirror-export checks (requires openpyxl)
pytest -q tests/test_obsidian_mirror_v27.py

# Confirm V26 & V22.1 regression suites remain green
pytest -q tests/test_legacy_redux_v26.py tests/test_remediation_v22_1.py

# Confirm exact V27 delta and frozen HEAD
git rev-parse --short HEAD && cat docs/OBSIDIAN_MIRROR_V27_CHANGED_SOURCE_PATHS.txt
```

## Remaining HOLDs & Boundaries
- Host `.venv-med` execution is required for live loopback HTTP verification of `/api/imperium/obsidian-mirror-export` (`V27_LIVE_HTTP_SERVER=PASS`) and `/api/imperium/scene-contract`.
- All 5 offline adapter hooks (`graphology_sigma`, `3d_force_graph`, `ruptures`, `stumpy`, `outlines`) remain strictly `ABSENT_HOOK_ONLY` (`enabled: False`) on Chromebook; no pip/npm installs performed.
- Manual browser visual sign-off on `127.0.0.1:8788` (verifying `3D`/`3.75D`/`4D` toggle, anchored `Play`, and Convergence Hub layout) remains required (`OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_UNOBSERVED`).
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | INDEPENDENT_ACCEPTANCE=HOLD`.
