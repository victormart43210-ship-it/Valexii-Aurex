"""Run bounded synthetic trials for all ten ELITE_002 capability adapters and seal outputs.

Single-threaded, zero network, zero model downloads, zero customer data.
Usage:
    PYTHONDONTWRITEBYTECODE=1 python scripts/run_capability_lab.py [--out-dir DIR]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_oss_capabilities import (  # noqa: E402
    DEFAULT_SEALED_DIR,
    run_all_capabilities_and_seal,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run and seal the ten VALEXII/SAX.OS engineering capability adapters."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_SEALED_DIR,
        help="Output directory for sealed JSON results (default: examples/industrial_synthetic/capability_lab)",
    )
    args = parser.parse_args(argv)
    summary = run_all_capabilities_and_seal(args.out_dir)
    print(
        json.dumps(
            {
                "bundle_sha256": summary["bundle_sha256"],
                "total_capabilities": summary["total_capabilities"],
                "active_local_count": summary["active_local_count"],
                "hold_count": summary["hold_count"],
                "status_counts": summary["status_counts"],
                "peak_rss_mib": summary["peak_rss_mib"],
                "elapsed_ms": summary["elapsed_ms"],
                "out_dir": str(args.out_dir),
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
