#!/usr/bin/env python3
"""dgsh-style composable Unix CLI for VALEXII / DISPATER Operation Aegean-Tokyo Bridge (V36).

Unites:
  - Embulk/Fluent-Bit-inspired auto-guess adapter router & Samsara offline ingestion
  - Pure-stdlib legacy Excel (.xlsx) formula forensics & DuckDB/Decimal blueprint
  - UMLGraph-inspired declarative lineage graph projection

Usage:
  python3 scripts/dispater_rescue_unix.py --dataset basin_ridge --format json
  python3 scripts/dispater_rescue_unix.py --dataset basin_ridge --xlsx path.xlsx --samsara-csv hos.csv --format summary

POSIX Exit Codes:
  0 = CLEAN
  2 = HOLD_OR_FORENSIC_FINDING
  1 = ERROR

Stdout carries clean structured JSON or summary text ONLY; diagnostics go to stderr.
PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE |
LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | STATUS=ADVISORY_ONLY | RECOVERY=$0.00.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
from aurex.surface_visual_projection import build_samsara_excel_forensics_projection

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_HOLD_OR_FORENSIC_FINDING = 2


def _eprint(msg: str) -> None:
    print(f"dispater-rescue: {msg}", file=sys.stderr)


def _emit_summary(proj: dict[str, Any]) -> None:
    xf = proj["xlsx_forensics"]
    lg = proj["umlgraph_lineage"]
    locks = proj["governance_locks"]
    print(
        f"DISPATER Aegean-Tokyo Rescue V36 (dataset={proj['dataset']} · status={proj['status']} · as_of={proj['as_of_date']})"
    )
    print(
        f"[XLSX] file={xf['source_filename']} | status={xf['status']} | sheets={len(xf['sheets_audited'])} | "
        f"formulas={xf['formula_cells_scanned']} | findings={xf['finding_count']} | stdlib_only={xf['stdlib_only']}"
    )
    print(
        f"[SAMSARA] drops={len(proj['samsara_drops'])} | alerts={proj['samsara_alert_count']} | "
        f"quarantined={proj['quarantine_count']}"
    )
    print(
        f"[LINEAGE] spec={lg['spec']} | nodes={lg['node_count']} | edges={lg['edge_count']} | "
        f"quarantine_count={lg['quarantine_count']}"
    )
    print(
        f"[BLUEPRINT] rules={len(proj['optimization_blueprint'])} | auto_apply_allowed={proj['auto_apply_allowed']}"
    )
    for row in proj.get("forensics_table_rows") or []:
        print(
            f"  - [{row['severity']}] {row['source']} | {row['category']} | {row['subject']} | {row['detail']}"
        )
    print(f"SHA-256: {proj['projection_sha256']}")
    print(
        f"Locks: PRODUCTION={locks['PRODUCTION']} | FINANCIAL_AUTHORITY={locks['FINANCIAL_AUTHORITY']} | "
        f"COMPLIANCE_AUTHORITY={locks['COMPLIANCE_AUTHORITY']} | LIVE_INFERENCE={locks['LIVE_INFERENCE']} | "
        f"MNEMOSYNE_TIER2={locks['MNEMOSYNE_TIER2']} | STATUS={locks['STATUS']} | "
        f"RECOVERY=${locks['CONFIRMED_RECOVERY_USD']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dispater_rescue_unix.py",
        description="dgsh-style Unix rescue CLI for Samsara offline ingestion & XLSX formula forensics (V36).",
    )
    parser.add_argument(
        "--dataset",
        default="basin_ridge",
        choices=IRON_LEDGER_ALLOWED_DATASETS,
        help="Dataset name (default: basin_ridge)",
    )
    parser.add_argument(
        "--xlsx",
        default=None,
        help="Optional path to a legacy .xlsx workbook for pure-stdlib formula forensics",
    )
    parser.add_argument(
        "--samsara-csv",
        action="append",
        default=None,
        help="Optional path to a Samsara CSV export (may be repeated)",
    )
    parser.add_argument(
        "--as-of-date",
        default="2026-10-15",
        help="Explicit ISO date YYYY-MM-DD (default: 2026-10-15)",
    )
    parser.add_argument(
        "--format",
        dest="out_format",
        choices=("json", "summary"),
        default="json",
        help="Output format (default: json)",
    )
    args = parser.parse_args(argv)

    try:
        xlsx_bytes: bytes | None = None
        xlsx_name = "legacy_bookkeeper_ledger.xlsx"
        if args.xlsx:
            xp = Path(args.xlsx)
            if not xp.is_file():
                _eprint(f"error: xlsx file not found: {xp}")
                return EXIT_ERROR
            xlsx_bytes = xp.read_bytes()
            xlsx_name = xp.name

        samsara_drops: list[tuple[str, bytes]] | None = None
        if args.samsara_csv:
            samsara_drops = []
            for raw_p in args.samsara_csv:
                sp = Path(raw_p)
                if not sp.is_file():
                    _eprint(f"error: samsara csv file not found: {sp}")
                    return EXIT_ERROR
                samsara_drops.append((sp.name, sp.read_bytes()))

        projection = build_samsara_excel_forensics_projection(
            dataset=args.dataset,
            as_of_date=args.as_of_date,
            xlsx_bytes=xlsx_bytes,
            xlsx_filename=xlsx_name,
            samsara_csv_drops=samsara_drops,
        )
    except Exception as exc:
        _eprint(f"error: {exc}")
        return EXIT_ERROR

    try:
        if args.out_format == "json":
            print(json.dumps(projection, indent=2, sort_keys=True, allow_nan=False))
        else:
            _emit_summary(projection)
    except Exception as exc:
        _eprint(f"output error: {exc}")
        return EXIT_ERROR

    hold_or_finding = bool(projection.get("hold_or_finding_present"))
    _eprint(
        f"ok dataset={args.dataset} status={projection['status']} "
        f"xlsx_findings={projection['xlsx_forensics']['finding_count']} "
        f"samsara_alerts={projection['samsara_alert_count']} "
        f"quarantined={projection['quarantine_count']} "
        f"sha256={projection['projection_sha256'][:12]}"
    )
    return EXIT_HOLD_OR_FORENSIC_FINDING if hold_or_finding else EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
