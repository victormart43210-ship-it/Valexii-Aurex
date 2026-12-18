"""Public engineering route contracts and real Git integration."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

# The checkout-only tools directory is not installed as a Python package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import rea_capability_router as router  # noqa: E402


def test_catalog_covers_staged_projects() -> None:
    expected = {
        "tree-sitter", "difftastic", "mergiraf", "libcst", "import-linter",
        "hypothesis", "fixit", "swh-model", "osv-scanner", "scorecard", "joern",
        "reana", "swe-agent", "mini-swe-agent", "swe-bench", "nist-combinatorial",
        "swhappe", "code-property-graph", "grimp",
    }
    plans = [router.plan(operation) for operation in router.OPERATIONS]
    assert {tool for plan in plans for tool in plan["candidates"]} == expected
    assert all(plan["qualification"] == "HOLD" for plan in plans)
    assert all(plan["authority"] == "NONE" for plan in plans)


def test_selects_relevant_candidates_only() -> None:
    assert router.plan("reproduce")["candidates"] == ["reana"]
    assert router.plan("compare-source")["candidates"] == ["difftastic"]
    assert router.plan("test")["candidates"] == ["hypothesis", "nist-combinatorial"]
    assert router.plan("compare-source")["builtin"] == "git-three-way"
    assert router.plan("test")["builtin"] is None


def test_unknown_operation_fails_closed() -> None:
    with pytest.raises(ValueError, match="unsupported operation"):
        router.plan("execute-any-shell")


def test_returned_plan_cannot_change_catalog() -> None:
    first = router.plan("reproduce")
    first["candidates"].append("untrusted")
    assert router.plan("reproduce")["candidates"] == ["reana"]


def test_cli_plan_is_machine_readable() -> None:
    raw = subprocess.check_output([sys.executable, "-m", "tools.rea_capability_router", "plan", "reproduce"])
    assert json.loads(raw) == router.plan("reproduce")


def test_cli_compare_uses_real_git_without_modification(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init", "-q")
    git("config", "user.email", "synthetic@example.invalid")
    git("config", "user.name", "Synthetic")
    source = tmp_path / "source.py"
    source.write_text("value = 1\n")
    git("add", "source.py")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    source.write_text("value = 2\n")
    git("commit", "-qam", "candidate")
    candidate = git("rev-parse", "HEAD")
    raw = subprocess.check_output([
        sys.executable, "-m", "tools.rea_capability_router", "compare", str(tmp_path), base, candidate,
    ])
    result = json.loads(raw)
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["comparison"]["rows"][0]["status"] == "CANDIDATE_CHANGE_REVIEW"
    assert git("rev-parse", "HEAD") == candidate
    assert git("status", "--porcelain") == ""
