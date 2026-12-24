#!/usr/bin/env bash
set -euo pipefail

# VALEXII / DISPATER V31 — Dell OptiPlex Linux Turnkey Bootstrap
# 1. Fail-closed SHA256SUMS.txt verification.
# 2. Verify Python 3.12+/3.13, create .venv-optiplex, install requirements-optiplex.txt.
# 3. Read-only Ollama status check on http://127.0.0.1:11434 (never auto-pulls unless --pull-models).
# 4. Run full cumulative pytest suite and print exact 1-line launch command for http://127.0.0.1:8788.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
WHEELHOUSE=""
PULL_MODELS=0
SKIP_PYTEST=0
SKIP_OLLAMA=0
VENV_DIR="${ROOT_DIR}/.venv-optiplex"
REQ_FILE="${ROOT_DIR}/requirements-optiplex.txt"
OLLAMA_URL="http://127.0.0.1:11434"

usage() {
  cat <<'EOF'
Usage: scripts/optiplex_bootstrap.sh [options]

Options:
  --offline-wheelhouse <dir>  Install requirements-optiplex.txt offline via --no-index --find-links <dir>.
  --pull-models               Explicitly pull local Ollama models configured in docs/OPTIPLEX_RUNTIME_CONFIG.example.json.
  --skip-pytest               Skip running pytest (not recommended for final acceptance).
  --skip-ollama               Skip Ollama loopback status check.
  -h, --help                  Show this help message.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --offline-wheelhouse)
      [ "$#" -ge 2 ] || { echo "[ERROR] --offline-wheelhouse requires a directory argument" >&2; exit 2; }
      WHEELHOUSE="$2"
      shift 2
      ;;
    --pull-models)
      PULL_MODELS=1
      shift
      ;;
    --skip-pytest)
      SKIP_PYTEST=1
      shift
      ;;
    --skip-ollama)
      SKIP_OLLAMA=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[ERROR] Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

echo "=== VALEXII / DISPATER OptiPlex Linux Bootstrap (V31) ==="
echo "Root:  ${ROOT_DIR}"
echo "Locks: PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED"

# 1. Fail-closed SHA-256 verification
MANIFEST="${ROOT_DIR}/SHA256SUMS.txt"
if [ ! -f "${MANIFEST}" ]; then
  echo "[HOLD] Missing SHA256SUMS.txt at ${MANIFEST} — refusing to bootstrap unverified package." >&2
  exit 3
fi
echo "[1/4] Verifying SHA256SUMS.txt..."
if ! (cd "${ROOT_DIR}" && sha256sum -c --quiet SHA256SUMS.txt); then
  echo "[FAIL] SHA256SUMS.txt verification FAILED — aborting bootstrap." >&2
  exit 4
fi
echo "[OK] SHA256SUMS.txt verified."

# 2. Check Python 3.12+/3.13, create .venv-optiplex, install requirements-optiplex.txt
PY_BIN=""
for candidate in python3.13 python3.12 python3; do
  if command -v "${candidate}" >/dev/null 2>&1; then
    if "${candidate}" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
      PY_BIN="$(command -v "${candidate}")"
      break
    fi
  fi
done
if [ -z "${PY_BIN}" ]; then
  echo "[HOLD] Python 3.12+ / 3.13 is required on OptiPlex Linux." >&2
  exit 5
fi
echo "[2/4] Using Python: $("${PY_BIN}" --version) (${PY_BIN})"

if [ ! -f "${REQ_FILE}" ]; then
  echo "[HOLD] Missing requirements file: ${REQ_FILE}" >&2
  exit 6
fi

if [ ! -d "${VENV_DIR}" ]; then
  "${PY_BIN}" -m venv "${VENV_DIR}"
fi
VENV_PY="${VENV_DIR}/bin/python"

if [ -n "${WHEELHOUSE}" ]; then
  if [ ! -d "${WHEELHOUSE}" ]; then
    echo "[ERROR] Offline wheelhouse directory does not exist: ${WHEELHOUSE}" >&2
    exit 7
  fi
  echo "Installing requirements-optiplex.txt from offline wheelhouse: ${WHEELHOUSE}"
  "${VENV_PY}" -m pip install --no-index --find-links "${WHEELHOUSE}" -r "${REQ_FILE}"
else
  echo "Installing requirements-optiplex.txt..."
  "${VENV_PY}" -m pip install -r "${REQ_FILE}"
fi
echo "[OK] .venv-optiplex dependencies installed."

# 3. Read-only Ollama status check on loopback 127.0.0.1:11434
if [ "${SKIP_OLLAMA}" -eq 0 ]; then
  echo "[3/4] Checking local Ollama on ${OLLAMA_URL} (read-only)..."
  "${VENV_PY}" - <<'PY'
import json, urllib.request, urllib.error
url = "http://127.0.0.1:11434/api/tags"
try:
    with urllib.request.urlopen(url, timeout=3) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    models = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
    print(f"[OK] Ollama loopback reachable (models installed: {len(models)})")
    for name in models:
        print(f"     - {name}")
except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
    print(f"[HOLD] Ollama loopback not reachable on 127.0.0.1:11434 ({exc}); continuing with LIVE_INFERENCE=HOLD.")
PY

  if [ "${PULL_MODELS}" -eq 1 ]; then
    if ! command -v ollama >/dev/null 2>&1; then
      echo "[HOLD] --pull-models requested, but 'ollama' CLI not found on PATH." >&2
      exit 8
    fi
    CONFIG_FILE="${ROOT_DIR}/docs/OPTIPLEX_RUNTIME_CONFIG.example.json"
    mapfile -t SLOT_MODELS < <("${VENV_PY}" - "${CONFIG_FILE}" <<'PY'
import json, sys
from pathlib import Path
cfg = Path(sys.argv[1])
if cfg.is_file():
    data = json.loads(cfg.read_text(encoding="utf-8"))
    slots = data.get("model_slots", {})
    for key in ("quantized_json_worker", "portable_os_interpreter"):
        model = slots.get(key, {}).get("model")
        if isinstance(model, str) and model.strip():
            print(model.strip())
else:
    print("qwen2.5:7b-instruct-q4_K_M")
    print("qwen2.5:14b-instruct-q4_K_M")
PY
    )
    for model_tag in "${SLOT_MODELS[@]}"; do
      echo "Pulling explicitly requested local model: ${model_tag}"
      ollama pull "${model_tag}"
    done
  else
    echo "[INFO] Model pull skipped (read-only check; pass --pull-models to pull local models explicitly)."
  fi
else
  echo "[3/4] Ollama check skipped (--skip-ollama)."
fi

# 4. Run cumulative pytest suite
if [ "${SKIP_PYTEST}" -eq 0 ]; then
  echo "[4/4] Running full cumulative pytest suite..."
  (cd "${ROOT_DIR}" && "${VENV_PY}" -m pytest)
  echo "[OK] pytest suite passed."
else
  echo "[4/4] pytest skipped (--skip-pytest)."
fi

echo ""
echo "=== OptiPlex Launch Command (http://127.0.0.1:8788) ==="
echo "${VENV_PY} -m aurex.surface_visual_server --port 8788"
