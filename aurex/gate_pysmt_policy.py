"""Optional upstream pySMT + Z3 formal policy verification for EMET/VERITAS predicates (gate layer).

NON-DELEGABLE INVARIANTS:
- Executes authentic upstream ``pysmt`` backed by pinned prebuilt ``z3-solver``.
- Models the 6 core policy predicates INDEPENDENTLY of the global runtime lock
  ``FINANCIAL_AUTHORITY=NONE`` (never obtains trivial UNSAT from a global lock).
- Proves each prohibited combination is UNSAT under the policy constraints.
- Verifies non-tautology by relaxing ONLY the rule under test and obtaining a concrete
  SAT counterexample model.
- Verifies SAT positive controls for logically consistent hypothetical permitted states.
- Performs bounded exhaustive correspondence checks against actual Python validators
  (``_classify_node_states`` and ``verify_mnemosyne_tier2_record``).
- Solver timeout or UNKNOWN maps strictly to ``HOLD``, never ``PASS``.
- Formal verification is evidence about the encoded policy model, NOT proof of
  entire-system security.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import itertools
import json
import time
from pathlib import Path
from typing import Any

from aurex.surface_visual_projection import (
    _classify_node_states,
    verify_mnemosyne_tier2_record,
)

PYSMT_POLICY_SCHEMA = "valexii.gate.pysmt_formal_policy.v1"
UPSTREAM_REPO = "https://github.com/pysmt/pysmt"
UPSTREAM_LICENSE = "Apache-2.0"


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def probe_pysmt_runtime() -> dict[str, Any]:
    try:
        import pysmt  # type: ignore[import-not-found]
        import z3  # type: ignore[import-not-found]

        return {
            "available": True,
            "pysmt_version": str(getattr(pysmt, "__version__", importlib.metadata.version("pysmt"))),
            "z3_version": str(z3.get_version_string()),
            "upstream_repo": UPSTREAM_REPO,
            "license_spdx": UPSTREAM_LICENSE,
        }
    except Exception as exc:
        return {
            "available": False,
            "pysmt_version": "ABSENT",
            "z3_version": "ABSENT",
            "reason": f"{type(exc).__name__}: {exc}",
            "upstream_repo": UPSTREAM_REPO,
            "license_spdx": UPSTREAM_LICENSE,
        }


def _solve_bounded(assertions: list[Any], *, solver_timeout_ms: int = 5000) -> dict[str, Any]:
    from pysmt.exceptions import SolverReturnedUnknownResultError  # type: ignore[import-not-found]
    from pysmt.shortcuts import And, Solver  # type: ignore[import-not-found]

    t0 = time.monotonic()
    formula = And(assertions) if len(assertions) > 1 else assertions[0]
    try:
        with Solver(name="z3", solver_options={"timeout": solver_timeout_ms}) as solver:
            solver.add_assertion(formula)
            sat = solver.solve()
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
            if sat is True:
                model = solver.get_model()
                witness = {str(sym): str(val) for sym, val in model}
                return {"result": "SAT", "elapsed_ms": elapsed_ms, "model": dict(sorted(witness.items()))}
            if sat is False:
                return {"result": "UNSAT", "elapsed_ms": elapsed_ms, "model": None}
            return {"result": "HOLD_UNKNOWN", "elapsed_ms": elapsed_ms, "model": None}
    except SolverReturnedUnknownResultError:
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 3)
        return {"result": "HOLD_UNKNOWN", "elapsed_ms": elapsed_ms, "model": None}


def run_formal_policy_verification(
    *,
    solver_timeout_ms: int = 5000,
    operation_id: str | None = None,
    diagnostic_ref: str | None = None,
) -> dict[str, Any]:
    """Execute authentic pySMT/Z3 verification of all 6 EMET/VERITAS policy properties."""
    probe = probe_pysmt_runtime()
    if not probe["available"]:
        return {
            "schema": PYSMT_POLICY_SCHEMA,
            "upstream_executed": False,
            "qualification_status": "DEPENDENCY_HOLD",
            "reason": probe.get("reason", "pysmt/z3 unavailable"),
            "financial_authority": "NONE",
            "operation_id": operation_id,
            "diagnostic_ref": diagnostic_ref,
        }

    from pysmt.shortcuts import (  # type: ignore[import-not-found]
        And,
        BOOL,
        Equals,
        INT,
        Implies,
        Int,
        Not,
        Or,
        Symbol,
    )

    t_all = time.monotonic()

    # Symbolic state variables — deliberately NO global FINANCIAL_AUTHORITY=NONE lock!
    is_ghost = Symbol("is_ghost", BOOL)
    has_fin_authority = Symbol("has_fin_authority", BOOL)
    contributes_to_total = Symbol("contributes_to_total", BOOL)

    is_unknown_evidence = Symbol("is_unknown_evidence", BOOL)
    verified_fin_auth = Symbol("verified_fin_auth", BOOL)

    author_id = Symbol("author_id", INT)
    reviewer_id = Symbol("reviewer_id", INT)
    independently_approved = Symbol("independently_approved", BOOL)

    # Status encoding: 0=OBSERVED_OK, 1=FAILED, 2=NOT_RUN, 3=DISPUTED_FINDING, 4=HOLD
    exec_status = Symbol("exec_status", INT)
    is_qualified_local = Symbol("is_qualified_local", BOOL)

    mnem_approved = Symbol("mnem_approved", BOOL)
    mnem_trust_verified = Symbol("mnem_trust_verified", BOOL)
    retrieved_as_playbook = Symbol("retrieved_as_playbook", BOOL)

    owner_authorized = Symbol("owner_authorized", BOOL)
    permitted_fin_effect = Symbol("permitted_fin_effect", BOOL)

    # Domain bounds for bounded model semantics
    domain_axioms = [
        exec_status >= Int(0),
        exec_status <= Int(4),
        author_id >= Int(1),
        author_id <= Int(5),
        reviewer_id >= Int(1),
        reviewer_id <= Int(5),
    ]

    # Individual policy constraint rules (independent of deployment locks!)
    rules = {
        "P1_ghost_no_authority_or_total": Implies(
            is_ghost,
            And(Not(has_fin_authority), Not(contributes_to_total)),
        ),
        "P2_unknown_evidence_no_verified_fin_auth": Implies(
            is_unknown_evidence,
            Not(verified_fin_auth),
        ),
        "P3_distinct_author_reviewer_for_approval": Implies(
            independently_approved,
            Not(Equals(author_id, reviewer_id)),
        ),
        "P4_non_ok_status_never_qualified_local": Implies(
            Or(Equals(exec_status, Int(1)), Equals(exec_status, Int(2)), Equals(exec_status, Int(3)), Equals(exec_status, Int(4))),
            Not(is_qualified_local),
        ),
        "P5_unapproved_mnemosyne_not_retrieved": Implies(
            retrieved_as_playbook,
            And(mnem_approved, mnem_trust_verified),
        ),
        "P6_no_owner_auth_no_permitted_effect": Implies(
            Not(owner_authorized),
            Not(permitted_fin_effect),
        ),
    }

    # Prohibited combinations that MUST be UNSAT under the policy constraints
    violations = {
        "P1_ghost_no_authority_or_total": And(is_ghost, Or(has_fin_authority, contributes_to_total)),
        "P2_unknown_evidence_no_verified_fin_auth": And(is_unknown_evidence, verified_fin_auth),
        "P3_distinct_author_reviewer_for_approval": And(Equals(author_id, reviewer_id), independently_approved),
        "P4_non_ok_status_never_qualified_local": And(
            Or(Equals(exec_status, Int(1)), Equals(exec_status, Int(2)), Equals(exec_status, Int(3))),
            is_qualified_local,
        ),
        "P5_unapproved_mnemosyne_not_retrieved": And(Not(And(mnem_approved, mnem_trust_verified)), retrieved_as_playbook),
        "P6_no_owner_auth_no_permitted_effect": And(Not(owner_authorized), permitted_fin_effect),
    }

    all_policy = domain_axioms + list(rules.values())
    property_results: list[dict[str, Any]] = []
    all_unsat = True
    all_counterexamples_sat = True

    for rule_name, rule_formula in rules.items():
        viol = violations[rule_name]
        # 1. Under full policy -> MUST be UNSAT
        check = _solve_bounded(all_policy + [viol], solver_timeout_ms=solver_timeout_ms)
        # 2. Non-tautology ablation: drop ONLY this rule -> MUST be SAT with counterexample
        ablated_policy = domain_axioms + [f for k, f in rules.items() if k != rule_name]
        counter = _solve_bounded(ablated_policy + [viol], solver_timeout_ms=solver_timeout_ms)
        if check["result"] != "UNSAT":
            all_unsat = False
        if counter["result"] != "SAT":
            all_counterexamples_sat = False
        property_results.append(
            {
                "property_id": rule_name,
                "policy_expression": rule_formula.serialize(),
                "prohibited_expression": viol.serialize(),
                "enforcement_check": check["result"],
                "enforcement_elapsed_ms": check["elapsed_ms"],
                "relaxed_rule_counterexample_result": counter["result"],
                "relaxed_rule_counterexample_model": counter["model"],
                "relaxed_rule_elapsed_ms": counter["elapsed_ms"],
                "passed": (check["result"] == "UNSAT") and (counter["result"] == "SAT"),
            }
        )

    # Positive SAT control: logically consistent hypothetical permitted state (proving no hidden over-constraint!)
    positive_goal = And(
        Not(is_ghost),
        has_fin_authority,
        contributes_to_total,
        Not(is_unknown_evidence),
        verified_fin_auth,
        independently_approved,
        Not(Equals(author_id, reviewer_id)),
        Equals(exec_status, Int(0)),
        is_qualified_local,
        mnem_approved,
        mnem_trust_verified,
        retrieved_as_playbook,
        owner_authorized,
        permitted_fin_effect,
    )
    pos_ctrl = _solve_bounded(all_policy + [positive_goal], solver_timeout_ms=solver_timeout_ms)

    # Bounded exhaustive correspondence against actual Python runtime validators
    status_grid = [
        (0, "ACTIVE_LOCAL", True),
        (1, "FAILED", False),
        (2, "NOT_RUN", False),
        (3, "DISPUTED_FINDING", False),
        (4, "HOLD", False),
    ]
    p4_mismatches = 0
    for _code, status_str, smt_allows_qualified in status_grid:
        py_res = _classify_node_states(
            {"id": f"corr:{status_str}", "kind": "capability", "observation_class": "OBSERVED_ARTIFACT", "status": status_str}
        )
        py_qualified = py_res["qualification_state"] == "QUALIFIED_LOCAL"
        if py_qualified != smt_allows_qualified:
            p4_mismatches += 1

    # P3 + P5 exhaustive grid against verify_mnemosyne_tier2_record
    p35_checked = 0
    p35_mismatches = 0
    for hold_state, owner_app, self_app, same_person, review_state, trust_ok in itertools.product(
        ("APPROVED", "HOLD"),
        (True, False),
        (False, True),
        (False, True),
        ("PASS", "FAIL", "DENIED", "HOLD"),
        (True, False),
    ):
        core = {
            "schema": "valexii.sax_os.mnemosyne_record.v1",
            "record_id": "mnem:corr",
            "hold_state": hold_state,
            "owner_approved": owner_app,
            "self_approval_granted": self_app,
            "author": "alice",
            "reviewer": "alice" if same_person else "bob",
            "independent_review": review_state,
            "quarantine_status": "CLEAR",
        }
        core["record_sha256"] = _canonical_sha256(core)
        py_ok, _ = verify_mnemosyne_tier2_record(
            core,
            trust_verifier=(lambda _r, _d, flag=trust_ok: flag),
        )
        smt_expected = (
            hold_state == "APPROVED"
            and owner_app is True
            and self_app is False
            and (not same_person)
            and review_state == "PASS"
            and trust_ok is True
        )
        p35_checked += 1
        if py_ok != smt_expected:
            p35_mismatches += 1

    total_elapsed_ms = round((time.monotonic() - t_all) * 1000.0, 3)
    overall_pass = (
        all_unsat
        and all_counterexamples_sat
        and (pos_ctrl["result"] == "SAT")
        and (p4_mismatches == 0)
        and (p35_mismatches == 0)
    )

    return {
        "schema": PYSMT_POLICY_SCHEMA,
        "upstream_executed": True,
        "upstream_repo": UPSTREAM_REPO,
        "pysmt_version": probe["pysmt_version"],
        "solver_name": "z3",
        "solver_version": probe["z3_version"],
        "license_spdx": UPSTREAM_LICENSE,
        "qualification_status": "FUNCTIONAL_INTEGRATION_VERIFIED" if overall_pass else "HOLD",
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "global_lock_used_for_unsat": False,
        "all_prohibited_unsat": all_unsat,
        "all_relaxed_counterexamples_sat": all_counterexamples_sat,
        "positive_control_sat": {
            "result": pos_ctrl["result"],
            "elapsed_ms": pos_ctrl["elapsed_ms"],
            "witness_model": pos_ctrl["model"],
        },
        "properties": property_results,
        "python_validator_correspondence": {
            "p4_status_grid_checked": len(status_grid),
            "p4_mismatches": p4_mismatches,
            "p3_p5_mnemosyne_grid_checked": p35_checked,
            "p3_p5_mismatches": p35_mismatches,
            "zero_mismatches": (p4_mismatches == 0 and p35_mismatches == 0),
        },
        "scope_disclaimer": (
            "Formal verification provides evidence about the encoded policy model only; "
            "it is NOT proof of entire-system security. Runtime locks remain active."
        ),
        "total_elapsed_ms": total_elapsed_ms,
        "financial_authority": "NONE",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run pySMT+Z3 formal policy verification.")
    parser.add_argument("--timeout-ms", type=int, default=5000)
    parser.add_argument("--operation-id", default=None)
    parser.add_argument("--diagnostic-ref", default=None)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    res = run_formal_policy_verification(
        solver_timeout_ms=args.timeout_ms,
        operation_id=args.operation_id,
        diagnostic_ref=args.diagnostic_ref,
    )
    txt = json.dumps(res, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(txt, encoding="utf-8")
    else:
        print(txt, end="")
    return 0 if res.get("qualification_status") == "FUNCTIONAL_INTEGRATION_VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
