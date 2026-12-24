# CLARITAS V20 R2 — Agent & Owner Handoff

## Scope & Governance Locks
- **Product**: `DISPATER` (within `VALEXII`, core package `aurex/`, 4 layers: `intake`, `audit`, `gate`, `surface`).
- **Base snapshot commit**: `af90d67abc01b72ae56230dae8d9a6837a563757` (`master`).
- **Prior owner-verified V19 checkpoint**: 443/443 passed on source digest `142dec0548bfbb97e1f63d6cf8119b0db2ba45e57362377bf4e2af9cf880e397` (V19 review seal `NOT_CREATED`, `browser_observed: false`).
- **Operating locks**: `PRODUCTION=HOLD`, `MERGE=NONE`, `GITHUB_PUSH=NONE`, `PAID_FALLBACK=OFF`, `FINANCIAL_AUTHORITY=NONE`, `COMPLIANCE_AUTHORITY=NONE`, `LIVE_INFERENCE=HOLD`, `INDEPENDENT_ACCEPTANCE=HOLD`, `OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_STATUS=BROWSER_UNOBSERVED`, `GHOST_FINANCIAL_DELTA_USD="0.00"`, `CONFIRMED_RECOVERY_USD="0.00"`.
- **Lineage note**: Historical `SKYDIVE` and `SHRIKE` references describe design lineage only and are NOT production-qualified runtime components.
- **Zero new dependencies, zero vendor modifications, zero Git index/HEAD edits, zero model weights/secrets/logs committed.**

## Architecture & Data Flow
1. **Canonical capability projection (read-only)**: `aurex/surface_visual_routing.py::build_visual_capability_projection()` derives directly from `aurex/audit_oss_capabilities.py::CAPABILITY_SPECS` and optionally `scripts/post_handoff_self_rea.py::build_system_capability_matrix()` (no competing registry).
2. **Evidence-bound guided tours**: `build_guided_tours()` consumes the admitted synthetic business corpus (`aurex/audit_business_reconstruction.py::build_synthetic_business_corpus(include_ops_events=True)` lazily imported so stdlib-only runtimes degrade honestly to `ABSTAIN`/`UNAVAILABLE`). Disputed evidence stays `DISPUTED_FOR_EXAMINATION` (`promoted_to_verified_claim: False`); missing payment evidence is explicitly distinguished from confirmed unpaid balances.
3. **Loopback HTTP API**: `GET /api/imperium/visual-routing` (optional `?tour=<PLAYBOOK_ID>&as_of=<YYYY-MM-DD>`) served by `aurex/surface_visual_server.py` with strict `_API_CSP`, loopback origin validation, and `405` on `POST`. `_DISPATER_WEB_ALLOWLIST` remains unchanged at the 3 modules (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`) to preserve V19 tests.
4. **Client runtime & adapter**: `dispater-web/renderer-adapter.mjs` exports the 10 typed `READ_ONLY` actions, `validateVisualAction()`, `validatePlaybookProposal()`, `createGuidedTourRunner()`, plus `adapter.getWorkspaceState()`, `adapter.setRoutingBinding()`, and `adapter.dispatchVisualAction()`. `demo/dispater_surface_visual.html` integrates `#v20-tour-bar` directly into the Interactive Business Map with manual-control-always-wins interruption and `v20PanelSeq` stale-fetch cancellation across unified panel fetches.
5. **ELK cache defect fix**: `dispater-web/imperium-graph-engine.mjs::runOmnivisionLayout()` now rejects degenerate zero-sized or out-of-bounds (`Math.abs(x/y) > 1e6`, `width/height <= 0 || > 1e5`) ELK nodes before caching in the bounded LRU cache.

## Owner-Approved Terminology Mapping
| Internal | Owner-Facing |
|---|---|
| `OMNIVISION` | Business Overview |
| `IMPERIUM` | Interactive Business Map |
| `REA` | Business Reconstruction |
| `Amelioration Chart` | Improvement Plan / Amelioration Chart |
| `Ghost Pieces` | Proposed Improvements |
| `Ponytail Focus` | Focus View |
| `MACRO` | Company Overview |
| `MESO` | Business Area |
| `MICRO` | Record Detail |
| `Bitemporal Replay` | Business History |
| `AUESKLIS` | Intelligent Coordination |
| `MNEMOSYNE` | System Knowledge |
| `EMET / VERITAS` | Verification and Governance |
| `XAELI` | Ask XAELI |

## Public Contracts & JSON Shapes
- **10 typed `READ_ONLY` actions (`ALLOWED_VISUAL_ACTIONS`)**:
  `SET_CONTEXT`, `FOCUS_ENTITY`, `HIGHLIGHT_RELATIONSHIP`, `SHOW_EVIDENCE`, `SET_SEMANTIC_SCALE`, `SET_AS_OF`, `SHOW_PROPOSAL`, `FIT_SELECTION`, `RESET_VIEW`, `ABSTAIN`.
- **6 canonical playbooks (`ALLOWED_PLAYBOOK_IDS`)**:
  `TOUR_UNPAID_INVOICE`, `TOUR_MISSING_REVENUE`, `TOUR_RATE_CONFLICT`, `TOUR_EQUIPMENT_MAINTENANCE`, `TOUR_CERTIFICATION`, `TOUR_EVIDENCE_TRACE`.
- **`GET /api/imperium/visual-routing` response (`valexii.surface.visual_routing.v1`)**:
  - `execution_mode`: `"DETERMINISTIC_OWNER_RUN"`
  - `model_directed_execution`: `"HOLD"`
  - `binding`: `{ operation_id, diagnostic_ref, source_revision, projection_revision, mode, knowledge_date }`
  - `supported_playbooks` / `unavailable_playbooks`
  - `workspace_state` (`valexii.surface.workspace_state.v1`, no DOM/selectors/code/files/network/shell/private reasoning)
  - `capability_projection` (`valexii.surface.visual_capability_projection.v1`)
  - `tours` (dict of 6 tour objects with `steps[].action_envelope`)
  - `selected_tour` (object or `null`)
  - `dell_benchmark_design` (`valexii.surface.dell_routing_benchmark_design.v1`, 20 held-out tasks, `executed_inference_count: 0`)
  - `governance_locks`, `browser_status: "BROWSER_UNOBSERVED"`
- **Dell local model proposal contract (`validate_model_playbook_proposal` / `validatePlaybookProposal`)**:
  Strictly ONE `playbook_id` + ONE canonical `entity_id` OR `ABSTAIN` (with `abstain_reason` and null `entity_id`), bound to `operation_id`, `diagnostic_ref`, `source_revision`, `projection_revision`, `knowledge_date`, `ghost_financial_delta_usd="0.00"`, `financial_authority="NONE"`. Rejects multi-step plans, extra fields, injection tokens, and never silently repairs invalid claims.

## Exact V20 Changed Source Paths
See `docs/CLARITAS_V20_CHANGED_SOURCE_PATHS.txt` (9 paths, one repo-relative path per line, no header/blank/comment).

## Loopback Launch & Owner Walkthrough
1. In the owner's qualified Python environment (with `duckdb`, `pytest`, etc.):
   ```bash
   python3 -m aurex.surface_visual_server --port 8788
   ```
2. Open `http://127.0.0.1:8788/` in a local browser (keep `BROWSER_UNOBSERVED` until actually observed and recorded).
3. Walkthrough:
   - Confirm top bar labels (`Import CSV`, `Cash & Compliance`, `Tool Check`, `Ask XAELI`, `ADVISORY_ONLY · HOLD`).
   - Open `Tool Check` -> select `Interactive Map` or `Table` to enter the Interactive Business Map panel.
   - Click each of the 6 Guided Tours (`1. Unpaid Invoice` .. `6. Evidence Trace`), step through `Prev` / `Next`, verify `NOW / WHY / PROOF`, source references, `$0.00` Proposed Improvements delta, and `DETERMINISTIC_OWNER_RUN · AI=HOLD` badge.
   - Test manual-control-always-wins: click any lens chip (`FINANCIAL`, `GOVERNANCE`, etc.) or type in the filter box mid-tour and confirm the tour pauses cleanly.
   - Inspect `Business History` across `2026-10-15` vs `2026-11-30` to confirm event date vs record import date separation.
   - Inspect `Proposed Improvements ($0)` and `AI Models (On Hold)` to verify zero fictional model activity and `$0.00` financial impact.

## Verification Commands
```bash
# Node verification harnesses (zero external network, zero npm install)
node scripts/verify_claritas_v20.mjs
node scripts/verify_surface_v19.mjs
node scripts/verify_imperium_v18.mjs

# Python syntax check
python3 -m py_compile aurex/surface_visual_routing.py aurex/surface_visual_server.py tests/test_claritas_v20.py

# Host-side full regression (requires owner venv with duckdb/pytest/etc.)
pytest -q tests/test_claritas_v20.py
# Plus full 443 preserved test IDs + V20 IDs via launcher verify mode
```

## Isolated Patch Replay Against `af90d67abc01b72ae56230dae8d9a6837a563757`
1. Clone/checkout the base snapshot `af90d67abc01b72ae56230dae8d9a6837a563757` into a clean temporary directory (do not modify the active checkout).
2. Apply the cumulative source-only patch generated outside the sandbox (`git apply --check <patch> && git apply <patch>`).
3. Restore verified local vendor assets (`vendor/cytoscape.min.js`, `vendor/elk.bundled.js`) matching `vendor/VERIFIED_VENDOR_MANIFEST.json` SHA-256 digests and rebuild the isolated Python venv from `pyproject.toml`.
4. Run the Node verification harnesses and full pytest regression (443 preserved exact IDs + new `tests/test_claritas_v20.py` IDs).

## Pending Qualifications & Limitations
- **Sandbox Python**: System `/usr/bin/python3` lacks `duckdb`/`pytest`; full pytest (including live DuckDB corpus route verification and 443 preserved IDs) must run in the owner's host verification launcher.
- **Browser observation**: `BROWSER_UNOBSERVED` — no live browser rendering or screenshot capture executed inside the sandbox.
- **Local AI inference**: `LIVE_INFERENCE=HOLD` — Chromebook RAM `< 1280 MiB` + headroom; Dell qualification of the 20-task held-out routing benchmark remains pending.
- **Three.js / WebGL2**: `RESOURCE_HOLD_FOR_DELL`.
- **Independent acceptance & V20 seal**: `HOLD` until host-side regression, cumulative patch replay proof, secret/SARIF scan, and owner visual walkthrough are completed independently.
