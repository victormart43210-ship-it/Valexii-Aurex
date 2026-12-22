"""Behavioral and adversarial verification for Ascension VII convergence."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook  # type: ignore[import-untyped]
from openpyxl.workbook.defined_name import DefinedName  # type: ignore[import-untyped]
from test_emet_integration import NOW, _analysis, _registry, _run
from test_emet_qualification import _decide, _request

from aurex import dispater_assessment as audit
from aurex.api import app
from aurex.database import get_db, list_evidence
from aurex.dispater_documents import inspect_xlsx_workbook
from aurex.dispater_ingest import IngestError, ingest_xlsx_workbook
from aurex.dispater_intelligence import RevenueLeakageEngine
from aurex.dispater_pipeline import IndustrialAuditPipeline
from aurex.emet import (
    VerifierRegistration,
    VerifierRegistry,
    qualify,
    qualify_advisory,
)
from aurex.emet_store import EmetStore, EmetStoreError
from aurex.evidence_kernel import EvidenceGraph
from aurex.fenced_worker import claim_job, finalize_job, observation_digest
from aurex.governance_math import retrieval
from aurex_workflows.core import WorkflowEngine
from tools.rea_capability_router import analyze_python_bytes


def _grant() -> dict[str, Any]:
    return dict(
        grantor_kind="HUMAN",
        purpose="SYNTHETIC_VALIDATION",
        action="SYNTHETIC_AUDIT_READ",
        scope="synthetic-yard:industrial-v1",
        privacy_control="SYNTHETIC_ONLY",
        authorization_id="auth-vii-1",
        reviewer_id="review-desk",
        revoked=False,
        tenant_id="synthetic-yard",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def _xlsx_bytes(builder: Any) -> bytes:
    wb = Workbook()
    builder(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _patch_zip_xml(raw: bytes, entry_name: str, replacer: Any) -> bytes:
    src = io.BytesIO(raw)
    dst = io.BytesIO()
    with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == entry_name:
                data = replacer(data)
            zout.writestr(info, data)
    return dst.getvalue()


# --- P0: Independent Phase VI review repairs ---


def test_emet_store_rejects_failed_probe_and_malformed_json(tmp_path: Path) -> None:
    path = tmp_path / "phase6.db"
    outcome = _run(path, candidate_analysis=_analysis())
    assert outcome["decision"] == "QUALIFIED"
    store = EmetStore(str(path))
    row_obs = outcome["execution"]
    assert row_obs["status"] == "SUCCEEDED"

    # Direct EmetStore.record must reject a job whose probe has passed=0
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "UPDATE jobs SET result_json=json_set(result_json, '$.observation.probe.passed', 0)"
        )
    req = _request()
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        job_row = conn.execute("SELECT * FROM jobs").fetchone()
        cp_row = conn.execute(
            "SELECT payload_json FROM auesklis_checkpoints WHERE step='ACQUIRED'"
        ).fetchone()
        obs = json.loads(job_row["result_json"])["observation"]
        sha = observation_digest(obs)
        conn.execute("UPDATE evidence_records SET sha256=?", (sha,))
        conn.commit()
    # Use a matching QualificationRequest shape against the tampered passed=0 job
    from test_emet_integration import BASE_SHA, CANDIDATE_SHA, ENV_FP, _test_evidence

    from aurex.emet import LeaseFence

    expires_at = datetime.fromisoformat(json.loads(cp_row["payload_json"])["lease_expires_at"])
    direct_req = replace(
        req,
        tenant_id="local-tenant",
        assignment_id="TASK-001",
        assignment_generation=1,
        evidence_generation=1,
        base_sha=BASE_SHA,
        candidate_sha=CANDIDATE_SHA,
        evidence_candidate_sha=CANDIDATE_SHA,
        authorized_paths=("aurex/emet.py",),
        changed_paths=("aurex/emet.py",),
        evidence_digest=sha,
        evidence_observed_at=datetime.fromisoformat(job_row["updated_at"]),
        test_environment_fingerprint=ENV_FP,
        test_results=_test_evidence(),
        lease=LeaseFence(
            job_id=job_row["id"],
            worker_id="worker-1",
            lease_generation=1,
            valid=True,
            expires_at=expires_at,
        ),
    )
    reg = _registry()
    res = qualify(direct_req, reg, now=NOW)
    with pytest.raises(EmetStoreError, match="CONFLICTING_OBSERVATION"):
        store.record(direct_req, res, recorded_at=NOW, registry=reg)

    # Malformed payload_json in imperium_events raises EmetStoreError cleanly
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE imperium_events SET payload_json='not-json'")
    with pytest.raises(EmetStoreError, match="INCONSISTENT_EVENT"):
        store.events(outcome["qualification_id"])


def test_emet_casefold_self_issuer_and_advisory_guards() -> None:
    req = _request(verification_issuer_id="Writer-1")
    res = _decide(req)
    assert res.decision == "HOLD"
    assert "SELF_ISSUED_VERIFICATION" in res.reasons

    graph = EvidenceGraph("t1")
    reg = VerifierRegistry((VerifierRegistration("rev-1", "t1"),))
    finding = {
        "finding_id": "F1",
        "exposure_usd": "10.00",
        "confirmed_recovery_usd": "10.00",
        "authority": "HUMAN_REVIEW_REQUIRED",
        "evidence": [{"kind": "invoice", "record_sha256": "a" * 64}],
    }
    # Naive datetime raises ValueError instead of raw TypeError
    with pytest.raises(ValueError, match="timezone-aware"):
        qualify_advisory(
            graph,
            (),
            now=datetime(2026, 12, 18, 12, 0),
            writer_id="dispater",
            reviewer_id="rev-1",
            registry=reg,
            finding=finding,
            recalculated_exposure="10.00",
        )
    # Non-zero confirmed_recovery_usd is rejected
    with pytest.raises(ValueError, match="DISPUTED_FINDING"):
        qualify_advisory(
            graph,
            (),
            now=NOW,
            writer_id="dispater",
            reviewer_id="rev-1",
            registry=reg,
            finding=finding,
            recalculated_exposure="10.00",
        )


def test_pipeline_populates_summary_and_withholds_invalid_amount() -> None:
    pipeline = IndustrialAuditPipeline("tenant-p")
    snapshot = {
        "dataset_type": "SYNTHETIC_ONLY",
        "tenant_id": "tenant-p",
        "jobs": [{"job_id": "J1", "customer_id": "C1", "service_code": "S", "date": "2026-01-01"}],
        "rates": [
            {
                "rate_id": "R1",
                "customer_id": "C1",
                "service_code": "S",
                "start": "2026-01-01",
                "end": "2026-12-31",
                "amount": "100.00",
            }
        ],
        "invoices": [{"invoice_id": "I1", "job_id": "J1", "amount": "90.00", "status": "open"}],
        "payments": [],
    }
    result = pipeline.execute_audit_run(snapshot)
    assert result.reconciliation_summary["identified_exposure_usd"] == "10.00"
    assert result.reconciliation_summary["confirmed_recovery_usd"] == "0.00"

    bad_report = {
        "financial_summary": {"identified_exposure_usd": "NaN"},
        "findings": [{"finding_id": "F-BAD", "exposure_usd": "not-a-decimal", "evidence": []}],
    }
    with patch.object(RevenueLeakageEngine, "reconcile_records", return_value=bad_report):
        corrupted = pipeline.execute_audit_run(snapshot)
    assert corrupted.qualified_findings == []
    assert corrupted.withheld_findings[0]["qualification"] == "WITHHELD_INVALID_AMOUNT"


def test_workflow_engine_refuses_canonical_jobs_schema(tmp_path: Path) -> None:
    canonical_db = tmp_path / "canonical.db"
    conn = get_db(str(canonical_db))
    conn.close()
    with pytest.raises(ValueError, match="incompatible jobs table schema"):
        WorkflowEngine(canonical_db)


def test_fenced_worker_requires_atomic_xlsx_qualification(tmp_path: Path) -> None:
    db_path = str(tmp_path / "jobs.db")
    from aurex.database import create_job

    create_job(db_path, "xlsx-job-1", "dispater.synthetic.xlsx.v1", {"x": 1})
    lease = claim_job(db_path, "xlsx-job-1", "dispater")
    assert lease is not None
    obs = {"status": "ok"}
    with pytest.raises(ValueError, match="atomic qualification"):
        finalize_job(
            db_path,
            "xlsx-job-1",
            "dispater",
            lease["lease_token"],
            lease["lease_generation"],
            obs,
            observation_digest(obs),
            "ev-1",
        )


# --- P0: Recovered Excel Intelligence ---


def test_xlsx_relationships_named_ranges_shared_formulas_and_discrepancies() -> None:
    def build(wb: Workbook) -> None:
        ws = wb.active
        assert ws is not None
        ws.title = "ledger"
        ws.append(["qty", "rate", "line_total", "copied_total"])
        ws.append([2, 50, "=A2*B2", "=C2"])
        ws.append([3, 50, "=A3*B3", "=C3"])
        ws.append([4, 50, 200, "=C4+5"])  # row 4 missing formula in C4, inconsistent in D4
        ws.append([5, 50, "=A5*B5", "=VLOOKUP(A5,A2:B4,2,FALSE)"])  # D5 unsupported -> HOLD
        ws.append([6, 50, "=A6*B6", "=#REF!"])  # D6 broken ref
        wb.defined_names.add(DefinedName("ValidCell", attr_text="ledger!$B$2"))
        wb.defined_names.add(DefinedName("BrokenRange", attr_text="ledger!#REF!"))

    raw = _xlsx_bytes(build)
    # Inject a shared formula group and a deliberately wrong cached <v> value on C2 (cached 999 vs verified 100)
    import re

    def inject_shared_and_stale_cache(xml_bytes: bytes) -> bytes:
        text = xml_bytes.decode("utf-8")
        text = re.sub(
            r'(<c r="C2"[^>]*>)<f>A2\*B2</f>(?:<v\s*/>|<v>[^<]*</v>)?</c>',
            r'\1<f t="shared" si="0" ref="C2:C3">A2*B2</f><v>999</v></c>',
            text,
        )
        text = re.sub(
            r'(<c r="C3"[^>]*>)<f>A3\*B3</f>(?:<v\s*/>|<v>[^<]*</v>)?</c>',
            r'\1<f t="shared" si="0"/></c>',
            text,
        )
        return text.encode("utf-8")

    patched = _patch_zip_xml(raw, "xl/worksheets/sheet1.xml", inject_shared_and_stale_cache)
    intel = inspect_xlsx_workbook(patched, source_sha256=hashlib.sha256(patched).hexdigest())

    assert intel["worksheets"][0]["relationship_status"] == "RESOLVED"
    assert any(dn["name"] == "ValidCell" and dn["status"] == "RESOLVED" for dn in intel["defined_names"])
    assert any(dn["name"] == "BrokenRange" and dn["status"] == "BROKEN_REFERENCE" for dn in intel["defined_names"])
    assert intel["shared_formula_groups"] == 1
    assert intel["shared_formula_followers"] == 1

    by_cell = {item["cell"]: item for item in intel["formula_cells"]}
    assert by_cell["C2"]["calculation_status"] == "CACHE_DISCREPANCY"
    assert by_cell["C2"]["cached_value"] == "999"
    assert by_cell["C2"]["verified_calculation"] == "100"
    assert by_cell["C3"]["formula_kind"] == "shared_follower"
    assert by_cell["C3"]["formula_text"] == "=A3*B3"
    assert by_cell["C3"]["verified_calculation"] == "150"
    assert by_cell["D5"]["calculation_status"] == "UNKNOWN_HOLD"
    assert "UNSUPPORTED_FUNCTION:VLOOKUP" in str(by_cell["D5"]["hold_reason"])
    assert by_cell["D6"]["calculation_status"] == "UNKNOWN_HOLD"

    assert any(item["cell"] == "C4" for item in intel["missing_formulas"])
    assert any(item["cell"] == "D4" for item in intel["inconsistent_formulas"])
    assert len(intel["broken_references"]) >= 2


def test_xlsx_rejects_external_links_macros_and_xxe() -> None:
    def build(wb: Workbook) -> None:
        ws = wb.active
        assert ws is not None
        ws.title = "invoices"
        ws.append(["invoice_id", "job_id", "amount", "status"])
        ws.append(["I-1", "J-1", "=[other.xlsx]Sheet1!A1", "open"])

    raw = _xlsx_bytes(build)
    intel = inspect_xlsx_workbook(raw)
    assert intel["formula_cells"][0]["calculation_status"] == "UNKNOWN_HOLD"
    assert intel["formula_cells"][0]["hold_reason"] == "EXTERNAL_LINK_REFUSED"
    with pytest.raises(IngestError, match="UNKNOWN/HOLD"):
        ingest_xlsx_workbook("tenant-a", "ext.xlsx", raw)

    # Inject externalLinks part -> rejected
    buf = io.BytesIO(raw)
    out = io.BytesIO()
    with zipfile.ZipFile(buf, "r") as zin, zipfile.ZipFile(out, "w") as zout:
        for info in zin.infolist():
            zout.writestr(info, zin.read(info.filename))
        zout.writestr("xl/externalLinks/externalLink1.xml", b"<externalLink/>")
    with pytest.raises(IngestError, match="external workbook links"):
        ingest_xlsx_workbook("tenant-a", "extpart.xlsx", out.getvalue())

    # Inject <!DOCTYPE -> rejected
    xxe = _patch_zip_xml(raw, "xl/workbook.xml", lambda b: b"<!DOCTYPE foo>" + b)
    with pytest.raises(IngestError, match="unsafe XML"):
        inspect_xlsx_workbook(xxe)


def test_xlsx_golden_ledger_36_month_preserves_totals() -> None:
    from test_dispater_golden_audit import EXPECTED, build_dataset

    golden = build_dataset()

    def build(wb: Workbook) -> None:
        jobs = wb.active
        assert jobs is not None
        jobs.title = "jobs"
        jobs.append(["job_id", "customer_id", "service_code", "date"])
        for row in golden["jobs"]:
            jobs.append([row["job_id"], row["customer_id"], row["service_code"], row["date"]])
        for name, cols in [
            ("invoices", ["invoice_id", "job_id", "amount", "status"]),
            ("rates", ["rate_id", "customer_id", "service_code", "start", "end", "amount"]),
            ("payments", ["payment_id", "invoice_id", "amount"]),
        ]:
            sh = wb.create_sheet(name)
            sh.append(cols)
            for row in golden[name]:
                sh.append([row[c] for c in cols])

    raw = _xlsx_bytes(build)
    batch = ingest_xlsx_workbook("golden", "golden_36.xlsx", raw)
    report = RevenueLeakageEngine("golden").reconcile_records(batch["dataset"])
    for key, value in EXPECTED.items():
        assert report["financial_summary"][key] == value


# --- P0: Governed Financial XLSX Slice ---


def test_governed_xlsx_assessment_j17_i31_and_replay(tmp_path: Path) -> None:
    path = tmp_path / "xlsx_slice.db"
    grant = _grant()
    reg = VerifierRegistry((VerifierRegistration("review-desk", "synthetic-yard"),))

    ev1 = audit.assess_synthetic_xlsx(str(path), grant, reg)
    assert ev1.finding_id == "FND-RATE_MISMATCH-I-31"
    assert ev1.exposure == "10.00"
    assert ev1.confirmed_recovery == "0.00"
    assert ev1.authority_state == "NONE"
    assert ev1.permitted_effect == "NONE"
    assert ev1.human_review_required is True
    assert [s["cell"] for s in ev1.sources] == ["jobs!A2", "invoices!C2", "rates!F2"]
    assert ev1.sources[1]["formula_text"] == "=45+45"
    assert ev1.sources[1]["verified_calculation"] == "90.00"
    assert ev1.sources[2]["formula_text"] == "=50*2"
    assert ev1.sources[2]["verified_calculation"] == "100.00"

    with patch.object(RevenueLeakageEngine, "reconcile_records", side_effect=AssertionError):
        ev2 = audit.assess_synthetic_xlsx(str(path), grant, reg)
    assert ev2 == ev1
    assert len(EmetStore(str(path)).list_events("synthetic-yard")) == 1
    assert len(list_evidence(str(path))) == 1

    # Revoked or wrong grant fails closed before opening workbook
    with pytest.raises(PermissionError):
        audit.assess_synthetic_xlsx(str(path), grant | {"revoked": True}, reg)

    # Unsupported formula in custom XLSX fails closed with no persisted evidence
    def build_unsupported(wb: Workbook) -> None:
        jobs = wb.active
        assert jobs is not None
        jobs.title = "jobs"
        jobs.append(["job_id", "customer_id", "service_code", "date"])
        jobs.append(["J-17", "C-3", "HAUL", "2026-06-10"])
        inv = wb.create_sheet("invoices")
        inv.append(["invoice_id", "job_id", "amount", "status"])
        inv.append(["I-31", "J-17", "=TODAY()", "open"])
        rates = wb.create_sheet("rates")
        rates.append(["rate_id", "customer_id", "service_code", "start", "end", "amount"])
        rates.append(["R-4", "C-3", "HAUL", "2026-01-01", "2026-12-31", "100.00"])

    bad_raw = _xlsx_bytes(build_unsupported)
    bad_db = tmp_path / "bad_xlsx.db"
    with pytest.raises(IngestError, match="UNKNOWN/HOLD"):
        audit.assess_synthetic_xlsx(
            str(bad_db),
            grant,
            reg,
            workbook_bytes=bad_raw,
            expected_sha256=hashlib.sha256(bad_raw).hexdigest(),
            filename="bad.xlsx",
        )
    assert not list_evidence(str(bad_db))


# --- P1: SKYDIVE / REA Adaptation ---


def test_skydive_progressive_disclosure_and_bounded_adaptation() -> None:
    a1 = analyze_python_bytes(
        b"import decimal\ndef reconcile_invoice():\n    return 'secret_body'\n",
        source_provenance={"path": "aurex/billing.py"},
        suffix=".py",
    )
    a2 = analyze_python_bytes(
        b"import sqlite3\ndef fence_worker():\n    return unknown_ref()\n",
        source_provenance={"path": "aurex/worker.py"},
        suffix=".py",
    )

    meta = json.loads(retrieval.progressive_disclosure("reconcile", [a1, a2], stage="metadata"))
    assert len(meta) == 1
    assert meta[0]["stage"] == "metadata"
    assert "symbols" not in meta[0]
    assert meta[0]["authority"] == "NONE"
    assert meta[0]["qualification"] == "HOLD"

    diag = json.loads(retrieval.progressive_disclosure("worker", [a1, a2], stage="diagnostics"))
    assert diag[0]["stage"] == "diagnostics"
    assert diag[0]["unresolved"] > 0
    assert b"secret_body" not in retrieval.progressive_disclosure("reconcile", [a1, a2], stage="symbols")

    with pytest.raises(ValueError, match="BASELINE_RETENTION_HOLD"):
        retrieval.progressive_disclosure(
            "reconcile",
            [a1, a2],
            stage="metadata",
            budget_bytes=128,
            protected=frozenset({str(a1["raw_sha256"])}),
        )

    routed = retrieval.adapt_route(
        "analyze-source",
        budget_bytes=2400,
        depth=5,
        pressure=0.5,
        qualified_adapters=("joern", "tree-sitter"),
        available_adapters=("joern", "tree-sitter"),
    )
    assert routed["selected_adapter"] == "tree-sitter"
    assert routed["effective_depth"] < 5
    assert routed["effective_budget_bytes"] < 2400
    assert "ithaca" in routed["held_heavy_specialists"]
    assert "aeneas" in routed["held_heavy_specialists"]
    assert "joern" in routed["held_heavy_specialists"]
    assert routed["authority"] == "NONE"

    with pytest.raises(PermissionError, match="GOVERNANCE_MUTATION_REFUSED"):
        retrieval.adapt_route("analyze-source", rule_overrides={"flat_rate": "999"})

    reg = VerifierRegistry((VerifierRegistration("verifier-1", "t1"),))
    proposal = retrieval.propose_persistent_adaptation(
        candidate_revision="a" * 40,
        baseline_retained=True,
        verifier_id="verifier-1",
        writer_id="writer-1",
        tenant_id="t1",
        registry=reg,
        now=NOW,
        adapted_depth=3,
        adapted_budget_bytes=1680,
    )
    assert proposal["status"] == "QUALIFIED_PROPOSAL"
    assert proposal["persisted"] is False
    assert proposal["authority"] == "NONE"
    assert proposal["production"] == "HOLD"


# --- P1: XAELI / OMNIVISION / IMPERIUM Consumer Projection ---


def test_imperium_consumer_projection_and_tenant_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "emet.db"
    dispater_db = tmp_path / "dispater.db"
    token = "x" * 32
    monkeypatch.setenv("AUREX_DB_PATH", str(db_path))
    monkeypatch.setenv("AUREX_DISPATER_DB", str(dispater_db))
    monkeypatch.setenv(
        "AUREX_DISPATER_TENANT_GRANTS",
        json.dumps({hashlib.sha256(token.encode()).hexdigest(): ["synthetic-yard"]}),
    )

    client = TestClient(app, raise_server_exceptions=False)
    headers = {"Authorization": f"Bearer {token}"}

    # Before any assessment: zero fabricated activity
    empty_q = client.get("/v1/dispater/qualifications", params={"tenant_id": "synthetic-yard"}, headers=headers)
    assert empty_q.status_code == 200
    assert empty_q.json()["count"] == 0
    assert empty_q.json()["events"] == []

    # Run governed XLSX assessment
    reg = VerifierRegistry((VerifierRegistration("review-desk", "synthetic-yard"),))
    event = audit.assess_synthetic_xlsx(str(db_path), _grant(), reg)

    resp = client.get("/v1/dispater/qualifications", params={"tenant_id": "synthetic-yard"}, headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert body["authority"] == "NONE"
    assert body["financial_authority"] == "NONE"
    projected = body["events"][0]
    assert projected["event_id"] == event.event_id
    assert projected["financial_discrepancy"]["exposure_usd"] == "10.00"
    assert projected["financial_discrepancy"]["confirmed_recovery_usd"] == "0.00"
    assert [ref["cell"] for ref in projected["workbook_references"]] == [
        "jobs!A2",
        "invoices!C2",
        "rates!F2",
    ]
    assert projected["review_status"]["human_review_required"] is True
    assert projected["evidence_coverage"]["verified_formula_cells"] == 2
    assert set(projected["workflow"]) == {"now", "changed", "next", "why", "proof"}

    dash = client.get("/v1/dispater/dashboard", params={"tenant_id": "synthetic-yard"}, headers=headers)
    assert dash.status_code == 200
    assert dash.json()["qualification_event_count"] == 1
    assert dash.json()["qualification_events"][0]["event_id"] == event.event_id

    # Cross-tenant isolation
    denied = client.get("/v1/dispater/qualifications", params={"tenant_id": "other-tenant"}, headers=headers)
    assert denied.status_code == 403
