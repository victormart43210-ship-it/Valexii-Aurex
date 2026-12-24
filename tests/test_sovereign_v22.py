"""Operation Sovereign Convergence V22 — Python regression suite.

Runnable BOTH via pure-stdlib ``python3 tests/test_sovereign_v22.py`` AND
via host ``pytest -q tests/test_sovereign_v22.py``.

Preserves all 463 existing V21 test IDs unchanged.
HARD LOCKS: PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | FINANCIAL_AUTHORITY=NONE |
PAID_FALLBACK=OFF | BROWSER_UNOBSERVED.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import io
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import warnings
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.database import get_db
from aurex.gate_knowledge_convergence import (
    _probe_fts5,
    record_knowledge_entry,
    run_brain_trust_learning_cycle,
)
from aurex.gate_quota_continuity import TaskContinuationLedger
from aurex.surface_visual_routing import (
    CONDUIT_STAGE_ORDER,
    UNIFIED_WORKSPACE_SCHEMA,
    build_unified_workspace_snapshot,
)
from scripts.sovereign_dell_preflight import (
    PINNED_ASSETS,
    RUNTIME_ARCHIVE_SHA256,
    build_execution_receipt,
    build_safe_llama_cli_command,
    extract_verified_llama_runtime,
    run_dell_preflight,
    validate_routing_json_output,
)

SVG_XML_NAMESPACE = "http://www.w3.org/2000/svg"
MAIN_HTML = ROOT / "demo" / "dispater_surface_visual.html"


def _make_company_corpus(company_name: str, *, inv_amt: str, pay_amt: str, unbilled_amt: str, rate_billed: str) -> dict[str, Any]:
    return {
        "company_name": company_name,
        "classification": "SYNTHETIC_DEMO",
        "customers": [{"customer_id": "CUST-01", "name": f"{company_name} Client"}],
        "vendors": [{"vendor_id": "VEND-01", "name": "Apex Supply"}],
        "equipment": [{"equipment_id": "EQ-PUMP-25", "status": "ACTIVE"}],
        "rate_cards": [{"rate_card_id": "RC-01", "hourly_rate_usd": "100.00"}],
        "jobs": [{"job_id": "JOB-101", "customer_id": "CUST-01"}],
        "field_tickets": [
            {
                "ticket_id": "FT-101",
                "job_id": "JOB-101",
                "amount_usd": inv_amt,
                "status": "VERIFIED",
                "currency": "USD",
                "event_date": "2026-10-01",
                "ingested_date": "2026-10-02",
            },
            {
                "ticket_id": "FT-102",
                "job_id": "JOB-101",
                "amount_usd": unbilled_amt,
                "status": "VERIFIED",
                "currency": "USD",
                "event_date": "2026-10-05",
                "ingested_date": "2026-10-06",
            },
            {
                "ticket_id": "FT-104",
                "job_id": "JOB-101",
                "amount_usd": "500.00",
                "status": "DISPUTED_RATE",
                "currency": "USD",
                "rate_card_id": "RC-01",
                "billed_rate_usd": rate_billed,
                "hours": "5",
                "dispute_reason": "RATE_CARD_MISMATCH",
                "event_date": "2026-10-08",
                "ingested_date": "2026-10-09",
            },
        ],
        "invoices": [
            {
                "invoice_id": "INV-101",
                "ticket_id": "FT-101",
                "customer_id": "CUST-01",
                "amount_usd": inv_amt,
                "status": "PARTIALLY_PAID",
                "currency": "USD",
                "event_date": "2026-10-02",
                "ingested_date": "2026-10-03",
            }
        ],
        "payments": [
            {
                "payment_id": "PAY-101A",
                "invoice_id": "INV-101",
                "amount_usd": pay_amt,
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


def test_v22_a1_unified_workspace_single_identity_convergence() -> None:
    corpus = _make_company_corpus("Alpha Field Services", inv_amt="1000.00", pay_amt="600.00", unbilled_amt="250.00", rate_billed="125.00")
    snap = build_unified_workspace_snapshot(
        corpus=corpus,
        target_root=ROOT,
        tenant_id="alpha",
        scope="ops",
        as_of="2026-10-15",
        context_id="financial",
        tour_id="TOUR_UNPAID_INVOICE",
        allow_default_corpus=False,
    )
    assert snap["schema"] == UNIFIED_WORKSPACE_SCHEMA
    assert snap["operation_id"]
    assert snap["diagnostic_ref"]
    assert len(snap["admitted_records_sha256"]) == 64
    assert len(snap["source_snapshot_sha256"]) == 64
    assert len(snap["snapshot_sha256"]) == 64
    assert snap["as_of"] == "2026-10-15"
    assert snap["governance_locks"]["financial_authority"] == "NONE"
    assert snap["governance_locks"]["confirmed_recovery_usd"] == "0.00"
    assert snap["governance_locks"]["ghost_financial_delta_usd"] == "0.00"
    assert snap["governance_locks"]["live_inference"] == "HOLD"
    assert snap["browser_status"] == "BROWSER_UNOBSERVED"

    # 1) Exact Decimal accounting
    cats = snap["subsystems"]["business_reconstruction"]["categories_usd"]
    assert cats["invoiced_revenue_usd"] == "1000.00"
    assert cats["cash_receipts_usd"] == "600.00"
    assert cats["accounts_receivable_usd"] == "400.00"
    assert cats["potential_unbilled_revenue_usd"] == "250.00"
    assert cats["disputed_amounts_usd"] == "500.00"
    assert cats["rate_variance_usd"] == "125.00"
    assert cats["confirmed_recovery_usd"] == "0.00"

    # 2) Graph projection & deterministic Mermaid digest
    gp = snap["subsystems"]["graph_projection"]
    assert len(gp["mermaid_sha256"]) == 64
    assert gp["immersive_node_count"] >= 1

    # 3) Guided Visual Intelligence (V20)
    gvi = snap["subsystems"]["guided_visual_intelligence"]
    assert len(gvi["allowed_actions"]) == 10
    assert len(gvi["allowed_playbooks"]) == 6
    assert gvi["selected_tour_id"] == "TOUR_UNPAID_INVOICE"
    assert gvi["workspace_state"]["operation_id"] == snap["operation_id"]
    assert gvi["workspace_state"]["diagnostic_ref"] == snap["diagnostic_ref"]
    assert gvi["workspace_state"]["knowledge_date"] == "2026-10-15"

    # 4) System Knowledge (V21 read-only)
    know = snap["subsystems"]["system_knowledge"]
    assert know["read_only"] is True
    assert know["financial_authority"] == "NONE"
    assert know["corpus_anchors"]

    # 5) Amelioration ($0.00 ghost delta) + capabilities + dormant models
    aml = snap["subsystems"]["amelioration_and_runtime"]
    assert aml["ghost_financial_delta_usd"] == "0.00"
    assert aml["confirmed_recovery_usd"] == "0.00"
    assert aml["capability_registry_competing"] is False
    assert aml["live_inference"] == "HOLD"
    assert len(aml["dormant_models"]) == 4

    # Deterministic 5-stage conduit digests
    stages = [c["stage"] for c in snap["evidence_conduits"]]
    assert tuple(stages) == CONDUIT_STAGE_ORDER
    assert all(len(c["stage_sha256"]) == 64 for c in snap["evidence_conduits"])


def test_v22_a1_two_company_isolation_and_live_mutation_propagation() -> None:
    alpha = _make_company_corpus("Alpha Energy", inv_amt="1000.00", pay_amt="600.00", unbilled_amt="250.00", rate_billed="125.00")
    beta = _make_company_corpus("Beta Logistics", inv_amt="2400.00", pay_amt="900.00", unbilled_amt="800.00", rate_billed="110.00")

    snap_alpha_1 = build_unified_workspace_snapshot(
        corpus=alpha, target_root=ROOT, tenant_id="alpha", scope="s1", as_of="2026-10-15", allow_default_corpus=False
    )
    snap_beta = build_unified_workspace_snapshot(
        corpus=beta, target_root=ROOT, tenant_id="beta", scope="s2", as_of="2026-10-15", allow_default_corpus=False
    )

    # Zero cross-tenant leakage
    assert snap_alpha_1["company_name"] == "Alpha Energy"
    assert snap_beta["company_name"] == "Beta Logistics"
    assert snap_alpha_1["admitted_records_sha256"] != snap_beta["admitted_records_sha256"]
    assert snap_alpha_1["snapshot_sha256"] != snap_beta["snapshot_sha256"]
    assert snap_alpha_1["subsystems"]["business_reconstruction"]["categories_usd"]["accounts_receivable_usd"] == "400.00"
    assert snap_beta["subsystems"]["business_reconstruction"]["categories_usd"]["accounts_receivable_usd"] == "1500.00"
    alpha_blob = json.dumps(snap_alpha_1["subsystems"]["system_knowledge"]["corpus_anchors"])
    assert "Beta Logistics" not in alpha_blob

    # Mutate ONE admitted record in Alpha (payment 600.00 -> 850.00) and verify atomic propagation
    alpha_mut = json.loads(json.dumps(alpha))
    alpha_mut["payments"][0]["amount_usd"] = "850.00"
    snap_alpha_2 = build_unified_workspace_snapshot(
        corpus=alpha_mut, target_root=ROOT, tenant_id="alpha", scope="s1", as_of="2026-10-15", allow_default_corpus=False
    )
    assert snap_alpha_2["admitted_records_sha256"] != snap_alpha_1["admitted_records_sha256"]
    assert snap_alpha_2["source_snapshot_sha256"] != snap_alpha_1["source_snapshot_sha256"]
    assert snap_alpha_2["snapshot_sha256"] != snap_alpha_1["snapshot_sha256"]
    assert snap_alpha_2["subsystems"]["business_reconstruction"]["categories_usd"]["accounts_receivable_usd"] == "150.00"
    assert snap_alpha_2["subsystems"]["guided_visual_intelligence"]["tours"]["TOUR_UNPAID_INVOICE"]["metrics"]["open_ar_balance_usd"] == "150.00"
    assert snap_alpha_2["subsystems"]["system_knowledge"]["corpus_anchors"][0]["source_digest"] == snap_alpha_2["admitted_records_sha256"]

    # Bitemporal cutoff hides later records strictly
    snap_early = build_unified_workspace_snapshot(
        corpus=alpha, target_root=ROOT, tenant_id="alpha", scope="s1", as_of="2026-10-03", allow_default_corpus=False
    )
    assert snap_early["subsystems"]["business_reconstruction"]["categories_usd"]["cash_receipts_usd"] == "0.00"
    assert snap_early["subsystems"]["business_reconstruction"]["held_future_records"] >= 2


def test_v22_a1_durable_knowledge_read_only_integration() -> None:
    corpus = _make_company_corpus("Gamma Ops", inv_amt="500.00", pay_amt="100.00", unbilled_amt="0.00", rate_billed="100.00")
    with tempfile.TemporaryDirectory() as td:
        db_file = Path(td) / "knowledge.db"
        # Missing DB file must NOT be created by read-only snapshot
        missing_db = Path(td) / "never_create.db"
        snap_missing = build_unified_workspace_snapshot(
            corpus=corpus, target_root=ROOT, db_path=missing_db, tenant_id="gamma", scope="ops", allow_default_corpus=False
        )
        assert not missing_db.exists()
        assert snap_missing["subsystems"]["system_knowledge"]["status"] == "HOLD_NO_DURABLE_STORE"

        # Populated DB: synthetic fixture qualified record appears, cross-tenant hidden
        def _synth_trust(rec: dict[str, Any], sha: str) -> bool:
            return len(sha) == 64

        run_brain_trust_learning_cycle(
            str(db_file),
            cycle_id="cycle-gamma-01",
            tenant_id="gamma",
            scope="ops",
            operation_id="op-g1",
            diagnostic_ref="diag-g1",
            observed_defect="Gamma INV-101 partial payment lesson mismatch",
            failed_attempt="Assumed open balance meant zero payments received",
            proposed_repair="Always reconcile partial payment receipts against invoices before marking open balance unpaid.",
            source_ref="gamma:invoices.csv",
            source_digest=hashlib.sha256(b"gamma-src").hexdigest(),
            source_revision="rev-1",
            lineage_group="lg-gamma-1",
            author_id="author-a",
            reviewer_id="reviewer-b",
            independent_source_roots=("gamma:bank_feed.csv",),
            counterexample_passed=True,
            trust_verifier=_synth_trust,
            trust_mode_label="SYNTHETIC_FIXTURE_ONLY",
        )
        snap_ok = build_unified_workspace_snapshot(
            corpus=corpus,
            target_root=ROOT,
            db_path=db_file,
            tenant_id="gamma",
            scope="ops",
            query="partial payment",
            allow_default_corpus=False,
        )
        assert snap_ok["subsystems"]["system_knowledge"]["eligible_count"] == 1
        snap_other = build_unified_workspace_snapshot(
            corpus=corpus,
            target_root=ROOT,
            db_path=db_file,
            tenant_id="other_tenant",
            scope="ops",
            query="partial payment",
            allow_default_corpus=False,
        )
        assert snap_other["subsystems"]["system_knowledge"]["eligible_count"] == 0


def test_v22_a2_warning_and_handle_leak_hygiene_guards() -> None:
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        assert _probe_fts5() is True
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "hygiene.db"
            conn = get_db(str(db_path))
            conn.close()
            with TaskContinuationLedger(db_path) as ledger:
                assert ledger._conn is not None
        # Confirm get_db fails cleanly on unwritable path without leaving ResourceWarning
        try:
            get_db("/nonexistent_dir_v22_guard/bad.db")
        except sqlite3.OperationalError:
            pass
    res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
    assert len(res_warns) == 0, f"Unexpected ResourceWarning: {res_warns}"


def test_v22_a3_dell_preflight_runner_contract_and_safety() -> None:
    # 1. Non-interactive CLI & Qwen3 non-thinking enforcement
    cmd, prompt = build_safe_llama_cli_command(
        cli_path=Path("/opt/llama/llama-cli"),
        model_path=Path("/models/qwen.gguf"),
        prompt="Pick one tool.",
        threads=2,
        ctx_size=512,
        max_tokens=64,
        disable_thinking=True,
    )
    assert "--single-turn" in cmd
    assert "--no-display-prompt" in cmd
    assert "--temp" in cmd and "0" in cmd
    assert "/no_think" in prompt

    # 2. Thinking-only & ungrounded dollar rejection
    ok_t, _, r_t = validate_routing_json_output("<think>still thinking")
    assert ok_t is False and r_t == "INCOMPLETE_THINKING_OUTPUT"
    ok_u, _, r_u = validate_routing_json_output('{"tool_id":"get_receipt","claim":"Saved $999.00"}')
    assert ok_u is False and r_u.startswith("UNGROUNDED_MONETARY_VALUE")
    ok_g, obj_g, _ = validate_routing_json_output('<think>brief</think>{"tool_id":"get_handoff_receipt"}')
    assert ok_g is True and obj_g == {"tool_id": "get_handoff_receipt"}

    # 3. SHA-256 verification before noexec local extraction (tampered archive rejected!)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        fake_tar = tmp / "llama.tar.gz"
        with tarfile.open(fake_tar, "w:gz") as tf:
            data = b"\x7fELFfake"
            info = tarfile.TarInfo("bin/llama-cli")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        bad_ex = extract_verified_llama_runtime(fake_tar, tmp / "exec_bad", expected_sha256="0" * 64)
        assert bad_ex["ok"] is False and "SHA256_MISMATCH" in bad_ex["error"]

        good_sha = hashlib.sha256(fake_tar.read_bytes()).hexdigest()
        good_ex = extract_verified_llama_runtime(fake_tar, tmp / "exec_good", expected_sha256=good_sha)
        assert good_ex["ok"] is True and good_ex["noexec_bypassed_locally"] is True

        # Traversal tar blocked
        evil_tar = tmp / "evil.tar.gz"
        with tarfile.open(evil_tar, "w:gz") as tf:
            data = b"boom"
            info = tarfile.TarInfo("../escape/llama-cli")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
        evil_sha = hashlib.sha256(evil_tar.read_bytes()).hexdigest()
        try:
            extract_verified_llama_runtime(evil_tar, tmp / "exec_evil", expected_sha256=evil_sha)
            raise AssertionError("Expected ValueError on traversal tar")
        except ValueError as exc:
            assert "TRAVERSAL" in str(exc)

        # 4. Chromebook fail-closed dry-contract mode (RAM < 1280 MiB => models_loaded == 0)
        cb_res = run_dell_preflight(
            model_root=tmp / "missing_usb",
            out_dir=tmp / "out",
            execute_live=True,
            hardware_override={
                "mem_total_mib": 2747,
                "mem_available_mib": 620,
                "free_disk_gib": 4.2,
                "cpu_cores": 2,
                "has_avx2": False,
                "has_sse4_2": True,
                "authorized_browsers": [],
                "ram_gate_passed": False,
                "disk_gate_passed": True,
                "execution_mode": "CHROMEBOOK_FAIL_CLOSED_DRY_CONTRACT",
            },
        )
        assert cb_res["models_loaded"] == 0
        assert cb_res["execution_status"] == "RESOURCE_HOLD_FOR_DELL"
        assert cb_res["live_inference"] == "HOLD"
        assert (tmp / "out" / "DELL_PREFLIGHT_REPORT.json").is_file()
        assert (tmp / "out" / "MODEL_EXECUTION_RECEIPTS.json").is_file()
        assert len(PINNED_ASSETS) == 4
        assert len(RUNTIME_ARCHIVE_SHA256) == 64

    # 5. Receipt schema matches qualify_local_models.verify_signed_model_receipt fields
    rec = build_execution_receipt(
        profile_id="shared_base",
        model_artifact_id="model_1_qwen3_06b_q8_0",
        model_sha256="a" * 64,
        cli_sha256="b" * 64,
        library_bundle_sha256="c" * 64,
        command=["llama-cli", "--single-turn", "-p", "secret"],
        prompt="secret",
        stdout='{"tool_id":"get_handoff_receipt"}',
        exit_status=0,
        elapsed_s=0.42,
        peak_ram_mib=0.0,
        operation_id="op-v22",
        capability_profile="general_structured",
        validation_ok=True,
        validation_reason="VALID_GROUNDED_JSON",
        is_dry_contract=True,
    )
    assert "<REDACTED_PROMPT>" in rec["command"]
    assert len(rec["receipt_sha256"]) == 64
    assert rec["inference_observed"] is False


def test_v22_b_node_harnesses_and_html_guards() -> None:
    if not shutil.which("node"):
        return
    html_text = MAIN_HTML.read_text(encoding="utf-8")
    assert SVG_XML_NAMESPACE in html_text
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function(", "backdrop-filter", "shadowBlur"):
        assert bad not in html_text, f"Forbidden token {bad!r} in HTML"

    # Syntax check inline scripts
    for sc in re.findall(r"<script[^>]*>(.*?)</script>", html_text, re.S | re.I):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
            tf.write(sc)
            tp = Path(tf.name)
        try:
            proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
            assert proc.returncode == 0, f"JS syntax error: {proc.stderr}"
        finally:
            tp.unlink(missing_ok=True)

    # V18/V19/V20 Node harnesses already execute in their own preserved test modules;
    # run only the V22 sovereign harness here to avoid duplicate ~50s V18 timeouts.
    proc = subprocess.run(
        ["node", str(ROOT / "scripts" / "verify_sovereign_v22.mjs")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"verify_sovereign_v22.mjs failed:\n{proc.stderr}\n{proc.stdout}"
    data = json.loads(proc.stdout)
    assert data.get("all_checks_passed") is True
    assert data.get("browser_status") == "BROWSER_UNOBSERVED"


def test_v22_host_only_unified_workspace_http_route_and_guards() -> None:
    if importlib.util.find_spec("openpyxl") is None:
        try:
            import pytest

            pytest.skip("openpyxl unavailable in stdlib sandbox (host-only HTTP test)")
        except ImportError:
            return
    from aurex.surface_visual_server import _API_CSP, create_visual_server

    @contextmanager
    def _srv():
        server = create_visual_server(port=0)
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            server.server_close()
            t.join(timeout=5)

    def _req(port: int, method: str, path: str) -> tuple[int, dict[str, str], str]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        try:
            conn.request(method, path)
            r = conn.getresponse()
            body = r.read().decode("utf-8", errors="replace")
            return r.status, {k.lower(): v for k, v in r.getheaders()}, body
        finally:
            conn.close()

    with _srv() as port:
        code, hdrs, body = _req(port, "GET", "/api/imperium/unified-workspace?as_of=2026-10-15&context=financial&tour=TOUR_UNPAID_INVOICE&q=INV")
        assert code == 200
        assert hdrs["content-security-policy"] == _API_CSP
        data = json.loads(body)
        assert data["schema"] == UNIFIED_WORKSPACE_SCHEMA
        assert data["tenant_id"] == "default"
        assert data["as_of"] == "2026-10-15"
        assert len(data["admitted_records_sha256"]) == 64
        assert data["governance_locks"]["financial_authority"] == "NONE"
        assert data["governance_locks"]["confirmed_recovery_usd"] == "0.00"
        assert data["governance_locks"]["ghost_financial_delta_usd"] == "0.00"
        assert data["browser_status"] == "BROWSER_UNOBSERVED"

        # Cross-subsystem identity and exact Decimal conservation
        from decimal import Decimal

        gvi = data["subsystems"]["guided_visual_intelligence"]
        assert gvi["workspace_state"]["operation_id"] == data["operation_id"]
        assert gvi["workspace_state"]["diagnostic_ref"] == data["diagnostic_ref"]
        assert gvi["workspace_state"]["knowledge_date"] == data["as_of"]
        assert gvi["workspace_state"]["tenant_id"] == data["tenant_id"]
        assert gvi["selected_tour_id"] == "TOUR_UNPAID_INVOICE"
        assert data["subsystems"]["system_knowledge"]["corpus_anchors"][0]["source_digest"] == data["admitted_records_sha256"]
        cats = data["subsystems"]["business_reconstruction"]["categories_usd"]
        per_inv = data["subsystems"]["business_reconstruction"]["per_invoice_balances"]
        assert sum((Decimal(r["invoice_amount_usd"]) for r in per_inv), Decimal("0.00")) == Decimal(cats["invoiced_revenue_usd"])
        assert sum((Decimal(r["balance_usd"]) for r in per_inv), Decimal("0.00")) == Decimal(cats["accounts_receivable_usd"])
        assert Decimal(cats["confirmed_recovery_usd"]) == Decimal("0.00")

        # Invalid params rejected with 400
        assert _req(port, "GET", "/api/imperium/unified-workspace?as_of=bad-date")[0] == 400
        assert _req(port, "GET", "/api/imperium/unified-workspace?context=bogus")[0] == 400
        assert _req(port, "GET", "/api/imperium/unified-workspace?tour=UNKNOWN_TOUR")[0] == 400

        # POST rejected with 405
        code_post, hdrs_post, _ = _req(port, "POST", "/api/imperium/unified-workspace")
        assert code_post == 405
        assert hdrs_post.get("allow") == "GET"


if __name__ == "__main__":
    tests = [
        ("test_v22_a1_unified_workspace_single_identity_convergence", test_v22_a1_unified_workspace_single_identity_convergence),
        ("test_v22_a1_two_company_isolation_and_live_mutation_propagation", test_v22_a1_two_company_isolation_and_live_mutation_propagation),
        ("test_v22_a1_durable_knowledge_read_only_integration", test_v22_a1_durable_knowledge_read_only_integration),
        ("test_v22_a2_warning_and_handle_leak_hygiene_guards", test_v22_a2_warning_and_handle_leak_hygiene_guards),
        ("test_v22_a3_dell_preflight_runner_contract_and_safety", test_v22_a3_dell_preflight_runner_contract_and_safety),
        ("test_v22_b_node_harnesses_and_html_guards", test_v22_b_node_harnesses_and_html_guards),
    ]
    t0 = time.perf_counter()
    for name, fn in tests:
        ts = time.perf_counter()
        fn()
        print(f"PASS {name} ({(time.perf_counter() - ts) * 1000:.1f} ms)")
    total = time.perf_counter() - t0
    print(f"SANDBOX_STDLIB_TESTS_PASSED: {len(tests)}/{len(tests)} in {total:.2f}s (host-only HTTP test requires openpyxl+pytest)")
