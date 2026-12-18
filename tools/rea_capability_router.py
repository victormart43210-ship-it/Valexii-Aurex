"""Agent-neutral, advisory engineering routes; no automatic external execution."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TypedDict

from tools import rea_tree_compare

# Public upstream roles only. Private admission records and worker bindings are
# deliberately outside this catalog. Ordering is a suggestion, not authority.
OPERATIONS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "analyze-source": ("tree-sitter", "joern", "code-property-graph"),
    "compare-source": ("difftastic",),
    "merge-review": ("mergiraf",),
    "transform-source": ("libcst", "fixit"),
    "review-dependencies": ("grimp", "import-linter"),
    "test": ("hypothesis", "nist-combinatorial"),
    "preserve-source": ("swh-model", "swhappe"),
    "review-supply-chain": ("osv-scanner", "scorecard"),
    "reproduce": ("reana",),
    "evaluate-engineering": ("swe-bench",),
    "engineering-worker": ("mini-swe-agent", "swe-agent"),
})


class RoutePlan(TypedDict):
    operation: str
    candidates: list[str]
    builtin: str | None
    candidate_status: str
    qualification: str
    authority: str


def plan(operation: str) -> RoutePlan:
    if operation not in OPERATIONS:
        raise ValueError("unsupported operation")
    return {
        "operation": operation,
        "candidates": list(OPERATIONS[operation]),
        "builtin": "git-three-way" if operation == "compare-source" else None,
        "candidate_status": "NOT_QUALIFIED",
        "qualification": "HOLD",
        "authority": "NONE",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan", help="select candidate tools without running them")
    planner.add_argument("operation", choices=sorted(OPERATIONS))
    comparator = commands.add_parser("compare", help="review exact commits in a trusted local Git repository")
    comparator.add_argument("repo", type=Path)
    comparator.add_argument("main_sha")
    comparator.add_argument("candidate_sha")
    args = parser.parse_args()
    if args.command == "plan":
        output: dict[str, object] = dict(plan(args.operation))
    else:
        output = dict(plan("compare-source"))
        output["comparison"] = rea_tree_compare.compare(args.repo, args.main_sha, args.candidate_sha)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
