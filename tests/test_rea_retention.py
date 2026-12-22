"""Retention runs across distinct workloads, not just the new financial query."""

import json

import pytest

from aurex.governance_math import retrieval
from tools.rea_capability_router import analyze_python_bytes


def analyze(name: str, source: bytes) -> dict[str, object]:
    return analyze_python_bytes(source, source_provenance={"path": name}, suffix=".py")


def test_budget_retains_protected_symbols_and_deduplicates() -> None:
    worker = b"import sqlite3\ndef fence_worker():\n    return 'private body'\n"
    cases = [
        analyze("worker.py", worker),
        analyze("copy.py", worker),
        analyze("billing.py", b"import decimal\ndef match_rate(): pass\n"),
    ]
    for query, expected in [("worker", cases[0]), ("rate", cases[2])]:
        baseline = retrieval.source_context(query, cases)
        assert baseline == retrieval.source_context(query, cases[::-1], depth=1, budget_bytes=750)
        assert len(baseline) <= 750 and b"private body" not in baseline
        (item,) = json.loads(baseline)
        assert item["sha256"] == expected["raw_sha256"]
        assert item["symbols"] and item["imports"]
        assert item["authority"] == "NONE" and item["qualification"] == "HOLD"
    rows = json.loads(retrieval.source_context("worker rate", cases))
    assert len(rows) == 2
    assert sorted(len(row["paths"]) for row in rows) == [1, 2]
    with pytest.raises(ValueError, match="RETENTION"):
        retrieval.source_context(
            "worker rate", cases, depth=1, protected=frozenset(r["sha256"] for r in rows)
        )


def test_backpressure_and_abstention() -> None:
    cases = [analyze("meter.py", b"def meter(): return unknown()")]
    assert retrieval.source_context("winter", cases) == b"[]"
    assert retrieval.source_context("meter", cases, budget_bytes=128) == b"[]"
    assert json.loads(retrieval.source_context("meter", cases))[0]["unresolved"] > 0
    with pytest.raises(ValueError):
        retrieval.source_context("meter", cases, depth=True)
    with pytest.raises(ValueError):
        retrieval.source_context("meter", cases, budget_bytes=12001)


def test_late_symbol_relevant_to_query_survives_compaction() -> None:
    raw = b"".join(f"def helper_{index}(): pass\n".encode() for index in range(15))
    analysis = analyze("accounts.py", raw + b"def reconcile_invoice(): pass\n")
    packet = retrieval.source_context("invoice", [analysis])
    assert b"reconcile_invoice" in packet
    assert json.loads(packet)[0]["truncated"] is True
