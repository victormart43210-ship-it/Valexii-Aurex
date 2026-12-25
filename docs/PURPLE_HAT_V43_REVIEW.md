# Purple Hat V43 Audit Review

**Verdict:** `PASS`  
**Scope:** Read-only audit of V43 (`tests/test_symphony_ai_bridge_v43.py`, `aurex/surface_visual_projection.py`, `aurex/surface_visual_server.py`, `requirements-optiplex.txt`)  
**Governance Locks:** `PRODUCTION=HOLD`, `FINANCIAL_AUTHORITY=NONE`, `COMPLIANCE_AUTHORITY=NONE`, `LIVE_INFERENCE=HOLD`, `MNEMOSYNE_TIER2=LOCKED`, `AUTO_APPLY_ALLOWED=False`, `AUTO_CLEAR_ALLOWED=False`, `RECOVERY_USD="0.00"`

## Verification Summary

1. **Zero V43 edits to `demo/*.html` or `vendor/`:** **PASS**
   - `grep -rn "V43\|ai-integration-bridge\|xgrammar\|lmql\|sglang\|camel-ai\|dspy" demo/ vendor/` returned zero matches.
   - `docs/SYMPHONY_AI_BRIDGE_V43_CHANGED_SOURCE_PATHS.txt` scopes V43 changes strictly to `aurex/surface_visual_projection.py`, `aurex/surface_visual_server.py`, `requirements-optiplex.txt`, `tests/test_symphony_ai_bridge_v43.py`, and V43 docs (existing working-tree diffs in `demo/*.html` are pre-V43; `vendor/` is clean).

2. **XGrammar/LMQL fail-closed enforcement & exact `Decimal` math:** **PASS**
   - `build_xgrammar_response_contract()` and `validate_xgrammar_advisory_output()` (`aurex/surface_visual_projection.py`, lines 8926–9129) enforce `allowed_statuses=["ADVISORY_ONLY", "HOLD"]`, `additionalProperties=False`, `recovery_usd == "0.00"`, `Decimal` string `exposure_usd` (`^[0-9]+\.[0-9]{2}$`, `is_finite()`), and fail-closed `status="HOLD"` on malformed JSON, non-finite constants, raw float literals, duplicate keys, `PASS`/forbidden claim tokens, or `auto_apply_allowed`/`auto_clear_allowed` not strictly `False`.
   - `build_lmql_constraint_policy()` and `verify_lmql_constraints()` (lines 9132–9262) enforce `max_tokens=512`, `_find_float_paths()` zero-float check, non-empty `citation_ids`, `recovery_usd == "0.00"`, and fail-closed `status="HOLD"`.
   - `build_university_ai_integration_bridge()` (lines 9400–9498) computes `identified_exposure_usd` via `usd_to_cents()`/`cents_to_usd()` and locks `RECOVERY_USD="0.00"`.

3. **CAMEL personas strictly GET-only:** **PASS**
   - `build_camel_readonly_personas()` (`aurex/surface_visual_projection.py`, lines 9308–9397) defines 3 personas (`billing_forensic_analyst`, `dot_49cfr_safety_officer`, `self_rea_architect`) with `allowed_http_method="GET"`, `write_tools_allowed=False`, `post_tools_allowed=False`, `shell_tools_allowed=False`, `disk_write_allowed=False`, `outbound_network_allowed=False`, `execution_authority="NONE"`, and all `allowed_routes` in `_GET_ONLY_ROUTES`.
   - `/api/imperium/ai-integration-bridge` (`aurex/surface_visual_server.py`, lines 183, 2546–2601) is GET-only (405 on POST, 403 on bad Origin, 400 on HPP/invalid params, `X-Payload-SHA256` on 200).

4. **172/172 `aurex/` lock & 3-key allowlist:** **PASS**
   - `aurex/` contains 172 `.py` files matching `docs/AUREX_APPROVED_MODULE_MANIFEST.json` (`172/172`).
   - `_DISPATER_WEB_ALLOWLIST` (`aurex/surface_visual_server.py`, lines 137–143) is locked to 3 keys: `scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`.

5. **Zero GPL/AGPL:** **PASS**
   - `build_university_ai_adapter_hooks()` (lines 8722–8810) registers 5 `ABSENT_HOOK_ONLY` OptiPlex-only hooks (`enabled=False`, `execution_authority="NONE"`, `gpl_agpl_rejected=True`, `millenniumdb_gpl2_rejected=True`) under permissive licenses only: `dspy` (`MIT`), `xgrammar` (`Apache-2.0`), `lmql` (`Apache-2.0`), `sglang` (`Apache-2.0`), `camel-ai` (`Apache-2.0`).
   - `requirements-optiplex.txt` (lines 30–38) pins the same 5 OptiPlex-only packages with zero GPL/AGPL dependencies.

## Test Execution

- `python3 -m unittest tests/test_symphony_ai_bridge_v43.py -v`: **8/8 OK** (6.823s), including live loopback HTTP verification on `/api/imperium/ai-integration-bridge` (200, 400, 403, 405, `X-Payload-SHA256`).
