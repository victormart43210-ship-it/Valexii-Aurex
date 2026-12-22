#!/usr/bin/env bash
set -euo pipefail

# Idempotent, user-owned SAX.OS installer. No sudo, no disk formatting, no model downloads.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
INSTALL_DIR="${SAX_OS_INSTALL_DIR:-${HOME}/SAX_OS_APP}"
MARKER_FILE=".valexii_sax_os_install"
PORT="${DISPATER_VISUAL_PORT:-8788}"

echo "=== VALEXII SAX.OS Portable Installer (USER-OWNED · NON-DESTRUCTIVE) ==="
echo "OS: $(uname -s) | Arch: $(uname -m)"
if [ -r /proc/meminfo ]; then
  awk '/MemTotal|MemAvailable|SwapTotal/ {print "  "$0}' /proc/meminfo
fi
df -h "${HOME}" | tail -n 1

PY_BIN="${SAX_OS_PYTHON:-python3}"
if ! command -v "${PY_BIN}" >/dev/null 2>&1; then
  echo "[HOLD] Python 3.12+ not found. Offline install cannot proceed without target Python runtime." >&2
  exit 2
fi
"${PY_BIN}" -c "import sys; assert sys.version_info >= (3, 12), f'Python 3.12+ required, got {sys.version}'"
echo "[OK] Python verified: $(${PY_BIN} --version)"

if [ -f "${PKG_ROOT}/MANIFEST.sha256" ]; then
  echo "Verifying package MANIFEST.sha256..."
  (cd "${PKG_ROOT}" && sha256sum -c MANIFEST.sha256 >/dev/null)
  echo "[OK] Package manifest integrity verified"
else
  echo "[WARN] MANIFEST.sha256 not present in ${PKG_ROOT}; running from source checkout."
fi

if "${PY_BIN}" -c "import socket; s=socket.socket(); r=s.connect_ex(('127.0.0.1', ${PORT})); s.close(); exit(0 if r!=0 else 1)"; then
  echo "[OK] Loopback port ${PORT} is free"
else
  echo "[WARN] Loopback port ${PORT} is currently in use"
fi

mkdir -p "${INSTALL_DIR}" "${INSTALL_DIR}/logs" "${INSTALL_DIR}/run"
if [ -d "${PKG_ROOT}/application" ]; then
  cp -a "${PKG_ROOT}/application/." "${INSTALL_DIR}/"
else
  echo "[INFO] Source-mode install pointer recorded (no application/ bundle copied)."
  printf '%s\n' "${PKG_ROOT}" > "${INSTALL_DIR}/source_root.txt"
fi
touch "${INSTALL_DIR}/${MARKER_FILE}"
echo "[OK] Installed to user-owned directory: ${INSTALL_DIR}"
echo "Mode: OFFLINE_CORE_ONLY (stdlib). Optional pip deps (openpyxl/pypdf/pytest) require offline wheels or download."
echo "HARD LOCKS: PRODUCTION=HOLD | PAID_FALLBACK=OFF | FINANCIAL_AUTHORITY=NONE"
