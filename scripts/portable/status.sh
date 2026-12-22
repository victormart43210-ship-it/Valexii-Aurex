#!/usr/bin/env bash
set -euo pipefail

INSTALL_DIR="${SAX_OS_INSTALL_DIR:-${HOME}/SAX_OS_APP}"
PID_FILE="${INSTALL_DIR}/run/sax_os.pid"
PORT="${DISPATER_VISUAL_PORT:-8788}"
PY_BIN="${SAX_OS_PYTHON:-python3}"

if [ -f "${PID_FILE}" ] && kill -0 "$(cat "${PID_FILE}")" 2>/dev/null; then
  echo "PROCESS: RUNNING (PID $(cat "${PID_FILE}"))"
else
  echo "PROCESS: STOPPED"
fi

"${PY_BIN}" -c "
import json, urllib.request
for path in ('/api/health', '/api/xaeli/status'):
    try:
        with urllib.request.urlopen('http://127.0.0.1:${PORT}' + path, timeout=3) as r:
            d = json.loads(r.read().decode())
            print(path, 'OK', 'status=' + str(d.get('status') or d.get('state')), 'live_inference=' + str(d.get('live_inference', 'N/A')))
    except Exception as e:
        print(path, 'UNAVAILABLE', type(e).__name__)
"
