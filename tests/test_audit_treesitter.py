"""Tests for multi-language Tree-sitter extraction, incremental cache, and AST fallback."""

from __future__ import annotations

from pathlib import Path

import pytest

from aurex.audit_self_rea_scanner import run_resumable_self_rea_scan
from aurex.audit_treesitter import (
    IncrementalSyntaxCache,
    MAX_PARSE_BYTES,
    TreeSitterError,
    extract_syntax_facts,
    probe_treesitter_runtime,
)


def test_treesitter_runtime_probe_and_five_languages() -> None:
    probe = probe_treesitter_runtime()
    assert probe["available"] is True
    assert probe["tree_sitter_version"] != "ABSENT"
    for lang in ("python", "javascript", "typescript", "java", "kotlin"):
        assert probe["grammars"][lang]["available"] is True

    samples = {
        "python": (b"import os\nclass Engine:\n    def run(self, x):\n        return x\n", "Engine", "run"),
        "javascript": (b"import fs from 'fs';\nexport class Widget { area(r) { return r * r; } }\n", "Widget", "area"),
        "typescript": (b"export class Ledger { total(a: number): number { return a; } }\n", "Ledger", "total"),
        "java": (b"import java.util.List;\nclass Audit { int check(int x) { return x; } }\n", "Audit", "check"),
        "kotlin": (b"class Guard {\n  fun verify(x: Int): Int {\n    return x\n  }\n}\n", "Guard", "verify"),
    }
    for lang, (code, cls_name, fn_name) in samples.items():
        res = extract_syntax_facts(code, rel_path=f"sample.{lang}", language=lang)
        assert res["parser_backend"] == "tree_sitter"
        assert res["upstream_executed"] is True
        assert res["has_error"] is False, f"{lang} unexpected syntax error"
        assert res["contains_source_text"] is False
        assert any(c["name"] == cls_name for c in res["classes"]), f"{lang} missing class {cls_name}"
        assert any(f["name"] == fn_name for f in res["functions"]), f"{lang} missing function {fn_name}"
        # Stable deterministic SHA-256 IDs
        res2 = extract_syntax_facts(code, rel_path=f"sample.{lang}", language=lang)
        assert res["classes"][0]["uid_sha256"] == res2["classes"][0]["uid_sha256"]
        assert res["functions"][0]["uid_sha256"] == res2["functions"][0]["uid_sha256"]


def test_treesitter_syntax_error_and_guards() -> None:
    bad = extract_syntax_facts(b"def broken(:\n    pass\n", rel_path="broken.py", language="python")
    assert bad["upstream_executed"] is True
    assert bad["has_error"] is True
    assert bad["error_node_count"] >= 1
    assert bad["parse_status"] == "PARSED_TREESITTER_ERROR_HOLD"

    with pytest.raises(TreeSitterError, match="UNSUPPORTED_LANGUAGE"):
        extract_syntax_facts(b"x = 1", rel_path="x.rb", language="ruby")
    with pytest.raises(TreeSitterError, match="OVERSIZED_SOURCE_REJECTED"):
        extract_syntax_facts(b"x" * (MAX_PARSE_BYTES + 1), rel_path="big.py", language="python")


def test_treesitter_incremental_cache_invalidation_and_tamper(tmp_path: Path) -> None:
    cache = IncrementalSyntaxCache()
    v1 = b"class Alpha:\n    def one(self):\n        return 1\n"
    v2 = b"class Alpha:\n    def one(self):\n        return 1\n    def two(self):\n        return 2\n"

    r1, e1 = cache.get_or_extract(v1, rel_path="aurex/alpha.py", language="python")
    assert e1 == "MISS"
    assert len(r1["functions"]) == 1

    r2, e2 = cache.get_or_extract(v1, rel_path="aurex/alpha.py", language="python")
    assert e2 == "HIT"
    assert r2["file_sha256"] == r1["file_sha256"]

    r3, e3 = cache.get_or_extract(v2, rel_path="aurex/alpha.py", language="python")
    assert e3 == "INVALIDATED"
    assert len(r3["functions"]) == 2
    assert r3["file_sha256"] != r1["file_sha256"]

    assert cache.stats() == {"entries": 1, "hits": 1, "misses": 1, "invalidations": 1}

    cache_file = tmp_path / "ts_cache.json"
    cache.save(cache_file)
    reloaded = IncrementalSyntaxCache.load(cache_file)
    _, e4 = reloaded.get_or_extract(v2, rel_path="aurex/alpha.py", language="python")
    assert e4 == "HIT"

    # Tamper detection
    cache_file.write_text(cache_file.read_text(encoding="utf-8").replace("Alpha", "Tampered"), encoding="utf-8")
    with pytest.raises(TreeSitterError, match="CACHE_TAMPER_DETECTED"):
        IncrementalSyntaxCache.load(cache_file)


def test_treesitter_ast_fallback_preserved_honestly() -> None:
    code = b"import json\nclass Fallback:\n    def check(self):\n        return json.dumps({})\n"
    fb = extract_syntax_facts(code, rel_path="fb.py", language="python", force_ast_fallback=True)
    assert fb["parser_backend"] == "stdlib_ast_fallback"
    assert fb["upstream_executed"] is False
    assert fb["parser_version"] == "ABSENT"
    assert fb["parse_status"] == "PARSED_AST_FALLBACK"
    assert any(c["name"] == "Fallback" for c in fb["classes"])

    with pytest.raises(TreeSitterError, match="AST_FALLBACK_PYTHON_ONLY"):
        extract_syntax_facts(b"class A {}", rel_path="a.js", language="javascript", force_ast_fallback=True)


def test_resumable_self_rea_treesitter_cross_check(tmp_path: Path) -> None:
    from aurex.audit_self_rea_scanner import verify_with_treesitter_cache

    aurex_dir = tmp_path / "aurex"
    aurex_dir.mkdir()
    (aurex_dir / "sample.py").write_text("import os\nclass S:\n    def f(self):\n        return 1\n", encoding="utf-8")
    cache = IncrementalSyntaxCache()
    first = verify_with_treesitter_cache(tmp_path, cache)
    assert first["cache_stats"]["misses"] == 1
    assert first["files_parsed_treesitter"] == 1
    assert first["syntax_error_files"] == []
    assert first["ast_fallback_files"] == []

    second = verify_with_treesitter_cache(tmp_path, cache)
    assert second["cache_stats"]["hits"] == 1
    assert second["cache_stats"]["misses"] == 1

    # Existing resumable Self-REA export remains deterministic and unaffected
    scan = run_resumable_self_rea_scan(tmp_path)
    assert scan["coverage"]["coverage_complete"] is True
