"""Unified 5-layer operation contract, capability routing, performance cache, and visual state tests."""

from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

import pytest

from aurex.audit_self_rea_scanner import SelfREAScanError, run_scoped_self_rea_audit
from aurex.gate_operation_contract import (
    build_capability_routing_plan,
    execute_unified_archive_operation,
)
from aurex.intake_archive_corpus import CorpusBudget, CorpusIngestionEngine
from aurex.surface_otel import LocalOTelCollector, OTelGovernanceError
from aurex.surface_visual_server import create_visual_server

ROOT = Path(__file__).resolve().parents[1]


def _make_mixed_zip(path: Path) -> Path:
    py_a = "from decimal import Decimal\n\ndef add_cents(a: int, b: int) -> int:\n    return a + b\n"
    py_b = "from pkg import a\n\nclass Runner:\n    def run(self) -> int:\n        return a.add_cents(10, 20)\n"
    csv_data = "ticket_id,category,amount_usd\nT-1,hauling,100.25\nT-2,hauling,49.75\nT-3,pump,25.00\n"
    mesa_xlsx = ROOT / "examples" / "industrial_synthetic" / "mesa_october.xlsx"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/a.py", py_a)
        zf.writestr("pkg/sub/b.py", py_b)
        zf.writestr("pkg/dup/a_copy.py", py_a)
        zf.writestr("finance/tickets.csv", csv_data)
        zf.writestr("finance/mesa_october.xlsx", mesa_xlsx.read_bytes())
    return path


def test_capability_routing_classifies_only_applicable_engines() -> None:
    fin_only = build_capability_routing_plan({"has_python": False, "has_js_ts": False, "has_xlsx": True, "has_csv": False, "has_image": False})
    by_id = {e["capability_id"]: e["decision"] for e in fin_only}
    assert by_id["dispater_duckdb_decimal"] == "REQUIRED"
    assert by_id["tree_sitter"] == "NOT_APPLICABLE"
    assert by_id["sarif_2_1_0"] == "NOT_APPLICABLE"
    assert by_id["tesseract_ocr"] == "NOT_APPLICABLE"
    assert by_id["pydantic_ai_live_inference"] == "HOLD"

    src_only = build_capability_routing_plan({"has_python": True, "has_js_ts": False, "has_xlsx": False, "has_csv": False, "has_image": False})
    by_id_src = {e["capability_id"]: e["decision"] for e in src_only}
    assert by_id_src["tree_sitter"] == "REQUIRED"
    assert by_id_src["sarif_2_1_0"] == "REQUIRED"
    assert by_id_src["dispater_duckdb_decimal"] == "NOT_APPLICABLE"
    assert by_id_src["tesseract_ocr"] == "NOT_APPLICABLE"
    assert by_id_src["pydantic_ai_live_inference"] == "HOLD"


def test_unified_mixed_archive_end_to_end_single_identity_and_loopback_http(tmp_path: Path) -> None:
    zpath = _make_mixed_zip(tmp_path / "mixed.zip")
    work = tmp_path / "work"
    collector = LocalOTelCollector()
    try:
        receipt = execute_unified_archive_operation(
            zpath,
            work_dir=work,
            task_id="test-unified-mixed",
            otel_collector=collector,
        )
        assert receipt["identity_converged"] is True
        op_id = receipt["operation_id"]
        diag_ref = receipt["diagnostic_ref"]
        assert op_id.startswith("op-")
        assert diag_ref.startswith("diag-")

        # Every stage preserves the exact same operation_id and diagnostic_ref
        for st in receipt["stages"]:
            assert st["operation_id"] == op_id
            assert st["diagnostic_ref"] == diag_ref
            assert st["authority_boundaries"]["FINANCIAL_AUTHORITY"] == "NONE"
            assert st["authority_boundaries"]["PRODUCTION"] == "HOLD"

        # Intake deduplication & real NetworkX
        assert receipt["intake_summary"]["duplicate_occurrences_deduped"] >= 1
        assert receipt["intake_summary"]["unauthorized_effects"] == 0
        assert receipt["intake_summary"]["networkx_dependency_summary"]["networkx_executed"] is True

        # Real Tree-sitter
        assert receipt["treesitter_summary"]["treesitter_executed_count"] == 3
        assert len(receipt["treesitter_summary"]["duplicates"]) == 1

        # Real DuckDB + independent Decimal cents + locked external access
        fin = receipt["financial_reconciliation"]
        assert fin["upstream_executed"] is True
        assert fin["reconciled"] is True
        assert fin["duckdb_total_cents"] == fin["decimal_reference_cents"]
        assert fin["external_access_rejected"] is True
        assert fin["confirmed_recovery_usd"] == "0.00"
        assert fin["financial_authority"] == "NONE"

        # Validated SARIF 2.1.0 for engineering findings only
        assert receipt["sarif_summary"]["schema_validated"] is True
        assert receipt["sarif_summary"]["operation_id"] == op_id
        assert receipt["sarif_summary"]["diagnostic_ref"] == diag_ref

        # Real AUESKLIS SQLite checkpoints
        assert receipt["auesklis_state"]["checkpoint_count"] >= 6
        assert receipt["auesklis_state"]["authority"] == "NONE"
        assert receipt["auesklis_state"]["production"] == "HOLD"

        # Loopback HTTP serves exact same operation_id and diagnostic_ref
        server = create_visual_server(port=0, target_root=ROOT, otel_collector=collector, operation_receipt=receipt)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=20)
            try:
                conn.request("GET", "/api/imperium/graph-projection")
                resp = conn.getresponse()
                assert resp.status == 200
                proj = json.loads(resp.read().decode("utf-8"))
                assert proj["operation_id"] == op_id
                assert proj["diagnostic_ref"] == diag_ref
                assert proj["telemetry_summary"]["span_count"] >= 6
                assert proj["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    finally:
        collector.shutdown()


def test_otel_correlation_preserves_privacy_and_rejects_secrets() -> None:
    collector = LocalOTelCollector()
    try:
        with collector.span(
            "intake.archive",
            attributes={
                "component": "intake",
                "layer": "intake",
                "product": "DISPATER",
                "operation": "intake.archive",
                "operation_id": "op-0123456789abcdef",
                "diagnostic_ref": "diag-fedcba9876543210",
                "stage": "intake",
                "capability_id": "intake_archive_corpus",
                "status": "EXECUTED_VERIFIED",
                "synthetic": True,
            },
        ):
            pass
        snap = collector.snapshot()
        assert snap["operation_ids"] == ["op-0123456789abcdef"]
        assert snap["diagnostic_refs"] == ["diag-fedcba9876543210"]

        with pytest.raises(OTelGovernanceError):
            with collector.span(
                "intake.archive",
                attributes={
                    "component": "intake",
                    "operation": "intake.archive",
                    "operation_id": "sk-secretkey12345678",
                },
            ):
                pass
    finally:
        collector.shutdown()


def test_intake_corpus_treesitter_opt_in_executes_real_parser(tmp_path: Path) -> None:
    zpath = tmp_path / "src.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("a.py", "def alpha(x: int) -> int:\n    return x + 1\n")
    with CorpusIngestionEngine(
        tmp_path / "db.sqlite3",
        budget=CorpusBudget(max_files=50),
        use_treesitter=True,
        analyzer_id="tree_sitter_python",
    ) as eng:
        rep = eng.ingest_zip(zpath, scan_id="ts-opt-in")
        assert rep["files_processed"] == 1
        assert rep["unauthorized_effects"] == 0
        row = eng.conn.execute("SELECT result_json FROM analysis_cache").fetchone()
        parsed = json.loads(str(row["result_json"]))
        assert parsed["parser_backend"] == "tree_sitter"
        assert parsed["upstream_executed"] is True


def test_scoped_self_rea_cache_tamper_and_invalidation(tmp_path: Path) -> None:
    mini = tmp_path / "repo"
    (mini / "aurex").mkdir(parents=True)
    (mini / "tests").mkdir(parents=True)
    (mini / "demo").mkdir(parents=True)
    (mini / "aurex" / "m.py").write_text("def one():\n    return 1\n")
    (mini / "tests" / "test_m.py").write_text("def test_one():\n    assert True\n")
    (mini / "demo" / "app.js").write_text("export function widget() { return 1; }\n")
    cache_file = tmp_path / "cache.json"

    r1 = run_scoped_self_rea_audit(mini, cache_path=cache_file)
    assert r1["scopes"]["frontend"]["parser_availability"]["tree_sitter_javascript"] is True
    assert r1["scopes"]["frontend"]["function_count"] >= 1

    r2 = run_scoped_self_rea_audit(mini, cache_path=cache_file)
    assert r2["report_sha256"] == r1["report_sha256"]
    assert r2["cache_telemetry"]["cache_hits"] >= 1
    assert r2["cache_telemetry"]["runtime_export_cache_hit"] is True

    # Modification invalidates cache cleanly
    (mini / "tests" / "test_m.py").write_text("def test_one():\n    assert True\ndef test_two():\n    assert True\n")
    r3 = run_scoped_self_rea_audit(mini, cache_path=cache_file)
    assert r3["report_sha256"] != r1["report_sha256"]
    assert r3["scopes"]["tests"]["function_count"] == 2
    assert r3["cache_telemetry"]["cache_invalidations"] >= 1

    # Tampered cache fails closed
    cache_file.write_text(cache_file.read_text().replace("stdlib_ast_bounded_v2", "TAMPERED", 1))
    with pytest.raises(SelfREAScanError, match="SCOPED_CACHE_TAMPER_DETECTED"):
        run_scoped_self_rea_audit(mini, cache_path=cache_file)


def test_unified_visual_state_and_layout_boundaries_in_html() -> None:
    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        html = (ROOT / rel).read_text(encoding="utf-8")
        assert "--topbar-h" in html
        assert "--bottombar-h" in html
        assert "ResizeObserver" in html
        assert "valexiiVisualState" in html
        assert "imperium-view-panel" in html
        assert "view-btn-canvas2d" in html
        assert "view-btn-omnivision_elk" in html
        assert "view-btn-imperium_cytoscape" in html
        assert "view-btn-timeline" in html
        assert "view-btn-table" in html
        assert "/api/imperium/graph-projection" in html
        assert "BROWSER_UNOBSERVED" in html
        assert "innerHTML" not in html
        assert "outerHTML" not in html
        assert "insertAdjacentHTML" not in html
        assert "backdrop-filter" not in html
        assert "shadowBlur" not in html
        from tests.test_gate_url_boundary import assert_no_external_urls
        assert_no_external_urls(html)
        if shutil.which("node"):
            for sc in re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                    tf.write(sc)
                    tp = Path(tf.name)
                try:
                    proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                    assert proc.returncode == 0, f"{rel} JS syntax error: {proc.stderr}"
                finally:
                    tp.unlink(missing_ok=True)
