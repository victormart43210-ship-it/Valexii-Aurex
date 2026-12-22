"""Executable adversarial tests for REA structural source intelligence.

All fixtures are bounded synthetic local files or synthetic Git repositories.
No network calls, dependency installation, or source execution are used.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import rea_capability_router as router  # noqa: E402
from tools import rea_tree_compare as tree_compare  # noqa: E402


def _write(root: Path, name: str, content: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Synthetic",
            "-c",
            "user.email=synthetic@example.invalid",
            *args,
        ],
        text=True,
    ).strip()


def test_inventory_preserves_raw_hash_and_adds_versioned_structural_fingerprint(
    tmp_path: Path,
) -> None:
    source = _write(tmp_path, "sample.py", "value = 1\n")
    raw = source.read_bytes()
    result = router.inventory(source)
    assert result["sha256"] == hashlib.sha256(raw).hexdigest()
    assert result["raw_sha256"] == result["sha256"]
    assert isinstance(result["structural_sha256"], str)
    assert len(result["structural_sha256"]) == 64
    assert result["fingerprint_schema_version"] == router.STRUCTURAL_FINGERPRINT_SCHEMA_VERSION
    assert result["python_parser_version"].startswith(f"{sys.implementation.name}-")
    assert result["python_parser_version"].count(".") == 2
    assert result["source_provenance"] == {
        "kind": "regular_file",
        "path": str(source),
        "suffix": ".py",
        "size_bytes": len(raw),
    }
    limitations = " ".join(result["analysis_limitations"])
    assert "semantic equivalence" in limitations
    assert "comments" in limitations
    assert "directives" in limitations
    assert "Dynamic behavior" in limitations
    assert "parser versions" in limitations
    assert result["authority"] == "NONE"
    assert result["qualification"] == "HOLD"
    assert result["imports"] == []
    assert result["classes"] == []
    assert result["functions"] == []


def test_identical_content_is_exact_match(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "def add(a, b):\n    return a + b\n")
    right = _write(tmp_path, "right.py", "def add(a, b):\n    return a + b\n")
    result = router.compare_sources(left, right)
    assert result["status"] == "EXACT_CONTENT_MATCH"
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    assert result["left"]["raw_sha256"] == result["right"]["raw_sha256"]
    assert result["left"]["structural_sha256"] == result["right"]["structural_sha256"]
    assert "never authorize" in result["advisory"]


def test_formatting_only_change_is_structural_match(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "def add(a, b):\n    return a + b\n")
    right = _write(
        tmp_path,
        "right.py",
        "def add( a, b ):\n\n        return a  +  b\n",
    )
    result = router.compare_sources(left, right)
    assert result["left"]["raw_sha256"] != result["right"]["raw_sha256"]
    assert result["left"]["structural_sha256"] == result["right"]["structural_sha256"]
    assert result["status"] == "STRUCTURAL_MATCH"


def test_ordinary_comment_only_change_is_structural_match(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "# header ordinary comment\nvalue = 1\n# footer\n")
    right = _write(tmp_path, "right.py", "value = 1  # inline ordinary comment\n")
    result = router.compare_sources(left, right)
    assert result["left"]["raw_sha256"] != result["right"]["raw_sha256"]
    assert result["status"] == "STRUCTURAL_MATCH"


def test_changed_constants_are_structural_difference(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "VALUE = 1\n")
    right = _write(tmp_path, "right.py", "VALUE = 2\n")
    result = router.compare_sources(left, right)
    assert result["status"] == "STRUCTURAL_DIFFERENCE"
    assert result["left"]["structural_sha256"] != result["right"]["structural_sha256"]


def test_changed_function_behavior_is_structural_difference(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "def compute(x):\n    return x + 1\n")
    right = _write(tmp_path, "right.py", "def compute(x):\n    return x - 1\n")
    result = router.compare_sources(left, right)
    assert result["status"] == "STRUCTURAL_DIFFERENCE"


def test_changed_imports_are_structural_difference(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "import os\n")
    right = _write(tmp_path, "right.py", "import sys\n")
    result = router.compare_sources(left, right)
    assert result["status"] == "STRUCTURAL_DIFFERENCE"
    assert router.inventory(left)["absolute_imports"] == ["os"]
    assert router.inventory(right)["imports"] == ["sys"]


def test_changed_docstrings_are_structural_difference(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", 'def f():\n    """alpha"""\n    return 1\n')
    right = _write(tmp_path, "right.py", 'def f():\n    """beta"""\n    return 1\n')
    result = router.compare_sources(left, right)
    assert result["status"] == "STRUCTURAL_DIFFERENCE"
    formatted = _write(tmp_path, "formatted.py", 'def f():\n    """alpha"""\n\n    return 1\n')
    assert router.compare_sources(left, formatted)["status"] == "STRUCTURAL_MATCH"


def test_type_comments_and_type_ignore_directives_are_preserved(tmp_path: Path) -> None:
    plain = _write(tmp_path, "plain.py", "def f(x):\n    return x\n")
    typed = _write(
        tmp_path,
        "typed.py",
        "def f(x):\n    # type: (int) -> int\n    return x\n",
    )
    retyped = _write(
        tmp_path,
        "retyped.py",
        "def f(x):\n    # type: (str) -> str\n    return x\n",
    )
    assert router.compare_sources(plain, typed)["status"] == "STRUCTURAL_DIFFERENCE"
    assert router.compare_sources(typed, retyped)["status"] == "STRUCTURAL_DIFFERENCE"
    assert router.compare_sources(typed, typed)["status"] == "EXACT_CONTENT_MATCH"

    variable = _write(tmp_path, "variable.py", "value = 1  # type: int\n")
    variable_plain = _write(tmp_path, "variable_plain.py", "value = 1\n")
    assert router.compare_sources(variable, variable_plain)["status"] == "STRUCTURAL_DIFFERENCE"

    ignored = _write(tmp_path, "ignored.py", "value = 1  # type: ignore\n")
    ignored_code = _write(tmp_path, "ignored_code.py", "value = 1  # type: ignore[assignment]\n")
    assert router.compare_sources(ignored, ignored_code)["status"] == "STRUCTURAL_DIFFERENCE"
    ordinary = _write(tmp_path, "ordinary.py", "value = 1  # ordinary comment\n")
    assert router.compare_sources(ignored_code, ordinary)["status"] == "STRUCTURAL_DIFFERENCE"


def test_structural_fingerprint_hash_includes_parser_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = b"value = 1\n"
    original = router.analyze_python_bytes(
        raw, source_provenance={"path": "sample.py"}, suffix=".py"
    )
    monkeypatch.setattr(router, "_python_parser_version", lambda: "synthetic-0.0.0")
    altered = router.analyze_python_bytes(
        raw, source_provenance={"path": "sample.py"}, suffix=".py"
    )
    assert altered["python_parser_version"] == "synthetic-0.0.0"
    assert altered["raw_sha256"] == original["raw_sha256"]
    assert altered["structural_sha256"] != original["structural_sha256"]


def test_invalid_python_syntax_is_analysis_failed(tmp_path: Path) -> None:
    valid = _write(tmp_path, "valid.py", "value = 1\n")
    invalid = _write(tmp_path, "invalid.py", "def broken(:\n")
    result = router.compare_sources(valid, invalid)
    assert result["status"] == "ANALYSIS_FAILED"
    assert result["left"]["analysis_status"] == "ANALYZED"
    assert result["right"]["analysis_status"] == "ANALYSIS_FAILED"
    assert result["right"]["error_code"] == "INVALID_PYTHON_SYNTAX"
    with pytest.raises(ValueError, match="syntax"):
        router.inventory(invalid)
    both_invalid = router.compare_sources(invalid, invalid)
    assert both_invalid["status"] == "ANALYSIS_FAILED"


def test_deep_ast_recursion_is_reported_as_bounded_analysis_failure(
    tmp_path: Path,
) -> None:
    valid = _write(tmp_path, "valid.py", "value = 1\n")
    deep = _write(tmp_path, "deep.py", "value = " + "+".join(["1"] * 10000) + "\n")
    with pytest.raises(ValueError, match="limit"):
        router.inventory(deep)
    result = router.compare_sources(valid, deep)
    assert result["status"] == "ANALYSIS_FAILED"
    assert result["right"]["analysis_status"] == "ANALYSIS_FAILED"
    assert result["right"]["error_code"] == "AST_ANALYSIS_LIMIT"


def test_unsupported_files_are_rejected(tmp_path: Path) -> None:
    python_source = _write(tmp_path, "valid.py", "value = 1\n")
    text_source = _write(tmp_path, "notes.txt", "value = 1\n")
    stub = _write(tmp_path, "types.pyi", "value: int\n")
    result = router.compare_sources(python_source, text_source)
    assert result["status"] == "UNSUPPORTED_SOURCE"
    assert result["right"]["analysis_status"] == "UNSUPPORTED_SOURCE"
    assert result["right"]["error_code"] == "UNSUPPORTED_FILE_TYPE"
    with pytest.raises(ValueError, match="supported"):
        router.inventory(text_source)
    assert router.inventory(stub)["analysis_status"] == "ANALYZED"


def test_oversized_source_is_bounded_and_analysis_failed(tmp_path: Path) -> None:
    small = _write(tmp_path, "small.py", "value = 1\n")
    large = tmp_path / "large.py"
    large.write_bytes(b" " * (router.MAX_SOURCE_BYTES + 1))
    with pytest.raises(ValueError, match="size"):
        router.inventory(large)
    result = router.compare_sources(small, large)
    assert result["status"] == "ANALYSIS_FAILED"
    assert result["right"]["analysis_status"] == "ANALYSIS_FAILED"
    assert result["right"]["error_code"] == "SOURCE_TOO_LARGE"


def test_symlink_is_rejected_and_target_is_not_followed(tmp_path: Path) -> None:
    target = _write(tmp_path, "target.py", "value = 1\n")
    link = tmp_path / "link.py"
    link.symlink_to(target)
    with pytest.raises(ValueError, match="regular"):
        router.inventory(link)
    result = router.compare_sources(target, link)
    assert result["status"] == "UNSUPPORTED_SOURCE"
    assert result["left"]["analysis_status"] == "ANALYZED"
    assert result["right"]["analysis_status"] == "UNSUPPORTED_SOURCE"
    assert result["right"]["error_code"] == "NOT_REGULAR_FILE"
    dangling = tmp_path / "dangling.py"
    dangling.symlink_to(tmp_path / "missing.py")
    assert router.compare_sources(target, dangling)["status"] == "UNSUPPORTED_SOURCE"


def test_fingerprint_schema_version_mismatch_is_incompatible(tmp_path: Path) -> None:
    left = router.inventory(_write(tmp_path, "left.py", "value = 1\n"))
    right = dict(router.inventory(_write(tmp_path, "right.py", "value = 1\n")))
    right["fingerprint_schema_version"] = "aurex.rea.python_ast_fingerprint.v999"
    result = tree_compare.compare_fingerprints(left, right)
    assert result["status"] == "INCOMPATIBLE_FINGERPRINT_VERSION"
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"


def test_repeated_execution_is_deterministic(tmp_path: Path) -> None:
    left = _write(tmp_path, "left.py", "import os\nvalue = 1\n")
    right = _write(tmp_path, "right.py", "import os\nvalue = 1  # comment\n")
    first_inventory = router.inventory(left)
    second_inventory = router.inventory(left)
    assert first_inventory == second_inventory
    assert json.dumps(first_inventory, sort_keys=True) == json.dumps(
        second_inventory, sort_keys=True
    )
    first_compare = router.compare_sources(left, right)
    second_compare = router.compare_sources(left, right)
    assert first_compare == second_compare
    assert json.dumps(first_compare, sort_keys=True) == json.dumps(
        second_compare, sort_keys=True
    )


def test_source_with_execution_side_effects_is_not_executed(tmp_path: Path) -> None:
    marker = tmp_path / "must_not_exist.txt"
    source = _write(
        tmp_path,
        "dangerous.py",
        (
            "from pathlib import Path\n"
            "import definitely_not_installed_package_xyz\n"
            f"Path({str(marker)!r}).write_text('executed')\n"
            "raise RuntimeError('must not execute')\n"
        ),
    )
    result = router.inventory(source)
    assert result["analysis_status"] == "ANALYZED"
    assert "definitely_not_installed_package_xyz" in result["imports"]
    assert not marker.exists()
    second = _write(tmp_path, "same.py", source.read_text())
    comparison = router.compare_sources(source, second)
    assert comparison["status"] == "EXACT_CONTENT_MATCH"
    assert not marker.exists()


def test_dependency_intelligence_distinguishes_observed_inferred_unresolved_ambiguous(
    tmp_path: Path,
) -> None:
    source = _write(
        tmp_path,
        "dependencies.py",
        (
            "import os\n"
            "import pkg.submodule as sub\n"
            "from pkg.module import thing as alias\n"
            "from . import sibling\n"
            "from ..parent import cousin\n"
            "from wildcard import *\n"
            "class Base:\n"
            "    pass\n"
            "class Example(Base):\n"
            "    def method(self):\n"
            "        return os.path.join(str(alias), str(sub), str(sibling))\n"
            "    async def amethod(self):\n"
            "        import importlib\n"
            "        return importlib.import_module('dynamic.target')\n"
            "def helper():\n"
            "    return unknown_external_name + foreign_attr.value\n"
        ),
    )
    result = router.inventory(source)
    assert result["imports"] == [
        ".",
        "..parent",
        "importlib",
        "os",
        "pkg.module",
        "pkg.submodule",
        "wildcard",
    ]
    assert result["absolute_imports"] == [
        "importlib",
        "os",
        "pkg.module",
        "pkg.submodule",
        "wildcard",
    ]
    assert result["relative_imports"] == [".", "..parent"]
    assert result["classes"] == ["Base", "Example"]
    assert result["functions"] == ["amethod", "helper", "method"]
    assert result["async_functions"] == ["amethod"]

    observed = result["dependencies"]["observed"]
    inferred = result["dependencies"]["inferred"]
    unresolved = result["dependencies"]["unresolved"]
    ambiguous = result["dependencies"]["ambiguous"]
    assert any(
        item["kind"] == "absolute_import" and item["module"] == "os"
        for item in observed
    )
    assert any(
        item["kind"] == "relative_import" and item["module"] == "."
        for item in observed
    )
    assert any(
        item["kind"] == "class" and item["name"] == "Example" and item["bases"] == ["Base"]
        for item in observed
    )
    assert any(
        item["kind"] == "async_function" and item["name"] == "amethod"
        for item in observed
    )
    assert any(
        item["kind"] == "name_reference"
        and item["name"] == "os"
        and item["scope"] == "module/class:Example/function:method"
        for item in observed
    )
    assert any(
        item["kind"] == "reference_resolution"
        and item["name"] == "alias"
        and item["target"] == "symbol:pkg.module:thing"
        for item in inferred
    )
    assert any(
        item["kind"] == "reference_resolution"
        and item["name"] == "sibling"
        and item["target"] == "relative:.:sibling"
        for item in inferred
    )
    assert any(
        item["kind"] == "dynamic_import"
        and item["callee"] == "importlib.import_module"
        for item in unresolved
    )
    assert sum(item["kind"] == "relative_import_context" for item in unresolved) == 2
    assert any(
        item["kind"] == "wildcard_import" and item["module"] == "wildcard"
        for item in ambiguous
    )
    assert not any(
        item["kind"] == "reference_resolution" and item["name"] == "unknown_external_name"
        for item in inferred
    )

    conditional = _write(
        tmp_path,
        "conditional.py",
        (
            "try:\n"
            "    import json\n"
            "except ImportError:\n"
            "    import simplejson as json\n"
        ),
    )
    conditional_result = router.inventory(conditional)
    assert any(
        item["kind"] == "ambiguous_import_binding" and item["name"] == "json"
        for item in conditional_result["dependencies"]["ambiguous"]
    )


def test_existing_rea_contracts_and_cli_remain_compatible(tmp_path: Path) -> None:
    assert router.plan("analyze-source")["builtin"] == "python-ast"
    assert router.plan("compare-source")["builtin"] == "git-three-way"
    assert router.plan("compare-source")["authority"] == "NONE"
    with pytest.raises(ValueError, match="unsupported operation"):
        router.plan("execute-any-shell")
    left = _write(tmp_path, "left.py", "value = 1\n")
    right = _write(tmp_path, "right.py", "value = 1\n")
    raw = subprocess.check_output(
        [
            sys.executable,
            "-m",
            "tools.rea_capability_router",
            "compare-sources",
            str(left),
            str(right),
        ],
        text=True,
    )
    cli_result = json.loads(raw)
    assert cli_result["status"] == "EXACT_CONTENT_MATCH"
    assert cli_result["authority"] == "NONE"
    assert cli_result["qualification"] == "HOLD"


def test_historical_recovery_candidates_are_deterministic_and_advisory(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    historical_files = {
        "pkg/exact.py": "value = 1\n",
        "pkg/format.py": "def add(a, b):\n    return a + b\n",
        "pkg/divergent.py": "CONSTANT = 1\n",
        "pkg/deps.py": (
            "from . import local\n"
            "from wild import *\n"
            "import importlib\n"
            "class A:\n"
            "    def f(self):\n"
            "        return importlib.import_module('x')\n"
        ),
        "pkg/notes.txt": "not python source\n",
    }
    for name, content in historical_files.items():
        _write(repo, name, content)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "historical")
    historical_sha = _git(repo, "rev-parse", "HEAD")

    candidate_files = {
        "pkg/exact.py": "value = 1\n",
        "pkg/format.py": "def add( a, b ):\n\n    return a + b  # ordinary comment\n",
        "pkg/divergent.py": "CONSTANT = 2\n",
        "pkg/deps.py": (
            "from . import local\n"
            "from wild import *\n"
            "import importlib\n"
            "class A:\n"
            "    def f(self):\n"
            "        return importlib.import_module('x')  # comment\n"
        ),
        "pkg/notes.txt": "not python source\n",
    }
    for name, content in candidate_files.items():
        _write(repo, name, content)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")

    paths = [
        "pkg/exact.py",
        "pkg/format.py",
        "pkg/divergent.py",
        "pkg/deps.py",
        "pkg/notes.txt",
        "pkg/missing.py",
    ]
    result = router.recovery_candidates(repo, candidate_sha, [historical_sha], paths)
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    assert result["provenance"]["candidate_sha"] == candidate_sha
    assert result["provenance"]["historical_shas"] == [historical_sha]
    assert result["provenance"]["repository"] == str(repo)
    assert [item["path"] for item in result["exact_duplicate_candidates"]] == [
        "pkg/exact.py"
    ]
    assert [item["path"] for item in result["structural_match_candidates"]] == [
        "pkg/deps.py",
        "pkg/format.py",
    ]
    assert [item["path"] for item in result["divergent_implementations"]] == [
        "pkg/divergent.py"
    ]
    assert [item["path"] for item in result["unsupported_sources"]] == ["pkg/notes.txt"]
    assert [item["path"] for item in result["unavailable_sources"]] == [
        "pkg/missing.py"
    ]
    assert result["unavailable_sources"][0]["status"] == "SOURCE_MISSING"
    for bucket in (
        result["exact_duplicate_candidates"],
        result["structural_match_candidates"],
        result["divergent_implementations"],
    ):
        entry = bucket[0]
        assert entry["candidate_commit"] == candidate_sha
        assert entry["historical_commit"] == historical_sha
        assert entry["qualification"] == "HOLD"
        assert entry["authority"] == "NONE"
        assert entry["production"] == "HOLD"
        assert entry["candidate"]["source_provenance"]["commit"] == candidate_sha
        assert entry["historical"]["source_provenance"]["commit"] == historical_sha
        assert isinstance(entry["candidate"]["raw_sha256"], str)
        assert isinstance(entry["candidate"]["structural_sha256"], str)
        assert isinstance(entry["historical"]["raw_sha256"], str)
        assert isinstance(entry["historical"]["structural_sha256"], str)
    unsupported = result["unsupported_sources"][0]
    assert unsupported["candidate"]["error_code"] == "UNSUPPORTED_FILE_TYPE"
    assert unsupported["candidate"]["source_provenance"]["commit"] == candidate_sha
    assert unsupported["historical"]["source_provenance"]["commit"] == historical_sha

    unresolved = result["unresolved_dependencies"]
    assert any(
        item["path"] == "pkg/deps.py"
        and item["side"] == "candidate"
        and item["kind"] == "dynamic_import"
        for item in unresolved
    )
    assert any(
        item["path"] == "pkg/deps.py"
        and item["side"] == "historical"
        and item["kind"] == "relative_import_context"
        for item in unresolved
    )
    ambiguous = result["ambiguous_dependencies"]
    assert any(
        item["path"] == "pkg/deps.py" and item["kind"] == "wildcard_import"
        for item in ambiguous
    )

    repeated = router.recovery_candidates(repo, candidate_sha, [historical_sha], paths)
    assert repeated == result
    assert json.dumps(repeated, sort_keys=True) == json.dumps(result, sort_keys=True)

    derived = router.recovery_candidates(repo, candidate_sha, [historical_sha])
    assert derived["paths"] == [
        "pkg/deps.py",
        "pkg/divergent.py",
        "pkg/exact.py",
        "pkg/format.py",
    ]
    with pytest.raises(ValueError, match="duplicate recovery path"):
        router.recovery_candidates(
            repo, candidate_sha, [historical_sha], ["pkg/exact.py", "pkg/exact.py"]
        )
    with pytest.raises(ValueError, match="between 1 and 32"):
        router.recovery_candidates(
            repo, candidate_sha, [f"{index:040x}" for index in range(33)], paths
        )
