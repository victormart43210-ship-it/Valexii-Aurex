"""Unit and contract tests for Ghidra 12.2 assimilation (audit layer)."""

from __future__ import annotations

import http.client
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from aurex.audit_ghidra_assimilation import (
    ANALYSIS_PRIORITY_CODE,
    ANALYSIS_PRIORITY_DISASSEMBLY,
    ANALYSIS_PRIORITY_FORMAT,
    ANALYSIS_PRIORITY_FUNCTION,
    ANALYSIS_PRIORITY_REFERENCE,
    GHIDRA_HEADLESS_RESULT_SCHEMA,
    GHIDRA_IMPERIUM_PROJECTION_SCHEMA,
    GHIDRA_UPSTREAM_COMMIT,
    PCODE_MAX,
    PCODE_OPCODES,
    PCODE_UNUSED_SLOTS,
    AnalyzerBudget,
    AnalyzerSpec,
    AutoAnalysisScheduler,
    CancelledError,
    FunctionNode,
    GhidraContractError,
    HeadlessAnalysisOptions,
    PcodeOpRecord,
    ProgramReferenceGraph,
    ReferenceEdge,
    SourceType,
    TaskMonitor,
    VarnodeRef,
    build_imperium_ghidra_projection,
    build_python_program_graph,
    extract_python_function_cfg,
    get_pcode_interop_capabilities,
    map_source_type_to_valexii_evidence,
    probe_ghidra_headless_runtime,
    validate_ghidra_headless_result,
)
from aurex.surface_visual_server import create_visual_server


@contextmanager
def _local_server(**kwargs: Any):
    server = create_visual_server(port=0, **kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _http(port: int, method: str, path: str, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_task_monitor_cancellation_and_listener() -> None:
    events: list[str] = []
    mon = TaskMonitor(max_items=5)
    mon.add_cancelled_listener(lambda: events.append("cancelled"))
    mon.increment(2)
    assert mon.snapshot()["progress"] == 2
    mon.cancel()
    assert mon.is_cancelled() is True
    assert events == ["cancelled"]
    with pytest.raises(CancelledError):
        mon.check_cancelled()
    mon.clear_cancelled()
    assert mon.is_cancelled() is False


def test_scheduler_priority_prerequisites_dedup_and_checkpoint_resume(tmp_path: Path) -> None:
    calls: list[str] = []
    ckpt = tmp_path / "ckpt.json"

    def make_handler(label: str):
        def _run(targets: list[str], mon: TaskMonitor, completed: dict[str, Any]) -> dict[str, Any]:
            mon.check_cancelled()
            calls.append(label)
            return {"count": len(targets), "targets": targets}

        return _run

    sched = AutoAnalysisScheduler(budget=AnalyzerBudget(max_elapsed_ms=5000, min_avail_ram_mib=0))
    sched.register(
        AnalyzerSpec(
            name="RefAnalyzer",
            analysis_type="INSTRUCTION_ANALYZER",
            priority=ANALYSIS_PRIORITY_REFERENCE,
            handler=make_handler("ref"),
            prerequisites=("FuncAnalyzer",),
        )
    )
    sched.register(
        AnalyzerSpec(
            name="FmtAnalyzer",
            analysis_type="BYTE_ANALYZER",
            priority=ANALYSIS_PRIORITY_FORMAT,
            handler=make_handler("fmt"),
        )
    )
    sched.register(
        AnalyzerSpec(
            name="FuncAnalyzer",
            analysis_type="FUNCTION_ANALYZER",
            priority=ANALYSIS_PRIORITY_FUNCTION,
            handler=make_handler("func"),
            prerequisites=("FmtAnalyzer",),
        )
    )

    # Duplicate dirty targets must coalesce
    sched.mark_dirty("FmtAnalyzer", ["a", "b", "a", "b"])
    sched.mark_dirty("FuncAnalyzer", ["f1", "f1"])
    sched.mark_dirty("RefAnalyzer", ["r1"])

    run1 = sched.run(state_hash="state_v1", checkpoint_path=ckpt)
    assert run1["status"] == "COMPLETE"
    assert calls == ["fmt", "func", "ref"]
    assert run1["duplicate_work_avoided"] == 3
    assert ckpt.is_file()

    # Resume with fresh scheduler instance: idempotent skip of all 3 completed analyzers
    sched2 = AutoAnalysisScheduler(budget=AnalyzerBudget(max_elapsed_ms=5000, min_avail_ram_mib=0))
    for spec in (
        AnalyzerSpec("FmtAnalyzer", "BYTE_ANALYZER", ANALYSIS_PRIORITY_FORMAT, make_handler("fmt2")),
        AnalyzerSpec("FuncAnalyzer", "FUNCTION_ANALYZER", ANALYSIS_PRIORITY_FUNCTION, make_handler("func2"), ("FmtAnalyzer",)),
        AnalyzerSpec("RefAnalyzer", "INSTRUCTION_ANALYZER", ANALYSIS_PRIORITY_REFERENCE, make_handler("ref2"), ("FuncAnalyzer",)),
    ):
        sched2.register(spec)
        sched2.mark_dirty(spec.name, ["requeued"])
    sched2.load_checkpoint(ckpt, expected_state_hash="state_v1")
    run2 = sched2.run(state_hash="state_v1")
    assert run2["executed"] == []
    assert run2["skipped_completed_idempotent"] == ["FmtAnalyzer", "FuncAnalyzer", "RefAnalyzer"]

    # Tampered checkpoint must fail closed
    tampered = json.loads(ckpt.read_text(encoding="utf-8"))
    tampered["duplicate_work_avoided"] = 999
    ckpt.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(GhidraContractError, match="CHECKPOINT_TAMPERED"):
        sched2.load_checkpoint(ckpt)


def test_scheduler_rejects_period_name_and_cycles() -> None:
    with pytest.raises(GhidraContractError, match="INVALID_ANALYZER_NAME"):
        AnalyzerSpec("bad.name", "BYTE_ANALYZER", ANALYSIS_PRIORITY_CODE, lambda t, m, c: {})

    sched = AutoAnalysisScheduler()
    sched.register(AnalyzerSpec("A", "BYTE_ANALYZER", ANALYSIS_PRIORITY_DISASSEMBLY, lambda t, m, c: {}, ("B",)))
    sched.register(AnalyzerSpec("B", "BYTE_ANALYZER", ANALYSIS_PRIORITY_CODE, lambda t, m, c: {}, ("A",)))
    with pytest.raises(GhidraContractError, match="PREREQUISITE_CYCLE"):
        sched.resolve_execution_order()


def test_source_type_precedence_and_emet_safeguard() -> None:
    assert SourceType.USER_DEFINED.is_higher_priority_than(SourceType.IMPORTED)
    assert SourceType.IMPORTED.is_higher_priority_than(SourceType.ANALYSIS)
    assert SourceType.ANALYSIS.priority == SourceType.AI.priority
    assert SourceType.AI.is_higher_priority_than(SourceType.DEFAULT)
    assert SourceType.from_storage_id(4) is SourceType.AI
    assert SourceType.from_storage_id(1) is SourceType.USER_DEFINED

    for st in SourceType:
        for anchored in (False, True):
            mapped = map_source_type_to_valexii_evidence(st, has_source_anchor=anchored)
            assert mapped["valexii_evidence_class"] != "CONFIRMED"
            assert mapped["can_override_emet_authority"] is False
            assert mapped["grants_independent_acceptance"] is False
            assert mapped["financial_authority"] == "NONE"

    assert map_source_type_to_valexii_evidence(SourceType.AI, has_source_anchor=True)["valexii_evidence_class"] == "INFERRED"
    assert map_source_type_to_valexii_evidence(SourceType.ANALYSIS, has_source_anchor=True)["valexii_evidence_class"] == "CALCULATED"
    assert map_source_type_to_valexii_evidence(SourceType.DEFAULT, has_source_anchor=True)["valexii_evidence_class"] == "UNVERIFIED"
    assert map_source_type_to_valexii_evidence(SourceType.IMPORTED, has_source_anchor=True, withheld=True)["valexii_evidence_class"] == "WITHHELD"


def test_program_reference_graph_and_cfg_extraction() -> None:
    graph = ProgramReferenceGraph("fixture")
    graph.add_function(FunctionNode("f::main", "main", "fixture", "fixture.c:10", SourceType.IMPORTED))
    # Lower priority ANALYSIS must not overwrite IMPORTED
    graph.add_function(FunctionNode("f::main", "sub_main", "fixture", "fixture.c:10", SourceType.ANALYSIS))
    assert graph.functions["f::main"].name == "main"

    graph.add_reference(ReferenceEdge("f::main", "f::helper", "UNCONDITIONAL_CALL", "fixture.c:12", SourceType.ANALYSIS))
    graph.add_reference(ReferenceEdge("f::main", "unresolved::indirect", "COMPUTED_CALL", "fixture.c:15", SourceType.ANALYSIS, "UNRESOLVED_TARGET"))
    data = graph.to_dict()
    assert data["resolved_reference_count"] == 1
    assert data["unresolved_reference_count"] == 1

    sample = """
def classify(x):
    if x > 0:
        return 1
    for i in range(2):
        x += i
    return x
"""
    cfg = extract_python_function_cfg(sample, "classify", source_anchor="sample.py")
    assert len(cfg.blocks) >= 5
    d = cfg.to_dict()
    assert d["block_count"] >= 5
    assert any(e["is_conditional"] for e in d["edges"])
    assert d["provenance"]["valexii_evidence_class"] == "CALCULATED"

    root = Path(__file__).resolve().parents[1]
    py_graph = build_python_program_graph(root, ["aurex/evidence_classes.py"], program_id="self_sample")
    assert py_graph.to_dict()["function_count"] >= 1


def test_headless_probe_validator_and_pcode_honesty() -> None:
    opts = HeadlessAnalysisOptions()
    assert opts.read_only is True
    assert opts.allow_scripts is False

    # Under constrained host specs, must report HOLD (never PASS)
    probe = probe_ghidra_headless_runtime(avail_ram_mib=757, disk_free_mib=6000)
    assert probe["reuse_category"] == "HOLD"
    assert probe["ready"] is False
    assert any("RESOURCE_HOLD" in h for h in probe["holds"])
    assert probe["real_execution_performed"] is False

    valid_res = {
        "schema": GHIDRA_HEADLESS_RESULT_SCHEMA,
        "ghidra_commit_sha": GHIDRA_UPSTREAM_COMMIT,
        "binary_sha256": "a" * 64,
        "read_only": True,
        "payload_executed": False,
        "financial_authority": "NONE",
        "functions": [],
        "references": [],
        "cfg_blocks": [],
    }
    assert validate_ghidra_headless_result(valid_res)["valid"] is True

    bad_exec = dict(valid_res, payload_executed=True)
    with pytest.raises(GhidraContractError, match="PAYLOAD_EXECUTION_FORBIDDEN"):
        validate_ghidra_headless_result(bad_exec)

    bad_auth = dict(valid_res, financial_authority="APPROVE")
    with pytest.raises(GhidraContractError, match="AUTHORITY_VIOLATION"):
        validate_ghidra_headless_result(bad_auth)

    caps = get_pcode_interop_capabilities()
    assert caps["reuse_category"] == "INTERFACE_ONLY"
    assert caps["execution_engine_implemented"] is False
    assert caps["pcode_max"] == PCODE_MAX == 75
    assert 45 in PCODE_UNUSED_SLOTS
    assert 45 not in PCODE_OPCODES
    assert len(PCODE_OPCODES) == 74
    assert PCODE_OPCODES[74] == "SPULL"

    rec = PcodeOpRecord("ram:0x1000", 0, 19, (VarnodeRef("register", 0, 8), VarnodeRef("const", 1, 8)), VarnodeRef("register", 0, 8))
    assert rec.to_dict()["mnemonic"] == "INT_ADD"
    assert rec.to_dict()["execution_engine_implemented"] is False


def test_imperium_ghidra_route_and_guards() -> None:
    proj = build_imperium_ghidra_projection()
    assert proj["schema"] == GHIDRA_IMPERIUM_PROJECTION_SCHEMA
    assert proj["renderer_default"] == "CANVAS2D"
    assert proj["governance_locks"]["PRODUCTION"] == "HOLD"
    assert proj["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"

    with _local_server() as port:
        code, hdrs, body = _http(port, "GET", "/api/imperium/ghidra-summary")
        assert code == 200
        assert hdrs["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        data = json.loads(body)
        assert data["schema"] == GHIDRA_IMPERIUM_PROJECTION_SCHEMA
        assert data["upstream_commit_sha"] == GHIDRA_UPSTREAM_COMMIT
        assert data["pcode_interop"]["execution_engine_implemented"] is False
        assert data["sample_cfg"]["block_count"] >= 2
        assert _http(port, "POST", "/api/imperium/ghidra-summary")[0] == 405
        assert _http(port, "GET", "/api/imperium/ghidra-summary", headers={"Host": "evil.example"})[0] == 403
