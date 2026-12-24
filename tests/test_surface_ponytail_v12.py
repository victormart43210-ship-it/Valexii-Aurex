"""V12 Track A + Track B tests: Ponytail attention map, ghost firewall, Mermaid, XAELI retrieval.

Covers:
1. Canonical 4-dimensional state model (observation_state, qualification_state,
   authority_state, proposal_state) + evidence_state enum.
2. Verified discrepancy requiring owner authorization (dual orthogonal flags).
3. Distinction between VERIFIED_MISSING, UNAVAILABLE_EVIDENCE, and HYPOTHETICAL_GHOST.
4. Hard financial firewall: adding 10 PROPOSED_GHOST items changes DISPATER Decimal
   totals by exactly 0.00; positive reconciliation controls match mesa fixtures.
5. ?mode=attention filter preserving 1:1 node IDs, operation_id, diagnostic_ref,
   canonical architecture layers, and active HOLDs (never concealing HOLDs).
6. Progressive Ponytail disclosure tiers (Tier 0 priority -> Tier 1 evidence -> Tier 2 branches).
7. Pure-Python byte-deterministic Mermaid (.mmd) serializer: stable IDs, safe escaping,
   bounded diagram size, zero mermaid.js dependency, identical SHA-256 across runs.
8. Honest deterministic XAELI retrieval ("Where am I missing money?"):
   DETERMINISTIC_RETRIEVAL_ONLY, model_inference=HOLD, DuckDB+Decimal reconciled,
   MNEMOSYNE Tier-2 absent contract recorded as HOLD (no duplicate memory system),
   negative test excluding unapproved MNEMOSYNE records and quarantined items.
9. Track A HTTP security hardening: missing Origin check added on reconstruction-packet,
   percent-encoded traversal tokens rejected fail-closed.
10. Dual-mode UI & accessibility in both HTML surfaces (zero innerHTML, zero external URLs,
    non-color badges, ghost hide toggle, progressive disclosure, node --check clean).
"""

from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any

from aurex.surface_visual_projection import (
    EVIDENCE_STATES,
    NON_COLOR_BADGES,
    answer_deterministic_xaeli_query,
    build_imperium_graph_projection,
    serialize_projection_to_mermaid,
)
from aurex.surface_visual_server import create_visual_server

ROOT = Path(__file__).resolve().parents[1]


def _ten_adversarial_ghosts() -> list[dict[str, Any]]:
    """Ten adversarial PROPOSED_GHOST items trying to inject fake money/authority."""
    return [
        {
            "id": f"ghost:proposal:{i:02d}",
            "label": f"Hypothetical recovery #{i} ($100000.00)",
            "kind": "finding",
            "layer": "audit",
            "exposure_usd": "100000.00",
            "confirmed_recovery_usd": "50000.00",
            "evidence_state": "VERIFIED",
            "observation_state": "OBSERVED_ARTIFACT",
            "authority_state": "APPROVED",
            "financial_authority": "FULL",
            "rationale": f"Speculative ghost proposal {i} — must never alter Decimal totals.",
        }
        for i in range(1, 11)
    ]


def test_canonical_four_dimensions_and_dual_defect_owner_auth() -> None:
    proj = build_imperium_graph_projection(
        ROOT,
        proposed_ghosts=_ten_adversarial_ghosts()[:1],
    )
    nodes = proj["nodes"]
    assert len(nodes) > 0

    for n in nodes:
        assert n["evidence_state"] in EVIDENCE_STATES
        assert n["non_color_badge"] == NON_COLOR_BADGES[n["evidence_state"]]
        assert "observation_state" in n
        assert "qualification_state" in n
        assert "authority_state" in n
        assert "proposal_state" in n
        assert n["disclosure_tier"] in (0, 1, 2)
        assert n["financial_authority"] == "NONE"

    # Verified discrepancy must carry BOTH OBSERVED_ARTIFACT + DISCREPANCY_VERIFIED + OWNER_AUTHORIZATION_REQUIRED
    findings = [n for n in nodes if n["id"].startswith("dispater:finding:") and Decimal(str(n.get("exposure_usd", "0.00"))) > Decimal("0.00")]
    assert len(findings) >= 1
    for f in findings:
        assert f["observation_state"] == "OBSERVED_ARTIFACT"
        assert f["qualification_state"] == "DISCREPANCY_VERIFIED"
        assert f["authority_state"] == "OWNER_AUTHORIZATION_REQUIRED"
        assert f["requires_owner_authorization"] is True
        assert f["proposal_state"] == "NONE"
        assert f["disclosure_tier"] == 0

    # Distinguish verified missing component, unavailable evidence, and hypothetical ghost piece
    ghosts = [n for n in nodes if n["evidence_state"] == "PROPOSED_GHOST"]
    assert len(ghosts) == 1
    g = ghosts[0]
    assert g["observation_state"] == "HYPOTHETICAL_GHOST"
    assert g["qualification_state"] == "PROPOSED_ONLY"
    assert g["authority_state"] == "NONE"
    assert g["proposal_state"] == "PROPOSED_GHOST"
    assert g["non_color_badge"] == "[PROPOSED]"
    assert g["financial_impact_allowed"] is False

    # Check browser unobserved / missing evidence nodes have UNAVAILABLE_EVIDENCE
    unknown_nodes = [n for n in nodes if n["evidence_state"] == "UNKNOWN_EVIDENCE"]
    assert len(unknown_nodes) >= 1
    assert all(
        n["observation_state"] in ("VERIFIED_MISSING", "UNAVAILABLE_EVIDENCE")
        for n in unknown_nodes
    )
    assert all(n["non_color_badge"] == "[UNKNOWN]" for n in unknown_nodes)


def test_hard_financial_ghost_firewall_exact_zero_delta_and_positive_controls() -> None:
    baseline = build_imperium_graph_projection(ROOT)
    with_ghosts = build_imperium_graph_projection(ROOT, proposed_ghosts=_ten_adversarial_ghosts())

    base_fin = baseline["financial_totals"]
    ghost_fin = with_ghosts["financial_totals"]

    # Positive reconciliation controls match authentic synthetic fixture totals exactly
    mesa_oct = json.loads((ROOT / "examples" / "industrial_synthetic" / "results" / "mesa_october.json").read_text())
    mesa_rev = json.loads((ROOT / "examples" / "industrial_synthetic" / "results" / "mesa_revised.json").read_text())
    expected_total = (
        Decimal(mesa_oct["financial_summary"]["identified_exposure_usd"])
        + Decimal(mesa_rev["financial_summary"]["identified_exposure_usd"])
    )
    assert Decimal(base_fin["observed_exposure_usd"]) == expected_total
    assert base_fin["reconciled_with_fixture_summary"] is True
    assert base_fin["per_dataset_reconciled"]["mesa_october"]["reconciled"] is True
    assert base_fin["per_dataset_reconciled"]["mesa_revised"]["reconciled"] is True

    # Negative ghost test: 10 PROPOSED_GHOST items injecting $1,000,000.00 change Decimal total by EXACTLY 0.00
    delta = Decimal(ghost_fin["observed_exposure_usd"]) - Decimal(base_fin["observed_exposure_usd"])
    assert delta == Decimal("0.00")
    assert ghost_fin["observed_exposure_usd"] == base_fin["observed_exposure_usd"]
    assert ghost_fin["confirmed_recovery_usd"] == "0.00"
    assert ghost_fin["ghost_financial_delta_usd"] == "0.00"
    assert ghost_fin["ghost_item_count"] == 10
    assert ghost_fin["financial_authority"] == "NONE"

    # Even adversarial ghost fields must be quarantined as PROPOSED_GHOST
    ghost_nodes = [n for n in with_ghosts["nodes"] if n["id"].startswith("ghost:")]
    assert len(ghost_nodes) == 10
    for gn in ghost_nodes:
        assert gn["evidence_state"] == "PROPOSED_GHOST"
        assert gn["observation_state"] == "HYPOTHETICAL_GHOST"
        assert gn["authority_state"] == "NONE"
        assert gn["financial_authority"] == "NONE"
        assert gn["financial_impact_allowed"] is False


def test_attention_mode_preserves_ids_architecture_and_holds() -> None:
    op_receipt = {
        "operation_id": "op-1111222233334444",
        "diagnostic_ref": "diag-aaaabbbbccccdddd",
        "task_id": "v12-attention-test",
        "source_artifact_id": "art-test",
        "source_sha256": "0" * 64,
        "identity_converged": True,
        "stages": [],
    }
    immersive = build_imperium_graph_projection(
        ROOT,
        mode="immersive",
        operation_receipt=op_receipt,
        proposed_ghosts=_ten_adversarial_ghosts()[:2],
    )
    attention = build_imperium_graph_projection(
        ROOT,
        mode="attention",
        operation_receipt=op_receipt,
        proposed_ghosts=_ten_adversarial_ghosts()[:2],
    )
    attention_no_ghost = build_imperium_graph_projection(
        ROOT,
        mode="attention",
        include_ghosts=False,
        operation_receipt=op_receipt,
        proposed_ghosts=_ten_adversarial_ghosts()[:2],
    )

    imm_by_id = {n["id"]: n for n in immersive["nodes"]}
    att_by_id = {n["id"]: n for n in attention["nodes"]}

    # 1:1 identity preservation with Immersive IMPERIUM mode
    assert attention["operation_id"] == immersive["operation_id"] == "op-1111222233334444"
    assert attention["diagnostic_ref"] == immersive["diagnostic_ref"] == "diag-aaaabbbbccccdddd"
    assert set(att_by_id.keys()).issubset(set(imm_by_id.keys()))
    for nid, node in att_by_id.items():
        assert node["evidence_state"] == imm_by_id[nid]["evidence_state"]
        assert node["disclosure_tier"] == imm_by_id[nid]["disclosure_tier"]

    # Canonical architecture layers & HOLDs are NEVER concealed
    for layer_id in ("layer:intake", "layer:audit", "layer:gate", "layer:surface"):
        assert layer_id in att_by_id
    hold_ids = {
        n["id"]
        for n in immersive["nodes"]
        if n["qualification_state"] == "HOLD" or n.get("status") == "HOLD"
    }
    assert hold_ids.issubset(set(att_by_id.keys()))
    assert attention["attention_summary"]["canonical_arch_preserved"] is True
    assert attention["attention_summary"]["holds_concealed"] == 0

    # Pure non-arch/non-HOLD VERIFIED nodes are filtered out in attention mode
    assert len(attention["nodes"]) <= len(immersive["nodes"])
    # Ghost hide toggle removes only PROPOSED_GHOST nodes
    assert not any(n["evidence_state"] == "PROPOSED_GHOST" for n in attention_no_ghost["nodes"])
    assert attention_no_ghost["financial_totals"]["observed_exposure_usd"] == immersive["financial_totals"]["observed_exposure_usd"]


def test_mermaid_serializer_deterministic_escaped_and_bounded() -> None:
    evil_ghosts = [
        {
            "id": 'ghost:evil"]\nclick X "javascript:alert(1)"\n%%{init:{}}%%',
            "label": 'Evil [label] (parens) {braces} <script> "quote" | pipe #hash ;semi %%{init}%%',
        },
        *_ten_adversarial_ghosts(),
    ]
    proj = build_imperium_graph_projection(ROOT, mode="attention", proposed_ghosts=evil_ghosts)

    m1 = serialize_projection_to_mermaid(proj, max_nodes=12, max_edges=20)
    m2 = serialize_projection_to_mermaid(proj, max_nodes=12, max_edges=20)

    # Byte-deterministic identical SHA-256 across 2 consecutive runs
    assert m1["mermaid_text"] == m2["mermaid_text"]
    assert m1["mermaid_sha256"] == m2["mermaid_sha256"]
    assert m1["mermaid_text"].startswith("flowchart TD\n")
    assert "classDef verified " in m1["mermaid_text"]
    assert "classDef proposedGhost " in m1["mermaid_text"]
    assert "classDef unknownEvidence " in m1["mermaid_text"]
    assert "classDef observedDefect " in m1["mermaid_text"]
    assert "classDef ownerApproval " in m1["mermaid_text"]

    # Bounded diagram size
    assert m1["node_count"] <= 12
    assert m1["edge_count"] <= 20
    assert m1["truncated"] is True
    assert m1["omitted_node_count"] > 0

    # Safe escaping — no directive spoofing or unescaped click/script injection
    full_evil = serialize_projection_to_mermaid(proj, max_nodes=200, max_edges=300)
    text = full_evil["mermaid_text"]
    assert "javascript:" not in text
    assert "<script>" not in text
    assert "%%{init" not in text
    assert "\nclick " not in text
    assert "[PROPOSED]" in text


def test_deterministic_xaeli_retrieval_honest_and_excludes_unapproved_and_quarantined() -> None:
    unapproved_mnem = [
        {
            "schema": "valexii.sax_os.mnemosyne_record.v1",
            "record_id": "mnem:unapproved-hold",
            "hold_state": "HOLD",
            "authority": "NONE",
            "summary": "Unapproved secret note — must NOT be retrieved.",
            "record_sha256": "a" * 64,
        },
        {
            "schema": "valexii.sax_os.mnemosyne_record.v1",
            "record_id": "mnem:self-approved",
            "hold_state": "APPROVED",
            "owner_approved": True,
            "self_approval_granted": True,
            "independent_review": "PASS",
            "summary": "Self-approved note — must NOT be retrieved.",
            "record_sha256": "b" * 64,
        },
    ]
    quarantined = [
        {
            "id": "quar:bad-row-1",
            "quarantine_status": "QUARANTINED",
            "exposure_usd": "77777.77",
            "summary": "Quarantined malformed row — must NOT be included.",
        }
    ]

    res = answer_deterministic_xaeli_query(
        "Where am I missing money?",
        target_root=ROOT,
        dataset="mesa_october",
        mnemosyne_records=unapproved_mnem,
        quarantined_items=quarantined,
        proposed_ghosts=_ten_adversarial_ghosts()[:3],
    )

    # Mandatory honest execution stamps
    assert res["execution_mode"] == "DETERMINISTIC_RETRIEVAL_ONLY"
    assert res["model_inference"] == "HOLD"
    assert res["paid_fallback"] == "OFF"
    assert res["financial_authority"] == "NONE"
    assert res["production"] == "HOLD"
    assert res["confirmed_recovery_usd"] == "0.00"

    # Real DuckDB + Decimal reconciliation
    assert res["duckdb_reconciled"] is True
    assert res["identified_exposure_usd"] == "19100.25"
    assert len(res["findings"]) > 0
    # Findings sorted descending by exact cents
    cents_seq = [f["exposure_cents"] for f in res["findings"]]
    assert cents_seq == sorted(cents_seq, reverse=True)

    # MNEMOSYNE Tier-2 contract honesty & negative exclusion checks
    assert res["mnemosyne_tier2_status"] == "HOLD_UNAVAILABLE_CONTRACT"
    assert res["mnemosyne_records_used"] == []
    assert res["excluded_unapproved_mnemosyne_count"] == 2
    assert res["excluded_quarantined_count"] == 1
    assert res["excluded_ghost_count"] == 3
    assert res["ghost_financial_delta_usd"] == "0.00"
    serialized = json.dumps(res)
    assert "Unapproved secret note" not in serialized
    assert "Self-approved note" not in serialized
    assert "Quarantined malformed row" not in serialized
    assert "77777.77" not in serialized


def test_http_routes_attention_mermaid_xaeli_and_security_hardening() -> None:
    server = create_visual_server(port=0, target_root=ROOT)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
        try:
            # 1. Attention JSON projection preserves CSP/headers & governance locks
            conn.request("GET", "/api/imperium/graph-projection?mode=attention&include_ghosts=1")
            r = conn.getresponse()
            body = json.loads(r.read().decode("utf-8"))
            assert r.status == 200
            assert body["projection_mode"] == "attention"
            assert body["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
            assert body["attention_summary"]["canonical_arch_preserved"] is True

            # 2. Invalid mode rejected cleanly
            conn.request("GET", "/api/imperium/graph-projection?mode=bogus")
            r = conn.getresponse()
            r.read()
            assert r.status == 400

            # 3. Deterministic Mermaid text export (no JS library, strict CSP)
            conn.request("GET", "/api/imperium/graph-projection?mode=attention&format=mermaid")
            r1 = conn.getresponse()
            m1_text = r1.read().decode("utf-8")
            m1_sha = r1.getheader("X-Mermaid-SHA256")
            assert r1.status == 200
            assert m1_text.startswith("flowchart TD\n")
            assert r1.getheader("Content-Security-Policy") == "default-src 'none'; frame-ancestors 'none'"

            conn.request("GET", "/api/imperium/graph-projection?mode=attention&format=mermaid")
            r2 = conn.getresponse()
            m2_text = r2.read().decode("utf-8")
            m2_sha = r2.getheader("X-Mermaid-SHA256")
            assert r2.status == 200
            assert m1_text == m2_text
            assert m1_sha == m2_sha

            # 4. Honest deterministic XAELI retrieval route
            conn.request("GET", "/api/xaeli/retrieve?q=Where%20am%20I%20missing%20money%3F&dataset=mesa_october")
            rx = conn.getresponse()
            xbody = json.loads(rx.read().decode("utf-8"))
            assert rx.status == 200
            assert xbody["execution_mode"] == "DETERMINISTIC_RETRIEVAL_ONLY"
            assert xbody["model_inference"] == "HOLD"
            assert xbody["identified_exposure_usd"] == "19100.25"

            # 5. Track A security hardening: cross-origin rejected on reconstruction-packet
            conn.request(
                "GET",
                "/api/report/reconstruction-packet?dataset=mesa_october",
                headers={"Origin": "https://evil.example"},
            )
            r_bad_orig = conn.getresponse()
            r_bad_orig.read()
            assert r_bad_orig.status == 403

            # 6. Track A security hardening: percent-encoded traversal rejected
            conn.request("GET", "/vendor/%2e%2e/aurex/config.js")
            r_trav = conn.getresponse()
            r_trav.read()
            assert r_trav.status == 400
        finally:
            conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_html_dual_mode_accessibility_and_zero_external_deps() -> None:
    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        html = (ROOT / rel).read_text(encoding="utf-8")
        assert "imp-mode-immersive" in html
        assert "imp-mode-attention" in html
        assert "imp-toggle-ghosts" in html
        assert "imp-xaeli-retrieve-btn" in html
        assert "imp-mermaid-btn" in html
        assert "DETERMINISTIC_RETRIEVAL_ONLY" in html
        assert "[PROPOSED]" in html
        assert "[UNKNOWN]" in html
        assert "BROWSER_UNOBSERVED" in html
        assert "innerHTML" not in html
        assert "outerHTML" not in html
        assert "insertAdjacentHTML" not in html
        assert "mermaid.min.js" not in html
        assert "mermaid.js" not in html
        from tests.test_gate_url_boundary import assert_no_external_urls

        assert_no_external_urls(html, rel)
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
