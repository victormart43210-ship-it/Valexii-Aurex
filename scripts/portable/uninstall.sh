#!/usr/bin/env bash
set -euo pipefail

INSTALL_DIR="${SAX_OS_INSTALL_DIR:-${HOME}/SAX_OS_APP}"
MARKER_FILE="${INSTALL_DIR}/.valexii_sax_os_install"

if [ ! -d "${INSTALL_DIR}" ]; then
  echo "[OK] Nothing to uninstall (${INSTALL_DIR} does not exist)."
  exit 0
fi
if [ ! -f "${MARKER_FILE}" ]; then
  echo "[HOLD] Refusing to remove ${INSTALL_DIR}: missing marker file ${MARKER_FILE}." >&2
  exit 2
fi
if [ -x "${INSTALL_DIR}/scripts/portable/stop.sh" ]; then
  SAX_OS_INSTALL_DIR="${INSTALL_DIR}" "${INSTALL_DIR}/scripts/portable/stop.sh" || true
fi
rm -rf "${INSTALL_DIR}"
echo "[OK] Removed user-owned SAX.OS installation at ${INSTALL_DIR}. Source data, models, and microSD untouched."
