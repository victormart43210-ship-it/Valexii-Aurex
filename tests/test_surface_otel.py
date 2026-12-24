"""Tests for bounded local OpenTelemetry SDK integration and IMPERIUM telemetry route."""

from __future__ import annotations

import http.client
import json
import threading
from contextlib import contextmanager

import pytest

from aurex.audit_duckdb_reconcile import reconcile_fixture_with_duckdb
from aurex.surface_otel import (
    LocalOTelCollector,
    MAX_OTEL_SPANS,
    OTelGovernanceError,
    assert_exporter_allowed,
    load_otel_projection,
    validate_typed_otel_attributes,
    write_otel_projection,
)
from aurex.surface_visual_server import create_visual_server


@contextmanager
def _local_server(**kwargs):
    server = create_visual_server(port=0, **kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_otel_captures_auesklis_and_dispater_spans_bounded() -> None:
    collector = LocalOTelCollector(max_spans=4)
    try:
        collector.record_auesklis_handoff(
            {"job_state": "SUCCEEDED", "checkpoint_count": 5, "authority": "NONE"}
        )
        recon = reconcile_fixture_with_duckdb("mesa_october", query_id="fixture_totals_v1")
        collector.record_dispater_reconciliation(recon)
        with pytest.raises(RuntimeError, match="boom"):
            with collector.span(
                "synthetic.fail",
                attributes={"component": "surface_server", "layer": "surface", "product": "VALEXII", "operation": "synthetic.fail", "status": "ERROR", "synthetic": True},
            ):
                raise RuntimeError("boom")
        # Push past bound to verify FIFO drop counter
        for _ in range(3):
            with collector.span(
                "synthetic.ok",
                attributes={"component": "imperium", "layer": "surface", "product": "VALEXII", "operation": "synthetic.ok", "status": "OK", "synthetic": True},
            ):
                pass
        snap = collector.snapshot()
        assert snap["upstream_executed"] is True
        assert snap["network_exporter"] is False
        assert snap["exporter_kind"] == "in_memory_bounded"
        assert snap["span_count"] == 4
        assert snap["dropped_spans"] == 2
        assert snap["max_spans"] == 4
        assert snap["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
        assert all(len(s["trace_id"]) == 32 and len(s["span_id"]) == 16 for s in snap["spans"])
    finally:
        collector.shutdown()


def test_otel_rejects_secrets_pii_external_exporters_and_authority_escalation() -> None:
    with pytest.raises(OTelGovernanceError, match="EXTERNAL_EXPORTER_FORBIDDEN"):
        assert_exporter_allowed("otlp_http")
    with pytest.raises(OTelGovernanceError, match="EXTERNAL_EXPORTER_FORBIDDEN"):
        LocalOTelCollector(exporter_kind="otlp_grpc")
    with pytest.raises(OTelGovernanceError, match="INVALID_SPAN_CAP"):
        LocalOTelCollector(max_spans=MAX_OTEL_SPANS + 1)

    for bad_key in ("api_key", "secret", "prompt", "customer_email", "password", "auth_token", "ssn"):
        with pytest.raises(OTelGovernanceError, match="FORBIDDEN_TELEMETRY_ATTRIBUTE"):
            validate_typed_otel_attributes({bad_key: "x"})
    with pytest.raises(OTelGovernanceError, match="FORBIDDEN_TELEMETRY_VALUE"):
        validate_typed_otel_attributes({"component": "sk-" + "live-1234567890abcdef"})
    with pytest.raises(OTelGovernanceError, match="DISALLOWED_TELEMETRY_VALUE"):
        validate_typed_otel_attributes({"component": "arbitrary_component"})
    with pytest.raises(OTelGovernanceError, match="INVALID_TELEMETRY_TYPE"):
        validate_typed_otel_attributes({"finding_count": True})

    collector = LocalOTelCollector()
    try:
        with pytest.raises(OTelGovernanceError, match="AUTHORITY_VIOLATION"):
            collector.record_dispater_reconciliation({"financial_authority": "GRANTED"})
        with pytest.raises(OTelGovernanceError, match="AUTHORITY_VIOLATION"):
            collector.record_auesklis_handoff({"authority": "GRANTED"})
    finally:
        collector.shutdown()


def test_imperium_otel_summary_http_route_security() -> None:
    with _local_server() as port:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", "/api/imperium/otel-summary")
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            assert resp.status == 200
            assert hdrs["x-content-type-options"] == "nosniff"
            assert "default-src 'none'" in hdrs["content-security-policy"]
            data = json.loads(body)
            assert data["network_exporter"] is False
            assert data["governance_locks"]["PRODUCTION"] == "HOLD"
            assert data["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"

            conn.request("POST", "/api/imperium/otel-summary")
            r2 = conn.getresponse()
            r2.read()
            assert r2.status == 405
        finally:
            conn.close()


def test_imperium_otel_shared_collector_and_projection_live_wiring(tmp_path) -> None:
    collector = LocalOTelCollector(max_spans=8)
    try:
        recon = reconcile_fixture_with_duckdb("mesa_october", query_id="fixture_totals_v1")
        collector.record_dispater_reconciliation(recon)
        collector.record_auesklis_handoff(
            {"job_state": "SUCCEEDED", "checkpoint_count": 3, "authority": "NONE"}
        )

        # 1. Shared in-process collector visible via HTTP route
        with _local_server(otel_collector=collector, otel_scope_id="scope-demo") as port:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", "/api/imperium/otel-summary")
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                assert resp.status == 200
                assert data["source_mode"] == "SHARED_IN_PROCESS_COLLECTOR"
                assert data["scope_id"] == "scope-demo"
                assert data["upstream_executed"] is True
                assert data["span_count"] == 2
                assert data["spans_by_component"] == {"auesklis": 1, "dispater": 1}
                assert data["network_exporter"] is False
                assert data["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
            finally:
                conn.close()

        # 2. Cross-process bounded projection file visible via HTTP route
        proj_path = tmp_path / "otel_proj.json"
        sealed = write_otel_projection(collector, proj_path, scope_id="tenant-a")
        assert len(sealed["projection_sha256"]) == 64

        with _local_server(otel_projection_path=proj_path, otel_scope_id="tenant-a") as port:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", "/api/imperium/otel-summary")
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                assert resp.status == 200
                assert data["source_mode"] == "BOUNDED_LOCAL_PROJECTION"
                assert data["scope_id"] == "tenant-a"
                assert data["span_count"] == 2
                assert data["projection_sha256"] == sealed["projection_sha256"]
                assert data["integrity_scope"] == "LOCAL_CORRUPTION_DETECTION_ONLY"
            finally:
                conn.close()

        # 3. Scope isolation mismatch rejected fail-closed (HTTP 403)
        with _local_server(otel_projection_path=proj_path, otel_scope_id="tenant-b") as port:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", "/api/imperium/otel-summary")
                resp = conn.getresponse()
                err = json.loads(resp.read().decode("utf-8"))
                assert resp.status == 403
                assert err["error"] == "TELEMETRY_SCOPE_MISMATCH"
            finally:
                conn.close()

        # 4. Symlink projection path rejected
        sym_proj = tmp_path / "sym_proj.json"
        sym_proj.symlink_to(proj_path)
        with pytest.raises(OTelGovernanceError, match="UNSAFE_PROJECTION_PATH"):
            load_otel_projection(sym_proj)

        # 5. Tampered projection rejected (HTTP 409)
        tampered = json.loads(proj_path.read_text(encoding="utf-8"))
        tampered["dropped_spans"] = 999
        proj_path.write_text(json.dumps(tampered), encoding="utf-8")
        with _local_server(otel_projection_path=proj_path, otel_scope_id="tenant-a") as port:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                conn.request("GET", "/api/imperium/otel-summary")
                resp = conn.getresponse()
                err = json.loads(resp.read().decode("utf-8"))
                assert resp.status == 409
                assert err["error"] == "PROJECTION_TAMPER_DETECTED"
            finally:
                conn.close()

        # 6. Secret/forbidden key inside forged re-sealed projection rejected
        import hashlib
        forged_core = json.loads(json.dumps({k: v for k, v in tampered.items() if k != "projection_sha256"}))
        forged_core["dropped_spans"] = 0
        forged_core["spans"][0]["attributes"]["prompt"] = "secret prompt leak"
        forged_core["projection_sha256"] = hashlib.sha256(
            json.dumps(forged_core, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        proj_path.write_text(json.dumps(forged_core), encoding="utf-8")
        with pytest.raises(OTelGovernanceError, match="FORBIDDEN_TELEMETRY_ATTRIBUTE"):
            load_otel_projection(proj_path, expected_scope_id="tenant-a")
    finally:
        collector.shutdown()
