"""Agent-neutral, advisory engineering routes; no automatic external execution."""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import stat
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
        "builtin": {"compare-source": "git-three-way", "analyze-source": "python-ast"}.get(operation),
        "candidate_status": "NOT_QUALIFIED",
        "qualification": "HOLD",
        "authority": "NONE",
    }


def inventory(path: Path) -> dict[str, object]:
    """Inspect one authorized local Python file without importing it."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK) if not path.is_symlink() else -1
    if fd == -1:
        raise ValueError("expected regular file")
    with os.fdopen(fd, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ValueError("expected regular file")
        raw = source.read(262145)
    if len(raw) > 262144:
        raise ValueError("source size exceeds limit")
    tree = ast.parse(raw)
    imports: set[str] = set()
    classes: set[str] = set()
    functions: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.add("." * node.level + (node.module or ""))
        elif isinstance(node, ast.ClassDef):
            classes.add(node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.add(node.name)
    return {**plan("analyze-source"), "sha256": hashlib.sha256(raw).hexdigest(),
            "imports": sorted(imports), "classes": sorted(classes),
            "functions": sorted(functions)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan", help="select candidate tools without running them")
    planner.add_argument("operation", choices=sorted(OPERATIONS))
    comparator = commands.add_parser("compare", help="review exact commits in a trusted local Git repository")
    comparator.add_argument("repo", type=Path)
    comparator.add_argument("main_sha")
    comparator.add_argument("candidate_sha")
    scanner = commands.add_parser("inventory", help="inspect one local Python source file")
    scanner.add_argument("source", type=Path)
    args = parser.parse_args()
    if args.command == "plan":
        output: dict[str, object] = dict(plan(args.operation))
    elif args.command == "inventory":
        output = inventory(args.source)
    else:
        output = dict(plan("compare-source"))
        output["comparison"] = rea_tree_compare.compare(args.repo, args.main_sha, args.candidate_sha)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
