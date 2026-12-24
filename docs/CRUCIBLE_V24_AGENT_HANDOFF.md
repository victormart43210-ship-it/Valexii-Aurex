# OPERATION CRUCIBLE (V24) — Business-Financial Forensic REA & Dirty Oilfield Gauntlet

## Scope, Anchor & Operating Locks
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67abc01b72ae56230dae8d9a6837a563757` (zero commits, merges, or pushes).
- **Selected Option**: **Option B** (approved by owner) — extend existing stdlib-importable modules in `aurex/`, keeping `aurex/` strictly at **172** modules and `docs/AUREX_APPROVED_MODULE_MANIFEST.json` untouched (`manifest_sha256: 44a0af8f46ffcb548378969071329f85908cb63e0256dde1f04ccde38867707e`).
- **Why `aurex/audit_duckdb_reconcile.py` instead of `aurex/audit_business_reconstruction.py`**: `audit_business_reconstruction.py` imports `duckdb`, `openpyxl`, and `pydantic` (transitively) at module top level, preventing stdlib-only verification. `audit_duckdb_reconcile.py` is already 100% stdlib-importable, already owns `DUCKDB_SECURITY_CONFIG`, `GOVERNANCE_LOCKS`, `usd_to_cents`, `cents_to_usd`, and lazy `_open_locked_duckdb()`, and lives in the `audit` layer.
- **Zero Collateral Edits**: zero edits to existing tests (all 477 sealed V22.1 prior test IDs, including `tests/test_remediation_v22_1.py:247` `== 172`, remain untouched), zero edits to `vendor/`, zero new Python/JS dependencies.
- **Operating Locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.

## Implemented Changes (Exact 5-File Delta)

### 1. Dirty Oilfield Intake Adapters — `aurex/intake_reconstruction.py` (`intake` layer, 100% stdlib)
- `normalize_ocr_text(raw, kind="text"|"id"|"number"|"vendor")`: preserves exact `raw_value`, maps Unicode lookalikes, repairs bounded OCR noise (`O`/`0`, `I`/`l`/`1`, `B`/`8`, leading `S`→`$`, comma decimal), produces `cluster_key` without silently merging distinct raw IDs, and flags empty/ambiguous vendor keys `ambiguous_hold=True`.
- `parse_dirty_date(raw, allow_ocr_repair=False)`: parses `ISO`, `YYYY.MM.DD`, `YYYY/MM/DD`, `MM/DD/YYYY` (marks `DD/MM` vs `MM/DD` ambiguity explicitly), and `DD-Mon-YYYY`. Rejects ambiguous Excel serial numbers (`AMBIGUOUS_EXCEL_SERIAL_DATE_HOLD`), invalid dates (`INVALID_DATE_HOLD`), `float`, and `bool`.
- `parse_dirty_currency_cents(raw, allow_negative=True, allow_ocr_repair=False)`: parses `$1,234.56`, `(450.00)`, `USD 1,200.00`, `-120.50` into exact `Decimal` integer cents; blocks formula-injection prefixes (`FORMULA_INJECTION_BLOCKED`); rejects sub-cent precision (`SUB_CENT_PRECISION_HOLD`), scientific notation, `float`, and `bool`; quarantines non-USD currencies (`EUR`, `CAD`, `MXN`, `GBP`, `€`, `£`, `¥`, etc.) as `NON_USD_QUARANTINED`.
- `parse_dirty_csv_records(...)`: enforces tenant scope, byte/row limits, UTF-8/BOM/CRLF handling, duplicate/blank header rejection, and formula-injection defense (`=`, `+`, `-`, `@`, `\t`, `\r`, including after leading whitespace) in both `"block"` (default, quarantines row as `FORMULA_INJECTION_BLOCKED`) and `"neutralize"` (`'` prefix with raw provenance retained) modes. Permits negative numeric strings strictly inside caller-declared `numeric_fields`.
- `parse_dirty_xlsx_workbook(...)`: pure-stdlib bounded OOXML ZIP/XML reader (`zipfile` + `xml.etree.ElementTree`):
  - **Fail-closed blocks**: macros/VBA (`vbaProject`, `vbaData`, macro content types, ActiveX/OLE), external links (`xl/externalLinks/`, `TargetMode="External"`, external relationship types, external `[book.xlsx]` references, `WEBSERVICE`/`FILTERXML`/`RTD`/`DDE`/`CALL`/`INDIRECT`/`HYPERLINK`), `<!DOCTYPE`/`<!ENTITY>` XXE, NUL bytes, duplicate/case-colliding ZIP entries, path traversal, and zip bombs.
  - **Dirty layout handling**: preserves `hidden` and `veryHidden` sheets explicitly (`HIDDEN_SHEET_FLAGGED` / `VERY_HIDDEN_SHEET_FLAGGED`); expands `<mergeCells>` with anchor provenance (`merged_from="Sheet!A2"`); separates raw `<f>` formulas from cached `<v>` values (**zero eval**), marking present cached values `CACHED_UNVERIFIED` and missing/error cached values `UNKNOWN_HOLD`.
- Verified **100% Python stdlib** via AST import scan (`sys.stdlib_module_names`).

### 2. 5-Layer Business-Financial Forensic REA Engine — `aurex/audit_duckdb_reconcile.py` (`audit` layer)
Entrypoint: `run_business_forensic_rea(records, *, tenant_id, ...)`
- **Layer 1 — Shadow org/asset topology**: builds typed nodes/edges aligned with `aurex/relationships/contracts.py` (`well`, `crew`, `equipment`, `company`/vendor, `field_ticket`, `invoice`, `payment`, `cost_center`), resolves vendor aliases via OCR normalization + signed crosswalk overrides (reusing `validate_crosswalk_overrides` for `EMPLOYEE`/`EQUIPMENT` and matching SHA-256 verification for `VENDOR`), surfaces `ambiguous_vendor_aliases`, `shadow_cost_centers` (undeclared cost centers), and `multi_cost_center_wells`.
- **Layer 2 — Hidden workflow/bottleneck REA**: reconstructs `dispatch -> ticket -> approval -> invoice -> payment` chains, exact integer-day lag distributions (`min`, `median`, `p90`, `max`), bottleneck stage, `REJECT_RESUBMIT_LOOP` / `SUPERSEDED_REVISION` rework loops, and `revision_cycles`.
- **Layer 3 — Implicit rate-card & margin leakage REA**: computes exact `Decimal` effective hourly rates, standby/mobilization ratios (`standby_alerts`), chronological price creep detection (`price_creep_findings`), and contracted rate-card overcharge exposure (`rate_variance_findings`).
- **Layer 4 — Negative-space missing-event REA**: detects `mobilization_without_ticket`, `ticket_without_invoice`, `invoice_without_approval` (`PENDING`/`REJECTED`/`WITHHELD` never satisfy approval), `orphan_invoices`, `orphan_payments`, `duplicate_invoices`, `duplicate_payments`, `impossible_rental_windows` (overlapping & inverted), `split_payment_masking`, `quarantined_non_usd`, and `unknown_hold_records`.
- **Layer 5 — Locked DuckDB + independent `Decimal` cross-check & tenant/hash seal**: enforces strict tenant isolation (`CROSS_TENANT_BLEED_DETECTED`, `MISSING_TENANT_SCOPE`), executes allowlisted SQL templates (`FORENSIC_QUERY_TEMPLATES`) in locked in-memory DuckDB (`BIGINT` cents, `lock_configuration=true`) when installed, cross-checks every bucket against pure-Python `Decimal` witness (`DISPUTED_FINDING` on any single-cent mismatch), checks `expected_manifest_sha256` (`DISPUTED_REPORT` on tamper), and reports `duckdb_status="UNAVAILABLE"` honestly when DuckDB is absent (never defaults to `PASS`).
- Hard locks preserved: `confirmed_recovery_usd == "0.00"`, `financial_authority == "NONE"`, `compliance_authority == "NONE"`, `permitted_effect == "NONE"`, `PRODUCTION == "HOLD"`.

### 3. Crucible Gauntlet, Benchmarks & Docs
- `tests/test_crucible_v24.py`: independent deterministic generator (separate SHA-256 ground-truth manifests, never imported by `aurex/`), 7 comprehensive stdlib-runnable & pytest-compatible test functions covering formula-injection CSV, macro/external/XXE/traversal XLSX, multi-sheet merged/hidden/cached-formula XLSX, dirty dates/currencies/OCR, 100/500/1,000-ticket ground-truth recall & scale benchmarks, tenant bleed/tamper/`DISPUTED_FINDING`/`DISPUTED_REPORT`/revision-cycle/unknown-hold/crosswalk negative tests, and manifest/stdlib invariants.
- `docs/CRUCIBLE_V24_AGENT_HANDOFF.md` (this document).
- `docs/CRUCIBLE_V24_CHANGED_SOURCE_PATHS.txt` (exact 5-file delta list).

## Measured Sandbox Verification Results (Python 3.13.5 stdlib-only, `-W always`)
- `python3 -m py_compile aurex/intake_reconstruction.py aurex/audit_duckdb_reconcile.py tests/test_crucible_v24.py`: **PASS** (exit 0).
- `python3 -W always tests/test_crucible_v24.py`: **PASS 7/7** (0 warnings).
- `python3 -W always tests/test_remediation_v22_1.py`: **PASS 7/7 in 0.42s** (0 warnings, manifest exact match `172/172`).

### Un-Instrumented Latency & Peak-Allocation Benchmarks (`CRUCIBLE_V24_SCALE_METRICS`)
| Base Tickets | Elapsed (s) | Budget (s) | Peak Traced RAM (MiB) | Budget (MiB) | DuckDB Status (Sandbox) |
| ---: | ---: | ---: | ---: | ---: | --- |
| 100 | `0.0656` | `1.5` | `0.98` | `32.0` | `UNAVAILABLE` (`DECIMAL_ONLY_DUCKDB_UNAVAILABLE`) |
| 500 | `0.2926` | `3.0` | `5.05` | `64.0` | `UNAVAILABLE` (`DECIMAL_ONLY_DUCKDB_UNAVAILABLE`) |
| 1,000 | `0.6834` | `6.0` | `10.69` | `128.0` | `UNAVAILABLE` (`DECIMAL_ONLY_DUCKDB_UNAVAILABLE`) |

## Host `.venv-med` Verification Commands
```bash
# Execute V24 crucible with live locked DuckDB parity checks
pytest -q tests/test_crucible_v24.py

# Confirm all V22.1 + V24 regressions and 172-module manifest lock
pytest -q tests/test_remediation_v22_1.py tests/test_audit_duckdb_reconcile.py tests/test_intake_reconstruction.py tests/test_crucible_v24.py

# Verify exact V24 delta matches docs/CRUCIBLE_V24_CHANGED_SOURCE_PATHS.txt
cat docs/CRUCIBLE_V24_CHANGED_SOURCE_PATHS.txt
```

## Remaining HOLDs & Boundaries
- Host `.venv-med` execution is required to verify live locked DuckDB execution (`duckdb_executed=True`, `reconciliation_status="RECONCILED_EXACT_CENTS"`); sandbox honestly reports `duckdb_status="UNAVAILABLE"`.
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.
- `THE SYSTEM MAY NEVER BE ITS OWN SOLE WITNESS.`
