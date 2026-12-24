# MNEMOSYNE ELITE_002 — OPERATION OPTIPLEX BRIDGE (V31) — AGENT HANDOFF

## Scope, Locks & Frozen Anchor
- **Product / Architecture**: `DISPATER` under `VALEXII`, core package `aurex/`, 4 layers (`intake`, `audit`, `gate`, `surface`).
- **Frozen Git Anchor**: `af90d67` (no `git commit`, merge, or `git push` executed inside sandbox).
- **Module & Allowlist Locks**:
  - `aurex/`: strictly **172/172** modules (exact match to `docs/AUREX_APPROVED_MODULE_MANIFEST.json`; zero added/renamed/deleted `.py` files).
  - `_DISPATER_WEB_ALLOWLIST`: strictly **3 keys** (`scene-contract.mjs`, `imperium-graph-engine.mjs`, `renderer-adapter.mjs`).
  - Zero external CDN/network URLs in HTML/CSS/JS; HTML/CSS/JS untouched (`http://www.w3.org/2000/svg` XML namespace only in `demo/dispater_surface_visual.html`).
  - Zero `pip`/`npm` installs executed on Chromebook.
- **Operating Locks**: `PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | PERMITTED_EFFECT=NONE | STATUS=ADVISORY_ONLY`.

## Implemented Changes (Exact 9-File Delta)
1. **`aurex/surface_visual_projection.py`** (`surface` layer — existing approved module):
   - Added `OPTIPLEX_RUNTIME_PROFILE_SCHEMA` (`valexii.optiplex.runtime_profile.v1`), `HOST_RUNTIME_READINESS_SCHEMA` (`valexii.surface.host_runtime_readiness.v1`), `ALLOWED_OLLAMA_BASE_URLS`, `ALLOWED_LIVE_INFERENCE_MODES`, and `OPTIPLEX_ADAPTER_IDS` (9 adapters).
   - Added `validate_loopback_ollama_url(raw_url)`: strict exact-match + `urlsplit` fail-closed validator allowing **only** `http://127.0.0.1:11434` or `http://localhost:11434` (rejects non-loopback hosts, HTTPS/other schemes, wrong ports, userinfo `@`, paths, queries, fragments, control chars, whitespace, non-strings).
   - Added `probe_optiplex_adapters(spec_finder=...)`: pure stdlib `importlib.util.find_spec` readiness probe (zero module imports/side effects) reporting `INSTALLED_LOCAL` vs `ABSENT_HOOK_ONLY` for `duckdb`, `openpyxl`, `cryptography`, `ruptures`, `stumpy`, `outlines`, `splink`, `rapidfuzz`, `pyod`.
   - Added `default_optiplex_runtime_profile()`, `validate_optiplex_runtime_profile()`, `load_optiplex_runtime_profile()`, and `build_host_runtime_readiness()` enforcing:
     - Dual-model slot schema (`quantized_json_worker` with `JSON_ONLY` + Outlines schema `valexii.obsidian_mirror.export.v1`; `portable_os_interpreter` with `VERIFIED_JSON_EXPORT_ONLY`).
     - Explicit `live_inference` defaulting to `"HOLD"`; even when set to `"OPTIPLEX_LOCAL_ADVISORY"` on OptiPlex, authority remains locked (`STATUS=ADVISORY_ONLY`, `FINANCIAL_AUTHORITY=NONE`, `COMPLIANCE_AUTHORITY=NONE`, `PERMITTED_EFFECT=NONE`, `PRODUCTION=HOLD`, `MNEMOSYNE_TIER2=LOCKED`).
     - Fail-closed fallback to default `HOLD` profile on missing/symlink/oversized/malformed/tampered config JSON or SHA-256 mismatch.
2. **`aurex/surface_visual_server.py`** (`surface` layer):
   - Minimal additive change inside `GET /api/imperium/scene-contract` attaching `"host_runtime_readiness"` from `build_host_runtime_readiness()` while preserving every existing key and keeping `_DISPATER_WEB_ALLOWLIST` strictly at 3 keys.
3. **`docs/OPTIPLEX_RUNTIME_CONFIG.example.json`**:
   - Validated example runtime profile (`ollama_base_url: "http://127.0.0.1:11434"`, `live_inference: "HOLD"`, dual model slots, locked authority block, canonical `profile_sha256: 317ff5556d210c860807674e1363ea5c558010ca1e8316b03dec4bc622fddd83`).
4. **`requirements-optiplex.txt`**:
   - Pinned bring-up dependency list for Dell OptiPlex Linux (`duckdb==1.1.3`, `openpyxl==3.1.5`, `cryptography==46.0.5`, `pytest==8.4.2`, `ruptures==1.1.9`, `stumpy==1.13.0`, `outlines==0.1.11`, `splink==4.0.5`, `rapidfuzz==3.10.1`, `pyod==2.0.2`).
   - `openpyxl==3.1.5`, `pytest==8.4.2`, and `cryptography==46.0.5` match existing repo pins; the remaining 7 baseline pins require wheel/hash verification on OptiPlex Python 3.12+/3.13 (or during `--offline-wheelhouse` build) since this Chromebook sandbox has no PyPI/network access.
5. **`scripts/pack_usb_transfer.sh`** (`chmod +x`, `set -euo pipefail`):
   - Supports `--dest <dir>`, `--source <dir>`, `--dry-run`, `--help`.
   - Copies `DISPATER` into `<DEST>/DISPATER_OPTIPLEX_PACK_<UTC_TIMESTAMP>`, preserving `.git/` and `vendor/`, excluding `.venv*`, `__pycache__`, `.pytest_cache`, `*.pyc`, `*.pyo`, `*.log`, `*.tmp`.
   - Generates sorted null-delimited `SHA256SUMS.txt` (space-safe) and verifies it immediately with `sha256sum -c --quiet SHA256SUMS.txt`.
6. **`scripts/optiplex_bootstrap.sh`** (`chmod +x`, `set -euo pipefail`):
   - Step 1: Fail-closed `SHA256SUMS.txt` verification (exit `3` if missing, exit `4` on mismatch).
   - Step 2: Checks Python `>= 3.12`, creates `.venv-optiplex`, installs `requirements-optiplex.txt` (supports `--offline-wheelhouse <dir>` with `--no-index --find-links`).
   - Step 3: Read-only Ollama status check on `http://127.0.0.1:11434/api/tags` (never auto-pulls models unless `--pull-models` is explicitly passed).
   - Step 4: Runs `.venv-optiplex/bin/python -m pytest` and prints exact 1-line launch command:
     `.venv-optiplex/bin/python -m aurex.surface_visual_server --port 8788`.
7. **`tests/test_optiplex_bridge_v31.py`**: Stdlib-runnable & pytest-compatible verification suite.
8. **`docs/OPTIPLEX_BRIDGE_V31_AGENT_HANDOFF.md`**: This handoff summary.
9. **`docs/OPTIPLEX_BRIDGE_V31_CHANGED_SOURCE_PATHS.txt`**: Exact 9-file delta list.

## Verification Results (Python 3.13.5, GNU bash 5.2.37, `-W always`)
- `python3 -m py_compile aurex/surface_visual_projection.py aurex/surface_visual_server.py tests/test_optiplex_bridge_v31.py`: **PASS** (exit 0).
- `bash -n scripts/pack_usb_transfer.sh scripts/optiplex_bootstrap.sh`: **PASS** (exit 0).
- `python3 -W always tests/test_optiplex_bridge_v31.py`: **PASS 7/7 in 4.41s** (`V31_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`; 0 warnings).
- `python3 -W always tests/test_leakage_rea_v30.py`: **PASS 6/6 in 2.66s** (`V30_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE`; 0 warnings).
- `find aurex -name '*.py' | wc -l`: **172**.

## Chromebook -> OptiPlex Transfer & Next Steps
1. Dry-run package check on Chromebook:
   ```bash
   scripts/pack_usb_transfer.sh --dest /mnt/shared/removable/<USB_NAME> --dry-run
   ```
2. Real SHA-256 verified transfer pack:
   ```bash
   scripts/pack_usb_transfer.sh --dest /mnt/shared/removable/<USB_NAME>
   ```
3. On Dell OptiPlex Linux inside the copied `DISPATER_OPTIPLEX_PACK_<TIMESTAMP>` directory:
   ```bash
   bash scripts/optiplex_bootstrap.sh
   # Or offline: bash scripts/optiplex_bootstrap.sh --offline-wheelhouse /path/to/wheels
   # To explicitly pull configured Ollama models: add --pull-models
   ```
4. Note: Live HTTP `/api/imperium/scene-contract` test (`V31_LIVE_HTTP_SERVER=PASS`) and exact Linux x86_64 wheel availability for the 7 non-repo-pinned packages must be confirmed inside `.venv-optiplex` on the Dell OptiPlex.
5. No `git commit` or `git push` performed inside the sandbox.
