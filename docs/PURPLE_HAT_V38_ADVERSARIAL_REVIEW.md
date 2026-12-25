# Purple-Hat Adversarial Security & UI/UX Audit — V38.1 (Operation Aerospace REANA)

**VERDICT: PASS**  
**Scope:** Read-only verification of V38.1 remediations across `aurex/surface_visual_projection.py`, `aurex/surface_visual_server.py`, `aurex/surface_visual.py`, `demo/dispater_surface_visual.html`, `demo/sax_os_3d_teardown.html`, and `tests/test_aerospace_reana_v38.py` + `tests/test_anastylosis_saxos_v37.py`.  
**Test Baseline:** `python3 -m unittest tests/test_aerospace_reana_v38.py tests/test_anastylosis_saxos_v37.py` — **12/12 tests passed (`18.204s`, OK)**.

---

## 1. V38.1 Remediation Verification (`PASS`)

1. **Canvas-First Landing (`#monday-brief-panel` Closed by Default): PASS.**
   - `demo/dispater_surface_visual.html:273-283`: `#monday-brief-panel` defaults to `display:none`, enforces `#monday-brief-panel[hidden]{display:none !important}`, and only shows with `.open`.
   - `demo/dispater_surface_visual.html:928,1053`: `#btn-monday-brief` has `aria-expanded="false"` and `<section id="monday-brief-panel" hidden ...>` has no `.open` class.
   - `demo/dispater_surface_visual.html:10455,10498-10510`: `reanaTelemetryState.open` initializes to `false`; `setMondayBriefOpen(open)` toggles `hidden`, `.open`, `aria-expanded`, and calls `closeCompetingDrawers('monday-brief-panel')`.

2. **Top-Bar / Breadcrumb Overlap Fix: PASS.**
   - `demo/dispater_surface_visual.html:217-230,322-327,882-955`: `#top-bar` (`position:static;min-height:40px;height:auto;flex-wrap:wrap`) and `#breadcrumb-bar` (`position:static`) are flex-column children inside `#hud-top-stack` (`position:fixed;top:8px;left:8px;right:8px;display:flex;flex-direction:column;gap:4px`).
   - `demo/dispater_surface_visual.html:8889-8906`: `syncLayoutBoundaries()` + `ResizeObserver` dynamically updates `--topbar-h`, `--crumb-h`, and `--bottombar-h` so drawers/popovers (`top:calc(var(--topbar-h) + var(--crumb-h) + 18px)`) never collide with the header stack.

3. **Dead Trace-Back Links (`gate:hold_interlock` & `setStageLayers`) Removed: PASS.**
   - Zero occurrences of `gate:hold_interlock` in `aurex/surface_visual_projection.py` and `demo/dispater_surface_visual.html`; zero occurrences of `setStageLayers` in `demo/dispater_surface_visual.html`.
   - `aurex/surface_visual_projection.py:5088,5102,5191,5213` and `demo/dispater_surface_visual.html:10422,10514` now target `gate:emet_claim_lattice`, which exists in `aurex/surface_visual.py:2816`.
   - `demo/dispater_surface_visual.html:10461-10496`: `focusLayerOrEntity(preferredId, fallbackLayer)` replaces `setStageLayers`, enabling all 4 layers and resolving valid per-layer entity IDs (`gate:emet_claim_lattice`, `gate:resum_latch`, `gate:observation_boundary`, `audit:core_frame`, `intake:adapter_dock_collar`, `surface:seer_lens`, etc.) or falling back to `entities[0]` / `applyPreset(...)`.

4. **Visible `"EMET"` Replaced with `"CONTROL GATE"` (Main Surface & `/sax-os-3d-teardown`): PASS.**
   - `demo/dispater_surface_visual.html:1367-1375`: `#emet-gov-bar` and `#emet-ws-lock` internal IDs preserved; visible label is `CONTROL GATE`.
   - `demo/dispater_surface_visual.html:5191-5210`: `INSPECTOR_LABEL_ALIASES` maps `emet_claim_state` -> `'Control Gate Claim State'` and `emet_evidence_state` -> `'Control Gate Evidence State'`; `sanitizeVisibleGateText()` rewrites `\bEMET_` / `\bEMET\b` at all dynamic UI sites (`1859,1938,4311,5090,5208,5262,7661,7774`) while preserving 64-char SHA-256 hex hashes. Remaining `"EMET"` occurrences in `demo/dispater_surface_visual.html` are JS comments (`2764,2786,4198,5357`) and the internal status check `lp.status === 'EMET_LEDGER_REPLAY'` (`7410`).
   - `demo/sax_os_3d_teardown.html:476-477`: `#emet-gov-bar` internal ID preserved; visible label is `CONTROL GATE ·`; zero `"EMET"` occurrences anywhere in `demo/sax_os_3d_teardown.html`.

5. **Off-Screen Label Clipping & Select+Hover Anti-Overlap: PASS.**
   - `demo/dispater_surface_visual.html:4354-4359`: Off-screen projected boxes (`box.r < 0 || box.l > vw || box.b < 0 || box.t > vh`) are clipped and counted in `labelsCulled` before `placedLabelBoxes.push(box)` and `labelsShown += 1`.
   - `demo/dispater_surface_visual.html:4312-4317,4361-4385`: Hover (`prio = 125`) is placed ahead of selected (`prio = 120`), and `if (isSelEnt && hitsPlaced(box))` shifts the selected label vertically (`[-16, 16, -32, 32]`) within `[0, vh]` to prevent select+hover overlap.

---

## 2. Hard Locks & Regression Suite (`PASS`)

- **`aurex/` Module Manifest:** **172/172** exact match (`tests/test_aerospace_reana_v38.py:412-417`).
- **`_DISPATER_WEB_ALLOWLIST`:** Strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`) at `aurex/surface_visual_server.py:137-143`.
- **`3D | 4D` Mode Group:** `#obsidian-mode-group` contains strictly `3D` and `4D` (`demo/dispater_surface_visual.html:1350-1353`).
- **`innerHTML` Check:** **0 occurrences** across `demo/dispater_surface_visual.html`, `demo/sax_os_3d_teardown.html`, and `aurex/surface_visual_server.py`.
- **Unit Tests:** `python3 -m unittest tests/test_aerospace_reana_v38.py tests/test_anastylosis_saxos_v37.py` — **12/12 PASS (`18.204s`)**.
