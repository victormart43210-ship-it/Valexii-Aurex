# MNEMOSYNE ELITE_002 — OPERATION ANASTYLOSIS (V37) AGENT HANDOFF

## Scope Delivered
Implemented Operation Anastylosis (V37) strictly within existing approved modules (`aurex/` **172/172** manifest match, `_DISPATER_WEB_ALLOWLIST` **3 keys**, zero external URLs/CDNs/fonts, zero `vendor/` bloat, zero GPL/AGPL dependencies).

1. **Workstream 1 — HUD Declutter & Pure `3D | 4D` Transport (`demo/dispater_surface_visual.html`)**:
   - Removed the visible `3.75D` button from `#obsidian-mode-group` so users see strictly **`3D | 4D`**.
   - Preserved backward compatibility: JS `setObsidianViewMode('3.75D')` and `'2.75D'` safely alias to `'4D'`, and backend `/api/imperium/obsidian-mirror-export` continues accepting `'3.75D'`.
   - Decluttered `#top-bar` into a max-2-row precision instrument header (`max-height:76px`, preserving `padding:5px 10px`, `min-height:40px`, `border-top:2px solid`, docked `#xaeli-orb-btn`, `#gov-badge`, `DISPATER | SAX.OS`, `#saxos-morphology-badge`, `#dataset-sel`, `#search-input`, `Overview`, `Flow/DOT`, `3D Teardown`, **`CAD & View ▾`**, **`Ops ▾`**).
   - Preserved all existing V26–V36 DOM IDs inside collapsible matte-obsidian popovers (`#cad-view-popover`, `#ops-popover`).
   - Kept `#bottom-bar` as the 2-row dock (`3D | 4D`, Play, horizontal `1.intake -> 2.audit -> 3.gate -> 4.surface`, scrubber, `t0..t3 · ANCHORED` on Row 1; Legend + `EMET PROD=HOLD ...` on Row 2).
   - Zero `innerHTML` in V37 JS; matte obsidian tokens (`#070B12`, `#0D131F`, `#162032`, `#1F2D45`) and `tabular-nums`.

2. **Workstream 2 — SAX.OS Adaptive Morphology & Pure-Stdlib DXF Blueprint (`aurex/surface_visual_projection.py`)**:
   - `build_adaptive_morphology_profile(dataset=..., as_of_date=..., root_dir=..., domain_signal_override=...)` using exact `Decimal` weights (sum = `1.0000`, `ROUND_HALF_EVEN`, zero floats) across Financial Leakage, DOT/Safety Holds, Equipment Docs, and Labor/Overtime.
   - Topologies mapped deterministically:
     - `FLEET_DOT_DOMINANT` → `LINEAR_CORRIDOR_SPINE`
     - `LEAKAGE_DISPUTE_DOMINANT` → `TERRACED_STRATIGRAPHY`
     - `LABOR_OVERTIME_DOMINANT` → `RADIAL_COURTYARD`
     - `BALANCED_INDUSTRIAL` → `TWIN_WING_COMPOUND`
   - Stratified layers (`EXTANT_VERIFIED`, `EXCAVATION_VOID`, `ANASTYLOSIS_CANDIDATE`) and bidirectional `temporal_reconstruction_sequence` (`PAST_RUIN <-> PRESENT_AUDIT <-> AMELIORATED_BLUEPRINT`) tied to `audit_amelioration_chart.py` playbook actions (`AUTO_CLEAR_ALLOWED=False`).
   - Pure-stdlib bounded ASCII DXF exporter (`export_morphology_dxf_blueprint`, AutoCAD R2010 `AC1024`) and fail-closed reader (`parse_dxf_blueprint_summary`) across `EXTANT_VERIFIED`, `HOLD_DEFECT`, `AMELIORATION_SHELL`, and `GRID_AXES`.
   - `build_anastylosis_adapter_hooks()` registering the 5 permissive OptiPlex hooks (`potree` BSD-2-Clause, `smithsonian_voyager` Apache-2.0, `openseadragon` BSD-3-Clause, `ezdxf` MIT, `dxf_parser` MIT) with `enabled=False`, `status="ABSENT_HOOK_ONLY"`, `gpl_agpl_rejected=True`, `rejected_copyleft_packages=["3dhop", "meshlab", "xeokit"]`.

3. **Workstream 3 — Reconstruction Mechanics & Read-Only Endpoint (`aurex/surface_visual_server.py` + `demo/dispater_surface_visual.html`)**:
   - Registered read-only `GET /api/imperium/adaptive-morphology` in `_GET_ONLY_ROUTES` and `do_GET`: loopback Origin 403, HPP single-value check on `dataset`/`as_of_date`/`format` (`json` | `dxf`), 405 on POST, `allow_nan=False`, `X-Payload-SHA256`, `Content-Disposition` attachment for DXF.
   - Wired inside `CAD & View ▾` popover:
     - **Anastylosis Render Mode** *(Voyager)*: `Solid` | `X-Ray` | `Blueprint` + CAD layer filter pills.
     - **Cross-Section Clipping Slider** *(Potree)*: Three.js `renderer.localClippingEnabled = true` + `THREE.Plane` clipping plane (+ Canvas2D cut line).
     - **"Then vs. Now" Reconstruction Curtain** *(OpenSeadragon)*: blends `PAST_RUIN` vs translucent `#38BDF8` `AMELIORATED_BLUEPRINT` shells linked to Amelioration Actions with camera strictly anchored.
     - **`Export DXF`**, **`4K Clarity`**, **`2D Slice`**, **`Exploded`**, `#teardown-stage`, `#teardown-range`, **`+`/`-`**, and **`Reset`**.

## Legacy Test Notes (Untouched per `AGENTS.md` Rule 7)
- `tests/test_obsidian_mirror_v27.py:110` (`'data-obsidian-mode="3.75D"' in html`) and line `153` (`state.obsidianMode === '3.75D'`) reflect the pre-V37 visible `3.75D` button contract and were intentionally left untouched.
- `tests/test_obsidian_visual_v28.py:107` (`'data-obsidian-mode="3.75D"' in row1`) similarly reflects the pre-V37 visible `3.75D` button contract and was intentionally left untouched.
- `git rev-parse --short HEAD` is `248cbdd` (pre-existing repo state); no `git commit` or `git push` was run.

## Governance Locks Preserved
`PRODUCTION=HOLD`, `FINANCIAL_AUTHORITY=NONE`, `COMPLIANCE_AUTHORITY=NONE`, `LIVE_INFERENCE=HOLD`, `MNEMOSYNE_TIER2=LOCKED`, `ADVISORY_ONLY`, `AUTO_CLEAR_ALLOWED=False`, `RECOVERY=$0.00`.
