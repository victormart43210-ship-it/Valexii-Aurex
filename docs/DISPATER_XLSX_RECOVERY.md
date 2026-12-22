# DISPATER XLSX recovery — provenance and evidence gaps

## Local workbook command

Run from the working tree with the existing Python environment on this host.

```sh
~/AUREX_THE_BIG_ONE_SANDBOX_R2/.venv/bin/python -B -m aurex.dispater_demo --authorize-read-only --input examples/industrial_synthetic/mesa_october.xlsx --output examples/industrial_synthetic/results/mesa_october.json
```

Use `--tenant-id` for a different local tenant. Omitting `--output` prints the assessment only.
The grant covers one synthetic workbook. No third-party contact, financial actions, verifier
registration or model invocation occurs. The original JSON package command remains available.

Use the example's exact sheet names and headers. Rows and columns can move. Each jobs row
represents a completed service ticket. The revenue sheets are jobs, invoices and rates.
An explicitly empty invoices sheet represents an empty ledger. Include payments for paid
invoices. Dates are ISO text and money is USD. Hourly rates can include standby_rate and
overtime_rate for quantities additional to base hours. The adjustments sheet supplies unique
adjustment_id, invoice_id, kind (CREDIT or DEBIT), amount and reason for a posted change
to receivables. Gross billing is compared with the service contract. Vendor credits are
separate from customer receipts. The optional vendor_invoices ledger can also run on its own.

The documents API adds an XLSX assessment alongside the existing stored report. JSON
includes the unmodified engine_report and the cited findings. Verify the unkeyed assessment
digest after removing assessment_sha256. It protects against accidental changes only.
EMET checks the original bytes and linked records. One workbook remains one evidence root.
The evidence kernel provides the local checks because VERITAS is unavailable. XAELI uses
the deterministic finding explanation. Independent verification remains pending.

## What was recovered, and from where

Recovery bundle: `.auesklis_recovery/INDEX.json` (untrusted reference material;
digests were not re-verified against any live system).

| Recovery file | Historical claim | Disposition in current code |
| --- | --- | --- |
| `01_reconciliation.py` | Exact-`int` nonnegative cents; `matched`/`short`/`over` by received−expected | Semantics rewritten as `reconcile_cents`/`reconcile_money` in `aurex/dispater_intelligence.py` (bool/float/negative/fractional-cents rejected). The Decimal `RevenueLeakageEngine` remains the reconciliation of record; the cents primitive is an independent cross-check. |
| `02_test_dispater_ingest_monitor.py` | Ingestion limits, digest, formula stripping, monitor idempotence | Already represented by current tests; reused as the contract, not copied in. |
| `03_dispater_ingest.py` / `04_dispater_ingest.py` | Bounded CSV/JSON ingestion; 04 routes PDF/XLSX/images | Current `aurex/dispater_ingest.py` already supersedes both and adds `ingest_xlsx_workbook`. Kept. |
| `05_dispater_documents.py` | openpyxl XLSX extraction, declared-size zip check, case-sensitive `vbaProject` | Current legacy `extract_xlsx` was at this level. Hardened (below) while preserving its text-only contract. |
| `06_dispater_documents.py` | Entry-count/duplicate bounds, casefold macro check, column/dimension limits, PDF duplicate-field and page-text guards | Adopted selectively (below). Not copied blindly. |

The OOXML scanner (`aurex/dispater_xlsx.py`: relationship resolution, shared
formulas, named ranges, Decimal countercalculation, cache-vs-verified
separation) already existed in the repository at inspection time; the recovery
bundle contains no scanner source. This slice hardens and connects it rather
than claiming to have recovered it.

## Changes

- `aurex/dispater_intelligence.py` — `reconcile_cents`, `reconcile_money` (Decimal only).
- `aurex/dispater_xlsx.py` — reconcilable extraction rejects boolean/error
  literal cells, negative or fractional-cent numeric money, numeric serial
  dates, duplicate headers, and workbooks with no reconciliation sheet;
  archive reader rejects casefold-duplicate/traversal entries and wraps
  corrupt-entry reads as `IngestError`.
- `aurex/dispater_documents.py` — legacy `extract_xlsx` gains the 06-style
  pre-scan (≤256 entries, no duplicates, case-insensitive macro/external-link
  parts, actually-read uncompressed ≤4 MB, DOCTYPE/ENTITY/NUL rejected in XML
  parts before openpyxl runs, `keep_links=False`, sheet dimension/column
  limits, duplicate-header rejection). PDF extraction rejects multiple table
  labels, duplicate field labels, and pages over 32,000 extracted characters.
- `aurex/dispater_ingest.py` — new `reconcile_xlsx_workbook`: scanner →
  verified extraction → `RevenueLeakageEngine` → exact-cents payment
  cross-check. Output keeps `authority_state=HOLD`,
  `financial_authority=NONE`, `confirmed_recovery_usd=0.00`, engine
  `dataset_sha256`/`receipt_sha256`, and per-cell cached-vs-verified
  provenance. It does not qualify findings under EMET.
- `aurex/dispater_api.py` — `POST /v1/dispater/documents` with `kind="xlsx"`
  now uses the verified workbook path (response adds a
  `workbook_intelligence` summary). Unsupported formulas fail closed (400)
  instead of degrading to sanitized formula text.
- `tests/test_dispater_xlsx_recovery.py` — new adversarial synthetic tests only.

## Compatibility

`ingest_source(kind="xlsx")` keeps its established legacy contract (text
cells only; numeric money cells rejected; formula-looking IDs sanitized),
because existing immutable tests pin that behavior. Verified numeric/formula
workbooks are admitted through `ingest_xlsx_workbook`,
`reconcile_xlsx_workbook`, the governed assessment, and the documents API.
There is no new persistence schema. EMET refuses incomplete legacy records missing result_digest.

Deliberately **not** adopted from 06: its `columns[-1]` header rejection
would fail every normal header (and the existing unrecognized-column
fixture), and its `CORE_TABLES` naming does not exist in the current code —
current `TABLES` is canonical. Both numeric and formula money must be exact to cents. Use explicit ROUND in a workbook when contractually appropriate.

## Missing evidence (explicit)

- No real or Excel/LibreOffice-generated workbook was available; fixtures are
  openpyxl-built and zip-patched synthetics. Cached-value serialization
  variants from other writers are untested.
- No cell-style/number-format evidence exists in the bundle, so Excel-native
  serial dates remain **rejected**, not converted. A date1904 workbook
  fixture is missing entirely.
- External-link and macro parts are zip-patched, not produced by Excel.
- Zip-expansion evidence is synthetic (entry count, declared/actual size,
  duplicates); no decompression-bomb corpus beyond those cases was run.
- PDF guards come from 06 only; the bundle's test file does not exercise them.
- No independent reviewer or deployment evidence is available. Local workbook findings are advisory.

## Verification on 2026-12-19

Local base and HEAD are `6b952c6dc42fb28f12d6fab1f86af0ca2208928b` with unstaged edits.
Remote main, CI and live deployment are unverified. No merge or deployment. CUSTOS and
production remain HOLD. No independent reviewer was assigned.

Ruff and compileall passed for all 23 changed Python paths. Strict mypy passed on
`aurex` and the remaining changed Python files (147 sources). Focused pytest passed
436 cases. One full pytest run produced 1,436 passed, 10 failed and 3 skipped. Nine
failures require loopback sockets denied here. A separate-process receipt test passed
on retry with the same pipe-based asyncio wakeup used in the parent test runner.
The skips require Torch or frontend dependencies. No assertion or network test was disabled.

Local source checks verified 1,171 cell citations and nine finding hashes in each of
mesa_october.xlsx and mesa_revised.xlsx. The original small Red Mesa regression had
an invoice and matching remittance assigned to FT-4212. Both now reference FT-4211
to leave the specified FT-4212 rental unbilled. The revised workbook exercises the
opposite assignment. The Golden Ledger amounts are unchanged.

For local rollback, restore only this pass's edits from the working tree's
`.pytest_cache/dispater-baseline/` before cleaning that cache. Remove the new
test_dispater_local_assessment.py, the two mesa_*.xlsx examples and their exports.
Preserve all earlier uncommitted work. No database rollback is required.
