# MNEMOSYNE ELITE_002 — OPERATION AEGEAN-TOKYO BRIDGE (V36) — AGENT HANDOFF

## Scope, Hard Locks & Integrity Baseline
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Git Discipline**: Zero `git commit`, merge, or `git push` executed inside the sandbox.
- **Module & Allowlist Locks**:
  - `aurex/`: strictly **172/172** modules matching `docs/AUREX_APPROVED_MODULE_MANIFEST.json` (zero added/renamed/deleted `aurex/*.py`).
  - `_DISPATER_WEB_ALLOWLIST`: strictly **3 keys** (`imperium-graph-engine.mjs`, `renderer-adapter.mjs`, `scene-contract.mjs`).
  - `_GET_ONLY_ROUTES`: **34** routes (added `/api/imperium/samsara-excel-forensics`).
- **Operating Locks**: `PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | PERMITTED_EFFECT=NONE | STATUS=ADVISORY_ONLY | RECOVERY=$0.00`.
- **Arithmetic & Commercial IP Hygiene**: Exact `Decimal` / integer-cents arithmetic ONLY (recursive zero-float assertions across engines, HTTP payloads, and CLI outputs). Zero external URLs/CDNs/fonts (only the SVG XML namespace literal `http://www.w3.org/2000/svg` inside DOM `createElementNS`), zero pip/npm installs, zero AGPL/GPL packages. All 5 V36 OptiPlex adapter hooks (`embulk`, `fluent_bit`, `dgsh`, `umlgraph`, `cheetah_grid`) are staged as `ABSENT_HOOK_ONLY`, `OPTIPLEX_ONLY`, `live_executed=False`.
- **UI Safety**: Zero `innerHTML` anywhere in `demo/dispater_surface_visual.html` (V36 caught and replaced a comment mention to keep V34's strict whole-file invariant green). Preserved `#bottom-bar`, `#xaeli-orb-btn`, `#slice-inset`, V26-V35 DOM IDs, and anchored-camera 4D playback hooks.

## Implemented Changes (Exact 9-File V36 Delta)
1. **`aurex/intake_archive_corpus.py`** (`intake`):
   - Added `build_aegean_tokyo_adapter_hooks()` registering `embulk` (`Apache-2.0`), `fluent_bit` (`Apache-2.0`), `dgsh` (`Apache-2.0`), `umlgraph` (`BSD-3-Clause`), and `cheetah_grid` (`MIT`) as `ABSENT_HOOK_ONLY`.
   - Added `auto_guess_and_route_drop(filename, raw_bytes)` implementing `Input -> Sniffer -> Normalizer -> Quarantine` with exact `Decimal` parsing (never coerces invalid values to 0):
     - `SAMSARA_HOS_ELD_CSV` -> 49 CFR Part 395 violations & approaching-overtime alerts.
     - `SAMSARA_DVIR_CSV` -> 49 CFR Part 396.11 unclosed/unsigned safety defect flags (ambiguous mechanic sign-off quarantined).
     - `SAMSARA_TELEMETRY_CSV` -> odometer miles & engine hours for Obsidian Equipment Registry PM checks.
     - `LEGACY_EXCEL_XLSX` -> OOXML ZIP container validation (`PK\x03\x04` + `xl/`).
     - `QUICKBOOKS_OPENINVOICE_CSV` -> delegates to `normalize_tabular_contract_rows()`.
     - Unrecognized formats, binary payloads, malformed numerics, or missing required keys -> `quarantined_records` (`unknown != pass`).
2. **`aurex/audit_business_reconstruction.py`** (`audit`):
   - Added pure-stdlib `audit_xlsx_formula_forensics(raw_xlsx_bytes, source_name=...)` using `zipfile` + `xml.etree.ElementTree` (ZERO `openpyxl`, bounded zip-bomb & XML `DOCTYPE`/`ENTITY` guards, symlink/traversal/encryption rejection):
     - Detects Excel formula errors (`#REF!`, `#VALUE!`, `#DIV/0!`, `#NAME?`, `#N/A`, `#NUM!`).
     - Detects hardcoded numeric overrides breaking formula-column consistency.
     - Detects formula-vs-cached-`<v>` drift using a safe recursive-descent exact `Decimal` evaluator (zero `eval()`), missing cached values, and fragile cross-sheet/external workbook links.
     - Emits deterministic **DuckDB/`Decimal` Optimization Blueprint** (`AUTO_APPLY_ALLOWED=False`, `ADVISORY_ONLY`).
   - Added `build_samsara_excel_forensics_report(...)` uniting Samsara HOS/DVIR/PM alerts (checked against Obsidian Equipment Registry asset classes & PM intervals), `.xlsx` forensics, blueprint, and governance locks, with pure-stdlib synthetic fixtures for `basin_ridge` and `iron_ledger_clean`.
3. **`aurex/surface_visual_projection.py`** (`surface`):
   - Added `build_samsara_excel_forensics_projection(...)` emitting a `umlgraph`-inspired declarative lineage graph (`nodes`, `edges`, `adapter_stage`, `quarantine_count`) tracing `Raw Drop -> Auto-Guess Adapter -> Formula Forensics / Samsara DOT / Financial Recon -> Monday-Morning Packet`, plus Cheetah-Grid-ready `forensics_table_rows` with `focus_select_id`.
4. **`scripts/dispater_rescue_unix.py`**:
   - `dgsh`-style Unix CLI supporting `--dataset <name> --xlsx <optional_path> --samsara-csv <optional_path> (repeatable) --as-of-date <iso> --format json|summary`, stdout clean output, stderr diagnostics, POSIX exit codes (`0=CLEAN`, `2=HOLD_OR_FORENSIC_FINDING`, `1=ERROR`).
5. **`aurex/surface_visual_server.py`** (`surface`):
   - Registered `"/api/imperium/samsara-excel-forensics"` in `_GET_ONLY_ROUTES` and added read-only `do_GET` handler (`parse_qs` at top of branch, loopback Origin `403`, HPP single-value param check `400`, `405` on POST, `allow_nan=False`, byte-level `X-Payload-SHA256`).
6. **`demo/dispater_surface_visual.html`** (`surface`):
   - Added `.v36-rf-*` matte-obsidian styling and `renderRescueForensicsCard(hub, state.dataset || 'mesa_october')` inside `openOwnerFlowInspector()` below `renderProcessMiningCard(...)`:
     - **UMLGraph-style inline SVG lineage blueprint** (`#0D131F` cards, `#1F2D45` connectors, `#22C55E`/`#F59E0B`/`#EF4444`/`#38BDF8` semantic badges) built via `document.createElementNS`.
     - **Cheetah-Grid-inspired sticky-header forensics table** (`tabular-nums`, safe `el()` DOM only) with 1-click `selectById()` focus + Blueprint tab.
7. **`tests/test_aegean_tokyo_v36.py`**:
   - 7-test stdlib + pytest suite (zero `openpyxl` skips): hard locks & adapter hooks, Samsara HOS/DVIR/Telemetry routing & quarantine, pure-stdlib `.xlsx` ZIP/XML formula forensics + XXE guard, lineage projection clean vs hold, unconditional live loopback `ThreadingHTTPServer` (`V36_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`), CLI subprocess exit codes `0` and `2`, `node --check` + zero external URLs + zero `innerHTML`.
8. **`docs/AEGEAN_TOKYO_V36_AGENT_HANDOFF.md`**: This handoff summary.
9. **`docs/AEGEAN_TOKYO_V36_CHANGED_SOURCE_PATHS.txt`**: Exact 9-file V36 delta list.

## Verified Metrics Snapshot (`as_of_date=2026-10-15`)
- **`basin_ridge`**: `status=HOLD_OR_FORENSIC_FINDING`, `xlsx_findings=4` (`HARDCODED_OVERRIDE: 1`, `CACHED_VALUE_DRIFT: 1`, `FORMULA_ERROR: 1`, `CROSS_SHEET_LINK: 1`), `optimization_blueprint_rules=4`, `samsara_alerts=5`, `quarantined=0`, `lineage_nodes=6`, `lineage_edges=7`, `forensics_table_rows=9`, `projection_sha256=9b1715763ca44f4e...`.
- **`iron_ledger_clean`**: `status=CLEAN_CANDIDATE`, `xlsx_findings=0`, `optimization_blueprint_rules=0`, `samsara_alerts=0`, `quarantined=0`, `lineage_nodes=6`, `lineage_edges=7`, `forensics_table_rows=0`, `projection_sha256=01f7e8937de8c35f...`.

## Verification Results
- `python3 -m py_compile` across all modified/new V36 Python files: **PASS** (exit 0).
- `python3 -W always tests/test_aegean_tokyo_v36.py`: **PASS 7/7** (`V36_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`).
- `python3 -W always tests/test_enterprise_shield_v35.py`: **PASS 8/8** (`V35_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`).
- `python3 -W always tests/test_process_prism_v34.py`: **PASS 6/6** (includes whole-file zero-`innerHTML` invariant & `node --check`).
- `python3 -W always tests/test_iron_ledger_v33a.py`: **PASS 7/7** (`V33A_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`).
- `python3 -W always tests/test_comprehension_rtk_v32.py`: **PASS 6/6** (`V32_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`).
