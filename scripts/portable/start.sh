#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="${SAX_OS_APP_ROOT:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
INSTALL_DIR="${SAX_OS_INSTALL_DIR:-${HOME}/SAX_OS_APP}"
RUN_DIR="${INSTALL_DIR}/run"
LOG_DIR="${INSTALL_DIR}/logs"
PID_FILE="${RUN_DIR}/sax_os.pid"
LOG_FILE="${LOG_DIR}/sax_os.log"
PORT="${DISPATER_VISUAL_PORT:-8788}"
PY_BIN="${SAX_OS_PYTHON:-python3}"

if [ -f "${HOME}/.local/share/aurex-oss-r2-venv/bin/python" ] && [ -z "${SAX_OS_PYTHON:-}" ]; then
  PY_BIN="${HOME}/.local/share/aurex-oss-r2-venv/bin/python"
fi

mkdir -p "${RUN_DIR}" "${LOG_DIR}"
if [ -f "${PID_FILE}" ] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
  echo "[OK] SAX.OS already running (PID $(cat "${PID_FILE}")) on http://127.0.0.1:${PORT}/"
  exit 0
fi

cd "${APP_ROOT}"
DISPATER_VISUAL_PORT="${PORT}" nohup "${PY_BIN}" -m aurex.surface_visual_server --port "${PORT}" >"${LOG_FILE}" 2>&1 < /dev/null &
PID=$!
echo "${PID}" > "${PID_FILE}"

for _ in 1 2 3 4 5; do
  if "${PY_BIN}" -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT}/api/health', timeout=2).read()" >/dev/null 2>&1; then
    echo "[OK] SAX.OS started (PID ${PID}) at http://127.0.0.1:${PORT}/ (XAELI works disconnected until model is qualified)"
    exit 0
  fi
  sleep 1
done

echo "[ERROR] SAX.OS did not respond on 127.0.0.1:${PORT}. Tail of ${LOG_FILE}:" >&2
tail -n 20 "${LOG_FILE}" >&2 || true
exit 1
