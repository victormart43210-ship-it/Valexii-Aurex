#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="${SAX_OS_APP_ROOT:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
PY_BIN="${SAX_OS_PYTHON:-python3}"
if [ -f "${HOME}/.local/share/aurex-oss-r2-venv/bin/python" ] && [ -z "${SAX_OS_PYTHON:-}" ]; then
  PY_BIN="${HOME}/.local/share/aurex-oss-r2-venv/bin/python"
fi

cd "${APP_ROOT}"
PYTHONPATH="${APP_ROOT}" "${PY_BIN}" -c "
import json, platform
from aurex.surface_xaeli_adapter import XaeliModelAdapter
from aurex.audit_rea_registry import build_registry

adapter = XaeliModelAdapter.from_env()
reg = build_registry()
out = {
    'platform': platform.platform(),
    'python': platform.python_version(),
    'xaeli_status': adapter.status(),
    'rea_tool_count': len(reg['tools']),
    'rea_available_locally': [t['tool'] for t in reg['tools'] if t['available_locally']],
    'video_source_status': reg['video_source_status'],
    'production': 'HOLD',
    'paid_fallback': 'OFF',
    'financial_authority': 'NONE',
}
print(json.dumps(out, indent=2, sort_keys=True))
"
