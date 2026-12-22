#!/usr/bin/env bash
set -euo pipefail

INSTALL_DIR="${SAX_OS_INSTALL_DIR:-${HOME}/SAX_OS_APP}"
PID_FILE="${INSTALL_DIR}/run/sax_os.pid"

if [ ! -f "${PID_FILE}" ]; then
  echo "[OK] SAX.OS is not running (no PID file)."
  exit 0
fi

PID="$(cat "${PID_FILE}")"
if kill -0 "${PID}" 2>/dev/null; then
  kill -TERM "${PID}" 2>/dev/null || true
  for _ in 1 2 3 4 5; do
    if ! kill -0 "${PID}" 2>/dev/null; then
      break
    fi
    sleep 1
  done
  echo "[OK] Sent graceful stop to SAX.OS PID ${PID}."
else
  echo "[OK] Stale PID ${PID} already exited."
fi
rm -f "${PID_FILE}"
