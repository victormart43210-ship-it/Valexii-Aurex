"""Unified V13 Mediterranean Convergence facade connecting qualified optional upstreams (gate layer).

Does NOT create a duplicate orchestrator, competing ledger, or alternate memory store:
- Reuses ``aurex.gate_operation_contract.execute_unified_archive_operation`` for intake,
  tree-sitter, locked DuckDB/Decimal reconciliation, SARIF 2.1.0, AUESKLIS SQLite, and OTel.
- Connects optional upstream capabilities strictly where qualified:
  * WS1 France — skrub 0.12.0 (INRIA, BSD-3-Clause): FUNCTIONAL_INTEGRATION_VERIFIED
  * WS2 Greece — pyJedAI 0.3.6 (UoA, Apache-2.0): RESOURCE_HOLD_FOR_DELL (unconditional PyTorch/transformers/faiss-cpu/ray/ollama)
  * WS3 Spain  — Morph-KGC 2.11.0 (UPM, Apache-2.0): FUNCTIONAL_INTEGRATION_VERIFIED (number_of_processes=1)
  * WS4 Italy  — pySMT 0.10.0 + z3-solver 4.15.4.0 (Apache-2.0/MIT): FUNCTIONAL_INTEGRATION_VERIFIED
  * WS5 Israel — POMDPPlanners 0.6.0 (MIT): RESOURCE_HOLD_FOR_DELL (sdist-only pybind11 C++17, unconditional torch/ray/mlflow/dask/numba/redis)
- Never fabricates or substitutes custom code for held upstreams.
- Preserves a single ``operation_id`` and ``diagnostic_ref`` across every participating stage.
- Preserves ``PRODUCTION=HOLD`` and ``FINANCIAL_AUTHORITY=NONE``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aurex.audit_morph_kgc_graph import materialize_dispater_knowledge_graph, probe_morph_kgc_runtime
from aurex.audit_skrub_prep import probe_skrub_runtime, run_skrub_oilfield_preparation
from aurex.gate_operation_contract import execute_unified_archive_operation
from aurex.gate_pysmt_policy import probe_pysmt_runtime, run_formal_policy_verification
from aurex.surface_otel import LocalOTelCollector
from aurex.surface_visual_projection import build_imperium_graph_projection

MED_CONVERGENCE_SCHEMA = "valexii.gate.med_convergence.v1"

MED_UPSTREAM_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "workstream": "WS1_FRANCE",
        "capability_id": "skrub",
        "organization": "INRIA",
        "repo_url": "https://github.com/skrub-data/skrub",
        "pinned_version": "0.12.0",
        "license_spdx": "BSD-3-Clause",
        "layer": "audit",
        "module": "aurex/audit_skrub_prep.py",
        "status": "FUNCTIONAL_INTEGRATION_VERIFIED",
        "blocker": None,
        "dell_continuation": None,
    },
    {
        "workstream": "WS2_GREECE",
        "capability_id": "pyjedai",
        "organization": "University of Athens (AI-team-UoA)",
        "repo_url": "https://github.com/AI-team-UoA/pyJedAI",
        "pinned_version": "0.3.6",
        "license_spdx": "Apache-2.0",
        "layer": "audit",
        "module": None,
        "status": "RESOURCE_HOLD_FOR_DELL",
        "blocker": (
            "All published PyPI releases (0.0.2 through 0.3.6) unconditionally require "
            "transformers, sentence-transformers (pulls PyTorch), and faiss-cpu; "
            "0.3.5-0.3.6 additionally require ray and ollama. Refusing --no-deps bypass."
        ),
        "dell_continuation": (
            "On Dell workstation (>=16 GiB RAM, >=20 GiB free disk): create isolated venv, "
            "install pyjedai==0.3.6 with full dependency closure, run CPU-only blocking/matching "
            "without model downloads, and share the aurex/audit_skrub_prep.py preparation contract."
        ),
    },
    {
        "workstream": "WS3_SPAIN",
        "capability_id": "morph_kgc",
        "organization": "Universidad Politecnica de Madrid",
        "repo_url": "https://github.com/morph-kgc/morph-kgc",
        "pinned_version": "2.11.0",
        "license_spdx": "Apache-2.0",
        "layer": "audit",
        "module": "aurex/audit_morph_kgc_graph.py",
        "status": "FUNCTIONAL_INTEGRATION_VERIFIED",
        "blocker": None,
        "dell_continuation": None,
    },
    {
        "workstream": "WS4_ITALY",
        "capability_id": "pysmt_z3",
        "organization": "pySMT / Z3Prover",
        "repo_url": "https://github.com/pysmt/pysmt",
        "pinned_version": "0.10.0+z3-4.15.4.0",
        "license_spdx": "Apache-2.0 AND MIT",
        "layer": "gate",
        "module": "aurex/gate_pysmt_policy.py",
        "status": "FUNCTIONAL_INTEGRATION_VERIFIED",
        "blocker": None,
        "dell_continuation": None,
    },
    {
        "workstream": "WS5_ISRAEL",
        "capability_id": "pomdp_planners",
        "organization": "yaacovpariente/POMDPPlanners",
        "repo_url": "https://github.com/yaacovpariente/POMDPPlanners",
        "pinned_version": "0.6.0",
        "license_spdx": "MIT",
        "layer": "gate",
        "module": None,
        "status": "RESOURCE_HOLD_FOR_DELL",
        "blocker": (
            "PyPI 0.3.1-0.6.0 distribute sdist-only (no prebuilt wheels); 0.6.0 requires "
            "pybind11 C++17 native compilation, lists Python classifiers only through 3.12, "
            "and unconditionally requires torch>=2.0.0, ray>=2.0.0, mlflow>=2.0.0, dask, "
            "distributed, dask_jobqueue, redis, numba<0.62,>=0.59, optuna, tensorboard."
        ),
        "dell_continuation": (
            "On Dell workstation (Python 3.12, C++17 toolchain, >=16 GiB RAM, >=25 GiB disk): "
            "install POMDPPlanners==0.6.0 in isolated venv, bind its smallest bounded discrete "
            "planner to AUESKLIS read-only action recommendations without overriding EMET."
        ),
    },
)


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def build_med_convergence_summary(
    *,
    include_live_execution: bool = False,
    target_root: Path | None = None,
    dataset: str = "mesa_october",
) -> dict[str, Any]:
    """Read-only capability & status projection for IMPERIUM / Focus / Amelioration."""
    root = target_root if target_root is not None else Path(__file__).resolve().parents[1]
    probes = {
        "skrub": probe_skrub_runtime(),
        "morph_kgc": probe_morph_kgc_runtime(),
        "pysmt_z3": probe_pysmt_runtime(),
    }
    verified_count = sum(1 for item in MED_UPSTREAM_CATALOG if item["status"] == "FUNCTIONAL_INTEGRATION_VERIFIED")
    hold_count = sum(1 for item in MED_UPSTREAM_CATALOG if item["status"] == "RESOURCE_HOLD_FOR_DELL")

    summary: dict[str, Any] = {
        "schema": MED_CONVERGENCE_SCHEMA,
        "verified_integration_count": verified_count,
        "total_workstreams": len(MED_UPSTREAM_CATALOG),
        "resource_hold_for_dell_count": hold_count,
        "runtime_probes": probes,
        "workstreams": list(MED_UPSTREAM_CATALOG),
        "browser_verification": "BROWSER_UNOBSERVED",
        "mnemosyne_tier2_status": "HOLD_UNAVAILABLE_CONTRACT",
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "MERGE": "NONE",
            "GITHUB_PUSH": "NONE",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "LIVE_INFERENCE": "HOLD",
        },
    }
    if include_live_execution:
        skrub_res = run_skrub_oilfield_preparation()
        morph_res = materialize_dispater_knowledge_graph(
            root,
            dataset=dataset,
            inferred_candidates=skrub_res.get("candidates"),
        )
        pysmt_res = run_formal_policy_verification()
        summary["live_summaries"] = {
            "skrub": {
                "qualification_status": skrub_res.get("qualification_status"),
                "ground_truth_metrics": skrub_res.get("ground_truth_metrics"),
                "financial_delta_from_fuzzy_matches_usd": skrub_res.get("financial_delta_from_fuzzy_matches_usd"),
            },
            "morph_kgc": {
                "qualification_status": morph_res.get("qualification_status"),
                "triple_count": morph_res.get("triple_count"),
                "observed_finding_nodes": morph_res.get("observed_finding_nodes"),
                "number_of_processes_effective": morph_res.get("number_of_processes_effective"),
                "canonical_nt_sha256": morph_res.get("canonical_nt_sha256"),
                "ghost_financial_delta_usd": morph_res.get("ghost_financial_delta_usd"),
            },
            "pysmt_z3": {
                "qualification_status": pysmt_res.get("qualification_status"),
                "all_prohibited_unsat": pysmt_res.get("all_prohibited_unsat"),
                "all_relaxed_counterexamples_sat": pysmt_res.get("all_relaxed_counterexamples_sat"),
                "positive_control_sat": (pysmt_res.get("positive_control_sat") or {}).get("result"),
                "python_validator_correspondence": pysmt_res.get("python_validator_correspondence"),
            },
        }
    return {**summary, "summary_sha256": _canonical_sha256(summary)}


def execute_mediterranean_convergence_operation(
    zip_path: Path,
    *,
    work_dir: Path,
    target_root: Path | None = None,
    dataset: str = "mesa_october",
    task_id: str = "v13-med-convergence-v1",
    proposed_ghosts: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute the connected V13 synthetic assessment preserving one operation_id & diagnostic_ref."""
    root = target_root if target_root is not None else Path(__file__).resolve().parents[1]
    collector = LocalOTelCollector()
    try:
        # Stages: PALINGENESIS intake -> capability routing -> tree-sitter -> DISPATER DuckDB/Decimal -> SARIF -> AUESKLIS -> OTel
        base_receipt = execute_unified_archive_operation(
            zip_path,
            work_dir=work_dir,
            task_id=task_id,
            otel_collector=collector,
        )
        op_id = str(base_receipt["operation_id"])
        diag_ref = str(base_receipt["diagnostic_ref"])

        # WS1 France: skrub preparation & candidate matching
        skrub_res = run_skrub_oilfield_preparation(
            operation_id=op_id,
            diagnostic_ref=diag_ref,
        )

        # WS2 Greece: pyJedAI honest checkpoint (never faked)
        pyjedai_res = {
            "capability_id": "pyjedai",
            "status": "RESOURCE_HOLD_FOR_DELL",
            "upstream_executed": False,
            "operation_id": op_id,
            "diagnostic_ref": diag_ref,
            "reason": MED_UPSTREAM_CATALOG[1]["blocker"],
        }

        # WS3 Spain: Morph-KGC derived knowledge projection (number_of_processes=1)
        ghost_list = list(proposed_ghosts) if proposed_ghosts else [{"id": "ghost:convergence:01", "label": "Speculative proposal ($50000.00)"}]
        morph_res = materialize_dispater_knowledge_graph(
            root,
            dataset=dataset,
            operation_id=op_id,
            diagnostic_ref=diag_ref,
            inferred_candidates=skrub_res.get("candidates"),
            proposed_ghosts=ghost_list,
        )

        # WS4 Italy: pySMT + Z3 formal policy verification (independent of global lock)
        pysmt_res = run_formal_policy_verification(
            operation_id=op_id,
            diagnostic_ref=diag_ref,
        )

        # WS5 Israel: POMDPPlanners honest checkpoint (never faked)
        pomdp_res = {
            "capability_id": "pomdp_planners",
            "status": "RESOURCE_HOLD_FOR_DELL",
            "upstream_executed": False,
            "operation_id": op_id,
            "diagnostic_ref": diag_ref,
            "reason": MED_UPSTREAM_CATALOG[4]["blocker"],
        }

        # Final stage: IMPERIUM / Ponytail projection with unified operation identity
        projection = build_imperium_graph_projection(
            root,
            otel_collector=collector,
            operation_receipt=base_receipt,
            mode="attention",
            proposed_ghosts=ghost_list,
        )
    finally:
        collector.shutdown()

    # Verify single operation_id and diagnostic_ref across every participating stage
    participating_ops = {
        base_receipt["operation_id"],
        skrub_res.get("operation_id"),
        pyjedai_res["operation_id"],
        morph_res.get("operation_id"),
        pysmt_res.get("operation_id"),
        pomdp_res["operation_id"],
        projection.get("operation_id"),
    }
    participating_diags = {
        base_receipt["diagnostic_ref"],
        skrub_res.get("diagnostic_ref"),
        pyjedai_res["diagnostic_ref"],
        morph_res.get("diagnostic_ref"),
        pysmt_res.get("diagnostic_ref"),
        pomdp_res["diagnostic_ref"],
        projection.get("diagnostic_ref"),
    }
    identity_converged = (
        participating_ops == {op_id}
        and participating_diags == {diag_ref}
        and bool(base_receipt.get("identity_converged"))
    )

    trace_core: dict[str, Any] = {
        "schema": MED_CONVERGENCE_SCHEMA,
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "operation_id": op_id,
        "diagnostic_ref": diag_ref,
        "identity_converged": identity_converged,
        "verified_integration_count": 3,
        "total_workstreams": 5,
        "base_unified_receipt": {
            "source_sha256": base_receipt["source_sha256"],
            "layers_executed": base_receipt["layers_executed"],
            "intake_summary": base_receipt["intake_summary"],
            "financial_reconciliation": base_receipt.get("financial_reconciliation"),
            "stage_count": len(base_receipt.get("stages", [])),
        },
        "workstream_results": {
            "WS1_FRANCE_skrub": skrub_res,
            "WS2_GREECE_pyjedai": pyjedai_res,
            "WS3_SPAIN_morph_kgc": morph_res,
            "WS4_ITALY_pysmt_z3": pysmt_res,
            "WS5_ISRAEL_pomdp_planners": pomdp_res,
        },
        "imperium_projection_summary": {
            "projection_sha256": projection["projection_sha256"],
            "projection_mode": projection["projection_mode"],
            "operation_id": projection["operation_id"],
            "diagnostic_ref": projection["diagnostic_ref"],
            "attention_summary": projection["attention_summary"],
            "financial_totals": projection["financial_totals"],
            "browser_verification": projection["browser_verification"],
        },
        "financial_separation": {
            "observed_exposure_usd": projection["financial_totals"]["observed_exposure_usd"],
            "confirmed_recovery_usd": "0.00",
            "hypothetical_ghost_delta_usd": "0.00",
            "fuzzy_match_delta_usd": skrub_res.get("financial_delta_from_fuzzy_matches_usd", "0.00"),
            "financial_authority": "NONE",
        },
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "MERGE": "NONE",
            "GITHUB_PUSH": "NONE",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "LIVE_INFERENCE": "HOLD",
            "BROWSER_UNOBSERVED": True,
        },
    }
    return {**trace_core, "trace_sha256": _canonical_sha256(trace_core)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run V13 Mediterranean Convergence summary or unified trace.")
    parser.add_argument("--zip-path", type=Path, default=None)
    parser.add_argument("--work-dir", type=Path, default=None)
    parser.add_argument("--dataset", default="mesa_october")
    parser.add_argument("--live-summary", action="store_true")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.zip_path is not None and args.work_dir is not None:
        res = execute_mediterranean_convergence_operation(
            args.zip_path,
            work_dir=args.work_dir,
            dataset=args.dataset,
        )
    else:
        res = build_med_convergence_summary(
            include_live_execution=bool(args.live_summary),
            dataset=args.dataset,
        )
    txt = json.dumps(res, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(txt, encoding="utf-8")
    else:
        print(txt, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
