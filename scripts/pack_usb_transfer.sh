#!/usr/bin/env bash
set -euo pipefail

# VALEXII / DISPATER V31 — Chromebook-side USB Transfer Packager
# Copies DISPATER (preserving vendor/ and .git/, excluding caches/venvs/temp logs)
# into <DEST>/DISPATER_OPTIPLEX_PACK_<UTC_TIMESTAMP> and generates verified SHA256SUMS.txt.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_SOURCE="$(cd "${SCRIPT_DIR}/.." && pwd)"
SOURCE_DIR="${DEFAULT_SOURCE}"
DEST_DIR=""
DRY_RUN=0

usage() {
  cat <<'EOF'
Usage: scripts/pack_usb_transfer.sh --dest <USB_MOUNT_DIR> [--source <REPO_DIR>] [--dry-run]

Options:
  --dest <dir>     Target mount or directory where DISPATER_OPTIPLEX_PACK_<TIMESTAMP> is created.
  --source <dir>   Source DISPATER directory (default: repo root containing this script).
  --dry-run        Print plan and matching file count without creating files or directories.
  -h, --help       Show this help message.
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dest)
      [ "$#" -ge 2 ] || { echo "[ERROR] --dest requires a directory argument" >&2; exit 2; }
      DEST_DIR="$2"
      shift 2
      ;;
    --source)
      [ "$#" -ge 2 ] || { echo "[ERROR] --source requires a directory argument" >&2; exit 2; }
      SOURCE_DIR="$2"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=1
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

if [ -z "${DEST_DIR}" ]; then
  echo "[ERROR] --dest <dir> is required" >&2
  usage >&2
  exit 2
fi

if [ ! -d "${SOURCE_DIR}" ]; then
  echo "[ERROR] Source directory does not exist: ${SOURCE_DIR}" >&2
  exit 2
fi

SOURCE_ABS="$(cd "${SOURCE_DIR}" && pwd)"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
PACK_NAME="DISPATER_OPTIPLEX_PACK_${TIMESTAMP}"
PACK_DIR="${DEST_DIR%/}/${PACK_NAME}"

TAR_EXCLUDES=(
  "--exclude=.venv*"
  "--exclude=__pycache__"
  "--exclude=*/__pycache__"
  "--exclude=.pytest_cache"
  "--exclude=*/.pytest_cache"
  "--exclude=*.pyc"
  "--exclude=*.pyo"
  "--exclude=*.log"
  "--exclude=*.tmp"
)

echo "=== DISPATER OptiPlex USB Transfer Packager (V31) ==="
echo "Source:      ${SOURCE_ABS}"
echo "Destination: ${PACK_DIR}"
echo "Preserves:   .git/, vendor/"
echo "Excludes:    .venv*, __pycache__, .pytest_cache, *.pyc, *.pyo, *.log, *.tmp"
echo "Locks:       PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | LIVE_INFERENCE=HOLD"

if [ "${DRY_RUN}" -eq 1 ]; then
  FILE_LIST="$(tar -C "${SOURCE_ABS}" "${TAR_EXCLUDES[@]}" -cf - . | tar -tf -)"
  FILE_COUNT="$(printf '%s\n' "${FILE_LIST}" | grep -v '/$' | grep -c . || true)"
  echo "[DRY-RUN] Would pack ${FILE_COUNT} files into ${PACK_DIR} and generate SHA256SUMS.txt."
  echo "[DRY-RUN] No directories or files were created."
  exit 0
fi

if [ ! -d "${DEST_DIR}" ]; then
  echo "[ERROR] Destination directory does not exist: ${DEST_DIR}" >&2
  exit 2
fi

DEST_ABS="$(cd "${DEST_DIR}" && pwd)"
PACK_DIR="${DEST_ABS}/${PACK_NAME}"

if [ -e "${PACK_DIR}" ]; then
  echo "[ERROR] Pack destination already exists: ${PACK_DIR}" >&2
  exit 2
fi

mkdir -p "${PACK_DIR}"
tar -C "${SOURCE_ABS}" "${TAR_EXCLUDES[@]}" -cf - . | tar -C "${PACK_DIR}" -xf -

echo "Generating SHA256SUMS.txt..."
(
  cd "${PACK_DIR}"
  : > SHA256SUMS.txt
  while IFS= read -r -d '' relpath; do
    sha256sum -- "${relpath}" >> SHA256SUMS.txt
  done < <(find . -type f ! -path './SHA256SUMS.txt' -print0 | LC_ALL=C sort -z)
)

echo "Verifying SHA256SUMS.txt..."
(
  cd "${PACK_DIR}"
  sha256sum -c --quiet SHA256SUMS.txt
)

SUM_COUNT="$(wc -l < "${PACK_DIR}/SHA256SUMS.txt" | tr -d ' ')"
echo "[OK] Packed and SHA-256 verified ${SUM_COUNT} files -> ${PACK_DIR}"
echo "[OK] Manifest: ${PACK_DIR}/SHA256SUMS.txt"
