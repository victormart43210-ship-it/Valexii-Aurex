# MNEMOSYNE V21 — Agent & Owner Handoff

## Scope, Ancestry & Governance Locks
- **Product**: `DISPATER` (within `VALEXII`, core package `aurex/`, 4 layers: `intake`, `audit`, `gate`, `surface`).
- **Base snapshot commit**: `af90d67abc01b72ae56230dae8d9a6837a563757` (`master`), built atop V20 (`3d7e5cd8fe4e10085d3e093f1355c84e03cc75ae93b4e65ed1268720b28d2b55`, `451` preserved exact IDs).
- **Engineering category**: Recovery-first system-wide Self-REA, Brain Trust governed learning, and MNEMOSYNE / Obsidian / retrieval convergence.
- **Operating locks**: `PRODUCTION=HOLD`, `MERGE=NONE`, `GITHUB_PUSH=NONE`, `PAID_FALLBACK=OFF`, `FINANCIAL_AUTHORITY=NONE`, `COMPLIANCE_AUTHORITY=NONE`, `LIVE_INFERENCE=HOLD`, `INDEPENDENT_ACCEPTANCE=HOLD`, `OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_STATUS=BROWSER_UNOBSERVED`, `GHOST_FINANCIAL_DELTA_USD="0.00"`, `CONFIRMED_RECOVERY_USD="0.00"`, Tier-2 memory `HOLD` absent independent trust.
- **Runtime & resources (sandbox)**: Python `3.13.5` (`/usr/bin/python3`, stdlib-only), Node `v22.24.0`, SQLite `3.46.1` (`FTS5=OK`), RAM `853 MiB` avail / `2747 MiB` total, disk `4.2 GiB` avail. Quota/token/cost: `UNKNOWN` (not exposed in sandbox).

## Track A — Self-REA Coverage, Repairs & Capability Map
- **Self-REA chunked scan (`aurex/audit_self_rea_scanner.py`, `chunk_size=48`)**:
  - `aurex/` modules: `172/172` scanned (`coverage_ratio=1.0`, `coverage_complete=True`, `unresolved_internal_count=0`, `unique_module_coupling_edges=282`, `famix_model` `mse_roundtrip_verified=True`).
  - Scoped audit cold vs warm: cold `~5.8s`, warm `~0.39s` (`~14.9×` speedup), identical `report_sha256`.
- **Proven Defects Repaired**:
  1. `aurex/audit_self_rea_diff.py`: `_SKIP_DIRS` excluded `"vendor"` (5 third-party blobs previously leaked into first-party inventory) and `_ALLOWED_EXTS` added `".mjs"` (including `dispater-web/*.mjs` and `scripts/verify_*.mjs`). Separates `module_count_aurex` (`172`) from repo-wide `file_count` (`439` after V21).
  2. `aurex/governance_math/retrieval.py`: `adapt_route()` guarded absent `tools.rea_capability_router` to fail closed with `RuntimeError("UNAVAILABLE_CAPABILITY_ROUTER: ...")` instead of raw `ModuleNotFoundError`.
- **Capability Status Map (`aurex/gate_knowledge_convergence.py::build_system_capability_status_map`)**:
  - Derived from `aurex.audit_oss_capabilities.CAPABILITY_SPECS` + runtime probes (`competing_registry_created=False`).
  - Sandbox counts: `QUALIFIED_LOCAL=5` (`python_ast`, `sqlite_fts5`, `decimal_cents`, `famix_mse`, `tfidf_retrieval`), `INVOKED_OBSERVED=2` (`cytoscape_js`, `elkjs` via Node), `PRESENT_SOURCE=1` (`opentelemetry`), `HOLD=5` (`pyjedai`, `pomdp_planners`, `live_llm_inference`, `threejs_webgl2`, `onyx_connector`), `UNAVAILABLE=8` (host `.venv-med` packages absent in sandbox).

## Track B — Brain Trust Sequential Roles & Two-Cycle Learning
- **Canonical SQLite storage (`aurex/database.py::get_db`)**: `knowledge_entries`, `knowledge_events`, and `knowledge_fts` (FTS5) tables in the same DB kernel; transactional idempotency (`ENTRY_CONFLICT` on mismatch) and rollback.
- **Sequential deterministic role pipeline (`run_brain_trust_learning_cycle`)**:
  `Planner` -> `Researcher` -> `Synthesizer` -> `Challenger` (`EvidencePresenceChallenger` / stdlib equivalent + independent root check) -> `Arbiter` (`verify_mnemosyne_tier2_record`) -> `Verifier` (SQLite ledger).
- **No self-approval / no voting**: without `trust_verifier`, records hold as `REVIEW_REQUIRED` (`TRUST_CONTRACT_UNAVAILABLE`). Positive path verified ONLY with isolated synthetic fixture (`trust_mode="SYNTHETIC_FIXTURE_ONLY"`).
- **Two-cycle synthetic evaluation (4 queries: 3 positive, 1 negative abstain)**:
  - Before learning: `0/4` matches (`ABSTAIN`).
  - After Cycle 1 + fresh SQLite connection restart: `Recall@3=3/3`, `citation_accuracy=3/3`, `exact_id_accuracy=1/1`, `abstention_accuracy=1/1`, `p50=1.9 ms`, `p95=2.07 ms`, `max_context_bytes=1354`.

## Track C — Scoped Retrieval Broker, Obsidian Portable View & XAELI
- **Pre-ranking broker (`retrieve_knowledge`)**: enforces `tenant_id`, `scope`, `authorized_scopes`, `entry_class`, `status` (excludes `REJECTED`/`REVOKED`/`SUPERSEDED`), `expires_at`, and `source_revision` BEFORE TF-IDF/FTS5 ranking, counts, or budget trimming. Read-only (`read_only=True`).
- **Obsidian portable view (`export_obsidian_vault`, `verify_obsidian_vault`, `import_obsidian_note_as_proposal`)**: deterministic Markdown + `MANIFEST.json` (SHA-256 per file + `snapshot_sha256`), atomic staging swap (rollback preserves prior snapshot), strict rejection of traversal/symlinks/duplicate IDs or links/unresolved wikilinks/oversize/malicious YAML-HTML-injection/hash mismatch/cross-scope. Edited notes ALWAYS import as `CANDIDATE_HYPOTHESIS` + `REVIEW_REQUIRED` + `owner_approved=False`.
- **Read-only HTTP & HTML (`GET /api/knowledge/retrieve`, `demo/dispater_surface_visual.html`)**: loopback origin + `_API_CSP` + `405` on `POST`, never creates or mutates DB on `GET`, renders `NOW / CHANGED / NEXT / WHY / PROOF` with `System Knowledge` and `Improvement Plan / Amelioration Chart` terminology.

## Comparable Metrics (V12->V13 vs V20->V21)
- **V12->V13**: Node/stdlib recovery + `skrub`/`morph-kgc`/`pysmt` host qualification; `pyjedai`/`pomdp_planners` `RESOURCE_HOLD_FOR_DELL`.
- **V20->V21**: `451` preserved V20 IDs + `12` new V21 IDs (`11/11` stdlib passed in sandbox `9.14s`; `1` host-only HTTP test pending `.venv-med`), `172/172` `aurex/` modules scanned, Node V18/V19/V20 harnesses all PASS (`BROWSER_UNOBSERVED`).
- **Historical 54 collection errors & 1,240 warnings**: 54 collection errors remain quarantined in `tests/QUARANTINED_MISSING_MODULES.txt`; host pytest warning classes (`DeprecationWarning`/collection) must be verified in host `.venv-med` (`pytest` absent in sandbox -> `NOT_RUN` in sandbox).

## Host Verification & Vault Restore Commands
```bash
# 1. Sandbox-verified checks (stdlib Python + Node v22.24.0)
python3 tests/test_mnemosyne_v21.py
node scripts/verify_claritas_v20.mjs
node scripts/verify_surface_v19.mjs
node scripts/verify_imperium_v18.mjs

# 2. Host .venv-med full regression (451 preserved IDs + 12 V21 IDs)
pytest -q tests/test_mnemosyne_v21.py
# Plus owner launcher verify mode for all 451 preserved IDs + V21 IDs and cumulative patch replay
```

## Remaining Limitations & Holds
- `PRODUCTION=HOLD`, `LIVE_INFERENCE=HOLD`, `INDEPENDENT_ACCEPTANCE=HOLD`, `OWNER_VISUAL_ACCEPTANCE=HOLD`, `BROWSER_UNOBSERVED`.
- Tier-2 memory remains `HOLD` absent an independent production trust contract (`SYNTHETIC_FIXTURE_ONLY` used for positive test control only).
- Host-only tests (`duckdb`, `openpyxl`, `networkx`, `skrub`, `morph-kgc`, `pysmt`, `z3-solver`, `pytest`) are `NOT_RUN` in sandbox and require owner `.venv-med` execution.
