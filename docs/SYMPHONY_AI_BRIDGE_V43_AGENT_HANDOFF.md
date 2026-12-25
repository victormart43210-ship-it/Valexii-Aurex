# MNEMOSYNE ELITE_002 — OPERATION SYMPHONY (V43) AGENT HANDOFF

## Scope Delivered
Implemented Operation Symphony (V43) strictly on backend, OptiPlex requirements, tests, and docs (`aurex/` **172/172** manifest match, `_DISPATER_WEB_ALLOWLIST` **3 keys**, zero edits to `demo/*.html` or `vendor/`, zero external URLs/CDNs, zero GPL/AGPL dependencies, zero pip/npm installs, zero Python floats).

1. **Workstream 1 — Unified Plug-and-Play AI Integration Layer (`aurex/surface_visual_projection.py`)**:
   - **`build_university_ai_integration_bridge(*, dataset="mesa_october", role="owner_admin", ...)`** (`valexii.surface.university_ai_integration_bridge.v1`) integrating 5 pure-stdlib, exact-`Decimal`, zero-GPL engines:
     1. **Stanford `DSPy` Typed Signatures (MIT):** `build_dspy_typed_signatures` defines deterministic, versioned declarative I/O contracts for `MONDAY_BRIEF_SIGNATURE`, `DOT_TRIAGE_SIGNATURE`, `SELF_REA_PLACEMENT_SIGNATURE`, and `BILINGUAL_TICKET_SIGNATURE` with `AUTO_CLEAR_ALLOWED=False`, `AUTO_APPLY_ALLOWED=False`, and `PASS` forbidden.
     2. **CMU `XGrammar` Strict JSON/CFG Schema Compiler (Apache-2.0):** `build_xgrammar_response_contract` emits offline JSON Schema + EBNF grammar forcing exact `Decimal` string amounts (`^[0-9]+\.[0-9]{2}$`), `recovery_usd="0.00"`, and `status in ["ADVISORY_ONLY", "HOLD"]`. `validate_xgrammar_advisory_output(raw_json_str)` fails closed (`HOLD`) on malformed JSON, non-finite constants (`NaN`/`Infinity`), duplicate keys, raw JSON float literals, missing/extra keys, unauthorized `PASS` status, forbidden tokens in `summary`, non-`"0.00"` `recovery_usd`, or `auto_apply_allowed`/`auto_clear_allowed != False`.
     3. **ETH Zurich `LMQL` Constraint Policy Engine (Apache-2.0):** `build_lmql_constraint_policy` emits declarative `WHERE` rules (`allowed_statuses=["ADVISORY_ONLY", "HOLD"]`, `max_tokens=512`, `require_citation_ids=True`, `forbid_auto_clear=True`, `forbid_auto_apply=True`, `forbid_float_values=True`). `verify_lmql_constraints(output_obj)` deterministically enforces these checks and fails closed (`HOLD`).
     4. **UC Berkeley `SGLang` Prefix-Cache Manifest (Apache-2.0):** `build_sglang_prefix_cache_manifest` packages static system rules, `172/172` Self-REA digest, and dataset summary into a deterministic `radix_prefix_block` with SHA-256 `cache_key_sha256` (`hashlib.sha256`).
     5. **Oxford/KAUST `CAMEL` Read-Only Multi-Agent Personas (Apache-2.0):** `build_camel_readonly_personas` defines 3 strictly read-only `GET`-only advisory personas (`billing_forensic_analyst`, `dot_49cfr_safety_officer`, `self_rea_architect`) bound solely to allowlisted `/api/imperium/*` routes present in `_GET_ONLY_ROUTES` (zero write/POST/shell/disk/network tools).
   - **5 Permissive OptiPlex Hooks (`build_university_ai_adapter_hooks`)**: `dspy_stanford` (`MIT`), `xgrammar_cmu` (`Apache-2.0`), `lmql_eth_zurich` (`Apache-2.0`), `sglang_berkeley` (`Apache-2.0`), `camel_ai_consortium` (`Apache-2.0`), all `status="ABSENT_HOOK_ONLY"`, `execution_host="OPTIPLEX_ONLY"`, `enabled=False`, `execution_authority="NONE"`, `gpl_agpl_rejected=True`, `millenniumdb_gpl2_rejected=True`.

2. **Workstream 2 — Read-Only API & OptiPlex Requirements (`aurex/surface_visual_server.py` + `requirements-optiplex.txt`)**:
   - Registered `GET /api/imperium/ai-integration-bridge` in `_GET_ONLY_ROUTES` and `do_GET` with top-of-branch `query` parsing, loopback Origin 403, HPP single-value checks on `dataset` and `role`, strict allowlist validation against `IRON_LEDGER_ALLOWED_DATASETS` and `LOCAL_RBAC_ROLES`, 405 on POST, `allow_nan=False`, and `X-Payload-SHA256`.
   - Appended OptiPlex-only baseline pins (`dspy==2.6.0`, `xgrammar==0.1.11`, `lmql==0.7.3`, `sglang==0.4.2`, `camel-ai==0.2.23`) to `requirements-optiplex.txt`, clearly commented as OptiPlex Linux ONLY (NOT for Chromebook), requiring wheel/hash verification on OptiPlex Python 3.12+/3.13.

## Fix Applied During Verification
- Replaced an unimported `sha256_bytes(...)` call in `build_sglang_prefix_cache_manifest` (`aurex/surface_visual_projection.py`) with `hashlib.sha256(...).hexdigest()`.

## Verification
- `python3 -m unittest tests/test_symphony_ai_bridge_v43.py -v`: **8/8 OK** (7.678s), including unconditional stdlib live loopback `ThreadingHTTPServer` tests (200 OK + `X-Payload-SHA256`, alternate `basin_ridge`/`billing_clerk`, 400 HPP duplicates, 400 invalid `dataset`/`role`, 403 bad Origin, 405 POST).
- Regression run (`unittest` in same batch prior to the single-line SHA-256 fix in `build_sglang_prefix_cache_manifest`):
  - `tests/test_cordillera_llm_trust_v42.py`: **7/7 OK**
  - `tests/test_enterprise_shield_v35.py`: **8/8 OK** (`V35_LIVE_HTTP_SERVER=PASS_STDLIB_NO_SKIP`)
- Manifest check: `approved 172 actual 172 match True`.
- `vendor/` clean (`git status --short vendor/` empty); no edits made to `demo/*.html` or `vendor/`.

## Governance Locks Preserved
`PRODUCTION=HOLD`, `FINANCIAL_AUTHORITY=NONE`, `COMPLIANCE_AUTHORITY=NONE`, `LIVE_INFERENCE=HOLD`, `MNEMOSYNE_TIER2=LOCKED`, `ADVISORY_ONLY`, `AUTO_APPLY_ALLOWED=False`, `AUTO_CLEAR_ALLOWED=False`, `ZERO_DISK_WRITE=True`, `RECOVERY=$0.00`, `gpl_agpl_rejected=True`, `millenniumdb_gpl2_rejected=True`.
No `git commit` or `git push` was run.
