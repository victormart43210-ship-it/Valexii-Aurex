"""Operation Sovereign Remediation & Seal (V22.1) — regression & negative-control suite.

Runnable BOTH via pure-stdlib ``python3 -W always tests/test_remediation_v22_1.py``
AND via host ``pytest -q tests/test_remediation_v22_1.py``.

HARD LOCKS: PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF |
FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD |
INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD | BROWSER_UNOBSERVED.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sqlite3
import sys
import tempfile
import time
import warnings
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_self_rea_scanner import (
    APPROVED_MODULE_MANIFEST_SCHEMA,
    DEFAULT_APPROVED_MODULE_MANIFEST_PATH,
    SelfREAScanError,
    canonical_digest,
    load_and_verify_approved_module_manifest,
    verify_approved_module_manifest,
)
from aurex.auesklis import AuesklisOrchestrator
from aurex.database import create_job, get_db, get_job, list_evidence, list_jobs, record_evidence
from aurex.gate_knowledge_convergence import (
    _connect_ledger,
    _probe_fts5,
    record_knowledge_entry,
    retrieve_knowledge,
)
from aurex.gate_quota_continuity import TaskContinuationLedger
from aurex.surface_visual_routing import (
    UNIFIED_WORKSPACE_SCHEMA,
    build_unified_workspace_snapshot,
)

_NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
_DIGEST_A = hashlib.sha256(b"remediation-v22-1-fixture-a").hexdigest()


def _write_manifest(path: Path, modules: list[str], *, expected_count: int | None = None, tamper_sha: bool = False) -> dict[str, Any]:
    mods = list(modules)
    core: dict[str, Any] = {
        "schema": APPROVED_MODULE_MANIFEST_SCHEMA,
        "manifest_version": "1.0.0",
        "base_git_anchor": "af90d67abc01b72ae56230dae8d9a6837a563757",
        "expected_count": len(mods) if expected_count is None else expected_count,
        "approved_modules": mods,
    }
    digest = "0" * 64 if tamper_sha else canonical_digest(core)
    manifest = {**core, "manifest_sha256": digest}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _make_fake_repo(tmp: Path, rel_paths: list[str]) -> Path:
    root = tmp / "repo"
    (root / "aurex").mkdir(parents=True, exist_ok=True)
    for rel in rel_paths:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# synthetic module\n", encoding="utf-8")
    _write_manifest(root / DEFAULT_APPROVED_MODULE_MANIFEST_PATH, sorted(rel_paths))
    return root


def _make_corpus() -> dict[str, Any]:
    return {
        "company_name": "V22.1 Verification Co",
        "classification": "SYNTHETIC_DEMO",
        "customers": [{"customer_id": "CUST-01", "name": "Client One"}],
        "vendors": [{"vendor_id": "VEND-01", "name": "Supply One"}],
        "equipment": [{"equipment_id": "EQ-01", "status": "ACTIVE"}],
        "rate_cards": [{"rate_card_id": "RC-01", "hourly_rate_usd": "100.00"}],
        "jobs": [{"job_id": "JOB-1", "customer_id": "CUST-01"}],
        "field_tickets": [
            {
                "ticket_id": "FT-1",
                "job_id": "JOB-1",
                "amount_usd": "1000.00",
                "status": "VERIFIED",
                "currency": "USD",
                "event_date": "2026-10-01",
                "ingested_date": "2026-10-02",
            },
            {
                "ticket_id": "FT-2",
                "job_id": "JOB-1",
                "amount_usd": "250.00",
                "status": "VERIFIED",
                "currency": "USD",
                "event_date": "2026-10-05",
                "ingested_date": "2026-10-06",
            },
        ],
        "invoices": [
            {
                "invoice_id": "INV-1",
                "ticket_id": "FT-1",
                "customer_id": "CUST-01",
                "amount_usd": "1000.00",
                "status": "PARTIALLY_PAID",
                "currency": "USD",
                "event_date": "2026-10-02",
                "ingested_date": "2026-10-03",
            }
        ],
        "payments": [
            {
                "payment_id": "PAY-1",
                "invoice_id": "INV-1",
                "amount_usd": "600.00",
                "kind": "PARTIAL_PAYMENT",
                "currency": "USD",
                "event_date": "2026-10-04",
                "ingested_date": "2026-10-04",
            }
        ],
        "credits": [],
        "expenses": [],
        "maintenance_records": [],
        "certification_events": [],
    }


def _assert_raises_scan_error(fn, expected_code: str) -> None:
    try:
        fn()
    except SelfREAScanError as exc:
        assert exc.code == expected_code, f"Expected {expected_code}, got {exc.code}: {exc.detail}"
        return
    raise AssertionError(f"Expected SelfREAScanError({expected_code!r})")


def test_v22_1_unified_workspace_single_scoped_report_and_contract_fixes() -> None:
    corpus = _make_corpus()
    sentinel_scoped = {"schema": "sentinel", "scopes": {}}
    seen_scoped: list[Any] = []
    seen_modes: list[str] = []

    def _fake_proj(_root: Path, **kwargs: Any) -> dict[str, Any]:
        seen_scoped.append(kwargs.get("scoped_report"))
        seen_modes.append(str(kwargs.get("mode")))
        return {
            "nodes": [
                {"id": "INV-1", "label": "Invoice INV-1 ($400.00)", "layer": "intake", "evidence_state": "OWNER_APPROVAL_REQUIRED"}
            ],
            "edges": [],
        }

    with (
        patch("aurex.surface_visual_projection.build_imperium_graph_projection", side_effect=_fake_proj),
        patch("aurex.audit_self_rea_scanner.run_scoped_self_rea_audit", side_effect=AssertionError("must not rescan when scoped_report is provided")),
    ):
        snap = build_unified_workspace_snapshot(
            corpus=corpus,
            target_root=ROOT,
            tenant_id="v221",
            scope="ops",
            as_of="2026-10-15",
            context_id="financial",
            tour_id="TOUR_UNPAID_INVOICE",
            allow_default_corpus=False,
            scoped_report=sentinel_scoped,
        )

    assert snap["schema"] == UNIFIED_WORKSPACE_SCHEMA
    assert seen_modes == ["immersive", "attention"]
    assert len(seen_scoped) == 2 and all(s is sentinel_scoped for s in seen_scoped)

    # mermaid_sha256 must NOT be the empty-string canonical hash (json.dumps(""))
    empty_json_sha = hashlib.sha256(b'""').hexdigest()
    empty_str_sha = hashlib.sha256(b"").hexdigest()
    m_sha = snap["subsystems"]["graph_projection"]["mermaid_sha256"]
    assert len(m_sha) == 64
    assert m_sha not in (empty_json_sha, empty_str_sha)

    # capability_status_summary must reflect counts_by_status (non-empty)
    cap_sum = snap["subsystems"]["amelioration_and_runtime"]["capability_status_summary"]
    assert isinstance(cap_sum, dict) and sum(cap_sum.values()) > 0

    # Exact Decimal conservation + cross-subsystem identity lock
    cats = snap["subsystems"]["business_reconstruction"]["categories_usd"]
    per_inv = snap["subsystems"]["business_reconstruction"]["per_invoice_balances"]
    assert sum((Decimal(r["invoice_amount_usd"]) for r in per_inv), Decimal("0.00")) == Decimal(cats["invoiced_revenue_usd"])
    assert sum((Decimal(r["balance_usd"]) for r in per_inv), Decimal("0.00")) == Decimal(cats["accounts_receivable_usd"])
    assert Decimal(cats["confirmed_recovery_usd"]) == Decimal("0.00")
    assert snap["governance_locks"]["financial_authority"] == "NONE"
    assert snap["governance_locks"]["ghost_financial_delta_usd"] == "0.00"
    assert snap["subsystems"]["guided_visual_intelligence"]["workspace_state"]["operation_id"] == snap["operation_id"]
    assert snap["subsystems"]["guided_visual_intelligence"]["workspace_state"]["diagnostic_ref"] == snap["diagnostic_ref"]
    assert snap["subsystems"]["system_knowledge"]["corpus_anchors"][0]["source_digest"] == snap["admitted_records_sha256"]


def test_v22_1_unified_workspace_computes_scoped_report_at_most_once() -> None:
    corpus = _make_corpus()
    scan_calls = 0
    seen_scoped: list[Any] = []

    def _fake_scan(_root: Path) -> dict[str, Any]:
        nonlocal scan_calls
        scan_calls += 1
        return {"schema": "fake", "scopes": {}, "runtime_famix_mse": "ignored"}

    def _fake_proj(_root: Path, **kwargs: Any) -> dict[str, Any]:
        seen_scoped.append(kwargs.get("scoped_report"))
        return {"nodes": [], "edges": []}

    with (
        patch("importlib.util.find_spec", return_value=object()),
        patch("aurex.audit_self_rea_scanner.run_scoped_self_rea_audit", side_effect=_fake_scan),
        patch("aurex.surface_visual_projection.build_imperium_graph_projection", side_effect=_fake_proj),
    ):
        build_unified_workspace_snapshot(
            corpus=corpus,
            target_root=ROOT,
            allow_default_corpus=False,
        )

    assert scan_calls == 1, f"Expected 1 scoped scan, got {scan_calls}"
    assert len(seen_scoped) == 2 and seen_scoped[0] is seen_scoped[1]
    assert "runtime_famix_mse" not in seen_scoped[0]


def test_v22_1_live_repo_approved_module_manifest_matches_exact() -> None:
    res = verify_approved_module_manifest(ROOT)
    assert res["ok"] is True, f"Manifest verification failed: {res}"
    assert res["status"] == "VERIFIED_EXACT_MATCH"
    assert res["schema"] == APPROVED_MODULE_MANIFEST_SCHEMA
    assert res["discovered_count"] == res["expected_count"] == 172
    assert res["unexpected_paths"] == []
    assert res["missing_paths"] == []
    assert res["symlink_paths"] == []
    assert res["vendor_paths"] == []
    assert len(res["manifest_sha256"]) == 64


def test_v22_1_manifest_negative_controls_drift_substitution_symlink_vendor() -> None:
    base = ["aurex/__init__.py", "aurex/alpha.py", "aurex/sub/beta.py"]
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # 1. Exact positive match
        r_ok = _make_fake_repo(tmp / "ok", base)
        ok_res = verify_approved_module_manifest(r_ok)
        assert ok_res["ok"] is True and ok_res["discovered_count"] == 3

        # 2. Unauthorized added module
        r_add = _make_fake_repo(tmp / "add", base)
        (r_add / "aurex" / "rogue.py").write_text("# rogue\n", encoding="utf-8")
        add_res = verify_approved_module_manifest(r_add)
        assert add_res["ok"] is False
        assert add_res["status"] == "FAIL_CLOSED_INVENTORY_DRIFT"
        assert add_res["unexpected_paths"] == ["aurex/rogue.py"]
        assert add_res["missing_paths"] == []
        assert add_res["discovered_count"] == 4

        # 3. Missing module
        r_miss = _make_fake_repo(tmp / "miss", base)
        (r_miss / "aurex" / "alpha.py").unlink()
        miss_res = verify_approved_module_manifest(r_miss)
        assert miss_res["ok"] is False
        assert miss_res["status"] == "FAIL_CLOSED_INVENTORY_DRIFT"
        assert miss_res["missing_paths"] == ["aurex/alpha.py"]
        assert miss_res["unexpected_paths"] == []
        assert miss_res["discovered_count"] == 2

        # 4. Equal-count substitution (1 removed + 1 unauthorized added)
        r_sub = _make_fake_repo(tmp / "sub", base)
        (r_sub / "aurex" / "alpha.py").unlink()
        (r_sub / "aurex" / "impostor.py").write_text("# impostor\n", encoding="utf-8")
        sub_res = verify_approved_module_manifest(r_sub)
        assert sub_res["ok"] is False
        assert sub_res["status"] == "FAIL_CLOSED_INVENTORY_DRIFT"
        assert sub_res["discovered_count"] == sub_res["expected_count"] == 3
        assert sub_res["missing_paths"] == ["aurex/alpha.py"]
        assert sub_res["unexpected_paths"] == ["aurex/impostor.py"]

        # 5. Symlink injection (file and directory)
        r_sym = _make_fake_repo(tmp / "sym", base)
        outside = tmp / "outside.py"
        outside.write_text("# outside\n", encoding="utf-8")
        (r_sym / "aurex" / "linked.py").symlink_to(outside)
        sym_res = verify_approved_module_manifest(r_sym)
        assert sym_res["ok"] is False
        assert sym_res["status"] == "FAIL_CLOSED_SYMLINK_DETECTED"
        assert "aurex/linked.py" in sym_res["symlink_paths"]

        r_symdir = _make_fake_repo(tmp / "symdir", base)
        ext_dir = tmp / "ext_pkg"
        ext_dir.mkdir()
        (ext_dir / "x.py").write_text("# ext\n", encoding="utf-8")
        (r_symdir / "aurex" / "linked_pkg").symlink_to(ext_dir)
        symdir_res = verify_approved_module_manifest(r_symdir)
        assert symdir_res["ok"] is False
        assert symdir_res["status"] == "FAIL_CLOSED_SYMLINK_DETECTED"
        assert "aurex/linked_pkg" in symdir_res["symlink_paths"]

        # 6. Vendor contamination inside aurex/
        r_vnd = _make_fake_repo(tmp / "vnd", base)
        (r_vnd / "aurex" / "vendor").mkdir()
        (r_vnd / "aurex" / "vendor" / "evil.py").write_text("# vendor\n", encoding="utf-8")
        vnd_res = verify_approved_module_manifest(r_vnd)
        assert vnd_res["ok"] is False
        assert vnd_res["status"] == "FAIL_CLOSED_VENDOR_CONTAMINATION"
        assert "aurex/vendor" in vnd_res["vendor_paths"]
        assert "aurex/vendor/evil.py" in vnd_res["vendor_paths"]


def test_v22_1_manifest_negative_controls_malformed_and_tampered() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        m = tmp / "manifest.json"

        # Missing manifest
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MANIFEST_UNAVAILABLE")

        # Malformed JSON & NaN constant
        m.write_text("{not valid json", encoding="utf-8")
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MALFORMED_MANIFEST")
        m.write_text('{"schema": NaN}', encoding="utf-8")
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MALFORMED_MANIFEST")

        # Non-object JSON
        m.write_text("[]", encoding="utf-8")
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MALFORMED_MANIFEST")

        # Wrong schema
        m.write_text(json.dumps({"schema": "bad.schema"}), encoding="utf-8")
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "INVALID_MANIFEST_SCHEMA")

        # Unsorted & duplicate & traversal & vendor path entries
        _write_manifest(m, ["aurex/b.py", "aurex/a.py"])
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MALFORMED_MANIFEST")
        _write_manifest(m, ["aurex/a.py", "aurex/a.py"])
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MALFORMED_MANIFEST")
        _write_manifest(m, ["aurex/../escape.py"])
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "INVALID_MANIFEST_PATH_ENTRY")
        _write_manifest(m, ["aurex/vendor/pkg.py"])
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "INVALID_MANIFEST_PATH_ENTRY")
        _write_manifest(m, ["other/mod.py"])
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "INVALID_MANIFEST_PATH_ENTRY")

        # Count mismatch
        _write_manifest(m, ["aurex/a.py"], expected_count=99)
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MANIFEST_COUNT_MISMATCH")

        # Tampered manifest_sha256
        _write_manifest(m, ["aurex/a.py"], tamper_sha=True)
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(m), "MANIFEST_TAMPER_DETECTED")

        # Symlinked manifest path
        real_m = tmp / "real.json"
        _write_manifest(real_m, ["aurex/a.py"])
        sym_m = tmp / "sym_manifest.json"
        sym_m.symlink_to(real_m)
        _assert_raises_scan_error(lambda: load_and_verify_approved_module_manifest(sym_m), "INVALID_MANIFEST_PATH")


def test_v22_1_sqlite_explicit_closure_and_restart_durability() -> None:
    # Confirm TaskContinuationLedger no longer defines duplicate __enter__ / __exit__
    tree = ast.parse((ROOT / "aurex" / "gate_quota_continuity.py").read_text(encoding="utf-8"))
    tcl = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TaskContinuationLedger")
    method_names = [n.name for n in tcl.body if isinstance(n, ast.FunctionDef)]
    assert method_names.count("__enter__") == 1
    assert method_names.count("__exit__") == 1

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)

            # 1. aurex/database.py
            db1 = str(tmp / "jobs.db")
            create_job(db1, "job-1", "scan", {"k": "v"})
            record_evidence(db1, "ev-1", "cap-1", "check", _DIGEST_A, "ok")
            assert get_job(db1, "job-1")["id"] == "job-1"
            assert len(list_jobs(db1)) == 1
            assert len(list_evidence(db1)) == 1
            conn1 = get_db(db1)
            conn1.close()
            try:
                conn1.execute("SELECT 1")
                raise AssertionError("Expected ProgrammingError after explicit close()")
            except sqlite3.ProgrammingError:
                pass

            # 2. aurex/auesklis.py
            db2 = str(tmp / "auesklis.db")
            orch = AuesklisOrchestrator(db2)
            c2 = orch._open()
            c2.close()
            try:
                c2.execute("SELECT 1")
                raise AssertionError("Expected ProgrammingError on closed auesklis connection")
            except sqlite3.ProgrammingError:
                pass
            orch.persist_assignment(
                {
                    "task_id": "t-v221",
                    "writer_id": "w-1",
                    "base_sha": "af90d67abc01b72ae56230dae8d9a6837a563757",
                    "generation": 1,
                    "paths": ["aurex/database.py"],
                    "retry": {"max_attempts": 1, "backoff_ms": 100},
                },
                provider="local",
            )
            reopened_orch = AuesklisOrchestrator(db2)
            assert reopened_orch.get_assignment("t-v221", 1)["task_id"] == "t-v221"

            # 3. aurex/gate_knowledge_convergence.py
            db3 = str(tmp / "knowledge.db")
            assert _probe_fts5() is True
            c3, _ = _connect_ledger(db3)
            c3.close()
            try:
                c3.execute("SELECT 1")
                raise AssertionError("Expected ProgrammingError on closed knowledge connection")
            except sqlite3.ProgrammingError:
                pass
            record_knowledge_entry(
                db3,
                entry_id="k-v221",
                tenant_id="tenant-v221",
                scope="audit",
                entry_class="QUALIFIED_LESSON",
                title="Explicit SQLite closure",
                body="Close sqlite3 connections explicitly in finally and __exit__.",
                source_ref="aurex/database.py",
                source_digest=_DIGEST_A,
                source_revision="rev-v221",
                lineage_group="lg-sqlite",
                author_id="author-1",
                reviewer_id="reviewer-2",
                status="QUALIFIED",
                hold_state="APPROVED",
                independent_review="APPROVED",
                owner_approved=True,
                trust_mode="SYNTHETIC_FIXTURE_ONLY",
                now=_NOW,
            )
            pkt = retrieve_knowledge(
                db3,
                query="Explicit SQLite closure",
                tenant_id="tenant-v221",
                scope="audit",
                authorized_scopes=("audit",),
                expected_source_revision="rev-v221",
                now=_NOW,
            )
            assert pkt["match_count"] == 1

            # 4. aurex/relationships/store.py (redirect db_path to temp file)
            import aurex.relationships.store as rel_store

            db4 = tmp / "rel.db"
            with (
                patch.object(rel_store, "db_path", return_value=db4),
                patch.object(rel_store, "validate_storage_mount", return_value=None),
            ):
                rc = rel_store.connect()
                rc.close()
                try:
                    rc.execute("SELECT 1")
                    raise AssertionError("Expected ProgrammingError on closed relationships connection")
                except sqlite3.ProgrammingError:
                    pass
                rel_store.save_projection(
                    "tenant-r",
                    {
                        "dataset_sha256": _DIGEST_A,
                        "objects": [
                            {
                                "object_id": "obj-1",
                                "object_type": "invoice",
                                "attributes": {"amount_usd": "100.00"},
                                "source_sha256": _DIGEST_A,
                            }
                        ],
                        "events": [],
                        "relations": [],
                    },
                )
                reopened = rel_store.read_projection("tenant-r", _DIGEST_A)
                assert len(reopened["objects"]) == 1 and reopened["financial_authority"] == "NONE"

            # 5. aurex/gate_quota_continuity.py (normal + exception exit closure + restart durability)
            db5 = tmp / "ledger.db"
            with TaskContinuationLedger(db5) as ledger:
                ledger.register_task(
                    task_id="task-v221",
                    base_sha="af90d67abc01b72ae56230dae8d9a6837a563757",
                    owner_executor="gemini",
                    lease_id="lease-1",
                    checkpoint_digest=_DIGEST_A,
                    remaining_work=["verify"],
                    acceptance_requirements=["zero_leaks"],
                )
                live_conn = ledger._conn
            try:
                live_conn.execute("SELECT 1")
                raise AssertionError("Expected ProgrammingError after __exit__")
            except sqlite3.ProgrammingError:
                pass

            try:
                with TaskContinuationLedger(db5) as ledger_exc:
                    exc_conn = ledger_exc._conn
                    raise RuntimeError("boom")
            except RuntimeError:
                pass
            try:
                exc_conn.execute("SELECT 1")
                raise AssertionError("Expected ProgrammingError after exception __exit__")
            except sqlite3.ProgrammingError:
                pass

            with TaskContinuationLedger(db5) as reopened_ledger:
                row = reopened_ledger._conn.execute(
                    "SELECT task_id FROM tasks WHERE task_id = ?", ("task-v221",)
                ).fetchone()
                assert row is not None and row["task_id"] == "task-v221"

    res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert res_warns == [], f"Unexpected ResourceWarnings: {res_warns}"


def test_v22_1_dispater_web_allowlist_strictly_three_keys() -> None:
    tree = ast.parse((ROOT / "aurex" / "surface_visual_server.py").read_text(encoding="utf-8"))
    found: set[str] | None = None
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            if isinstance(node.value, ast.Call) and len(node.value.args) == 1 and isinstance(node.value.args[0], ast.Set):
                found = {elt.value for elt in node.value.args[0].elts if isinstance(elt, ast.Constant) and isinstance(elt.value, str)}
    assert found == {"scene-contract.mjs", "imperium-graph-engine.mjs", "renderer-adapter.mjs"}


if __name__ == "__main__":
    tests = [
        ("test_v22_1_unified_workspace_single_scoped_report_and_contract_fixes", test_v22_1_unified_workspace_single_scoped_report_and_contract_fixes),
        ("test_v22_1_unified_workspace_computes_scoped_report_at_most_once", test_v22_1_unified_workspace_computes_scoped_report_at_most_once),
        ("test_v22_1_live_repo_approved_module_manifest_matches_exact", test_v22_1_live_repo_approved_module_manifest_matches_exact),
        ("test_v22_1_manifest_negative_controls_drift_substitution_symlink_vendor", test_v22_1_manifest_negative_controls_drift_substitution_symlink_vendor),
        ("test_v22_1_manifest_negative_controls_malformed_and_tampered", test_v22_1_manifest_negative_controls_malformed_and_tampered),
        ("test_v22_1_sqlite_explicit_closure_and_restart_durability", test_v22_1_sqlite_explicit_closure_and_restart_durability),
        ("test_v22_1_dispater_web_allowlist_strictly_three_keys", test_v22_1_dispater_web_allowlist_strictly_three_keys),
    ]
    t0 = time.perf_counter()
    for name, fn in tests:
        ts = time.perf_counter()
        fn()
        print(f"PASS {name} ({(time.perf_counter() - ts) * 1000:.1f} ms)")
    print(f"SANDBOX_STDLIB_TESTS_PASSED: {len(tests)}/{len(tests)} in {time.perf_counter() - t0:.2f}s")
