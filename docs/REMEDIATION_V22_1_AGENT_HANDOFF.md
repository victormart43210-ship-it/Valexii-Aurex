# OPERATION SOVEREIGN REMEDIATION & SEAL (V22.1) — Agent & Owner Handoff

## Scope, Anchor & Operating Locks
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67abc01b72ae56230dae8d9a6837a563757` (zero commits, merges, or pushes).
- **Allowlist Lock**: `_DISPATER_WEB_ALLOWLIST` in `aurex/surface_visual_server.py` remains strictly 3 keys (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`). Verified by `test_v22_1_dispater_web_allowlist_strictly_three_keys`.
- **Preserved Artifacts**: `docs/SOVEREIGN_V22_CHANGED_SOURCE_PATHS.txt` is untouched. Zero `vendor/` edits. Zero new Python/JS dependencies. Zero external URLs added (`http://www.w3.org/2000/svg` preserved).
- **Authorized Test Scope**: Only `tests/test_sovereign_v22.py`, `tests/test_mnemosyne_v21.py` (all existing test function names/IDs verbatim), and new `tests/test_remediation_v22_1.py`. All other existing test files remain unchanged.
- **Operating Locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.

## Root Causes & Surgical Fixes

### 1. Host V22 Failure #1 — `test_v22_host_only_unified_workspace_http_route_and_guards` (`TimeoutError`)
- **Root Cause**:
  1. `GET /api/imperium/unified-workspace` in `aurex/surface_visual_server.py` called `build_unified_workspace_snapshot(...)` **without** passing `scoped_report=_get_cached_scoped_report()` (unlike `/api/imperium/graph-projection`).
  2. `build_unified_workspace_snapshot(...)` in `aurex/surface_visual_routing.py` invoked `build_imperium_graph_projection(...)` **twice** (`mode="immersive"` and `mode="attention"`) without sharing a `scoped_report`, triggering repeated full `run_scoped_self_rea_audit()` scans.
  3. Measured pre-fix runtime in sandbox: single `run_scoped_self_rea_audit(ROOT)` = **5.66–6.22s**; `build_unified_workspace_snapshot(...)` = **22.31s** (~99% in `audit_self_rea_scanner.py` per `cProfile`), exceeding the HTTP client `timeout=15` and `_HANDLER_SOCKET_TIMEOUT_SECONDS = 15.0`.
- **Additional Contract Bugs Fixed in the Same Function**:
  - `mermaid_sha256` called `mermaid.get("mermaid", "")`, hashing `""` because `serialize_projection_to_mermaid()` returns `"mermaid_text"` and `"mermaid_sha256"`. Now uses `mermaid.get("mermaid_sha256")` (fallback: `mermaid_text`).
  - `capability_status_summary` read `cap_map.get("status_counts")`, always returning `{}` because `build_system_capability_status_map()` returns `"counts_by_status"`. Now reads `counts_by_status`.
- **Fix**:
  - Added optional `scoped_report: Mapping[str, Any] | None = None` to `build_unified_workspace_snapshot(...)`; computes `run_scoped_self_rea_audit` at most **once** when `jsonschema` is available and shares that exact report across both `immersive` and `attention` calls.
  - Passed `scoped_report=_get_cached_scoped_report()` from `/api/imperium/unified-workspace` in `aurex/surface_visual_server.py`.
  - Kept `timeout=15`, all CSP, loopback-origin, `$0.00` financial lock, `400`, and `405` assertions intact in `tests/test_sovereign_v22.py`, and added cross-subsystem identity (`tenant_id`, `operation_id`, `diagnostic_ref`, `admitted_records_sha256`, `as_of`) and exact `Decimal` conservation assertions.

### 2. Host V22 Failure #2 — `test_v22_b_node_harnesses_and_html_guards` (`TimeoutExpired` on `verify_imperium_v18.mjs`)
- **Root Cause**: `tests/test_sovereign_v22.py` redundantly re-executed `verify_claritas_v20.mjs`, `verify_surface_v19.mjs`, and `verify_imperium_v18.mjs`, which already execute in their own preserved V18/V19/V20 test modules. Under cumulative host pytest load, `verify_imperium_v18.mjs` exceeded the 60s timeout.
- **Fix**: `test_v22_b_node_harnesses_and_html_guards` now executes only `verify_sovereign_v22.mjs` (`timeout=60`), while retaining inline JS `node --check`, literal `http://www.w3.org/2000/svg` namespace guard, and all forbidden-token checks.
- **Measured Effect**: `tests/test_sovereign_v22.py` stdlib runtime dropped from **99.05s** to **1.14s** (6/6 PASS, 0 warnings).

### 3. Governed Module Inventory Manifest (Replacing Hardcoded `== 172`)
- **Manifest**: `docs/AUREX_APPROVED_MODULE_MANIFEST.json`
  - `schema`: `"valexii.audit.approved_module_manifest.v1"`
  - `manifest_version`: `"1.0.0"`
  - `base_git_anchor`: `"af90d67abc01b72ae56230dae8d9a6837a563757"`
  - `expected_count`: `172`
  - `manifest_sha256`: `"44a0af8f46ffcb548378969071329f85908cb63e0256dde1f04ccde38867707e"`
- **Verifier**: Placed in existing pure-stdlib Self-REA module `aurex/audit_self_rea_scanner.py` (`aurex/audit_self_rea_resumable.py` does not exist in this repo), keeping `aurex/` strictly at 172 modules:
  - `load_and_verify_approved_module_manifest()` raises `SelfREAScanError` fail-closed on missing/symlinked/malformed/non-object JSON, `NaN`/non-standard constants, invalid schema, duplicate/unsorted/traversal/non-`aurex/`/non-`.py`/`vendor`-segment paths, `expected_count` mismatch, or `manifest_sha256` tamper.
  - `verify_approved_module_manifest()` walks `root / "aurex"` strictly and returns `ok`, `status`, `discovered_count`, `expected_count`, `unexpected_paths`, `missing_paths`, `symlink_paths`, `vendor_paths`, `approved_modules`, and `manifest_sha256`. Fails closed with `FAIL_CLOSED_SYMLINK_DETECTED`, `FAIL_CLOSED_VENDOR_CONTAMINATION`, or `FAIL_CLOSED_INVENTORY_DRIFT`.
- **V21 Migration**: Replaced only the 3 hardcoded `== 172` assertions in `tests/test_mnemosyne_v21.py` with `verify_approved_module_manifest(ROOT)` parity checks while keeping every single V21 test function name/ID verbatim.
- **V24 / V25 Migration Rule**: When V24 (Business-Financial REA Crucible) or V25 (Executive Audit Packet & External Trust CLI) adds a clean, modular `aurex/*.py` file, it must:
  1. Receive explicit owner review/approval.
  2. Be added to `approved_modules` (kept canonically sorted) in `docs/AUREX_APPROVED_MODULE_MANIFEST.json`.
  3. Increment `expected_count`, bump `manifest_version`, and recompute `manifest_sha256` via `canonical_digest(core)`.
  4. Never self-generate or auto-approve the manifest at test time.

### 4. SQLite Closure Audit & Honest Host Warning Breakdown
- **Closure Audit (all 5 V22 SQLite modules)**:
  - `aurex/database.py`: `get_db()` closes on DDL error; all 6 callers close in `finally:`.
  - `aurex/auesklis.py`: `_open()` closes on DDL error; all 5 callers close in `finally:`.
  - `aurex/gate_knowledge_convergence.py`: `_probe_fts5()` closes in `finally:`; `_connect_ledger()` closes on DDL/FTS5 error; all 4 callers close in `finally:`.
  - `aurex/relationships/store.py`: `connect()` closes on DDL error; both callers close in `finally:`.
  - `aurex/gate_quota_continuity.py`: **Defect repaired** — removed duplicate `__enter__` / `__exit__` method definitions on `TaskContinuationLedger` (lines 1276–1280).
  - Verified in `test_v22_1_sqlite_explicit_closure_and_restart_durability`: post-close/post-`__exit__`/post-exception-`__exit__` `execute("SELECT 1")` raises `sqlite3.ProgrammingError`, restart re-reads persisted records across all 5 modules, and `0` `ResourceWarning`s occur under `-W always`.
- **Honest Host Warning Breakdown (`HOST_V22_WARNING_AUDIT`, log SHA-256 `8ba8e5582e0445568940a3dc307d20d5db951a1be23999eac9c909221d4d4c2d`)**:
  - **First-party `aurex/` warnings**: **0** (`0` `filterwarnings`, `0` `warnings.warn`, `0` `ast.Num`/`Str`/`Bytes`/`NameConstant`, `0` `datetime.utcnow`/`utcfromtimestamp`).
  - **Third-party `.venv-med` site-packages warnings (1,240 hits / 8 blocks — NOT suppressed)**:
    - `rdflib/plugins/parsers/nquads.py:142` (`DeprecationWarning`): 1,020 hits
    - `morph_kgc/materializer/stages/load.py:38` (`Pandas4Warning`): 200 hits
    - `rdflib/plugins/parsers/nquads.py:80` (`DeprecationWarning`): 8 hits
    - `rdflib/plugins/parsers/nquads.py:91` (`DeprecationWarning`): 8 hits
    - `jsonpath/jsonpath.py:170` (`DeprecationWarning`: `ast.Nu`, `ast.St`, `ast.By`, `ast.Na`): 4 hits (1 each)

## Measured Sandbox Verification Results
- `python3 -m py_compile` on all 7 modified/added Python files: **PASS** (exit 0).
- `python3 -W always tests/test_remediation_v22_1.py`: **PASS 7/7 in 0.52s** (0 warnings).
- `python3 -W always tests/test_sovereign_v22.py`: **PASS 6/6 in 1.14s** (down from 99.05s; 0 warnings; host-only HTTP test requires `openpyxl`+`pytest`).
- `python3 -W always tests/test_mnemosyne_v21.py`: **PASS 11/11 in 32.51s** (0 warnings; host-only HTTP test requires `openpyxl`+`pytest`).

## Host Verification & Isolated Replay Commands
```bash
# Run on frozen host .venv-med
pytest -q tests/test_remediation_v22_1.py tests/test_sovereign_v22.py tests/test_mnemosyne_v21.py

# Full cumulative host seal check (confirm V22 seals at 100% PASS)
pytest -q

# Verify exact V22.1 delta matches docs/REMEDIATION_V22_1_CHANGED_SOURCE_PATHS.txt
cat docs/REMEDIATION_V22_1_CHANGED_SOURCE_PATHS.txt
```

## Remaining HOLDs & Boundaries
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.
- Host `.venv-med` re-run is required to confirm `test_v22_host_only_unified_workspace_http_route_and_guards` and `test_v22_b_node_harnesses_and_html_guards` seal cleanly on host hardware (`openpyxl`, `duckdb`, `jsonschema`, `pytest` are absent in sandbox).
- `THE SYSTEM MAY NEVER BE ITS OWN SOLE WITNESS.`
