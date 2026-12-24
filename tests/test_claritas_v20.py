"""Operation Claritas V20 R2 — Atomic visual routing, guided tours & Purple Redux tests.

Follows ARCHITECTURE.md 4-layer naming (`intake`, `audit`, `gate`, `surface`).
All new V20 Python tests live strictly in this file so the 443 prior test IDs
remain untouched.

Preserves:
- PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD
- GHOST_FINANCIAL_DELTA_USD="0.00" | BROWSER_STATUS=BROWSER_UNOBSERVED
"""

from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from aurex.surface_visual_routing import (
    ALLOWED_PLAYBOOK_IDS,
    ALLOWED_VISUAL_ACTIONS,
    CAPABILITY_PROJECTION_SCHEMA,
    DELL_BENCHMARK_SCHEMA,
    OWNER_TERMINOLOGY,
    VISUAL_ROUTING_SCHEMA,
    WORKSPACE_STATE_SCHEMA,
    build_dell_routing_benchmark_design,
    build_guided_tours,
    build_visual_capability_projection,
    build_visual_routing_bundle,
    build_workspace_state,
    validate_model_playbook_proposal,
    validate_visual_action,
)
from tests.test_gate_url_boundary import SVG_XML_NAMESPACE, assert_no_external_urls

ROOT = Path(__file__).resolve().parents[1]
MAIN_HTML = ROOT / "demo" / "dispater_surface_visual.html"
TEARDOWN_HTML = ROOT / "demo" / "sax_os_3d_teardown.html"

_SYNTH_CORPUS: dict[str, Any] = {
    "company_name": "Basin Ridge Oilfield Services (SYNTHETIC_DEMO)",
    "customers": [{"customer_id": "CUST-01", "name": "Canyon Basin Energy (SYNTH)"}],
    "vendors": [{"vendor_id": "VEND-01", "name": "Iron Bend Rentals"}, {"vendor_id": "VEND-02", "name": "Mesa Ridge Drilling"}],
    "equipment": [
        {"equipment_id": "EQ-PUMP-25", "label": "Frac Pump 2500HP Unit A", "owner_vendor_id": "VEND-01"},
        {"equipment_id": "EQ-VAC-130", "label": "Vacuum Truck 130 BBL", "owner_vendor_id": "VEND-02"},
    ],
    "rate_cards": [
        {"rate_card_id": "RC-PUMP-2026", "service_code": "PUMP-2500", "daily_rate_usd": "1000.00"},
        {"rate_card_id": "RC-DRILL-CONFLICT", "service_code": "DRILL-675", "daily_rate_usd": "1200.00"},
    ],
    "jobs": [
        {"job_id": "JOB-101", "customer_id": "CUST-01", "equipment_id": "EQ-PUMP-25", "rate_card_id": "RC-PUMP-2026", "days": 1},
        {"job_id": "JOB-102", "customer_id": "CUST-01", "equipment_id": "EQ-VAC-130", "rate_card_id": "RC-PUMP-2026", "days": 1},
        {"job_id": "JOB-104", "customer_id": "CUST-01", "equipment_id": "EQ-VAC-130", "rate_card_id": "RC-DRILL-CONFLICT", "days": 1},
    ],
    "field_tickets": [
        {"ticket_id": "FT-101", "is_active": True, "job_id": "JOB-101", "equipment_id": "EQ-PUMP-25", "vendor_id": "VEND-01", "amount_usd": "1000.00", "status": "VERIFIED"},
        {"ticket_id": "FT-102", "is_active": True, "job_id": "JOB-102", "equipment_id": "EQ-VAC-130", "vendor_id": "VEND-02", "amount_usd": "600.00", "status": "VERIFIED"},
        {"ticket_id": "FT-104", "is_active": True, "job_id": "JOB-104", "equipment_id": "EQ-VAC-130", "vendor_id": "VEND-02", "amount_usd": "1350.00", "status": "DISPUTED_RATE"},
    ],
    "invoices": [
        {"invoice_id": "INV-101", "ticket_id": "FT-101", "job_id": "JOB-101", "customer_id": "CUST-01", "amount_usd": "1000.00", "duplicate_of": "", "status": "ISSUED"},
        {"invoice_id": "INV-103", "ticket_id": "FT-103", "job_id": "JOB-103", "customer_id": "CUST-02", "amount_usd": "2000.00", "duplicate_of": "", "status": "ISSUED"},
        {"invoice_id": "INV-104", "ticket_id": "FT-104", "job_id": "JOB-104", "customer_id": "CUST-02", "amount_usd": "1350.00", "duplicate_of": "", "status": "DISPUTED"},
    ],
    "payments": [
        {"payment_id": "PAY-101A", "invoice_id": "INV-101", "amount_usd": "700.00", "kind": "PARTIAL_PAYMENT", "duplicate_of": ""},
    ],
    "credits": [],
    "maintenance_records": [
        {"record_id": "MNT-101", "equipment_id": "EQ-PUMP-25", "status": "OVERDUE", "due_date": "2026-09-15", "summary": "Overdue inspection (SYNTH)"},
    ],
    "certification_events": [
        {"event_id": "CERT-101", "employee_id": "EMP-042", "certification": "H2S_SAFETY", "status": "EXPIRING_SOON", "expiry_date": "2026-12-31", "ingested_date": "2026-10-01"},
    ],
}


@contextmanager
def _local_server(**kwargs: Any):
    from aurex.surface_visual_server import create_visual_server

    server = create_visual_server(port=0, **kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _http(port: int, method: str, path: str) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_v20_capability_projection_derived_without_competing_registry() -> None:
    proj = build_visual_capability_projection()
    assert proj["schema"] == CAPABILITY_PROJECTION_SCHEMA
    assert proj["competing_registry_created"] is False
    assert proj["read_only"] is True
    assert proj["allowed_effects"] == "NONE"
    assert proj["live_inference"] == "HOLD"
    assert proj["financial_authority"] == "NONE"
    assert "design lineage only" in proj["lineage_note"].lower()
    assert proj["capability_count"] == 10
    assert {c["id"] for c in proj["capabilities"]} >= {"networkx", "duckdb", "tesseract", "z3", "joern"}


def test_v20_six_guided_tours_positive_and_disputed_honesty() -> None:
    tours = build_guided_tours(
        _SYNTH_CORPUS,
        operation_id="op-v20",
        diagnostic_ref="diag-v20",
        knowledge_date="2026-10-15",
    )
    assert tuple(tours.keys()) == ALLOWED_PLAYBOOK_IDS
    for pid, tour in tours.items():
        assert tour["status"] == "AVAILABLE", f"{pid} unexpectedly unavailable"
        assert tour["financial_authority"] == "NONE"
        assert tour["ghost_financial_delta_usd"] == "0.00"
        assert tour["confirmed_recovery_usd"] == "0.00"
        assert tour["execution_mode"] == "DETERMINISTIC_OWNER_RUN"
        assert 1 <= len(tour["steps"]) <= 6

    # Missing payment evidence is explicitly distinguished from confirmed unpaid balance
    unpaid = tours["TOUR_UNPAID_INVOICE"]
    assert unpaid["primary_entity_id"] == "INV-103"
    assert unpaid["qualification_state"] == "MISSING_PAYMENT_EVIDENCE_NOT_CONFIRMED_UNPAID"
    assert unpaid["metrics"]["payment_evidence_present"] is False
    assert unpaid["metrics"]["confirmed_unpaid_claim"] is False

    # Unbilled revenue comes strictly from verified unbilled ticket FT-102 ($600.00)
    unbilled = tours["TOUR_MISSING_REVENUE"]
    assert unbilled["primary_entity_id"] == "FT-102"
    assert unbilled["metrics"]["potential_unbilled_usd"] == "600.00"

    # Disputed evidence is never promoted to a verified financial claim
    rate_conflict = tours["TOUR_RATE_CONFLICT"]
    assert rate_conflict["primary_entity_id"] == "FT-104"
    assert rate_conflict["qualification_state"] == "DISPUTED_FOR_EXAMINATION"
    assert rate_conflict["promoted_to_verified_claim"] is False
    assert rate_conflict["metrics"]["variance_usd"] == "150.00"

    assert tours["TOUR_EQUIPMENT_MAINTENANCE"]["primary_entity_id"] == "EQ-PUMP-25"
    assert tours["TOUR_CERTIFICATION"]["primary_entity_id"] == "CERT-101"
    assert tours["TOUR_EVIDENCE_TRACE"]["metrics"]["payment_id"] == "PAY-101A"


def test_v20_guided_tours_abstain_on_empty_or_missing_corpus() -> None:
    empty_tours = build_guided_tours(
        {"customers": [], "field_tickets": [], "invoices": [], "payments": [], "credits": [], "maintenance_records": [], "certification_events": []},
        operation_id="op-empty",
        diagnostic_ref="diag-empty",
    )
    for pid, tour in empty_tours.items():
        assert tour["status"] == "UNAVAILABLE", f"{pid} should abstain on empty corpus"
        assert tour["primary_entity_id"] is None
        assert tour["steps"][0]["action_envelope"]["action"] == "ABSTAIN"

    missing_tours = build_guided_tours(None)
    assert all(t["status"] == "UNAVAILABLE" for t in missing_tours.values())


def test_v20_action_validation_and_negative_security_cases() -> None:
    binding = {
        "operation_id": "op-1",
        "diagnostic_ref": "diag-1",
        "source_revision": "sha256:aaa",
        "projection_revision": "proj-v20",
        "mode": "DETERMINISTIC_OWNER_RUN",
        "knowledge_date": "2026-10-15",
    }
    valid_ids = ["INV-101", "FT-101"]
    base = {
        "action": "FOCUS_ENTITY",
        "params": {"entity_id": "INV-101"},
        **binding,
        "ghost_financial_delta_usd": "0.00",
        "financial_authority": "NONE",
    }
    assert validate_visual_action(base, expected_binding=binding, valid_entity_ids=valid_ids)["accepted"] is True

    # Negative matrix
    negatives = [
        {**base, "action": "RUN_SHELL"},
        {**base, "operation_id": "op-cross"},
        {**base, "diagnostic_ref": "diag-other"},
        {**base, "source_revision": "sha256:old"},
        {**base, "projection_revision": "proj-old"},
        {**base, "mode": "MODEL_PROPOSAL_HOLD"},
        {**base, "knowledge_date": "2026-09-01"},
        {**base, "forged": True},
        {**base, "signature_valid": False},
        {**base, "extra": "forbidden"},
        {**base, "params": {"entity_id": "INV-101", "extra": 1}},
        {**base, "params": {"entity_id": "INV-UNKNOWN"}},
        {**base, "ghost_financial_delta_usd": "10.00"},
        {**base, "financial_authority": "APPROVE"},
    ]
    for bad in negatives:
        assert validate_visual_action(bad, expected_binding=binding, valid_entity_ids=valid_ids)["accepted"] is False

    ws = build_workspace_state(**binding, selected_entity_id="INV-101")
    assert ws["schema"] == WORKSPACE_STATE_SCHEMA
    assert ws["ghost_financial_delta_usd"] == "0.00"
    assert ws["financial_authority"] == "NONE"
    assert ws["live_inference"] == "HOLD"
    assert ws["browser_status"] == "BROWSER_UNOBSERVED"
    assert len(ALLOWED_VISUAL_ACTIONS) == 10


def test_v20_dell_model_contract_and_20_task_benchmark_design() -> None:
    binding = {
        "operation_id": "op-1",
        "diagnostic_ref": "diag-1",
        "source_revision": "sha256:aaa",
        "projection_revision": "proj-v20",
        "mode": "DETERMINISTIC_OWNER_RUN",
        "knowledge_date": "2026-10-15",
    }
    prop = {
        "playbook_id": "TOUR_UNPAID_INVOICE",
        "entity_id": "INV-101",
        **binding,
        "ghost_financial_delta_usd": "0.00",
        "financial_authority": "NONE",
    }
    # Held while live inference is HOLD
    held = validate_model_playbook_proposal(prop, expected_binding=binding, valid_entity_ids=["INV-101"], live_inference_allowed=False)
    assert held["accepted"] is False and held["decision"] == "HOLD" and held["live_inference"] == "HOLD"

    # Multi-step plans, extra fields, injection, and unknown entities rejected
    assert validate_model_playbook_proposal({**prop, "steps": ["a", "b"]}, expected_binding=binding, valid_entity_ids=["INV-101"], live_inference_allowed=True)["accepted"] is False
    assert validate_model_playbook_proposal({**prop, "entity_id": "INV-999"}, expected_binding=binding, valid_entity_ids=["INV-101"], live_inference_allowed=True)["accepted"] is False
    assert validate_model_playbook_proposal({**prop, "playbook_id": "ABSTAIN", "entity_id": None, "abstain_reason": "fetch('https://evil.test')"}, expected_binding=binding, valid_entity_ids=["INV-101"], live_inference_allowed=True)["accepted"] is False

    # Valid abstention
    ab = validate_model_playbook_proposal({"playbook_id": "ABSTAIN", "entity_id": None, "abstain_reason": "MISSING_RECORD", **binding, "ghost_financial_delta_usd": "0.00", "financial_authority": "NONE"}, expected_binding=binding, valid_entity_ids=["INV-101"], live_inference_allowed=False)
    assert ab["accepted"] is True and ab["decision"] == "ABSTAIN"

    bench = build_dell_routing_benchmark_design()
    assert bench["schema"] == DELL_BENCHMARK_SCHEMA
    assert bench["status"] == "DESIGN_ONLY_LIVE_INFERENCE_HOLD"
    assert bench["executed_inference_count"] == 0
    assert bench["task_count"] == 20
    assert bench["positive_task_count"] == 10
    assert bench["abstention_task_count"] == 10


def test_v20_owner_terminology_and_bundle_contract() -> None:
    assert OWNER_TERMINOLOGY["OMNIVISION"] == "Business Overview"
    assert OWNER_TERMINOLOGY["IMPERIUM"] == "Interactive Business Map"
    assert OWNER_TERMINOLOGY["REA"] == "Business Reconstruction"
    assert OWNER_TERMINOLOGY["Ghost Pieces"] == "Proposed Improvements"
    assert OWNER_TERMINOLOGY["Bitemporal Replay"] == "Business History"
    assert OWNER_TERMINOLOGY["XAELI"] == "Ask XAELI"

    bundle = build_visual_routing_bundle(corpus=_SYNTH_CORPUS, requested_tour_id="TOUR_MISSING_REVENUE")
    assert bundle["schema"] == VISUAL_ROUTING_SCHEMA
    assert bundle["execution_mode"] == "DETERMINISTIC_OWNER_RUN"
    assert bundle["model_directed_execution"] == "HOLD"
    assert bundle["selected_tour"]["playbook_id"] == "TOUR_MISSING_REVENUE"
    assert len(bundle["supported_playbooks"]) == 6
    assert bundle["browser_status"] == "BROWSER_UNOBSERVED"


def test_v20_visual_routing_http_endpoint_and_guards() -> None:
    from aurex.surface_visual_server import _API_CSP

    with _local_server() as port:
        code, hdrs, body = _http(port, "GET", "/api/imperium/visual-routing?tour=TOUR_RATE_CONFLICT&as_of=2026-10-15")
        assert code == 200
        assert hdrs["content-security-policy"] == _API_CSP
        data = json.loads(body)
        assert data["schema"] == VISUAL_ROUTING_SCHEMA
        assert data["selected_tour"]["playbook_id"] == "TOUR_RATE_CONFLICT"
        assert data["selected_tour"]["promoted_to_verified_claim"] is False
        assert data["governance_locks"]["financial_authority"] == "NONE"
        assert data["governance_locks"]["live_inference"] == "HOLD"

        # Invalid tour and date rejected with 400
        assert _http(port, "GET", "/api/imperium/visual-routing?tour=TOUR_FAKE")[0] == 400
        assert _http(port, "GET", "/api/imperium/visual-routing?as_of=2026-02-31")[0] == 400

        # POST rejected with 405
        code, hdrs, _ = _http(port, "POST", "/api/imperium/visual-routing")
        assert code == 405
        assert hdrs.get("allow") == "GET"


def test_v20_node_harness_and_html_svg_guard() -> None:
    if shutil.which("node"):
        proc = subprocess.run(
            ["node", str(ROOT / "scripts" / "verify_claritas_v20.mjs")],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, f"V20 Node harness failed:\n{proc.stderr}\n{proc.stdout}"
        data = json.loads(proc.stdout)
        assert data["all_checks_passed"] is True
        assert data["browser_status"] == "BROWSER_UNOBSERVED"
        assert data["live_inference"] == "HOLD"
        assert all(data["checks"].values())

    for path in (MAIN_HTML, TEARDOWN_HTML):
        text = path.read_text(encoding="utf-8")
        assert_no_external_urls(text, path.name)
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function(", "backdrop-filter", "shadowBlur"):
            assert bad not in text, f"Forbidden token {bad!r} in {path.name}"
        if shutil.which("node"):
            for sc in re.findall(r"<script[^>]*>(.*?)</script>", text, re.S | re.I):
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                    tf.write(sc)
                    tp = Path(tf.name)
                try:
                    proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                    assert proc.returncode == 0, f"{path.name} JS syntax error: {proc.stderr}"
                finally:
                    tp.unlink(missing_ok=True)
    main_html = MAIN_HTML.read_text(encoding="utf-8")
    assert SVG_XML_NAMESPACE in main_html
    assert "v20-tour-bar" in main_html
    assert "v20PanelSeq" in main_html
    assert "Ask XAELI" in main_html
