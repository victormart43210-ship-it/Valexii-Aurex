# MNEMOSYNE ELITE_002 — OPERATION IRON LEDGER (V33A) — AGENT HANDOFF

## Scope, Locks & Frozen Anchor
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Blast Radius**: Backend + Unix CLI + Tests + Docs ONLY. Zero V33A edits to `demo/*.html` or `vendor/` (UI wiring isolated to V33B). Pre-existing V32 uncommitted changes in the working tree were left untouched.
- **Git Discipline**: Zero `git commit`, merge, or `git push` executed inside the sandbox.
- **Module & Allowlist Locks**:
  - `aurex/`: strictly **172/172** modules (exact match to `docs/AUREX_APPROVED_MODULE_MANIFEST.json`; zero added/renamed/deleted `aurex/*.py` files).
  - `_DISPATER_WEB_ALLOWLIST`: strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`).
- **Operating Locks**: `PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | PERMITTED_EFFECT=NONE | STATUS=ADVISORY_ONLY | RECOVERY=$0.00`.
- **Network / Dependency Hygiene**: Zero live outbound network/HTTP calls from `aurex/` or tests; zero `pip`/`npm` installs on Chromebook. Exact `Decimal` / integer-cents / integer-hundredths-hour arithmetic ONLY (recursive zero-float verification).

## Implemented Changes (Exact 7-File V33A Delta)
1. **`aurex/audit_business_reconstruction.py`** (`audit` layer — existing approved module):
   - Converted eager imports of `duckdb`, `openpyxl`, `aurex.audit_model_registry` (`pydantic`), and `aurex.gate_operation_contract` (`openpyxl`) into lazy imports inside their respective functions so the module runs cleanly in stdlib-only Python while preserving `DUCKDB_PRIMARY_WITH_DECIMAL_RECHECK` identically when `duckdb` is installed (`DECIMAL_PRIMARY_DUCKDB_UNAVAILABLE`, `duckdb_executed: False` when absent).
   - **Workstream 1 — Proof-of-Cash & REA Source-to-Ledger Tie-Out** (`build_proof_of_cash_tie_out`): links Field Tickets → Labor/Standby → Equipment Rental/Mobilization → Invoices → Payments/Receivables using strict `Decimal`/integer-cents helpers (`_strict_usd_to_cents`, `_strict_hours_to_hundredths` rejecting `float`, `bool`, `NaN`, `Infinity`). Computes exact `billed_total_usd`, `unbilled_work_exposure_usd`, `unmatched_invoice_usd`, `reconciled_tie_out_delta_usd`, `missing_link_ledger` citing exact `source_record_id`s, and `tie_out_sha256`.
   - **Workstream 2 — DOT 49 CFR Audit & Inspection Readiness Engine** (`evaluate_dot_audit_readiness`): scores all 6 FMCSA pillars (`PART_391`, `PART_382`, `PART_395` with exact `Decimal` HOS hours, `PART_396_17`, `PART_396_11`, `PART_393_396`). Strict `unknown != pass`: empty pillars, blank, `UNKNOWN`, `UNAVAILABLE`, or missing statuses count in `expired_or_missing_count` / `unknown_count` and trigger `MISSING_EVIDENCE_HOLD`. Outputs `verified_count`, `expiring_soon_count`, `expired_or_missing_count`, `unknown_count`, `readiness_band` (`AUDIT_READY_CANDIDATE`, `DEFICIENT_HOLD`, `MISSING_EVIDENCE_HOLD`), per-pillar citations, and `readiness_sha256`.
   - **Workstream 3 — Obsidian Equipment Make/Model Registry & Worldwide OEM Doc Spec** (`build_equipment_registry`): keyed by `unit_id`, `make`, `model`, `serial_or_vin`, `asset_class` with canonical oilfield/fleet catalog (JLG 1055, Kenworth T880, Peterbilt 389, Fontaine Magnitude 55, Trail King TK110HDG, SPM QWS 2500, Halliburton HT-400, FMC 1502 Iron, Dragon 130BBL Vac) plus fail-closed `UNKNOWN_MAKE_MODEL_HOLD`. Resolves `required_doc_checklist`, offline `obsidian_index_pointers` (SHA-256 verified only when `vault_root` is mounted and non-symlink/contained; otherwise `UNMOUNTED_OFFLINE_HOLD`), `oem_search_manifest` (`network_execution="GATED_OPTIPLEX_ONLY"`, `live_network_executed=False`), and `registry_sha256`.
   - Added stdlib synthetic corpus/bundle helpers `build_iron_ledger_corpus(dataset)` (`basin_ridge`, `mesa_october`, `mesa_revised`, `iron_ledger_clean`) and `build_iron_ledger_bundle(...)`.
2. **`aurex/audit_amelioration_chart.py`** (`audit` layer — existing approved module):
   - **Workstream 4 — Closed-Loop Amelioration Playbook Engine** (`build_closed_loop_amelioration_playbook`): emits a deterministic, prioritized action for every financial variance/missing link (`FINANCIAL_RECON`), DOT deficiency/missing item (`DOT_COMPLIANCE`), and missing equipment manual/cert (`EQUIPMENT_DOCS`) carrying `action_id`, `domain`, `priority` (`P0_BLOCKING_HOLD` | `P1_HIGH` | `P2_PREVENTIVE`), `blocking_hold_id`, `root_cause_summary`, `required_evidence_artifact`, `regulatory_or_accounting_basis`, `deterministic_clearance_rule`, and `governance_lock` (`STATUS=ADVISORY_ONLY`, `AUTHORITY=NONE`, `AUTO_CLEAR_ALLOWED=False`). Computes deterministic `amelioration_readiness_delta` (`auto_cleared_count=0`) and `playbook_sha256`.
3. **`aurex/surface_visual_server.py`** (`surface` layer — existing approved module):
   - Added clean `ModuleNotFoundError` import guard around `surface_xaeli_context` and `surface_visual` so live loopback `ThreadingHTTPServer` runs unconditionally in stdlib Python without `openpyxl`/`pypdf` (zero behavior change when installed).
   - Registered `/api/imperium/dot-equipment-readiness` in `_GET_ONLY_ROUTES` (`405` on POST/PUT/DELETE/PATCH/OPTIONS/HEAD).
   - Added read-only `GET /api/imperium/dot-equipment-readiness` parsing `query` at the top of the branch, enforcing `_valid_loopback_origin()`, HPP single-value query validation (`dataset`, `as_of_date`, `section`), `allow_nan=False`, and canonical `X-Payload-SHA256` matching raw response bytes.
   - Preserved `_DISPATER_WEB_ALLOWLIST` strictly at 3 keys.
4. **`scripts/dispater_ops_unix.py`** (executable CLI):
   - Supports `--dataset <name> --mode reconstruct|dot|equipment|ameliorate|all --format json|summary` (plus optional `--as-of-date` and `--vault-root`).
   - Emits clean JSON/summary stdout, diagnostics on stderr, POSIX exit codes `0=CLEAN`, `2=HOLD_OR_DEFICIENCY_PRESENT`, `1=ERROR`.
5. **`tests/test_iron_ledger_v33a.py`** (stdlib + pytest-compatible):
   - Covers all 4 workstreams (positive + adversarial), unconditional live loopback `ThreadingHTTPServer` verification (NO `openpyxl` skip), subprocess CLI checks, and 172/172 manifest + 3-key allowlist hard locks.
6. **`docs/IRON_LEDGER_V33A_AGENT_HANDOFF.md`**: This handoff summary.
7. **`docs/IRON_LEDGER_V33A_CHANGED_SOURCE_PATHS.txt`**: Exact 7-file V33A delta list.

## Verification Results (Python 3.13.5, stdlib-only, `-W always`)
- `python3 -m py_compile aurex/audit_business_reconstruction.py aurex/audit_amelioration_chart.py aurex/surface_visual_server.py scripts/dispater_ops_unix.py tests/test_iron_ledger_v33a.py`: **PASS** (exit 0).
- `python3 -W always tests/test_iron_ledger_v33a.py`: **PASS 7/7** (`V33A_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`: live loopback `200`, `200`, `400` HPP, `403` Origin, `405` POST; subprocess CLI exits `2` hold, `2` unmounted clean, `0` mounted clean with real SHA-256 vault, `1` unknown dataset).
- `python3 -W always tests/test_comprehension_rtk_v32.py`: **PASS 6/6** (regression intact).
- `python3 scripts/dispater_ops_unix.py --dataset basin_ridge --mode all --format summary`: exit `2` (`SHA-256: 7e9f833605df7b26358657138ae57bb8e026fae53f16cdac6a2c2c36f6fa3c58`, `[RECON] billed=$4350.00 | unbilled=$600.00 | unmatched_inv=$1350.00 | delta=$0.00 | missing_links=7`, `[DOT] band=MISSING_EVIDENCE_HOLD | verified=1 | expiring_soon=1 | expired_or_missing=5`, `[EQUIP] assets=5 | verified_docs=0 | missing_docs=19 | live_network_executed=False`, `[AMELIORATE] actions=32 | blocking_holds=24 | auto_cleared=0`).

## Next Steps (V33B / OptiPlex)
- **V33B (UI Wiring)**: Wire read-only `GET /api/imperium/dot-equipment-readiness` into `demo/dispater_surface_visual.html` (strictly matte-obsidian, zero `.innerHTML`, zero external URLs).
- **Dell OptiPlex**: Fetch and SHA-256 verify OEM PDFs listed in `oem_search_manifest` into the mounted local Obsidian vault path, then re-run `scripts/dispater_ops_unix.py --vault-root <mounted_vault>` and `pytest -q tests/test_iron_ledger_v33a.py`.
- No `git commit` or `git push` performed inside the sandbox.
