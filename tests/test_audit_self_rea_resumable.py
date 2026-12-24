"""Tests for the resource-bounded, deterministic, resumable Self-REA scanner."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aurex.audit_self_rea_diff import diff_self_rea_snapshots
from aurex.audit_self_rea_scanner import (
    SELF_REA_CHECKPOINT_SCHEMA,
    SelfREAResourceBudget,
    SelfREAScanError,
    build_resumable_self_rea_export,
    discover_self_rea_python_files,
    run_resumable_self_rea_scan,
    scan_self_rea_chunk,
    stable_uid_sha256,
)
from aurex.sax_os_rea_engine import MAX_SELF_REA_MODULES


def _make_synth_repo(tmp_path: Path, count: int = 12) -> Path:
    aurex_dir = tmp_path / "aurex"
    sub = aurex_dir / "sub"
    sub.mkdir(parents=True)
    for idx in range(count):
        target_dir = sub if idx % 3 == 0 else aurex_dir
        target_file = target_dir / f"mod_{idx:02d}.py"
        if idx > 0:
            prev = f"aurex.{'sub.' if (idx - 1) % 3 == 0 else ''}mod_{idx - 1:02d}"
            imp_line = f"import {prev}\n"
        else:
            imp_line = "import os\n"
        target_file.write_text(
            f'"""Synthetic module {idx:02d}."""\n{imp_line}HOLD_FLAG = "HOLD"\n'
            f"def fn_{idx:02d}(x: int) -> int:\n    return x + {idx}\n",
            encoding="utf-8",
        )
    return tmp_path


def test_resource_budget_preserves_48_module_chunk_cap() -> None:
    with pytest.raises(SelfREAScanError, match="INVALID_RESOURCE_BUDGET"):
        SelfREAResourceBudget(chunk_size=MAX_SELF_REA_MODULES + 1)
    with pytest.raises(SelfREAScanError, match="INVALID_RESOURCE_BUDGET"):
        SelfREAResourceBudget(chunk_size=0)


def test_resumable_scan_determinism_and_cross_chunk_resolution(tmp_path: Path) -> None:
    repo = _make_synth_repo(tmp_path, count=10)
    ckpt_path = tmp_path / "state" / "ckpt.json"
    budget_small = SelfREAResourceBudget(chunk_size=3, max_total_modules=20)

    # First run: only 1 chunk (3 of 10 modules)
    partial = run_resumable_self_rea_scan(repo, budget=budget_small, max_chunks=1, checkpoint_path=ckpt_path)
    assert partial["coverage"]["total_discovered_modules"] == 10
    assert partial["coverage"]["scanned_modules"] == 3
    assert partial["coverage"]["unscanned_modules"] == 7
    assert partial["coverage"]["coverage_complete"] is False
    assert partial["scan_truncated"] is True
    assert partial["coverage"]["unscanned_interpretation"] == "UNSCANNED_NOT_REMOVED"
    assert ckpt_path.is_file()

    # Resume from persisted checkpoint to completion
    resumed = run_resumable_self_rea_scan(repo, budget=budget_small, checkpoint_path=ckpt_path)
    assert resumed["coverage"]["coverage_complete"] is True
    assert resumed["coverage"]["scanned_modules"] == 10
    assert resumed["coverage"]["unscanned_modules"] == 0
    assert resumed["scan_truncated"] is False
    assert resumed["famix_model"]["mse_roundtrip_verified"] is True
    assert resumed["dependency_resolution"]["unique_module_coupling_edges"] >= 8
    assert resumed["observation_separation"]["hypotheses_promoted_to_pass"] == 0

    # Compare against single-shot chunk_size=10: deterministic hashes must match identically
    single = run_resumable_self_rea_scan(repo, budget=SelfREAResourceBudget(chunk_size=10, max_total_modules=20))
    assert resumed["famix_model"]["famix_sha256"] == single["famix_model"]["famix_sha256"]
    assert resumed["famix_model"]["mse_sha256"] == single["famix_model"]["mse_sha256"]
    assert resumed["checkpoint_sha256"] != single["checkpoint_sha256"]  # batch_count differs
    assert resumed["entities"][0]["uid_sha256"] == stable_uid_sha256(resumed["entities"][0]["id"])


def test_checkpoint_tamper_and_low_ram_hold(tmp_path: Path) -> None:
    repo = _make_synth_repo(tmp_path, count=6)
    budget = SelfREAResourceBudget(chunk_size=4, min_avail_ram_mib=512)

    low_ram_ckpt = scan_self_rea_chunk(repo, budget=budget, avail_ram_mib_override=256)
    assert low_ram_ckpt["stop_reason"] == "LOW_RAM_HOLD"
    assert low_ram_ckpt["coverage"]["scanned_modules"] == 0
    assert low_ram_ckpt["coverage"]["unscanned_modules"] == 6

    ok_ckpt = scan_self_rea_chunk(repo, budget=SelfREAResourceBudget(chunk_size=3), avail_ram_mib_override=1024)
    assert ok_ckpt["schema"] == SELF_REA_CHECKPOINT_SCHEMA
    tampered = dict(ok_ckpt)
    tampered["cursor_index"] = 999
    with pytest.raises(SelfREAScanError, match="CHECKPOINT_TAMPER_DETECTED"):
        build_resumable_self_rea_export(tampered)


def test_diff_never_reports_unscanned_entities_as_removed(tmp_path: Path) -> None:
    repo = _make_synth_repo(tmp_path, count=8)
    full = run_resumable_self_rea_scan(repo, budget=SelfREAResourceBudget(chunk_size=8))
    partial = run_resumable_self_rea_scan(repo, budget=SelfREAResourceBudget(chunk_size=3), max_chunks=1)

    diff = diff_self_rea_snapshots(full, partial, source_root=repo)
    assert diff["entities_removed"] == []
    assert len(diff["truncation_displaced"]) > 0
    assert diff["unscanned_interpretation"] == "UNSCANNED_NOT_REMOVED"
    assert diff["scan_truncated"] == {"before": False, "after": True}
    assert diff["mnemosyne_learned_record"]["self_approval_granted"] is False


def test_discovery_skips_symlinks_and_is_deterministic(tmp_path: Path) -> None:
    repo = _make_synth_repo(tmp_path, count=3)
    (repo / "aurex" / "link.py").symlink_to(repo / "aurex" / "mod_01.py")
    d1 = discover_self_rea_python_files(repo)
    d2 = discover_self_rea_python_files(repo)
    assert d1["discovery_manifest_sha256"] == d2["discovery_manifest_sha256"]
    assert d1["skipped_symlinks"] == 1
    assert d1["total_discovered_modules"] == 3
    assert all("link.py" not in f["rel_path"] for f in d1["files"])


def test_alphabetical_symbol_insertion_never_displaces_existing_entities(tmp_path: Path) -> None:
    aurex_dir = tmp_path / "aurex"
    aurex_dir.mkdir(parents=True)
    mod_file = aurex_dir / "big_mod.py"
    base_lines = ["import os", "import json"]
    for i in range(10):
        base_lines.append(f"class Cls{i:02d}:\n    pass")
    for i in range(12):
        base_lines.append(f"def fn_{i:02d}():\n    return {i}")
    mod_file.write_text("\n".join(base_lines) + "\n", encoding="utf-8")

    before = run_resumable_self_rea_scan(tmp_path, budget=SelfREAResourceBudget(chunk_size=10))
    assert before["extraction_completeness"]["per_module_display_slice_removed"] is True
    assert before["extraction_completeness"]["visual_presentation_separated"] is True
    assert before["visual_presentation"]["by_module"]["aurex/big_mod.py"]["visual_truncated_count"] > 0

    # Insert symbols that sort alphabetically EARLIER than existing Cls00 / fn_00
    after_lines = ["import ast", "class AaaNewClass:\n    pass", "def aaa_new_fn():\n    return -1"] + base_lines
    mod_file.write_text("\n".join(after_lines) + "\n", encoding="utf-8")
    after = run_resumable_self_rea_scan(tmp_path, budget=SelfREAResourceBudget(chunk_size=10))

    diff = diff_self_rea_snapshots(before, after, source_root=tmp_path)
    assert diff["entities_removed"] == []
    assert diff["truncation_displaced"] == []
    assert "famix:cls:aurex/big_mod.py:AaaNewClass" in diff["entities_added"]
    assert "famix:fn:aurex/big_mod.py:aaa_new_fn" in diff["entities_added"]
    assert after["famix_model"]["mse_roundtrip_verified"] is True


def test_scoped_self_rea_audit_isolates_runtime_tests_scripts_frontend(tmp_path: Path) -> None:
    from aurex.audit_self_rea_scanner import run_scoped_self_rea_audit

    (tmp_path / "aurex").mkdir()
    (tmp_path / "aurex" / "mod_a.py").write_text("def runtime_fn():\n    return 1\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("from aurex import mod_a\ndef test_one():\n    assert mod_a.runtime_fn() == 1\n", encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "helper.py").write_text("def helper_fn():\n    return 2\n", encoding="utf-8")
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "app.html").write_text("<script>fetch('/api/health')</script>\n", encoding="utf-8")
    (tmp_path / "demo" / "notes.txt").write_text("ignore me\n", encoding="utf-8")

    rep = run_scoped_self_rea_audit(tmp_path)
    assert rep["runtime_metrics_isolated_from_tests_and_scripts"] is True
    assert rep["scopes"]["runtime"]["function_count"] == 1
    assert rep["scopes"]["tests"]["function_count"] == 1
    assert rep["scopes"]["scripts"]["function_count"] == 1
    assert rep["scopes"]["frontend"]["analyzed_count"] == 1
    assert rep["scopes"]["frontend"]["excluded_count"] == 1
    assert "/api/health" in rep["scopes"]["frontend"]["api_routes_referenced"]
    assert rep["scopes"]["runtime"]["mse_roundtrip_verified"] is True
    assert len(rep["report_sha256"]) == 64
