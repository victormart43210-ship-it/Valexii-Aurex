# ASCENSION — Antigravity implementation handoff

Status: candidate engineering only. Production HOLD. Independent acceptance HOLD. No paid fallback. This document does not override AGENTS.md or mainline policy.

## Startup and ownership

Read AGENTS.md, docs/AGENT_MAINLINE_POLICY.md and docs/KUSANAGI_LX_AGENT_KNOWLEDGE_PLAYBOOK.md. Fetch origin/main and record exact SHA; create an isolated branch from fresh main. Review PR #240 as an intake source, not canonical main. At preparation its head was 16ac27a1165743135d97419654bc923c5f1aa715, main 56c0121c00adf9a581045671d9084d7383dfa11c, five CI workflows passed. Recheck both refs and CI. Reconcile reviewed changes using exact diffs and tests; do not blindly merge. Request the current ASCENSION local candidate receipt from the operator before overlapping edits. If unavailable, mark local candidate UNKNOWN and avoid overlapping writer assignments. One writer per path. Declare ownership, dependencies, test plan and rollback before edits.

## Existing implementation map (verified at preparation head)

| Scope | Existing path | Reuse target |
|---|---|---|
| Worker | aurex/fenced_worker.py | claim_next_regression_job, claim_job, finalize_job, fail_job, recover_expired_leases, cancel_job |
| Governance | aurex/sovereign_kernel.py | ActionProposal, Evaluation, evaluate_proposal, ShellTransition |
| Recovery | tools/rea_capability_router.py | plan, inventory |
| Comparison | tools/rea_tree_compare.py | exact Git tree comparison |
| Documents | aurex/dispater_documents.py | extract_xlsx, extract_pdf |
| Ingestion | aurex/dispater_ingest.py | ingest_source |
| Financial | aurex/dispater_intelligence.py | RevenueLeakageEngine, parse_money, receipt verification |

Historical aurex/financial/scanner.py and aurex/financial/workbook.py were not found at preparation head. Recover from authorized history or local inventory; do not assume they are absent everywhere. Never publish private archives, customer data or proprietary material.

## Ordered implementation queue

1. Reconcile PR #240 and any independently reviewed local candidate against fresh main. Use exact source and test diffs, preserve existing behavior. No bulk merges. If a dependency is not accepted, include only reviewed prerequisite changes in the isolated candidate and document them.
2. SCRIPTOR: typed assignment with exact base SHA, writer identity, generation, bounded retries and owned relative paths. Reject traversal, absolute paths, duplicates, stale ownership and scope expansion. Check existing contracts before creating modules.
3. AUESKLIS: classify auth failures as provider HOLD, transient overload/timeouts as bounded retries, resource shortage as HOLD. Explicit free/authorized provider selection; no paid fallback. Extend existing fenced worker and persisted queue with one real synthetic execution step and resumable checkpoint semantics. Test concurrent acquisition, cancellation, expiry, restart and duplicate effects.
4. REA: versioned AST structural fingerprint alongside raw SHA256, with interpreter/version and limitations; never equate structural identity with semantic equivalence. Preserve bounded nonexecuting source inventory. Review existing dependency tools before introducing dependencies.
5. EMET: exact candidate/base binding, scope and generation checks, stale/missing/conflicting evidence rejection. Eligibility is not authorization; no self-witness. No remote publication mechanism enabled.
6. DISPATER: recover workbook and formula handling before rebuilding. Trace synthetic XLSX/CSV through existing ingestion and reconciliation; preserve formulas, provenance, Decimal cents, exposure versus confirmed recovery. No formula execution or customer data. Add adversarial fixtures.
7. IMPERIUM: project actual typed worker lifecycle events into existing interface; distinguish queued, active, waiting, blocked, failed, completed and unknown. Preserve accessibility, reduced motion, reconnect/replay and no fabricated telemetry.
8. Integration: one real local synthetic task submit -> persisted queue -> fenced acquire -> execute -> evidence -> status projection -> restart/replay. Verify no duplicate effect and no unauthorized authority. Keep XAELI advisory. Do not create a competing backend.

## Execution discipline

Implement and test one small slice at a time. Use targeted reads, not full repository dumps. Use git status, git diff --stat and bounded path-specific searches; shallow history is not a full historical inventory. Prefer existing Python 3.12 tooling and dependencies. Run focused tests first, then applicable broader suites, Ruff and strict Mypy. Record exact commands, exit codes, counts, base/head and changed paths. Do not weaken tests or CI. Do not install heavyweight dependencies on constrained hardware. Treat missing tools as NOT RUN, not PASS. Review dependency security findings separately; no blind audit fix.

Suggested focused suites (confirm files exist after reconciliation): tests/test_fenced_queue_recovery.py, tests/test_fenced_worker_integrity.py, tests/test_sovereign_kernel.py, tests/test_rea_capability_router.py, tests/test_rea_source_inventory.py, tests/test_rea_tree_compare.py, tests/test_dispater_documents.py, tests/test_dispater_reconciliation.py, tests/test_dispater_golden_audit.py. Run only applicable tests and record actual results.

## Exit receipt

Record main_base_sha, candidate_sha, exact owned/changed paths, recovered source identities, test commands/results, unresolved gaps, independent reviewer identity or NOT VERIFIED, rollback commit, deployment NOT AUTHORIZED. Preserve local commits and unfinished work. Submit candidate for owner/integrator review; no automatic push, merge or deploy. A local commit or model assertion is not independent acceptance.
