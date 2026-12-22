"""Adversarial and integration contracts for REA Omega convergence extensions."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import rea_capability_router as router  # noqa: E402
from tools import rea_dependency_graph as graph  # noqa: E402
from tools import rea_reconstruction as reconstruction  # noqa: E402
from tools import rea_recovery_benchmark as benchmark  # noqa: E402
from tools import rea_specialists as specialists  # noqa: E402
from tools import rea_tree_compare as tree_compare  # noqa: E402


def _analyze(raw: str | bytes, path: str) -> dict[str, object]:
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    return router.analyze_python_bytes(
        data,
        source_provenance={"kind": "test", "path": path},
        suffix=Path(path).suffix.lower(),
    )


def _git(repo: Path, *args: str) -> str:
    return tree_compare.git(repo, *args).decode("utf-8").strip()


def _commit(repo: Path, message: str) -> str:
    _git(
        repo,
        "-c",
        "user.name=REA Test",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-qm",
        message,
    )
    return _git(repo, "rev-parse", "HEAD")


def _write(repo: Path, files: dict[str, bytes]) -> None:
    for relative, raw in files.items():
        target = repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)


def _clear(repo: Path) -> None:
    import shutil

    for child in repo.iterdir():
        if child.name == ".git":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()


def _fixture_repo(tmp_path: Path) -> tuple[Path, str, str, list[str]]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    oversized = b"value = " + b"1" * (router.MAX_SOURCE_BYTES + 10)
    historical: dict[str, bytes] = {
        "historical/exact_old.py": b"def exact_fn():\n    return 1\n",
        "historical/format_old.py": b"def fmt(x):\n    return x + 1\n",
        "historical/mod.py": b"def relocated():\n    return 2\n",
        "historical/symbol_old.py": (
            b"def keep():\n    return 0\n\ndef moved_fn(x):\n    return x * 2\n"
        ),
        "historical/hist_only.py": b"def only_hist():\n    return 7\n",
        "historical/amb_a.py": b"def ambiguous_fn():\n    return 5\n",
        "historical/amb_b.py": b"def ambiguous_fn():\n    return 5\n",
        "shared/invalid.py": b"def broken(:\n",
        "large/oversized.py": oversized,
        "shared/data.txt": b"plain text\n",
    }
    candidate: dict[str, bytes] = {
        "candidate/exact_new.py": historical["historical/exact_old.py"],
        "candidate/format_new.py": b"def fmt(x):\n    return (x + 1)  # c\n",
        "candidate/mod.py": historical["historical/mod.py"],
        "candidate/symbol_new.py": b"def moved_fn(x):\n    return x * 2\n",
        "candidate/amb.py": historical["historical/amb_a.py"],
        "shared/invalid.py": b"def broken(:\n",
        "large/oversized.py": oversized,
        "shared/data.txt": b"plain text\n",
    }
    _write(repo, historical)
    _git(repo, "add", "-A")
    historical_sha = _commit(repo, "historical")
    _clear(repo)
    _write(repo, candidate)
    _git(repo, "add", "-A")
    candidate_sha = _commit(repo, "candidate")
    paths = sorted({
        "historical/exact_old.py",
        "historical/format_old.py",
        "historical/mod.py",
        "historical/symbol_old.py",
        "historical/hist_only.py",
        "historical/amb_a.py",
        "historical/amb_b.py",
        "shared/invalid.py",
        "large/oversized.py",
        "shared/data.txt",
        "candidate/exact_new.py",
        "candidate/format_new.py",
        "candidate/mod.py",
        "candidate/symbol_new.py",
        "candidate/amb.py",
    })
    return repo, candidate_sha, historical_sha, paths


def test_symbol_fingerprints_expose_structure_scope_and_references() -> None:
    source = (
        "from pkg import base\n"
        "from other import base\n"
        "import os\n\n"
        "class Child(base):\n"
        "    async def method(self, value: int = 1) -> int:\n"
        "        return os.getpid() + value\n\n"
        "def caller():\n"
        "    return base() + unknown_call()\n"
    )
    result = _analyze(source, "pkg/mod.py")
    intelligence = result["symbol_intelligence"]
    assert intelligence["symbol_fingerprint_schema_version"] == (
        router.SYMBOL_FINGERPRINT_SCHEMA_VERSION
    )
    symbols = intelligence["symbols"]
    kinds = {(item["qualname"], item["kind"]) for item in symbols}
    assert ("Child", "class") in kinds
    assert ("Child.method", "async_method") in kinds
    assert ("caller", "function") in kinds
    method = next(item for item in symbols if item["qualname"] == "Child.method")
    assert method["is_async"] is True
    assert method["has_annotations"] is True
    assert method["has_defaults"] is True
    assert len(method["structural_sha256"]) == 64
    assert len(method["signature_sha256"]) == 64
    assert intelligence["import_bindings"]["base"] == [
        "symbol:other:base",
        "symbol:pkg:base",
    ]
    inheritance = intelligence["inheritance"]
    assert any(item["class"] == "Child" and item["resolution"] == "ambiguous" for item in inheritance)
    assert intelligence["unresolved_references"]
    assert intelligence["ambiguous_references"]
    assert any(
        item.get("kind") == "call" and item.get("resolution") == "unresolved"
        for item in intelligence["unresolved_references"]
    )


def test_analysis_cache_hits_misses_and_invalidates_by_content() -> None:
    router.clear_analysis_cache()
    first = _analyze("value = 1\n", "a.py")
    second = _analyze("value = 1\n", "b.py")
    third = _analyze("value = 2\n", "a.py")
    info = router.analysis_cache_info()
    assert first["structural_sha256"] == second["structural_sha256"]
    assert first["structural_sha256"] != third["structural_sha256"]
    assert info["misses"] == 2
    assert info["hits"] >= 1
    assert info["entries"] <= info["max_entries"]
    second["symbol_intelligence"]["symbols"].append({"mutated": True})
    fresh = _analyze("value = 1\n", "c.py")
    assert all("mutated" not in symbol for symbol in fresh["symbol_intelligence"]["symbols"])


def test_analysis_cache_evicts_oldest_entry_at_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(router, "MAX_ANALYSIS_CACHE_ENTRIES", 2)
    router.clear_analysis_cache()
    for index in range(4):
        _analyze(f"value = {index}\n", f"file_{index}.py")
    info = router.analysis_cache_info()
    assert info["entries"] == 2
    assert info["evictions"] == 2
    assert info["misses"] == 4
    assert info["hits"] == 0


def test_recovery_finds_moved_renamed_relocated_and_preserves_ambiguity(tmp_path: Path) -> None:
    repo, candidate_sha, historical_sha, paths = _fixture_repo(tmp_path)
    router.clear_analysis_cache()
    result = tree_compare.historical_recovery_candidates(
        repo, candidate_sha, [historical_sha], paths
    )
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    renamed = {(item["candidate_path"], item["historical_path"]) for item in result["renamed_files"]}
    assert ("candidate/exact_new.py", "historical/exact_old.py") in renamed
    assert ("candidate/format_new.py", "historical/format_old.py") in renamed
    assert ("candidate/mod.py", "historical/mod.py") in renamed
    relocated = {item["candidate_path"] for item in result["relocated_modules"]}
    assert "candidate/mod.py" in relocated
    moved = {(item["candidate_path"], item["historical_path"]) for item in result["moved_symbols"]}
    assert ("candidate/symbol_new.py", "historical/symbol_old.py") in moved
    anomalous = {(item["candidate_path"], item["historical_path"]) for item in result["renamed_files"]}
    assert not any(candidate == "candidate/amb.py" for candidate, _ in anomalous)
    assert any(item["candidate_path"] == "candidate/amb.py" for item in result["ambiguous_matches"])
    historical_only = {item["path"] for item in result["historical_only_files"]}
    assert "historical/hist_only.py" in historical_only
    assert {item["path"] for item in result["unsupported_sources"]} == {
        "shared/data.txt",
    }
    failed = {item["path"] for item in result["analysis_failed"]}
    assert {"shared/invalid.py", "large/oversized.py"} <= failed
    first = json.dumps(result, sort_keys=True)
    second = json.dumps(
        tree_compare.historical_recovery_candidates(repo, candidate_sha, [historical_sha], paths),
        sort_keys=True,
    )
    assert first == second


def test_recovery_explicit_path_selection_and_bounds(tmp_path: Path) -> None:
    repo, candidate_sha, historical_sha, _ = _fixture_repo(tmp_path)
    result = tree_compare.historical_recovery_candidates(
        repo,
        candidate_sha,
        [historical_sha],
        ["candidate/exact_new.py", "historical/exact_old.py"],
    )
    assert result["paths"] == ["candidate/exact_new.py", "historical/exact_old.py"]
    assert not result["historical_only_files"][0]["path"].startswith("candidate/")
    with pytest.raises(ValueError, match="between 1 and 64"):
        tree_compare.historical_recovery_candidates(
            repo, candidate_sha, [historical_sha], [f"p{i}.py" for i in range(65)]
        )
    with pytest.raises(ValueError, match="normalized"):
        tree_compare.historical_recovery_candidates(
            repo, candidate_sha, [historical_sha], ["../escape.py"]
        )
    with pytest.raises(ValueError, match="duplicate historical"):
        tree_compare.historical_recovery_candidates(
            repo, candidate_sha, [historical_sha, historical_sha], ["candidate/exact_new.py"]
        )


def _graph_fixture() -> dict[str, object]:
    sources = {
        "pkg/a.py": (
            "from . import b\n"
            "import pkg.missing\n"
            "import os\n\n"
            "def run():\n"
            "    return b.value() + unknown_call()\n"
        ),
        "pkg/b.py": "from pkg import a\n\n\ndef value():\n    return 1\n",
        "pkg/b.pyi": "from pkg import a\n\ndef value() -> int: ...\n",
    }
    analyses = {path: _analyze(source, path) for path, source in sources.items()}
    return graph.build_dependency_graph(analyses)


def test_dependency_graph_edges_cycles_ambiguity_and_references() -> None:
    result = _graph_fixture()
    assert result["contract"] == "aurex.rea.dependency_graph.v1"
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    edges = {(edge["source"], edge["target"]) for edge in result["edges"]}
    assert ("pkg/a.py", "pkg/b.py") in edges
    assert ("pkg/b.py", "pkg/a.py") in edges
    assert result["has_cycles"] is True
    assert any(set(cycle) >= {"pkg/a.py", "pkg/b.py"} for cycle in result["cycles"])
    assert any(item["module"] == "pkg.b" for item in result["ambiguous_modules"])
    assert any(edge.get("ambiguous_target") for edge in result["edges"])
    assert any(item["module"] == "pkg.missing" for item in result["missing_dependencies"])
    assert any(item["module"] == "os" for item in result["external_imports"])
    assert any(
        item.get("origin") == "symbol_intelligence" and item.get("kind") == "call"
        for item in result["unresolved_references"]
    )
    assert result["forward_dependencies"]["pkg/a.py"]
    assert result["reverse_dependencies"]["pkg/a.py"]


def test_dependency_closure_conflicts_and_extraction_plan() -> None:
    built = _graph_fixture()
    closure = graph.bounded_closure(built, ["pkg/a.py"], max_depth=0, max_nodes=2)
    assert closure["truncated"] is True
    assert closure["qualification"] == "HOLD"
    bounded = graph.bounded_closure(built, ["pkg/a.py", "pkg/missing_root.py"])
    assert "pkg/a.py" in bounded["included"]
    assert "pkg/missing_root.py" in bounded["missing_roots"]
    assert bounded["missing_dependencies"]
    with pytest.raises(graph.DependencyGraphError, match="INVALID_BOUND"):
        graph.bounded_closure(built, ["pkg/a.py"], max_depth=999)
    with pytest.raises(graph.DependencyGraphError, match="INVALID_PATH"):
        graph.bounded_closure(built, ["../pkg/a.py"])
    conflicts = graph.cross_assignment_conflicts(
        built,
        {"assignment-a": ["pkg/a.py", "pkg/shared.py"], "assignment-b": ["pkg/shared.py", "pkg/b.py"]},
    )
    kinds = {item["kind"] for item in conflicts["conflicts"]}
    assert "overlapping_assignment_path" in kinds
    assert "cross_assignment_dependency" in kinds
    assert conflicts["qualification"] == "HOLD"
    limited = graph.cross_assignment_conflicts(
        built,
        {"assignment-a": ["pkg/a.py"], "assignment-b": ["pkg/b.py"]},
        max_records=1,
    )
    assert limited["truncated"] is True
    assert len(limited["conflicts"]) == 1
    plan = graph.candidate_extraction_plan(built, ["pkg/a.py"])
    assert "pkg/a.py" in plan["required_dependency_closure"]
    assert plan["missing_dependencies"]
    assert plan["qualification"] == "HOLD"
    assert plan["authority"] == "NONE"
    assert plan["production"] == "HOLD"
    with pytest.raises(graph.DependencyGraphError, match="INVALID_CANDIDATES"):
        graph.candidate_extraction_plan(built, [])


def test_graph_rejects_malformed_and_unbounded_inputs() -> None:
    with pytest.raises(graph.DependencyGraphError, match="INVALID_PATH"):
        graph.build_dependency_graph({"../bad.py": {}})
    with pytest.raises(graph.DependencyGraphError, match="INVALID_PATH"):
        graph.build_dependency_graph({"bad.txt": {}})
    with pytest.raises(graph.DependencyGraphError, match="INVALID_INPUT"):
        graph.build_dependency_graph({"a.py": []})  # type: ignore[dict-item]
    with pytest.raises(graph.DependencyGraphError, match="INVALID_ASSIGNMENT_ID"):
        graph.cross_assignment_conflicts(_graph_fixture(), {"../bad": ["pkg/a.py"]})
    with pytest.raises(graph.DependencyGraphError, match="INVALID_PATH"):
        graph.cross_assignment_conflicts(_graph_fixture(), {"assignment": ["../bad.py"]})


def test_specialist_metadata_and_unavailable_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(specialists, "_runtime_available", lambda runtime: False)
    monkeypatch.setattr(specialists, "_runtime_version", lambda runtime: None)
    adapters = specialists.list_adapters()
    assert len(adapters) == 9
    required = {
        "capability_identity",
        "version",
        "source_provenance",
        "supported_operations",
        "input_limits",
        "timeout_seconds",
        "availability",
        "result_schema",
        "known_limitations",
        "qualification_state",
        "authority",
        "production",
    }
    for descriptor in adapters:
        assert required <= set(descriptor)
        assert descriptor["authority"] == "NONE"
        assert descriptor["production"] == "HOLD"
        assert descriptor["source_provenance"]["license_evidence"] == "NOT_VERIFIED"
        assert descriptor["qualification_state"].startswith("HOLD")
    sources = specialists.upstream_source_register()
    assert len(sources) == 13
    assert all(source["inspected"] is False for source in sources)
    assert all(source["disposition"] == "HOLD" for source in sources)
    result = specialists.execute_adapter("tree-sitter", "analyze-source", b"x = 1\n")
    assert result["status"] == "UNAVAILABLE"
    assert result["error_code"] == "SPECIALIST_RUNTIME_UNAVAILABLE"
    assert result["result"] is None
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    assert specialists.adapter_status("tree-sitter")["adapter_contract"] == (
        specialists.ADAPTER_CONTRACT_VERSION
    )
    with pytest.raises(specialists.SpecialistAdapterError, match="UNKNOWN_ADAPTER"):
        specialists.adapter_status("missing")
    with pytest.raises(specialists.SpecialistAdapterError, match="UNSUPPORTED_OPERATION"):
        specialists.execute_adapter("tree-sitter", "transform-source", b"x = 1\n")
    with pytest.raises(specialists.SpecialistAdapterError, match="INVALID_TIMEOUT"):
        specialists.execute_adapter("tree-sitter", "analyze-source", b"x = 1\n", timeout_seconds=0)
    with pytest.raises(specialists.SpecialistAdapterError, match="INVALID_PAYLOAD"):
        specialists.execute_adapter("difftastic", "compare-source", {"left_bytes": b"x = 1\n"})
    assert router.specialist_adapters() == adapters
    assert len(router.upstream_sources()) == 13


def test_specialist_synthetic_runtime_protocol_and_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(specialists, "_runtime_available", lambda runtime: True)
    monkeypatch.setattr(specialists, "_runtime_version", lambda runtime: "synthetic-1.0")
    monkeypatch.setattr(
        specialists,
        "_handler_for",
        lambda name: lambda inputs: {
            "parser": name,
            "status": "PARSED",
            "source_sha256": "hash",
            "node_count": len(inputs.get("source_bytes", b"")),
        },
    )
    result = specialists.execute_adapter(
        "tree-sitter",
        "analyze-source",
        b"x = 1\n",
        source_provenance={"kind": "test"},
    )
    assert result["status"] == "COMPLETED"
    assert result["result"]["parser"] == "tree-sitter"
    assert result["result"]["node_count"] == 6
    assert result["availability"] == "AVAILABLE_UNQUALIFIED"
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    oversized = specialists.execute_adapter(
        "tree-sitter", "analyze-source", b"x" * (specialists.MAX_SOURCE_BYTES + 1)
    )
    assert oversized["status"] == "REJECTED"
    assert oversized["error_code"] == "SOURCE_TOO_LARGE"
    assert oversized["result"] is None

    def parse_error(inputs: dict[str, bytes]) -> dict[str, object]:
        raise specialists._AdapterParseError("SyntaxError", "synthetic parse failure")

    monkeypatch.setattr(specialists, "_handler_for", lambda name: parse_error)
    failed = specialists.execute_adapter("libcst", "transform-source", b"x = 1\n")
    assert failed["status"] == "PARSE_ERROR"
    assert failed["error_code"] == "SPECIALIST_PARSE_ERROR"
    assert failed["result"] is None

    def slow(inputs: dict[str, bytes]) -> dict[str, object]:
        import time

        time.sleep(0.2)
        return {"status": "PARSED"}

    monkeypatch.setattr(specialists, "_handler_for", lambda name: slow)
    timed = specialists.execute_adapter(
        "tree-sitter", "analyze-source", b"x = 1\n", timeout_seconds=0.05
    )
    assert timed["status"] == "FAILED"
    assert timed["error_code"] == "ADAPTER_TIMEOUT"
    assert timed["result"] is None

    monkeypatch.setattr(
        specialists,
        "_handler_for",
        lambda name: lambda inputs: (_ for _ in ()).throw(
            specialists._AdapterRuntimeHold("ADAPTER_IMPLEMENTATION_HOLD", "hold")
        ),
    )
    held = specialists.execute_adapter("grimp", "review-dependencies", b"x = 1\n")
    assert held["status"] == "FAILED"
    assert held["error_code"] == "ADAPTER_IMPLEMENTATION_HOLD"
    assert held["result"] is None


def test_specialist_fake_libcst_tree_sitter_and_difftastic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(specialists, "_runtime_available", lambda runtime: True)
    parsed_module = SimpleNamespace(
        code="x = 1\n",
        bytes=b"x = 1\n",
        body=SimpleNamespace(body=[object()]),
    )
    fake_libcst = SimpleNamespace(
        __version__="fake-libcst",
        parse_module=lambda text: parsed_module,
    )
    monkeypatch.setitem(sys.modules, "libcst", fake_libcst)
    libcst_result = specialists.execute_adapter("libcst", "transform-source", b"x = 1\n")
    assert libcst_result["status"] == "COMPLETED"
    assert libcst_result["result"]["lossless_roundtrip"] is True
    assert libcst_result["result"]["top_level_statements"] == 1

    class FakeNode:
        type = "module"
        has_error = False
        children = ()
        named_children = ()
        sexp = "(module)"

    class FakeTree:
        root_node = FakeNode()

    class FakeParser:
        def __init__(self, language=None):
            self.language = language

        def parse(self, raw):
            return FakeTree()

    fake_tree_sitter = SimpleNamespace(Parser=FakeParser, Language=lambda source: source)
    fake_tree_sitter_python = SimpleNamespace(language=lambda: object())
    monkeypatch.setitem(sys.modules, "tree_sitter", fake_tree_sitter)
    monkeypatch.setitem(sys.modules, "tree_sitter_python", fake_tree_sitter_python)
    ts_result = specialists.execute_adapter("tree-sitter", "analyze-source", b"x = 1\n")
    assert ts_result["status"] == "COMPLETED"
    assert ts_result["result"]["root_type"] == "module"
    assert ts_result["result"]["node_count"] == 1
    assert ts_result["result"]["has_error"] is False

    monkeypatch.setattr(specialists.shutil, "which", lambda command: "/fake/difft")
    completed = SimpleNamespace(
        stdout=b'{"status":"changed"}',
        stderr=b"",
        returncode=1,
    )
    monkeypatch.setattr(specialists.subprocess, "run", lambda *args, **kwargs: completed)
    diff_result = specialists.execute_adapter(
        "difftastic",
        "compare-source",
        {"left_bytes": b"x = 1\n", "right_bytes": b"x = 2\n"},
    )
    assert diff_result["status"] == "COMPLETED"
    assert diff_result["result"]["exit_code"] == 1
    assert diff_result["result"]["structured_json"] == {"status": "changed"}
    assert diff_result["result"]["stdout_truncated"] is False


def test_reconstruction_plan_is_advisory_and_bounded() -> None:
    built = _graph_fixture()
    mechanism = {
        "status": "RENAMED_FILE_CANDIDATE",
        "candidate_path": "pkg/a.py",
        "historical_path": "old/a.py",
        "historical_commit": "a" * 40,
    }
    provenance = {"kind": "test", "candidate_commit": "b" * 40}
    plan = reconstruction.build_reconstruction_plan(
        mechanism,
        dependency_graph=built,
        candidate_destination="candidate/pkg/a.py",
        source_provenance=provenance,
        conflicting_implementations=[
            {"candidate_path": "pkg/b.py", "reason": "overlapping assignment"}
        ],
    )
    assert plan["contract"] == "aurex.rea.reconstruction_plan.v1"
    assert plan["status"] == "ADVISORY_PLAN"
    assert plan["qualification"] == "HOLD"
    assert plan["authority"] == "NONE"
    assert plan["production"] == "HOLD"
    assert plan["candidate_destination"] == "candidate/pkg/a.py"
    assert "pkg/a.py" in plan["required_dependency_closure"]
    assert plan["missing_dependencies"]
    assert plan["conflicting_implementations"]
    assert plan["required_verification"]
    assert plan["rollback_requirements"]
    assert plan["source_provenance"] == provenance
    assert plan["recovered_mechanism_identity"] == mechanism
    original = copy.deepcopy(plan)
    copied = reconstruction.build_reconstruction_plan(
        mechanism,
        dependency_graph=built,
        candidate_destination="candidate/pkg/a.py",
        source_provenance=provenance,
        conflicting_implementations=[
            {"candidate_path": "pkg/b.py", "reason": "overlapping assignment"}
        ],
    )
    assert copied == plan
    plan["candidate_paths"].append("mutated.py")
    assert copied == original
    with pytest.raises(reconstruction.ReconstructionError, match="INVALID_DESTINATION"):
        reconstruction.build_reconstruction_plan(
            mechanism,
            dependency_graph=built,
            candidate_destination="../escape.py",
            source_provenance=provenance,
        )
    with pytest.raises(reconstruction.ReconstructionError, match="MISSING_CANDIDATE_PATH"):
        reconstruction.build_reconstruction_plan(
            {"status": "NO_PATH"},
            dependency_graph=built,
            candidate_destination="candidate/pkg/a.py",
            source_provenance=provenance,
        )
    with pytest.raises(reconstruction.ReconstructionError, match="INVALID_CONFLICT"):
        reconstruction.build_reconstruction_plan(
            mechanism,
            dependency_graph=built,
            candidate_destination="candidate/pkg/a.py",
            source_provenance=provenance,
            conflicting_implementations=["bad"],  # type: ignore[list-item]
        )
    with pytest.raises(reconstruction.ReconstructionError, match="INVALID_CANDIDATE_PATH"):
        reconstruction.build_reconstruction_plan(
            mechanism,
            dependency_graph=built,
            candidate_destination="candidate/pkg/a.py",
            source_provenance=provenance,
            candidate_paths=["../escape.py"],
        )


def test_benchmark_reports_metrics_hold_and_specialists_not_run() -> None:
    result = benchmark.run_benchmark()
    json.dumps(result)
    assert result["contract"] == "aurex.rea.recovery_benchmark.v1"
    assert result["passed"] is True
    assert all(result["checks"].values())
    assert result["improved"]["precision"] == 1.0
    assert result["improved"]["recall"] == 1.0
    assert result["improved"]["false_matches"] == []
    assert result["improved"]["missed_mechanisms"] == []
    assert result["baseline"]["recall"] < result["improved"]["recall"]
    assert result["comparison"]["recall_gain"] > 0
    assert result["qualification"] == "HOLD"
    assert result["authority"] == "NONE"
    assert result["production"] == "HOLD"
    assert result["specialists"]["execution"] == "NOT_RUN"
    assert all(
        adapter["execution_status"] == "NOT_RUN"
        and adapter["qualification_state"].startswith("HOLD")
        for adapter in result["specialists"]["adapters"]
    )
    assert result["determinism"]["repeated_run_equal"] is True
    assert result["resources"]["cache_second"]["hits"] > result["resources"]["cache_first"]["hits"]
    assert result["dependency_graph"]["has_cycles"] is True
    assert result["dependency_graph"]["unresolved_reference_count"] >= 1
    assert result["reconstruction"]["qualification"] == "HOLD"


def test_router_cli_reports_specialist_catalog() -> None:
    raw = subprocess.check_output(
        [sys.executable, "-m", "tools.rea_capability_router", "specialists"],
        text=True,
    )
    output = json.loads(raw)
    assert len(output["adapters"]) == 9
    assert len(output["upstream_sources"]) == 13
    assert output["authority"] == "NONE"
    assert output["production"] == "HOLD"
