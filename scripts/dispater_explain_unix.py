#!/usr/bin/env python3
"""Unix-composable CLI for VALEXII / DISPATER Explainability Workbench (V32).

Runs the 5 deterministic university comprehension models:
  - Souffle-style (Univ. of Sydney) Minimal Proof Trees
  - W3C PROV-DM (Univ. of Southampton) Causal Lineage
  - bupaR-style (Hasselt Univ.) Directly-Follows Process Map
  - Zeno-style (CMU) Cohort Slicer
  - Vega-Lite (Univ. of Washington) Declarative v5 JSON Spec (zero external URLs)

Usage:
  python3 scripts/dispater_explain_unix.py --dataset mesa_october --format json
  python3 scripts/dispater_explain_unix.py --dataset mesa_october --format jsonl
  python3 scripts/dispater_explain_unix.py --dataset mesa_october --format summary
  cat scene.json | python3 scripts/dispater_explain_unix.py --scene-json - --format jsonl

Exit codes (POSIX):
  0 = clean (zero candidate holds)
  2 = candidate_hold_present (one or more HOLD findings surfaced; ADVISORY_ONLY)
  1 = error (invalid input, missing dependency, parse failure)

Stdout carries clean structured data only; diagnostics go exclusively to stderr.
PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE |
LIVE_INFERENCE=HOLD | MNEMOSYNE_TIER2=LOCKED | ADVISORY_ONLY.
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

from aurex.surface_visual_projection import build_explain_workbench

EXIT_CLEAN = 0
EXIT_ERROR = 1
EXIT_CANDIDATE_HOLD_PRESENT = 2


def _eprint(msg: str) -> None:
    print(f"dispater-explain: {msg}", file=sys.stderr)


def _load_scene_from_json_arg(scene_json_arg: str) -> dict[str, Any]:
    if scene_json_arg == "-":
        raw = sys.stdin.read()
    else:
        path = Path(scene_json_arg)
        if not path.is_file():
            raise FileNotFoundError(f"Scene JSON file not found: {scene_json_arg}")
        raw = path.read_text(encoding="utf-8")
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Scene JSON root must be an object")
    return parsed


def _load_scene_live(dataset: str, as_of_date: str) -> dict[str, Any]:
    from aurex.surface_visual import ALLOWED_DATASETS, load_live_scene

    if dataset not in ALLOWED_DATASETS:
        raise ValueError(f"Unknown dataset '{dataset}'; allowed: {', '.join(sorted(ALLOWED_DATASETS))}")
    return load_live_scene(dataset, as_of_date=as_of_date)


def _emit_jsonl(workbench: dict[str, Any]) -> None:
    meta = {
        "record_type": "workbench_header",
        "schema": workbench["schema"],
        "dataset": workbench["dataset"],
        "as_of_date": workbench["as_of_date"],
        "status": workbench["status"],
        "hold_state": workbench["hold_state"],
        "candidate_hold_present": workbench["candidate_hold_present"],
        "finding_count": workbench["finding_count"],
        "total_candidate_exposure_usd": workbench["total_candidate_exposure_usd"],
        "confirmed_recovery_usd": workbench["confirmed_recovery_usd"],
        "workbench_sha256": workbench["workbench_sha256"],
        "governance_locks": workbench["governance_locks"],
    }
    print(json.dumps(meta, sort_keys=True, allow_nan=False))

    models = workbench["models"]
    for tree in models["souffle_proof_trees"]:
        print(json.dumps({"record_type": "souffle_proof_tree", **tree}, sort_keys=True, allow_nan=False))
    for chain in models["prov_dm_lineage"]["chains"]:
        print(json.dumps({"record_type": "prov_dm_chain", **chain}, sort_keys=True, allow_nan=False))
    for tr in models["bupar_process_map"]["transitions"]:
        print(json.dumps({"record_type": "bupar_transition", **tr}, sort_keys=True, allow_nan=False))
    for dim_key in ("by_hold_reason", "by_entity_type", "by_severity"):
        for sl in models["zeno_cohort_slices"][dim_key]:
            print(json.dumps({"record_type": "zeno_slice", **sl}, sort_keys=True, allow_nan=False))
    print(
        json.dumps(
            {"record_type": "vega_lite_spec", "spec": models["vega_lite_spec"]},
            sort_keys=True,
            allow_nan=False,
        )
    )


def _emit_summary(workbench: dict[str, Any]) -> None:
    models = workbench["models"]
    print(f"DISPATER Explainability Workbench ({workbench['dataset']} · {workbench['as_of_date']})")
    print(
        f"Status: {workbench['status']} | Hold: {workbench['hold_state']} | "
        f"Candidate Exposure: ${workbench['total_candidate_exposure_usd']} | "
        f"Confirmed Recovery: ${workbench['confirmed_recovery_usd']}"
    )
    print(
        f"Findings: {workbench['finding_count']} | "
        f"Proof Trees: {len(models['souffle_proof_trees'])} | "
        f"PROV Chains: {len(models['prov_dm_lineage']['chains'])} | "
        f"Process Transitions: {models['bupar_process_map']['total_observed_transitions']}"
    )
    print("Cohort Slices (by hold_reason):")
    slices = models["zeno_cohort_slices"]["by_hold_reason"]
    if not slices:
        print("  - (none)")
    else:
        for sl in slices:
            print(f"  - {sl['key']}: {sl['count']} finding(s) · ${sl['candidate_exposure_usd']} CANDIDATE_EXPOSURE")
    bns = models["bupar_process_map"]["bottlenecks"]
    print(f"Process Bottlenecks ({len(bns)}):")
    if not bns:
        print("  - (none)")
    else:
        for bn in bns:
            print(f"  - {bn['path']} [{bn['status']}]: {bn['reason']}")
    print(f"SHA-256: {workbench['workbench_sha256']}")
    locks = workbench["governance_locks"]
    print(
        f"Locks: PRODUCTION={locks['PRODUCTION']} | FINANCIAL_AUTHORITY={locks['FINANCIAL_AUTHORITY']} | "
        f"COMPLIANCE_AUTHORITY={locks['COMPLIANCE_AUTHORITY']} | LIVE_INFERENCE={locks['LIVE_INFERENCE']} | "
        f"MNEMOSYNE_TIER2={locks['MNEMOSYNE_TIER2']}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="dispater_explain_unix.py",
        description="Deterministic Unix CLI for V32 5-Model Explainability Workbench.",
    )
    parser.add_argument(
        "--dataset",
        default="mesa_october",
        help="Dataset identifier (default: mesa_october)",
    )
    parser.add_argument(
        "--as-of-date",
        default="2026-10-15",
        help="Explicit ISO date YYYY-MM-DD (default: 2026-10-15)",
    )
    parser.add_argument(
        "--scene-json",
        default=None,
        help="Optional scene JSON file path or '-' for stdin (offline pipe mode)",
    )
    parser.add_argument(
        "--format",
        dest="out_format",
        choices=("json", "jsonl", "summary"),
        default="json",
        help="Output format on stdout (default: json)",
    )
    args = parser.parse_args(argv)

    try:
        if args.scene_json is not None:
            scene = _load_scene_from_json_arg(args.scene_json)
            _eprint(f"loaded scene JSON from {'stdin' if args.scene_json == '-' else args.scene_json}")
        else:
            scene = _load_scene_live(args.dataset, args.as_of_date)
            _eprint(f"loaded live scene for dataset={args.dataset}")
    except ModuleNotFoundError as exc:
        _eprint(f"missing runtime dependency ({exc.name}); supply --scene-json <path|-> or run in OptiPlex venv")
        return EXIT_ERROR
    except Exception as exc:
        _eprint(f"failed to load scene: {exc}")
        return EXIT_ERROR

    try:
        workbench = build_explain_workbench(
            scene,
            dataset=args.dataset,
            as_of_date=args.as_of_date,
        )
        if args.out_format == "json":
            print(json.dumps(workbench, indent=2, sort_keys=True, allow_nan=False))
        elif args.out_format == "jsonl":
            _emit_jsonl(workbench)
        else:
            _emit_summary(workbench)
    except Exception as exc:
        _eprint(f"failed to emit explanation output: {exc}")
        return EXIT_ERROR

    _eprint(
        f"ok findings={workbench['finding_count']} hold={workbench['candidate_hold_present']} "
        f"duckdb={workbench['duckdb_crosscheck']['duckdb_executed']}"
    )
    return EXIT_CANDIDATE_HOLD_PRESENT if workbench["candidate_hold_present"] else EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
