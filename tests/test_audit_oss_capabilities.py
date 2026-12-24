"""Tests for the ten-workstream capability lab, sealed HTTP routes, UI safety, and Self-REA diff."""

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

from aurex.audit_oss_capabilities import (
    ALLOWED_CAPABILITY_IDS,
    CAPABILITY_SPECS,
    DEFAULT_SEALED_DIR,
    DUCKDB_QUERY_TEMPLATES,
    GOVERNANCE_LOCKS,
    MAX_GRAPH_NODES,
    load_sealed_capability_detail,
    load_sealed_capability_status,
    render_synthetic_invoice_png,
    resolve_duckdb_query_template,
    run_all_capabilities_and_seal,
    run_capstone_disasm,
    run_duckdb_reconciliation,
    run_highs_allocation,
    run_joern_cpg_query,
    run_networkx_topology,
    run_otel_trace_demo,
    run_sklearn_metrics,
    run_tesseract_ocr,
    run_tree_sitter_probe,
    run_z3_policy_check,
    validate_duckdb_query,
    validate_otel_attributes,
)
from aurex.audit_self_rea_diff import (
    collect_allowlisted_source_inventory,
    diff_self_rea_snapshots,
)
from aurex.surface_visual_server import create_visual_server

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def _local_server(capability_dir: Path | None = None):
    kwargs: dict[str, Any] = {"port": 0}
    if capability_dir is not None:
        kwargs["capability_dir"] = capability_dir
    server = create_visual_server(**kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _http(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def test_ten_capability_specs_ordered_and_governed() -> None:
    assert len(CAPABILITY_SPECS) == 10
    assert [s["order"] for s in CAPABILITY_SPECS] == list(range(1, 11))
    assert ALLOWED_CAPABILITY_IDS == (
        "tree-sitter",
        "networkx",
        "duckdb",
        "z3",
        "highs",
        "tesseract",
        "scikit-learn",
        "capstone",
        "opentelemetry",
        "joern",
    )
    assert GOVERNANCE_LOCKS["PRODUCTION"] == "HOLD"
    assert GOVERNANCE_LOCKS["FINANCIAL_AUTHORITY"] == "NONE"
    assert GOVERNANCE_LOCKS["PERMITTED_EFFECT"] == "NONE"


def test_networkx_active_local_exact_topology_and_negative_guards() -> None:
    res = run_networkx_topology()
    assert res["status"] == "ACTIVE_LOCAL"
    assert res["upstream_executed"] is True
    assert res["license_spdx"] == "BSD-3-Clause"
    obs = res["observed"]
    assert obs["shortest_path"] == ["A", "B", "D"]
    assert obs["path_state"] == "PATH_FOUND"
    assert obs["cycles"] == [["C", "E"]]
    assert obs["isolated_nodes"] == ["Z"]
    assert obs["component_count"] == 2
    assert all(c["passed"] for c in res["negative_checks"])

    # Missing path must be explicit, never fabricated; custom bounded run is VERIFIED_LOCAL (not ACTIVE_LOCAL)
    no_path = run_networkx_topology(
        nodes=["A", "Z"],
        edges=[],
        source="A",
        target="Z",
    )
    assert no_path["status"] == "VERIFIED_LOCAL"
    assert no_path["observed"]["shortest_path"] is None
    assert no_path["observed"]["path_state"] == "NO_PATH_EXPLICIT"

    # Self-loop flagged
    loop = run_networkx_topology(nodes=["A"], edges=[("A", "A")], source="A", target="A")
    assert loop["observed"]["self_loops"] == ["A"]

    # Negative guards
    with pytest.raises(ValueError, match="INVALID_NODE_ID"):
        run_networkx_topology(nodes=["bad node; DROP"], edges=[])
    with pytest.raises(ValueError, match="NODE_CAP_EXCEEDED"):
        run_networkx_topology(nodes=[f"N{i}" for i in range(MAX_GRAPH_NODES + 1)], edges=[])


def test_tesseract_active_local_synthetic_invoice_and_quarantine(tmp_path: Path) -> None:
    res = run_tesseract_ocr()
    assert res["status"] == "ACTIVE_LOCAL"
    assert res["upstream_executed"] is True
    obs = res["observed"]
    assert obs["exact_id_match"] is True
    assert obs["exact_amounts_match"] is True
    assert "INV-2026-0412" in obs["extracted_invoice_ids"]
    assert obs["extracted_amounts_usd"] == ["18375.25", "725.00"]
    assert obs["mean_confidence"] >= 70.0
    assert obs["financial_authority"] == "NONE"
    assert obs["confirmed_recovery_usd"] == "0.00"
    assert obs["ocr_text_is_untrusted_data"] is True
    assert obs["prompt_execution_forbidden"] is True

    # Low-confidence blurred image MUST quarantine as HOLD
    blurred = render_synthetic_invoice_png(
        tmp_path / "blurred.png",
        degrade_low_confidence=True,
    )
    q_res = run_tesseract_ocr(blurred)
    assert q_res["status"] == "HOLD"
    assert q_res["observed"]["quarantined"] is True

    # Non-image payload rejected
    fake_png = tmp_path / "fake.png"
    fake_png.write_bytes(b"NOT_A_REAL_PNG_FILE")
    with pytest.raises(ValueError, match="UNSUPPORTED_OR_INVALID_IMAGE_MAGIC"):
        run_tesseract_ocr(fake_png)

    # Symlink rejected (direct and parent-directory symlink)
    sym = tmp_path / "sym.png"
    sym.symlink_to(blurred)
    with pytest.raises(ValueError, match="SYMLINK_IMAGE_REJECTED"):
        run_tesseract_ocr(sym)

    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    real_png = render_synthetic_invoice_png(real_dir / "ok.png")
    sym_dir = tmp_path / "sym_dir"
    sym_dir.symlink_to(real_dir)
    with pytest.raises(ValueError, match="SYMLINK_IMAGE_REJECTED"):
        run_tesseract_ocr(sym_dir / "ok.png")

    # Path outside allowlisted synthetic roots & traversal rejected
    with pytest.raises(ValueError, match="DISALLOWED_IMAGE_PATH"):
        run_tesseract_ocr(Path("/etc/hosts"))
    with pytest.raises(ValueError, match="PATH_TRAVERSAL_REJECTED"):
        run_tesseract_ocr(tmp_path / ".." / "etc" / "hosts")

    # Happy-path OCR negative checks must not falsely claim unexecuted probes passed
    neg_by_case = {c["case"]: c for c in res["negative_checks"]}
    assert neg_by_case["non_image_rejected"]["status"] == "NOT_RUN"
    assert neg_by_case["non_image_rejected"]["passed"] is None
    assert neg_by_case["symlink_rejected"]["status"] == "NOT_RUN"
    assert neg_by_case["symlink_rejected"]["passed"] is None
    assert neg_by_case["confidence_threshold_checked"]["status"] == "PASS"
    assert neg_by_case["confidence_threshold_checked"]["passed"] is True


def test_absent_upstream_adapters_fail_closed_with_guards() -> None:
    # 01 tree-sitter
    ts_bad = run_tree_sitter_probe(language="ruby")
    assert ts_bad["status"] == "HOLD" and "UNSUPPORTED_LANGUAGE" in ts_bad["reason"]
    ts_big = run_tree_sitter_probe(source_bytes=b"x" * 300_000, language="python")
    assert ts_big["status"] == "HOLD" and "OVERSIZED_SOURCE_REJECTED" in ts_big["reason"]
    ts_res = run_tree_sitter_probe()
    assert ts_res["status"] in ("HOLD", "ACTIVE_LOCAL")
    if not ts_res["upstream_executed"]:
        assert ts_res["status"] == "HOLD"

    # 03 duckdb SQL guards (strict fixed query-ID template allowlist)
    assert resolve_duckdb_query_template("discrepancies_nonzero_v1") == DUCKDB_QUERY_TEMPLATES["discrepancies_nonzero_v1"]
    assert validate_duckdb_query(DUCKDB_QUERY_TEMPLATES["summary_totals_v1"]) == DUCKDB_QUERY_TEMPLATES["summary_totals_v1"]
    with pytest.raises(ValueError, match="UNKNOWN_QUERY_TEMPLATE_ID"):
        resolve_duckdb_query_template("arbitrary_sql")
    for bad_sql in (
        "",
        "DELETE FROM x",
        "SELECT 1; DROP TABLE x",
        "SELECT * FROM synth_ledger",
        "SELECT version() FROM synth_ledger",
        "SELECT current_setting(invoice_id) FROM synth_ledger",
        "SELECT 1 FROM synth_ledger WHERE 1=1",
        "SELECT * FROM read_csv('a.csv')",
        "SELECT * FROM read_csv_auto('/etc/passwd')",
        "SELECT * FROM read_text('/etc/hostname')",
        "SELECT * FROM read_blob('/etc/hostname')",
        "SELECT * FROM glob('/home/*')",
        "SELECT getenv('HOME')",
        "SELECT * FROM parquet_scan('/tmp/x.parquet')",
        "SELECT * FROM 'https://evil.example/x.parquet'",
        "SELECT * FROM 'hf://datasets/x/y.parquet'",
        "SELECT 1 /* comment */",
        "ATTACH 'foo.db'",
        "COPY t TO '/tmp/out.csv'",
        "INSTALL httpfs",
        "LOAD httpfs",
    ):
        with pytest.raises(ValueError):
            validate_duckdb_query(bad_sql)
    ddb = run_duckdb_reconciliation()
    assert ddb["status"] in ("HOLD", "ACTIVE_LOCAL")
    if not ddb["upstream_executed"]:
        assert all(c["status"] == "NOT_RUN" and c["passed"] is None for c in ddb["negative_checks"])

    # 04 z3 timeout guard
    with pytest.raises(ValueError, match="INVALID_SOLVER_TIMEOUT_MS"):
        run_z3_policy_check(timeout_ms=0)
    with pytest.raises(ValueError, match="INVALID_SOLVER_TIMEOUT_MS"):
        run_z3_policy_check(timeout_ms=True)  # type: ignore[arg-type]
    z3r = run_z3_policy_check()
    assert z3r["status"] in ("HOLD", "ACTIVE_LOCAL")

    # 05 highs
    hr = run_highs_allocation()
    assert hr["status"] in ("HOLD", "ACTIVE_LOCAL")

    # 07 scikit-learn label guards
    with pytest.raises(ValueError, match="INVALID_LABELS"):
        run_sklearn_metrics(y_true=[], y_pred=[])
    with pytest.raises(ValueError, match="INVALID_LABELS"):
        run_sklearn_metrics(y_true=[1, 0], y_pred=[1])
    with pytest.raises(ValueError, match="INVALID_BINARY_LABEL"):
        run_sklearn_metrics(y_true=[True], y_pred=[1])  # type: ignore[list-item]
    sk = run_sklearn_metrics()
    assert sk["status"] in ("HOLD", "ACTIVE_LOCAL")

    # 08 capstone guards
    with pytest.raises(ValueError, match="UNSUPPORTED_ARCH"):
        run_capstone_disasm(arch="mips")
    with pytest.raises(ValueError, match="EMPTY_BYTES_REJECTED"):
        run_capstone_disasm(raw_bytes=b"")
    cp = run_capstone_disasm()
    assert cp["status"] in ("HOLD", "ACTIVE_LOCAL")

    # 09 opentelemetry attribute guard (typed enum allowlist + PII/secret rejection)
    assert validate_otel_attributes({"component": "capability_lab", "synthetic": True, "layer": "gate"}) == {
        "component": "capability_lab",
        "synthetic": True,
        "layer": "gate",
    }
    for bad_key in ("api_key", "secret_token", "prompt_text", "customer_id", "ssn", "authorization", "cookie", "session_id", "user.name"):
        with pytest.raises(ValueError, match="FORBIDDEN_TELEMETRY_ATTRIBUTE"):
            validate_otel_attributes({bad_key: "nope"})
    with pytest.raises(ValueError, match="FORBIDDEN_TELEMETRY_VALUE"):
        validate_otel_attributes({"component": "sk-" + "live-ABCDEF0123456789"})
    with pytest.raises(ValueError, match="FORBIDDEN_TELEMETRY_VALUE"):
        validate_otel_attributes({"component": "alice@example.com"})
    with pytest.raises(ValueError, match="FORBIDDEN_TELEMETRY_VALUE"):
        validate_otel_attributes({"component": "123-45-6789"})
    with pytest.raises(ValueError, match="DISALLOWED_TELEMETRY_VALUE"):
        validate_otel_attributes({"component": "arbitrary_text"})
    with pytest.raises(ValueError, match="INVALID_TELEMETRY_TYPE"):
        validate_otel_attributes({"synthetic": 1})
    ot = run_otel_trace_demo()
    assert ot["status"] in ("HOLD", "ACTIVE_LOCAL")

    # 10 joern fails closed without JVM launch; all HOLD adapters report NOT_RUN (never hardcoded passed=True)
    jn = run_joern_cpg_query()
    assert jn["status"] == "HOLD"
    assert jn["upstream_executed"] is False
    assert all(c["status"] == "NOT_RUN" and c["passed"] is None for c in jn["negative_checks"])
    assert jn["observed"]["jvm_launched"] is False
    assert jn["observed"]["docker_launched"] is False
    for absent_res in (ts_res, ddb, z3r, hr, sk, cp, ot, jn):
        if not absent_res["upstream_executed"]:
            assert absent_res["status"] == "HOLD"
            assert all(c["status"] == "NOT_RUN" and c["passed"] is None for c in absent_res["negative_checks"])


def test_sealed_bundle_integrity_and_tamper_rejection(tmp_path: Path) -> None:
    sealed = run_all_capabilities_and_seal(tmp_path)
    assert sealed["total_capabilities"] == 10
    assert sealed["active_local_count"] >= 2  # networkx + tesseract
    verified = load_sealed_capability_status(tmp_path)
    assert verified["seal_state"] == "VERIFIED_SEALED_LOCAL"
    assert verified["integrity_scope"] == "LOCAL_CORRUPTION_DETECTION_ONLY"
    assert verified["authenticity_status"] == "UNVERIFIED_UNKEYED_SELF_DIGEST"

    pinned = load_sealed_capability_status(tmp_path, expected_bundle_sha256=sealed["bundle_sha256"])
    assert pinned["authenticity_status"] == "PINNED_EXTERNAL_DIGEST_MATCH"
    with pytest.raises(ValueError, match="external pin mismatch"):
        load_sealed_capability_status(tmp_path, expected_bundle_sha256="0" * 64)

    nx_detail = load_sealed_capability_detail("networkx", tmp_path)
    assert nx_detail["seal_state"] == "VERIFIED_SEALED_LOCAL"
    assert nx_detail["integrity_scope"] == "LOCAL_CORRUPTION_DETECTION_ONLY"
    assert nx_detail["authenticity_status"] == "UNVERIFIED_UNKEYED_SELF_DIGEST"
    assert nx_detail["status"] == "ACTIVE_LOCAL"

    # Deterministic seal: two consecutive runs produce identical bundle_sha256 & result_sha256
    d2 = tmp_path / "run2"
    sealed2 = run_all_capabilities_and_seal(d2)
    assert sealed2["bundle_sha256"] == sealed["bundle_sha256"]

    # Forge detail JSON with valid self-hash but mismatched against bundle -> cross-binding rejects
    from aurex.audit_oss_capabilities import canonical_digest

    joern_path = tmp_path / "joern.json"
    forged_joern = json.loads(joern_path.read_text("utf-8"))
    forged_joern["status"] = "ACTIVE_LOCAL"
    forged_joern["upstream_executed"] = True
    forged_joern.pop("result_sha256", None)
    forged_joern.pop("elapsed_ms", None)
    forged_joern.pop("runtime_metrics", None)
    forged_joern["result_sha256"] = canonical_digest(forged_joern)
    joern_path.write_text(json.dumps(forged_joern), encoding="utf-8")
    with pytest.raises(ValueError, match="bundle cross-binding mismatch"):
        load_sealed_capability_detail("joern", tmp_path)

    # Tamper with detail JSON -> DISPUTED_CAPABILITY_RESULT
    nx_path = tmp_path / "networkx.json"
    tampered_nx = json.loads(nx_path.read_text("utf-8"))
    tampered_nx["status"] = "HOLD"
    nx_path.write_text(json.dumps(tampered_nx), encoding="utf-8")
    with pytest.raises(ValueError, match="DISPUTED_CAPABILITY_RESULT"):
        load_sealed_capability_detail("networkx", tmp_path)

    # Tamper with bundle status -> DISPUTED_CAPABILITY_BUNDLE
    status_path = tmp_path / "CAPABILITY_STATUS.json"
    tampered = json.loads(status_path.read_text("utf-8"))
    tampered["hold_count"] = 0
    status_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="DISPUTED_CAPABILITY_BUNDLE"):
        load_sealed_capability_status(tmp_path)


def test_capability_http_routes_security_and_tamper_guards(tmp_path: Path) -> None:
    run_all_capabilities_and_seal(tmp_path)
    with _local_server(capability_dir=tmp_path) as port:
        # Valid GET status
        code, hdrs, body = _http(port, "GET", "/api/sax-os/capabilities")
        assert code == 200
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        assert hdrs["cache-control"] == "no-store"
        data = json.loads(body)
        assert data["total_capabilities"] == 10
        assert data["active_local_count"] >= 2
        assert data["seal_state"] == "VERIFIED_SEALED_LOCAL"

        # Valid GET detail
        code, _, body = _http(port, "GET", "/api/sax-os/capabilities/networkx")
        assert code == 200
        assert json.loads(body)["status"] == "ACTIVE_LOCAL"

        # Bad host & origin rejected
        code, _, _ = _http(port, "GET", "/api/sax-os/capabilities", headers={"Host": "evil.example"})
        assert code == 403
        code, _, _ = _http(port, "GET", "/api/sax-os/capabilities", headers={"Origin": "http://evil.example"})
        assert code == 403

        # Unknown & traversal rejected
        code, _, _ = _http(port, "GET", "/api/sax-os/capabilities/unknown-tool")
        assert code == 404
        code, _, _ = _http(port, "GET", "/api/sax-os/capabilities/../secret")
        assert code == 400

        # Non-GET rejected with 405
        for method in ("POST", "PUT", "DELETE"):
            code, hdrs, _ = _http(port, method, "/api/sax-os/capabilities")
            assert code == 405
            assert hdrs.get("allow") == "GET"
            code, hdrs, _ = _http(port, method, "/api/sax-os/capabilities/networkx")
            assert code == 405
            assert hdrs.get("allow") == "GET"


def test_self_rea_diff_detects_changes_explicit_unknowns_and_no_source_leak(tmp_path: Path) -> None:
    # Create tiny synthetic source tree with one valid file and one syntax error
    (tmp_path / "aurex").mkdir()
    (tmp_path / "aurex" / "good.py").write_text("SECRET_SHOULD_NOT_APPEAR = 'tok_xyz'\ndef alpha():\n    return 1\n")
    (tmp_path / "aurex" / "broken.py").write_text("def broken(:\n")
    inv = collect_allowlisted_source_inventory(tmp_path)
    assert inv["file_count"] == 2
    assert len(inv["parse_errors"]) == 1
    assert inv["parse_errors"][0]["observation_class"] == "MISSING_EVIDENCE"

    before = {
        "scene_sha256": "aaa",
        "entities": [{"id": "e1", "label": "one"}],
        "filaments": [],
        "famix_model": {"mse_sha256": "m1", "entities": [{"id": "f1"}], "relations": []},
    }
    after = {
        "scene_sha256": "bbb",
        "entities": [{"id": "e1", "label": "one"}, {"id": "e2", "label": "two"}],
        "filaments": [{"from_id": "e1", "to_id": "e2"}],
        "famix_model": {"mse_sha256": "m2", "entities": [{"id": "f1"}, {"id": "f2"}], "relations": [{}]},
    }
    diff = diff_self_rea_snapshots(before, after, inventory_summary=inv, source_root=tmp_path)
    assert diff["scene_changed"] is True
    assert diff["entities_added"] == ["e2"]
    assert diff["filaments_added"] == ["e1->e2"]
    assert diff["contains_source_text"] is False
    assert diff["contains_secrets"] is False
    assert "SECRET_SHOULD_NOT_APPEAR" not in json.dumps(diff)
    assert "tok_xyz" not in json.dumps(diff)
    assert diff["mnemosyne_learned_record"]["self_approval_granted"] is False
    assert diff["mnemosyne_learned_record"]["independent_review"] == "HOLD"

    # Truncation-displaced module still on disk must NOT be reported in entities_removed
    (tmp_path / "aurex" / "still_here.py").write_text("x = 1\n")
    b_trunc = {"scene_sha256": "a", "scan_truncated": True, "entities": [{"id": "self_rea:mod:audit:aurex/still_here.py"}], "filaments": []}
    a_trunc = {"scene_sha256": "b", "scan_truncated": True, "entities": [], "filaments": []}
    t_diff = diff_self_rea_snapshots(b_trunc, a_trunc, source_root=tmp_path)
    assert t_diff["entities_removed"] == []
    assert t_diff["truncation_displaced"] == ["self_rea:mod:audit:aurex/still_here.py"]


def test_capability_lab_html_wiring_safety_and_node_syntax() -> None:
    assert (DEFAULT_SEALED_DIR / "CAPABILITY_STATUS.json").is_file()
    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        html = (ROOT / rel).read_text(encoding="utf-8")
        assert 'id="btn-caplab"' in html
        assert 'id="caplab-drawer"' in html
        assert "/api/sax-os/capabilities" in html
        assert "innerHTML" not in html
        assert "outerHTML" not in html
        assert "insertAdjacentHTML" not in html
        assert "backdrop-filter" not in html
        assert "shadowBlur" not in html
        from tests.test_gate_url_boundary import assert_no_external_urls
        assert_no_external_urls(html)

        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
        assert len(scripts) >= 1
        if shutil.which("node"):
            for sc in scripts:
                with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as tf:
                    tf.write(sc)
                    tp = Path(tf.name)
                try:
                    proc = subprocess.run(["node", "--check", str(tp)], capture_output=True, text=True, check=False)
                    assert proc.returncode == 0, f"{rel} JS syntax error: {proc.stderr}"
                finally:
                    tp.unlink(missing_ok=True)


def test_detached_ed25519_signature_boundary_honors_authenticity_hold(tmp_path: Path) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    # Without externally controlled trusted public key, detached_signature_status MUST be AUTHENTICITY_HOLD
    hold_status = load_sealed_capability_status(DEFAULT_SEALED_DIR)
    assert hold_status["authenticity_status"] == "UNVERIFIED_UNKEYED_SELF_DIGEST"
    assert hold_status["detached_signature_status"] == "AUTHENTICITY_HOLD"
    assert hold_status["independent_authenticity_verified"] is False

    # Test-only ephemeral keypair verifying signature boundary (never persisted or claimed as independent root)
    priv = Ed25519PrivateKey.generate()
    pub_pem = priv.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    sig_file = tmp_path / "bundle.sig"
    sig_file.write_bytes(priv.sign(hold_status["bundle_sha256"].encode("ascii")))

    ok = load_sealed_capability_status(
        DEFAULT_SEALED_DIR,
        detached_signature_path=sig_file,
        trusted_public_key_pem=pub_pem,
    )
    assert ok["detached_signature_status"] == "VERIFIED_EXTERNAL_DETACHED_SIGNATURE"
    assert ok["independent_authenticity_verified"] is True

    # Corrupted signature MUST raise DISPUTED_CAPABILITY_SIGNATURE
    sig_file.write_bytes(b"\x00" * 64)
    with pytest.raises(ValueError, match="DISPUTED_CAPABILITY_SIGNATURE"):
        load_sealed_capability_status(
            DEFAULT_SEALED_DIR,
            detached_signature_path=sig_file,
            trusted_public_key_pem=pub_pem,
        )
