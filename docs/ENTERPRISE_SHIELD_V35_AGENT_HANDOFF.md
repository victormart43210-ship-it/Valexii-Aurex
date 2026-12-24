# MNEMOSYNE ELITE_002 — OPERATION ENTERPRISE SHIELD (V35) — AGENT HANDOFF

## Scope, Hard Locks & Integrity Baseline
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Blast Radius**: Backend + Unix CLI + Tests + Docs ONLY. Zero edits to `demo/*.html` or `vendor/` in V35.
- **Git Discipline**: Zero `git commit`, merge, or `git push` executed inside the sandbox. Pre-existing uncommitted V32/V33A/V34 changes were left intact.
- **Module & Allowlist Locks**:
  - `aurex/`: strictly **172/172** modules matching `docs/AUREX_APPROVED_MODULE_MANIFEST.json` (zero added/renamed/deleted `aurex/*.py`).
  - `_DISPATER_WEB_ALLOWLIST`: strictly **3 keys** (`imperium-graph-engine.mjs`, `renderer-adapter.mjs`, `scene-contract.mjs`).
  - `vendor/VERIFIED_VENDOR_MANIFEST.json`: **7/7** assets SHA-256 verified, **0** errors.
  - `_GET_ONLY_ROUTES`: **33** routes (added `/api/imperium/enterprise-shield`); zero unlisted/unhandled routes.
- **Operating Locks**: `PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | PERMITTED_EFFECT=NONE | STATUS=ADVISORY_ONLY | CONFIRMED_RECOVERY_USD="0.00"`.
- **Arithmetic & Commercial IP Hygiene**: Exact `Decimal` / integer-cents arithmetic ONLY (recursive zero-float assertions across all engines, HTTP responses, and CLI outputs). Zero outbound network calls, zero external URLs/CDNs/fonts, zero pip/npm installs, zero AGPL/GPL packages. All 6 OptiPlex adapter hooks (`frictionless`, `docling`, `typst`, `pycasbin`, `restic`, `tuf`) are honestly staged as `ABSENT_HOOK_ONLY`, `OPTIPLEX_ONLY`, `live_executed=False`.
- **Pre-Edit Sandbox Findings**: `scripts/post_handoff_self_rea.py` requires `pydantic` (absent in Chromebook sandbox). `aurex/gate_operation_contract.py` previously failed import without `openpyxl` due to an unguarded top-level import of `aurex.dispater_xlsx`; V35 guarded that single import cleanly (matching `surface_visual_server.py`).

## Implemented Changes (Exact 10-File V35 Delta)
1. **`aurex/intake_archive_corpus.py`** (`intake` — Frictionless + Docling, MIT):
   - Added `normalize_tabular_contract_rows()`: UTF-8 BOM stripping, delimiter sniffing (`,`, `\t`, `;`, `|`), QuickBooks/OpenInvoice header alias mapping, exact `Decimal` currency parsing (`"$1,250.00"`, `"(450.00)"`), and fail-closed quarantine of invalid currency, NaN/Inf, missing keys, and column drift into `quarantined_rows` with exact 1-based row index and reasons (`unknown != pass`).
   - Added `validate_docling_document_envelope()`: validates 64-hex `source_sha256`, page provenance, line items, and exact `Decimal` confidence bands; forces `HUMAN_REVIEW_REQUIRED` on any low/missing confidence or bad provenance.
   - Added `build_intake_shield_adapter_hooks()` (`frictionless`, `docling`, `license="MIT"`).
2. **`aurex/audit_business_reconstruction.py`** (`audit` — Typst, Apache-2.0):
   - Added `build_monday_morning_action_packet()` + `render_monday_packet_typst()` + `_typst_escape()` generating both canonical SHA-256-sealed JSON and an offline-compilable Typst (`.typ`) document (zero `@import`/`#import`, zero remote fonts/URLs, markup escaping prevents code injection).
   - Structured into **Billing Manager** (unbilled tickets, disguised duplicates, rate creep/disputes — exact `Decimal` `CANDIDATE_EXPOSURE`, `RECOVERY=$0.00`), **Safety / DOT Director** (medical cards/DQ, overdue 396.17 annual inspections, open DVIRs, missing OEM equipment manuals), and **Owner Summary** (total exposure, blocking HOLD count, top 3 priority actions).
   - Added `build_monday_packet_adapter_hooks()` (`typst`, `license="Apache-2.0"`).
3. **`aurex/gate_operation_contract.py`** (`gate` — Apache Casbin PERM RBAC, Apache-2.0):
   - Guarded top-level `from aurex.dispater_xlsx import extract_xlsx_reconcilable` for stdlib-only importability.
   - Added `evaluate_local_rbac_policy()`, `build_local_rbac_matrix()`, and `CASBIN_PERM_MODEL` with strict **deny-override** and **fail-closed default deny** for `billing_clerk`, `safety_dot_director`, and `owner_admin`. Unknown role/resource/action evaluates to `DENY`. Hard locks deny `auto_clear`/`hold_clear` even for `owner_admin`.
   - Added `build_rbac_adapter_hooks()` (`pycasbin`, `license="Apache-2.0"`).
4. **`aurex/audit_assurance_registry.py`** (`audit` — Restic BSD-2-Clause + TUF MIT/Apache-2.0):
   - Added `verify_restic_backup_manifest()`: requires `repository_id`, valid 64-hex `snapshot_sha256`, `encrypted=True`, and recent passing `restore_drill_timestamp` (`restore_drill_status="PASS"`) to emit `BACKUP_VERIFIED_CANDIDATE` (else `BACKUP_UNVERIFIED_HOLD`).
   - Added `verify_tuf_update_metadata()` + `compute_tuf_role_signature_sha256()`: enforces `root -> targets -> snapshot -> timestamp` chain, version monotonicity (rejects `new_version <= current_version`), non-expired timestamps, cross-role version/SHA-256 bindings, and SHA-256 signature digests fail-closed.
   - Added `build_resilience_adapter_hooks()` (`restic`, `tuf`).
5. **`requirements-optiplex.txt`**: Appended pinned OptiPlex-only entries (`docling==2.15.1`, `frictionless==5.18.0`, `pycasbin==1.36.3`, `tuf==5.1.0`) plus comments for `typst` and `restic` system binaries.
6. **`aurex/surface_visual_server.py`** (`surface`): Registered `"/api/imperium/enterprise-shield"` in `_GET_ONLY_ROUTES` and added read-only `GET /api/imperium/enterprise-shield` (top-of-branch `parse_qs`, loopback Origin check `403`, HPP single-value param checks `400`, `405` on POST, `allow_nan=False`, byte-level `X-Payload-SHA256`).
7. **`scripts/dispater_enterprise_unix.py`**: Composable Unix CLI supporting `--mode self-rea|monday-packet|rbac-check|backup-verify|update-verify|all --dataset <name> --role owner_admin|billing_clerk|safety_dot_director --format json|typst|summary`, POSIX exit codes (`0=CLEAN`, `2=HOLD_OR_ACTION_REQUIRED`, `1=ERROR`).
8. **`tests/test_enterprise_shield_v35.py`**: Stdlib + pytest suite with 8 tests covering Self-REA invariants, all 6 engines (positive + adversarial), unconditional live loopback `ThreadingHTTPServer`, and CLI subprocess verification.
9. **`docs/ENTERPRISE_SHIELD_V35_AGENT_HANDOFF.md`**: This handoff summary.
10. **`docs/ENTERPRISE_SHIELD_V35_CHANGED_SOURCE_PATHS.txt`**: Exact 10-file V35 delta list.

## Verified Metrics Snapshot (`as_of_date=2026-10-15`)
- **Monday-Morning Action Packet — `basin_ridge`**: `status=ACTION_REQUIRED_HOLD`, `exposure=$2950.00` (`unbilled=$600.00` + `duplicates=$1000.00` + `rate_creep_or_disputes=$1350.00`), `confirmed_recovery=$0.00`, `billing_items=3`, `safety_items=25` (`missing_oem_manuals=8`), `blocking_hold_count=16`, `dot_band=MISSING_EVIDENCE_HOLD`.
- **Monday-Morning Action Packet — `iron_ledger_clean`**: `exposure=$0.00`, `billing_items=0`, `dot_band=AUDIT_READY_CANDIDATE`, `safety_items=4` (`missing_oem_manuals=2`, unmounted vault -> `unknown != pass`).

## Verification Results
- `python3 -m py_compile` across all modified/new V35 Python files: **PASS** (exit 0).
- `python3 -W always tests/test_enterprise_shield_v35.py`: **PASS 8/8** (`V35_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`).
- `python3 -W always tests/test_process_prism_v34.py`: **PASS 6/6**.
- `python3 -W always tests/test_iron_ledger_v33a.py`: **PASS 7/7**.
- `python3 -W always tests/test_comprehension_rtk_v32.py`: **PASS 6/6**.
