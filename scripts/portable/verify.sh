#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ROOT="${SAX_OS_APP_ROOT:-$(cd "${SCRIPT_DIR}/../.." && pwd)}"
PY_BIN="${SAX_OS_PYTHON:-python3}"
if [ -f "${HOME}/.local/share/aurex-oss-r2-venv/bin/python" ] && [ -z "${SAX_OS_PYTHON:-}" ]; then
  PY_BIN="${HOME}/.local/share/aurex-oss-r2-venv/bin/python"
fi

cd "${APP_ROOT}"
if [ -f "MANIFEST.sha256" ]; then
  sha256sum -c MANIFEST.sha256
fi
if [ -f "../INHERITED_LOCKS.sha256" ]; then
  echo "Checking unchanged protected files..."
  grep -v "dispater_surface_visual.html" "../INHERITED_LOCKS.sha256" | sha256sum -c -
fi
"${PY_BIN}" -m pytest -q \
  tests/test_surface_visual.py \
  tests/test_sax_os_rea_engine.py \
  tests/test_intake_reconstruction.py \
  tests/test_intake_rea_draft.py \
  tests/test_surface_xaeli.py
