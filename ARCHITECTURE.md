# VALEXII Architecture (Consolidated)

One umbrella (`VALEXII`), one core Python package (`aurex/`), four internal layers, and two products. Do not introduce new mythological codenames for modules, branches, or execution folders.

## Pipeline Invariant
`Evidence -> Qualification -> Reality -> Authority -> Effect`
- `UNKNOWN` or `UNAVAILABLE` never defaults to `PASS` or `SAFE`.
- `status`: `ADVISORY_ONLY`, `financial_authority`: `NONE`, `permitted_effect`: `NONE`.
- Human owns final approval. `PRODUCTION=HOLD` until explicitly released.
- Preflight-to-command discipline: clean inputs and hashes (`Posism`) -> bounded planning (`Volantia`) -> signed/validated command (`Decretism`).
- Operator UI stays in active review mode (evidence receipts visible; browser/session tokens opened, bounded, and sealed on exit).

## Four Internal Layers (Aliases Only — Keep Existing Filenames Stable for Beta)
1. **intake** — `aurex/dispater_ingest.py`, `aurex/dispater_documents.py`, `aurex/dispater_xlsx.py` (replaces `DECEM`, `REA` wrapper terms).
2. **audit** — `aurex/dispater_intelligence.py`, `aurex/dispater_assessment.py`, `aurex/dispater_pipeline.py`, `aurex/governance_math/retrieval.py`, `aurex/relationships/explain.py`, `aurex/auesklis.py` (replaces `AUREX`, `AUSEKLIS`, `Hermes`, `Model Forge`, `Brain Trust`, `DAEDALUS`).
3. **gate** — `aurex/emet.py`, `aurex/emet_store.py`, `aurex/fenced_worker.py`, `aurex_workflows/core.py`, `aurex/ascension.py`, `tests/` (replaces `EMET`, `CUSTOS`, `VERITAS`, `MNEMOSYNE`, `NEMESIS`, `BOMBE-SELF`, `AUREX-OX`).
4. **surface** — `aurex/cli.py`, `aurex/dispater_api.py`, `aurex/dispater_demo.py` (replaces `XAELI`, `EIDOLON`).

## Two Products
- **DISPATER** — Industrial and oilfield ticket/invoice reconciliation (this repository).
- **MEDAURUS** — Android security application (`coreguard-android` repository; absorbs `CoreGuard`, `Quilla`, `BCXMET`).

## External Tools & Legal Labels
- Third-party upstreams stay outside this repository: `morluto/rea`, `ithaca`, `aeneas`, `reconforge-erp`, `llama.cpp`, `ledger`, `LRPlan`.
- `ZENITH` is used strictly for the USPTO Form PTO/SB/16 provisional patent reference, not as a runtime subsystem name.
- All prior run codenames (`PALINGENESIS`, `LABYRINTH`, `HEPHAESTUS`, `MINERVA`, `PANTHEON`, `AZOTH`, `METATRON`, `CITADEL`, `OLYMPUS`, `ARGUS`, `YUREI`, `ASCENSION`, etc.) are retired from new work.
