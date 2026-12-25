# Purple-Hat Adversarial Audit — Operation Iron Vault (V44)

**VERDICT: PASS**  
**Scope:** Read-only adversarial audit of `tests/test_iron_vault_harden_v44.py`, `aurex/surface_visual_projection.py`, `aurex/surface_visual_server.py`, `requirements-optiplex.txt`, and `docs/IRON_VAULT_HARDENING_V44_REPORT.md` (`PRODUCTION=HOLD`, `FINANCIAL_AUTHORITY=NONE`, `AUTO_APPLY_ALLOWED=False`).

---

## 1. Exact Integer-Cents / `Decimal` Math & Fail-Closed `HOLD`
- **TigerBeetle (`aurex/surface_visual_projection.py:9731-9916`):** Strict integer-cents accounting (`_is_strict_int` rejects `bool`, `float`, negative, or missing values); `delta_cents != 0` or any violation fails closed to `UNBALANCED_LEDGER_HOLD` (`balanced=False`, `financial_authority="NONE"`, `AUTO_APPLY_ALLOWED=False`).
- **Splink (`aurex/surface_visual_projection.py:9919-10076`):** Pure-`Decimal` Fellegi-Sunter scoring (`Decimal.exp()`, `_decimal_bigram_dice`, `_decimal_levenshtein_sim`); rejects `float`/`bool` thresholds with `ValueError`; `AUTO_MERGE_ALLOWED=False`.
- **Formance / Numscript (`aurex/surface_visual_projection.py:10079-10216`):** Strict integer-cents `// 10_000` math with residual allocation (`drift_cents == 0`); invalid types, out-of-range bps, or `operator_share_bps + subcontractor_share_bps != 10_000` fail closed to `INVALID_NUMSCRIPT_RULE_HOLD`.
- **IronCalc (`aurex/surface_visual_projection.py:10253-10513`):** Pure-`Decimal` recursive-descent evaluator (zero `eval()`, zero `float`); flags cached-value mismatches as `FORMULA_OVERRIDE_DETECTED` (`FORMULA_OVERRIDE_HOLD`) and cycles/unsupported functions/invalid cached values as `CIRCULAR_FORMULA_HOLD` / `UNSUPPORTED_FORMULA_HOLD` / `FORMULA_REPLAY_ERROR_HOLD`.
- **dlt (`aurex/surface_visual_projection.py:10537-10635`):** Quarantines unmapped columns and duplicate alias collisions (`unknown_equals_pass=False`, `SCHEMA_DRIFT_QUARANTINE_HOLD`), flags `MIXED_DRIFT`, and neutralizes formula-injection previews (`_safe_formula_preview`).

## 2. 100% HTML <-> Python Route Parity & `/api/imperium/*` Hardening
- **Parity:** `44/44` `/api/*` routes (`26/26` `/api/imperium/*`) referenced in `demo/dispater_surface_visual.html` exist in `_GET_ONLY_ROUTES | _POST_ONLY_ROUTES | _XAELI_GET_ROUTES | _XAELI_POST_ROUTES` (`missing_in_py: []`, `dead_route_count=0`). `31/31` `/api/imperium/*` routes are registered in `_GET_ONLY_ROUTES` (`aurex/surface_visual_server.py:156-186`).
- **Hardening (`31/31` routes):** Every `/api/imperium/*` handler enforces `_valid_loopback_origin()` (`403` on bad `Origin`), `allow_nan=False` (via `_send_json` at `aurex/surface_visual_server.py:616` and custom `json.dumps(..., allow_nan=False)`), and `X-Payload-SHA256` (`aurex/surface_visual_server.py:623`, `1741`, `2680`). All `20` query-accepting `/api/imperium/*` handlers use `parse_qs(parsed.query, keep_blank_values=True)` with single-value HPP rejection (`400`).

## 3. Zero Visible `EMET` & Zero `innerHTML`
- **`innerHTML`:** `0` occurrences in `demo/dispater_surface_visual.html` and `demo/sax_os_3d_teardown.html`; `dispater-web/imperium-graph-engine.mjs:9` and `dispater-web/scene-contract.mjs:14` contain only JSDoc comments (`zero DOM innerHTML`).
- **`EMET`:** `0` visible UI occurrences in `demo/dispater_surface_visual.html` (only JS comments at lines `2941`, `2963`, `4718`, `5877` and internal status comparison `lp.status === 'EMET_LEDGER_REPLAY'` at line `7930`).

## 4. `172/172` `aurex/` Manifest & 3-Key Allowlist
- **`aurex/` modules:** `172/172` `.py` files match `docs/AUREX_APPROVED_MODULE_MANIFEST.json` (`diff: []`).
- **`_DISPATER_WEB_ALLOWLIST`:** Strictly `3` keys (`imperium-graph-engine.mjs`, `renderer-adapter.mjs`, `scene-contract.mjs`).

## 5. Zero GPL/AGPL Dependencies
- **`requirements-optiplex.txt:40-47` & `build_iron_vault_adapter_hooks()` (`aurex/surface_visual_projection.py:9646-9728`):** Only permissive licenses (`tigerbeetle` `Apache-2.0`, `splink` `MIT`, `formance_numscript` `MIT`, `ironcalc` `MIT/Apache-2.0`, `dlt` `Apache-2.0`); `gpl_agpl_rejected=True`, `millenniumdb_gpl2_rejected=True`.

## 6. Live Verification
- `python3 tests/test_iron_vault_harden_v44.py`: **8/8 OK** (exit code `0`, `8.159s`), including live loopback `ThreadingHTTPServer` tests and `node --check` on inline JS and `dispater-web/*.mjs`.
