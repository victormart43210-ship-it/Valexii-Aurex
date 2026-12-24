#!/usr/bin/env python3
"""Composable Unix CLI for VALEXII / DISPATER Operation Iron Ledger (V33A).

Modes:
  reconstruct  -> Proof-of-Cash & REA Source-to-Ledger Tie-Out
  dot          -> 49 CFR DOT Audit & Inspection Readiness (6 FMCSA pillars)
  equipment    -> Obsidian Equipment Make/Model Registry & OEM Search Manifest
  ameliorate   -> Closed-Loop Amelioration Playbook & Readiness Delta
  all          -> Unified Iron Ledger bundle (all 4 workstreams)

Usage:
  python3 scripts/dispater_ops_unix.py --dataset basin_ridge --mode all --format json
  python3 scripts/dispater_ops_unix.py --dataset basin_ridge --mode dot --format summary
  python3 scripts/dispater_ops_unix.py --dataset iron_ledger_clean --mode all --vault-root /path/to/vault

POSIX Exit Codes:
  0 = CLEAN (no blocking holds, deficiencies, or missing required docs)
  2 = HOLD_OR_DEFICIENCY_PRESENT (advisory holds/deficiencies surfaced)
  1 = ERROR (invalid args, unknown dataset, parse/IO failure)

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

from aurex.audit_business_reconstruction import (
    IRON_LEDGER_ALLOWED_DATASETS,
    build_iron_ledger_bundle,
)

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_HOLD_OR_DEFICIENCY_PRESENT = 2


def _eprint(msg: str) -> None:
    print(f"dispater-ops: {msg}", file=sys.stderr)


def _select_payload(bundle: dict[str, Any], mode: str) -> tuple[dict[str, Any], bool]:
    if mode == "all":
        return bundle, bool(bundle["hold_or_deficiency_present"])
    if mode == "reconstruct":
        sec = bundle["proof_of_cash_tie_out"]
        return sec, bool(sec["has_blocking_gap"])
    if mode == "dot":
        sec = bundle["dot_audit_readiness"]
        return sec, sec["readiness_band"] != "AUDIT_READY_CANDIDATE"
    if mode == "equipment":
        sec = bundle["equipment_registry"]
        return sec, int(sec["missing_doc_count"]) > 0
    if mode == "ameliorate":
        sec = bundle["amelioration_playbook"]
        return sec, int(sec["amelioration_readiness_delta"]["current_blocking_holds"]) > 0
    raise ValueError(f"Unsupported mode: {mode}")


def _emit_summary(bundle: dict[str, Any], mode: str) -> None:
    tie = bundle["proof_of_cash_tie_out"]
    dot = bundle["dot_audit_readiness"]
    eq = bundle["equipment_registry"]
    aml = bundle["amelioration_playbook"]
    locks = bundle["governance_locks"]

    print(f"DISPATER Operation Iron Ledger ({bundle['dataset']} · {bundle['as_of_date']} · mode={mode})")
    if mode in ("all", "reconstruct"):
        print(
            f"[RECON] status={tie['tie_out_status']} | billed=${tie['billed_total_usd']} | "
            f"unbilled=${tie['unbilled_work_exposure_usd']} | unmatched_inv=${tie['unmatched_invoice_usd']} | "
            f"delta=${tie['reconciled_tie_out_delta_usd']} | missing_links={tie['missing_link_count']}"
        )
    if mode in ("all", "dot"):
        print(
            f"[DOT] band={dot['readiness_band']} | verified={dot['verified_count']} | "
            f"expiring_soon={dot['expiring_soon_count']} | expired_or_missing={dot['expired_or_missing_count']} | "
            f"unknown_equals_pass={dot['unknown_equals_pass']}"
        )
        for p in dot["pillars"]:
            print(
                f"  - {p['pillar_id']} ({p['cfr_citation']}): {p['readiness_band']} "
                f"(v={p['verified_count']}, exp={p['expiring_soon_count']}, miss/def={p['expired_or_missing_count']})"
            )
    if mode in ("all", "equipment"):
        print(
            f"[EQUIP] assets={eq['asset_count']} | verified_docs={eq['verified_doc_count']} | "
            f"missing_docs={eq['missing_doc_count']} | vault_mounted={eq['vault_mounted']} | "
            f"network_execution={eq['network_execution']} | live_network_executed={eq['live_network_executed']}"
        )
    if mode in ("all", "ameliorate"):
        delta = aml["amelioration_readiness_delta"]
        print(
            f"[AMELIORATE] actions={aml['action_count']} | blocking_holds={delta['current_blocking_holds']} | "
            f"eligible_for_human_reverification={delta['eligible_for_human_reverification_count']} | "
            f"auto_cleared={delta['auto_cleared_count']} | auto_clear_allowed={aml['governance']['AUTO_CLEAR_ALLOWED']}"
        )
    print(f"SHA-256: {bundle['bundle_sha256']}")
    print(
        f"Locks: PRODUCTION={locks['PRODUCTION']} | FINANCIAL_AUTHORITY={locks['FINANCIAL_AUTHORITY']} | "
        f"COMPLIANCE_AUTHORITY={locks['COMPLIANCE_AUTHORITY']} | LIVE_INFERENCE={locks['LIVE_INFERENCE']} | "
        f"MNEMOSYNE_TIER2={locks['MNEMOSYNE_TIER2']} | STATUS={locks['STATUS']} | "
        f"RECOVERY=${locks['CONFIRMED_RECOVERY_USD']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dispater_ops_unix.py",
        description="Composable Unix CLI for Operation Iron Ledger (V33A).",
    )
    parser.add_argument(
        "--dataset",
        default="basin_ridge",
        help=f"Dataset name ({', '.join(IRON_LEDGER_ALLOWED_DATASETS)})",
    )
    parser.add_argument(
        "--mode",
        choices=("reconstruct", "dot", "equipment", "ameliorate", "all"),
        default="all",
        help="Execution mode (default: all)",
    )
    parser.add_argument(
        "--format",
        dest="out_format",
        choices=("json", "summary"),
        default="json",
        help="Stdout output format (default: json)",
    )
    parser.add_argument(
        "--as-of-date",
        default="2026-10-15",
        help="Explicit ISO date YYYY-MM-DD (default: 2026-10-15)",
    )
    parser.add_argument(
        "--vault-root",
        default=None,
        help="Optional local mounted Obsidian vault root path for offline SHA-256 checks",
    )
    args = parser.parse_args(argv)

    try:
        vault_path = Path(args.vault_root) if args.vault_root else None
        bundle = build_iron_ledger_bundle(
            dataset=args.dataset,
            as_of_date=args.as_of_date,
            vault_root=vault_path,
        )
        payload, hold_present = _select_payload(bundle, args.mode)
    except Exception as exc:
        _eprint(f"error: {exc}")
        return EXIT_ERROR

    try:
        if args.out_format == "json":
            print(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False))
        else:
            _emit_summary(bundle, args.mode)
    except Exception as exc:
        _eprint(f"output error: {exc}")
        return EXIT_ERROR

    _eprint(
        f"ok dataset={bundle['dataset']} mode={args.mode} "
        f"hold_or_deficiency={hold_present} sha256={bundle['bundle_sha256'][:12]}"
    )
    return EXIT_HOLD_OR_DEFICIENCY_PRESENT if hold_present else EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
