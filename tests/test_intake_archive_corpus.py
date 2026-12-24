"""Tests for isolated SQLite archive & directory corpus ingestion (intake layer)."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from aurex.intake_archive_corpus import (
    CorpusBudget,
    CorpusIngestionEngine,
    CorpusIngestionError,
    compute_analysis_cache_key,
    probe_corpus_capability_adapters,
    validate_safe_inner_path,
)


def test_cache_key_binds_all_five_dimensions() -> None:
    base = compute_analysis_cache_key(
        content_sha256="a" * 64,
        analyzer_id="python_stdlib_ast",
        analyzer_version="1.0.0",
        grammar_config={"mode": "v1"},
        schema_version="schema.v1",
        semantic_context={"scope": "static"},
    )
    assert base != compute_analysis_cache_key(
        content_sha256="b" * 64,
        analyzer_id="python_stdlib_ast",
        analyzer_version="1.0.0",
        grammar_config={"mode": "v1"},
        schema_version="schema.v1",
        semantic_context={"scope": "static"},
    )
    assert base != compute_analysis_cache_key(
        content_sha256="a" * 64,
        analyzer_id="tree_sitter_py",
        analyzer_version="1.0.0",
        grammar_config={"mode": "v1"},
        schema_version="schema.v1",
        semantic_context={"scope": "static"},
    )
    assert base != compute_analysis_cache_key(
        content_sha256="a" * 64,
        analyzer_id="python_stdlib_ast",
        analyzer_version="2.0.0",
        grammar_config={"mode": "v1"},
        schema_version="schema.v1",
        semantic_context={"scope": "static"},
    )
    assert base != compute_analysis_cache_key(
        content_sha256="a" * 64,
        analyzer_id="python_stdlib_ast",
        analyzer_version="1.0.0",
        grammar_config={"mode": "v2"},
        schema_version="schema.v1",
        semantic_context={"scope": "static"},
    )
    assert base != compute_analysis_cache_key(
        content_sha256="a" * 64,
        analyzer_id="python_stdlib_ast",
        analyzer_version="1.0.0",
        grammar_config={"mode": "v1"},
        schema_version="schema.v2",
        semantic_context={"scope": "static"},
    )
    assert base != compute_analysis_cache_key(
        content_sha256="a" * 64,
        analyzer_id="python_stdlib_ast",
        analyzer_version="1.0.0",
        grammar_config={"mode": "v1"},
        schema_version="schema.v1",
        semantic_context={"scope": "dynamic"},
    )


def test_path_validation_rejects_traversal_and_absolute_paths() -> None:
    assert validate_safe_inner_path("pkg/mod_a.py") == "pkg/mod_a.py"
    for bad in ("", "../escape.py", "a/../../b.py", "/etc/passwd", "C:/win/sys.py", "a\\b.py", "bad\x00.py"):
        with pytest.raises(CorpusIngestionError):
            validate_safe_inner_path(bad)


def test_dedup_provenance_and_verified_cache_reuse(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    dup_src = "import os\nclass Alpha:\n    pass\ndef helper(x):\n    return x\n"
    (corpus / "dup_1.py").write_text(dup_src, encoding="utf-8")
    (corpus / "dup_2.py").write_text(dup_src, encoding="utf-8")
    (corpus / "dup_3.py").write_text(dup_src, encoding="utf-8")
    (corpus / "unique.py").write_text("import json\ndef u():\n    return 1\n", encoding="utf-8")

    db_path = tmp_path / "corpus.sqlite"
    with CorpusIngestionEngine(db_path) as eng:
        r1 = eng.ingest_directory(corpus, scan_id="run-1")
        assert r1["status"] == "COMPLETE"
        assert r1["files_processed"] == 4
        assert r1["occurrences_recorded"] == 4
        assert r1["unique_content_blobs_in_scan"] == 2
        assert r1["duplicate_occurrences_deduped"] == 2
        assert r1["unique_analyses"] == 2
        assert r1["cache_hits"] == 2
        assert r1["parse_invocations_last_run"] == 2
        assert r1["false_removals"] == 0
        assert r1["unauthorized_effects"] == 0

        # Replay on unchanged corpus: zero parser invocations!
        r2 = eng.ingest_directory(corpus, scan_id="run-2")
        assert r2["parse_invocations_last_run"] == 0
        assert r2["cache_hits"] == 4

        # Modify 1 file: only 1 new parse invocation
        (corpus / "unique.py").write_text("import json\ndef u():\n    return 2\n", encoding="utf-8")
        r3 = eng.ingest_directory(corpus, scan_id="run-3")
        assert r3["parse_invocations_last_run"] == 1
        assert r3["cache_hits"] == 3


def test_cache_tamper_detection_fails_closed(tmp_path: Path) -> None:
    corpus = tmp_path / "c"
    corpus.mkdir()
    (corpus / "a.py").write_text("x = 1\n", encoding="utf-8")
    db_path = tmp_path / "tamper.sqlite"
    with CorpusIngestionEngine(db_path) as eng:
        eng.ingest_directory(corpus, scan_id="s1")

    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE analysis_cache SET result_json = ?", (json.dumps({"parse_status": "FORGED"}),))
    conn.commit()
    conn.close()

    with CorpusIngestionEngine(db_path) as eng:
        with pytest.raises(CorpusIngestionError, match="CACHE_TAMPER_DETECTED"):
            eng.ingest_directory(corpus, scan_id="s2")


def test_malformed_and_unsafe_archives_rejected_safely(tmp_path: Path) -> None:
    # 1. Corrupt ZIP
    corrupt = tmp_path / "corrupt.zip"
    corrupt.write_bytes(b"not-a-valid-zip-file")
    db_path = tmp_path / "safety.sqlite"
    with CorpusIngestionEngine(db_path) as eng:
        rc = eng.ingest_zip(corrupt, scan_id="corrupt-scan")
        assert rc["status"] == "REJECTED_MALFORMED_ARCHIVE"
        assert rc["rejected_unsafe"] == 1

    # 2. Mixed malicious ZIP (traversal, abs path, symlink, secret, exec, zip-bomb)
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("../escape.py", "print(1)\n")
        zf.writestr("/etc/passwd", "root:x:0:0\n")
        sym = zipfile.ZipInfo("link.py")
        sym.external_attr = (0o120777 << 16)
        zf.writestr(sym, "/etc/hostname")
        zf.writestr(".env", "API_KEY=do_not_store\n")
        zf.writestr("payload.sh", "#!/bin/sh\necho nope\n")
        zf.writestr("elf_bin.dat", b"\x7fELF\x02\x01\x01\x00")
        zf.writestr("bomb.txt", b"A" * 200_000)
        zf.writestr("clean.py", "def ok():\n    return True\n")

    with CorpusIngestionEngine(db_path, budget=CorpusBudget(max_compression_ratio=20.0)) as eng:
        re_ = eng.ingest_zip(evil, scan_id="evil-scan")
        assert re_["executable_payloads_executed"] == 0
        assert re_["quarantined_secrets"] == 1
        assert re_["quarantined_executables"] == 2
        assert re_["rejected_unsafe"] >= 4  # traversal, abs, symlink, bomb
        assert re_["unique_analyses"] == 1  # only clean.py analyzed

    # Confirm secret content was never stored in SQLite
    raw_db = db_path.read_bytes()
    assert b"do_not_store" not in raw_db

    # 3. Excessive nesting depth
    inner_buf = io.BytesIO()
    with zipfile.ZipFile(inner_buf, "w") as izf:
        izf.writestr("deep.py", "x = 1\n")
    mid_buf = io.BytesIO()
    with zipfile.ZipFile(mid_buf, "w") as mzf:
        mzf.writestr("inner.zip", inner_buf.getvalue())
    outer = tmp_path / "nested.zip"
    with zipfile.ZipFile(outer, "w") as ozf:
        ozf.writestr("mid.zip", mid_buf.getvalue())
    with CorpusIngestionEngine(db_path, budget=CorpusBudget(max_nesting_depth=1)) as eng:
        rn = eng.ingest_zip(outer, scan_id="nest-scan")
        assert rn["rejected_unsafe"] >= 1


def test_interrupted_scan_checkpoint_resume_and_low_ram_hold(tmp_path: Path) -> None:
    corpus = tmp_path / "resume"
    corpus.mkdir()
    for i in range(10):
        (corpus / f"m_{i:02d}.py").write_text(f"import os\ndef f_{i}():\n    return {i}\n", encoding="utf-8")
    db_path = tmp_path / "resume.sqlite"

    with CorpusIngestionEngine(db_path, budget=CorpusBudget(min_avail_ram_mib=2048)) as eng:
        held = eng.ingest_directory(corpus, scan_id="low-ram", avail_ram_mib_override=128)
        assert held["status"] == "LOW_RAM_HOLD"
        assert held["files_processed"] == 0

    # Interrupted at 4 files per run -> resume to 10
    with CorpusIngestionEngine(db_path, budget=CorpusBudget(max_files_per_run=4)) as eng:
        p1 = eng.ingest_directory(corpus, scan_id="chunked")
        assert p1["status"] == "CHECKPOINT_PAUSED"
        assert p1["files_processed"] == 4
        assert p1["coverage_ratio"] == 0.4

        p2 = eng.ingest_directory(corpus, scan_id="chunked")
        assert p2["status"] == "CHECKPOINT_PAUSED"
        assert p2["files_processed"] == 8

        p3 = eng.ingest_directory(corpus, scan_id="chunked")
        assert p3["status"] == "COMPLETE"
        assert p3["files_processed"] == 10
        assert p3["coverage_ratio"] == 1.0


def test_dependency_ground_truth_and_capability_adapters(tmp_path: Path) -> None:
    corpus = tmp_path / "deps"
    corpus.mkdir()
    (corpus / "a.py").write_text("import b\n", encoding="utf-8")
    (corpus / "b.py").write_text("import c\n", encoding="utf-8")
    (corpus / "c.py").write_text("import json\n", encoding="utf-8")
    db_path = tmp_path / "deps.sqlite"
    with CorpusIngestionEngine(db_path) as eng:
        eng.ingest_directory(corpus, scan_id="dep-scan")
        graph = eng.compute_dependency_graph_summary("dep-scan")
        assert graph["edge_count"] == 3
    adapters = probe_corpus_capability_adapters()
    assert adapters["python_ast"]["status"] == "ACTIVE_LOCAL"
    assert adapters["sqlite3"]["status"] == "ACTIVE_LOCAL"
    assert adapters["tree_sitter"]["executed"] is False
    assert adapters["joern"]["status"] == "RESOURCE_HOLD"
