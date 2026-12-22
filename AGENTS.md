# Agent Operating Rules (VALEXII / DISPATER)

1. Follow `ARCHITECTURE.md`: use only the 4 layer names (`intake`, `audit`, `gate`, `surface`) and 2 product names (`DISPATER`, `MEDAURUS`) in new modules, docs, tests, and branch names (`feat/intake-...`, `fix/audit-...`, `fix/gate-...`, `feat/surface-...`).
2. Enforce `Evidence -> Qualification -> Reality -> Authority -> Effect`. Never treat `UNKNOWN`, `UNAVAILABLE`, or missing evidence as `PASS`.
3. Evidence before edits, test before fixes. Show the minimal diff plan and wait for human approval before modifying files.
4. Keep `PRODUCTION=HOLD`. Never push, merge, reset, delete, or touch directories outside the active checkout.
5. Do not rename existing Python modules inside `aurex/` during beta stabilization unless explicitly approved; fold access through a thin facade (`aurex/kernel.py`) instead.
6. Preserve `Decimal`/cents accounting, independent re-sum/hash checks (`DISPUTED_FINDING`, `DISPUTED_REPORT`), cell-level XLSX provenance, and `financial_authority == "NONE"`.
7. Never weaken test assertions to silence a mismatch (for example, changing expected USD figures to `0.00`) without proving the accounting contract changed.
