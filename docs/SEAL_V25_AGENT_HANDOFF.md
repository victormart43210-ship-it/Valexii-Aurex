# OPERATION SEAL & DELIVERABLE (V25) — CFO Audit Packet, Offline Ed25519 Trust CLI & V24 Benchmark Fix

## Scope, Anchor & Operating Locks
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67` (zero commits, merges, or pushes).
- **Module Lock**: `aurex/` strictly unchanged at **172/172** modules; `docs/AUREX_APPROVED_MODULE_MANIFEST.json` untouched (`manifest_sha256: 44a0af8f46ffcb548378969071329f85908cb63e0256dde1f04ccde38867707e`).
- **Zero Collateral Edits**: zero edits to `aurex/`, zero edits to `vendor/`, zero new Python/JS dependencies.
- **Operating Locks**: `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | MNEMOSYNE_TIER2=LOCKED | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.

## Implemented Changes (Exact 6-File Delta)

### 1. V24 Cold-Start DuckDB Timing Separation — `tests/test_crucible_v24.py`
- Added a single bounded cold-start warmup probe (`10` tickets, `tenant_id="TENANT-WARMUP"`) before the `100 / 500 / 1,000` steady-state loop inside `test_v24_crucible_ground_truth_and_scale_benchmark_100_500_1000`.
- Logs cold-start initialization separately via `CRUCIBLE_V24_COLD_START_METRICS=...` while preserving the steady-state `1.5s / 3.0s / 6.0s` latency and `32 / 64 / 128 MiB` peak-allocation budgets and `CRUCIBLE_V24_SCALE_METRICS=...` format.
- Enforces governance locks (`financial_authority == "NONE"`, `compliance_authority == "NONE"`, `permitted_effect == "NONE"`, `confirmed_recovery_usd == "0.00"`, `PRODUCTION == "HOLD"`) and honest DuckDB status (`EXECUTED_LOCKED` vs `UNAVAILABLE`) on the warmup probe.

### 2. Zero-Server CFO/Controller Executive Audit Packet Exporter — `scripts/export_cfo_audit_packet.py` (`surface` layer)
- Exports a portable, symlink-safe packet from V24 forensic REA outputs (`--report-json` or `--records-json` + `--tenant-id`):
  - `executive_summary.html`: standalone offline HTML with inline CSS only, **zero external URLs/fonts/scripts/network calls** (verified fail-closed by regex check), full `html.escape(..., quote=True)` XSS escaping, and non-delegable governance lock banner.
  - `findings.csv`: formula-safe CSV reusing `aurex.intake_reconstruction.{has_formula_injection_prefix, neutralize_formula_text}` to block (default, clearing cell and tagging `FORMULA_INJECTION_BLOCKED`) or neutralize (`'` prefix) `=`, `+`, `-`, `@`, `\t`, `\r` (including after leading whitespace). Negative decimal strings are allowed strictly inside declared numeric column `amount_usd`.
  - `forensic_report.json`: canonical V24 forensic REA JSON preserving exact Decimal strings and governance locks.
  - `audit_findings.sarif`: applicable SARIF 2.1.0 **only** for findings matching static-analysis semantics (`unknown_hold_records` -> `REA-SCOPE-002`, `duckdb_status == "UNAVAILABLE"` -> `GATE-COLL-007`, `DISPUTED_REPORT` / unverified local self-digest -> `GATE-AUTH-004`, `ambiguous_vendor_aliases` -> `REA-INF-003`). Financial/business anomalies are excluded from SARIF and counted in `sarif_excluded_financial_finding_count`. Reports `schema_validation_status` honestly (`VALIDATED_OASIS_SCHEMA` vs `SEMANTIC_ONLY_JSONSCHEMA_UNAVAILABLE`).
  - `source_manifest.json`: SHA-256 inventory of packet artifacts, `csv_safety`, `sarif` scoping summary, locked governance fields (`mnemosyne_tier2_unlocked: false`), and canonical `receipt_manifest` (`valexii.gate.signed_receipt_manifest.v1`) ready for external signing.

### 3. External Offline Ed25519 Trust CLI — `scripts/ed25519_trust_cli.py` (`gate` layer)
- Subcommands reusing `aurex.audit_oss_capabilities.{build_canonical_receipt_manifest, verify_signed_receipt_manifest}`:
  - `keygen`: generates PEM Ed25519 keypair (`0o600` private key), refuses symlinks, refuses overwriting without `--force`, and refuses writing private keys inside `aurex/` or `vendor/`.
  - `sign`: signs `manifest_sha256` with detached 64-byte raw Ed25519 signature (supports `--manifest-in` on CFO `source_manifest.json` directly or `--payload` + metadata).
  - `verify`: enforces canonical manifest hash, raw payload SHA-256, trust policy (`valexii.gate.trust_policy.v1`), detached revocation list (`valexii.gate.revocation_list.v1`), scope restriction, expiry, rollback (`--min-trusted-version`), and Ed25519 detached signature. Always emits `mnemosyne_tier2_unlocked: false`, `financial_authority: "NONE"`, `compliance_authority: "NONE"`, `permitted_effect: "NONE"`, `production: "HOLD"`, `independent_acceptance: "HOLD"`.
  - `check-policy` & `check-revocation`: standalone validation of trust policies and revocation state (fail-closed on revoked, unknown, or malformed schemas).
- Fails closed with exit code `2` and `status="CRYPTOGRAPHY_UNAVAILABLE"` when `cryptography` is absent (never fabricates signatures or downgrades to unkeyed SHA-256), while still enforcing non-crypto hash/payload/rollback/scope/revocation/expiry checks first.

### 4. Tests & Deliverables
- `tests/test_seal_v25.py`: stdlib-runnable + pytest-compatible suite covering CFO packet export (offline HTML zero external URLs/XSS, CSV formula-injection block & neutralize across all 6 prefixes + leading whitespace + legitimate numeric credits, static-analysis-only SARIF scoping, manifest SHA-256 & symlink refusal, CLI execution), Trust CLI policy/revocation/negative controls (untrusted, revoked inline & detached, tampered manifest, tampered payload, rollback, scope, expiry, missing trust material -> `AUTHENTICITY_HOLD`, fail-closed `CRYPTOGRAPHY_UNAVAILABLE` in stdlib sandbox), live Ed25519 `keygen -> sign -> verify` + tampered-signature/revoked-key negatives + `verify_mnemosyne_tier2_record` non-escalation check (runs live on host `.venv-med`), and `172/172` approved module manifest lock.
- `docs/SEAL_V25_AGENT_HANDOFF.md` (this document).
- `docs/SEAL_V25_CHANGED_SOURCE_PATHS.txt` (exact 6-file delta list).

## Measured Sandbox Verification Results (Python 3.13.5 stdlib-only, `-W always`)
- `python3 -m py_compile scripts/export_cfo_audit_packet.py scripts/ed25519_trust_cli.py tests/test_crucible_v24.py tests/test_seal_v25.py`: **PASS** (exit 0).
- `python3 -W always tests/test_seal_v25.py`: **PASS 4/4** (0 warnings).
  - Sandbox runtime note (honest): `SEAL_V25_ED25519_RUNTIME=UNAVAILABLE_ON_SANDBOX`, `SEAL_V25_LIVE_ED25519_ROUNDTRIP=SKIPPED_CRYPTOGRAPHY_UNAVAILABLE`.
  - SARIF validation in sandbox: `SEMANTIC_ONLY_JSONSCHEMA_UNAVAILABLE` (`jsonschema` absent in sandbox).
- `python3 -W always tests/test_crucible_v24.py`: **PASS 7/7** (0 warnings).
  - `CRUCIBLE_V24_COLD_START_METRICS`: `10` tickets = `0.0174s`, `duckdb_executed=false`, `duckdb_status="UNAVAILABLE"`.
  - `CRUCIBLE_V24_SCALE_METRICS`: `100` tickets = `0.0537s` (`0.98 MiB`), `500` tickets = `0.3781s` (`5.05 MiB`), `1,000` tickets = `0.6206s` (`10.69 MiB`).
- `python3 -W always tests/test_remediation_v22_1.py`: **PASS 7/7 in 0.47s** (0 warnings, `172/172` exact match).

## Host `.venv-med` Verification Commands
```bash
# Execute V25 suite with live Ed25519 cryptography + OASIS SARIF 2.1.0 schema validation
pytest -q tests/test_seal_v25.py

# Execute V24 crucible with live locked DuckDB (cold-start logged separately from steady-state)
pytest -q tests/test_crucible_v24.py

# Confirm V22.1 manifest and regression locks remain green
pytest -q tests/test_remediation_v22_1.py

# Verify exact V25 delta list
cat docs/SEAL_V25_CHANGED_SOURCE_PATHS.txt
```

## Remaining HOLDs & Boundaries
- Host `.venv-med` execution is required to verify live locked DuckDB (`EXECUTED_LOCKED`), live Ed25519 `keygen/sign/verify` (`SEAL_V25_LIVE_ED25519_ROUNDTRIP=PASS`), and OASIS SARIF 2.1.0 JSON Schema validation (`VALIDATED_OASIS_SCHEMA`).
- `PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | MNEMOSYNE_TIER2=LOCKED | INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED`.
- `THE SYSTEM MAY NEVER BE ITS OWN SOLE WITNESS.`
