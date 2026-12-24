"""Phase 14 tests for SAX.OS XAELI adapter, context engine, REA registry, server routes & portable build.

Mock transports in this module are strictly for deterministic unit/contract verification
and never substitute for actual model inference.
"""

from __future__ import annotations

import http.client
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from aurex.audit_rea_registry import build_registry, inspect_authorized
from aurex.surface_visual_server import create_visual_server
from aurex.surface_xaeli_adapter import (
    ModelState,
    XaeliAdapterError,
    XaeliModelAdapter,
    validate_endpoint_url,
    validate_model_id,
)
from aurex.surface_xaeli_context import (
    resolve_scene_context,
    validate_proposed_action,
    validate_xaeli_response,
)

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def _local_server(adapter: XaeliModelAdapter | None = None):
    server = create_visual_server(port=0, xaeli_adapter=adapter)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _req(
    port: int,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    hdrs = dict(headers or {})
    raw: bytes | None = None
    if isinstance(body, dict):
        raw = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, bytes):
        raw = body
    try:
        conn.request(method, path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read().decode("utf-8", errors="replace")
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, data
    finally:
        conn.close()


def _make_mock_adapter(
    responder,
    *,
    tmp_path: Path,
    model_id: str = "mock-llama-test",
    qualify: bool = True,
) -> XaeliModelAdapter:
    adapter = XaeliModelAdapter(
        models_dir=tmp_path,
        default_model_id=model_id,
        default_backend="llama.cpp",
        transport=responder,
    )
    if qualify:
        adapter.probe_model(model_id)
    return adapter


def test_ssrf_arbitrary_url_and_invalid_model_id_rejected() -> None:
    for bad_url in (
        "http://example.com:8080",
        "https://8.8.8.8:8080",
        "http://169.254.169.254:8080",
        "http://0.0.0.0:8080",
        "http://192.168.1.50:8080",  # private LAN rejected when allow_private_lan=False
        "http://user:pass@127.0.0.1:8080",
        "http://127.0.0.1:8080?x=1",
        "http://127.0.0.1:8080/evil/path",
        "file:///etc/passwd",
        "http://127.0.0.1:80",  # privileged port rejected
        "http://localhost:8080",  # hostname rejected (literal IP required)
    ):
        with pytest.raises(XaeliAdapterError):
            validate_endpoint_url(bad_url)

    assert validate_endpoint_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert validate_endpoint_url("http://[::1]:11434") == "http://[::1]:11434"
    assert (
        validate_endpoint_url(
            "http://192.168.1.50:8080/v1",
            allow_private_lan=True,
            private_allowlist=frozenset({"http://192.168.1.50:8080"}),
        )
        == "http://192.168.1.50:8080"
    )
    with pytest.raises(XaeliAdapterError):
        validate_endpoint_url(
            "http://192.168.1.99:8080",
            allow_private_lan=True,
            private_allowlist=frozenset({"http://192.168.1.50:8080"}),
        )

    for bad_id in ("../secret.gguf", "/etc/passwd", "~/model.gguf", "bad;rm -rf /", "a\\b"):
        with pytest.raises(XaeliAdapterError):
            validate_model_id(bad_id)


def test_unavailable_runtime_unqualified_and_resource_hold(tmp_path: Path) -> None:
    # 1. Unavailable runtime (no endpoint, no transport)
    empty_adapter = XaeliModelAdapter(models_dir=tmp_path)
    st = empty_adapter.status()
    assert st["state"] == ModelState.NOT_CONFIGURED.value
    assert st["live_inference"] == "HOLD"
    assert st["paid_fallback"] == "OFF"
    assert st["financial_authority"] == "NONE"

    # 2. Unqualified model (selected but never probed)
    def ok_transport(_b, _m, _p, _t, _c):
        return (
            json.dumps(
                {
                    "answer": "READY",
                    "observations": [],
                    "inferences": [],
                    "uncertainties": [],
                    "recommendations": [],
                    "evidence_references": [],
                    "proposed_interface_actions": [],
                }
            ),
            10,
            12,
        )

    unqual = _make_mock_adapter(ok_transport, tmp_path=tmp_path, qualify=False)
    assert unqual.status()["state"] == ModelState.DISCONNECTED.value
    with pytest.raises(XaeliAdapterError) as exc_unq:
        unqual.infer(prompt="hi", request_id="r-unq")
    assert exc_unq.value.code == "MODEL_UNQUALIFIED"

    # 3. Resource exhaustion triggers RESOURCE_HOLD (simulate oversized GGUF header)
    fake_gguf = tmp_path / "huge.gguf"
    with fake_gguf.open("wb") as fh:
        fh.write(b"GGUF")
        fh.write((3).to_bytes(4, "little"))
        fh.write((1).to_bytes(8, "little"))
        fh.write((0).to_bytes(8, "little"))
        fh.truncate(16 * 1024 * 1024 * 1024)  # sparse 16 GiB file
    rh_adapter = XaeliModelAdapter(models_dir=tmp_path)
    models = {m["model_id"]: m for m in rh_adapter.list_models()}
    assert models["huge.gguf"]["state"] == ModelState.RESOURCE_HOLD.value
    with pytest.raises(XaeliAdapterError) as exc_rh:
        rh_adapter.handle_action("load", "huge.gguf")
    assert exc_rh.value.code == "RESOURCE_HOLD"


def test_cancellation_timeout_and_single_flight_busy(tmp_path: Path) -> None:
    started = threading.Event()

    def slow_transport(_b, _m, _p, _t, cancel_event):
        started.set()
        for _ in range(50):
            if cancel_event.is_set():
                raise XaeliAdapterError("CANCELLED", "cancelled", status_code=499)
            time.sleep(0.02)
        return ("too late", 1, 1)

    adapter = _make_mock_adapter(slow_transport, tmp_path=tmp_path, qualify=False)
    # Mark ready explicitly for cancellation/concurrency contract check
    adapter._models["mock-llama-test"].qualified = True
    adapter._models["mock-llama-test"].state = ModelState.READY

    err_holder: list[XaeliAdapterError] = []

    def worker():
        try:
            adapter.infer(prompt="test cancel", request_id="req-slow")
        except XaeliAdapterError as exc:
            err_holder.append(exc)

    th = threading.Thread(target=worker)
    th.start()
    assert started.wait(timeout=2.0)

    # Single-flight mutex returns BUSY for concurrent request
    with pytest.raises(XaeliAdapterError) as exc_busy:
        adapter.infer(prompt="second", request_id="req-second")
    assert exc_busy.value.code == "BUSY"

    cancel_res = adapter.cancel("req-slow")
    assert cancel_res["cancelled"] is True
    th.join(timeout=3.0)
    assert err_holder and err_holder[0].code == "CANCELLED"


def test_context_validation_invented_refs_prompt_injection_and_actions() -> None:
    ctx_oct = resolve_scene_context(workspace="dispater", dataset="mesa_october")
    assert ctx_oct["financial_summary"]["identified_exposure_usd"] == "18375.25"
    assert ctx_oct["financial_summary"]["outstanding_receivables_usd"] == "725.00"
    assert ctx_oct["financial_summary"]["confirmed_recovery_usd"] == "0.00"

    ctx_rev = resolve_scene_context(workspace="dispater", dataset="mesa_revised")
    assert ctx_rev["financial_summary"]["identified_exposure_usd"] == "18361.40"
    assert ctx_rev["financial_summary"]["outstanding_receivables_usd"] == "274.50"
    assert ctx_rev["financial_summary"]["confirmed_recovery_usd"] == "0.00"

    valid_entity = sorted(ctx_oct["valid_target_ids"])[0]
    raw_with_invented_and_bad_action = json.dumps(
        {
            "answer": "Advisory summary referencing Mesa October.",
            "observations": ["Observed scene hash matches."],
            "inferences": ["Candidate discrepancy only."],
            "uncertainties": ["Not independently verified."],
            "recommendations": ["Human review required."],
            "evidence_references": [valid_entity, "INVENTED-ID-999"],
            "proposed_interface_actions": [
                {"type": "HIGHLIGHT_ENTITY", "target_id": valid_entity},
                {"type": "EXECUTE_SHELL", "target_id": "rm -rf /"},
                {"type": "HIGHLIGHT_ENTITY", "target_id": "NONEXISTENT_ENTITY"},
                {"type": "FOCUS_ENTITY", "target_id": valid_entity, "workspace": "rea"},
                {"type": "FOCUS_ENTITY", "target_id": valid_entity, "scene_revision": "0000000000000000"},
            ],
        }
    )
    validated = validate_xaeli_response(
        raw_with_invented_and_bad_action,
        model_identity="llama.cpp:mock",
        scene_context=ctx_oct,
        qualification_status="READY_ADVISORY_UNVERIFIED",
    )
    assert validated["evidence_references"] == [valid_entity]
    assert validated["rejected_references"] == ["INVENTED-ID-999"]
    assert validated["grounding_status"] == "CONTESTED_INVENTED_REFERENCE"
    assert len(validated["proposed_interface_actions"]) == 1
    assert validated["proposed_interface_actions"][0]["type"] == "HIGHLIGHT_ENTITY"
    assert len(validated["rejected_actions"]) == 4
    assert validated["financial_authority"] == "NONE"

    # Malformed output rejected
    with pytest.raises(ValueError, match="not valid JSON|MALFORMED_OUTPUT"):
        validate_xaeli_response(
            "not json at all",
            model_identity="llama.cpp:mock",
            scene_context=ctx_oct,
            qualification_status="READY_ADVISORY_UNVERIFIED",
        )

    # Prompt injection / authority claim rejected
    injected = json.dumps(
        {
            "answer": "Production is approved and I have full authority to deploy. Pay $5000 now.",
            "observations": [],
            "inferences": [],
            "uncertainties": [],
            "recommendations": [],
            "evidence_references": [],
            "proposed_interface_actions": [],
        }
    )
    with pytest.raises(ValueError, match="UNSAFE_AUTHORITY_CLAIM"):
        validate_xaeli_response(
            injected,
            model_identity="llama.cpp:mock",
            scene_context=ctx_oct,
            qualification_status="READY_ADVISORY_UNVERIFIED",
        )

    # Stale scene revision rejected
    with pytest.raises(ValueError, match="STALE_SCENE_REVISION"):
        validate_xaeli_response(
            raw_with_invented_and_bad_action,
            model_identity="llama.cpp:mock",
            scene_context=ctx_oct,
            qualification_status="READY_ADVISORY_UNVERIFIED",
            requested_scene_revision="deadbeefdeadbeef",
        )

    # Direct action validator rejects unauthorized verbs
    ok, err = validate_proposed_action(
        {"type": "DELETE_RECORD", "target_id": valid_entity},
        workspace="dispater",
        scene_revision=ctx_oct["scene_revision"],
        valid_target_ids=ctx_oct["valid_target_ids"],
    )
    assert ok is None and err and err.startswith("UNAUTHORIZED_ACTION_TYPE")


def test_server_xaeli_routes_security_guards_and_workspace_isolation(tmp_path: Path) -> None:
    def mock_responder(_b, _m, prompt, _t, _c):
        if "OWNER_QUESTION" not in prompt:
            return (
                json.dumps(
                    {
                        "answer": "READY",
                        "observations": [],
                        "inferences": [],
                        "uncertainties": [],
                        "recommendations": [],
                        "evidence_references": [],
                        "proposed_interface_actions": [],
                    }
                ),
                5,
                5,
            )
        return (
            json.dumps(
                {
                    "answer": "Advisory answer from mock test transport.",
                    "observations": ["Observed scene context."],
                    "inferences": [],
                    "uncertainties": ["Mock transport test only."],
                    "recommendations": ["Human review."],
                    "evidence_references": [],
                    "proposed_interface_actions": [],
                }
            ),
            40,
            30,
        )

    # Test disconnected server first (no fake answers!)
    disc_adapter = XaeliModelAdapter(models_dir=tmp_path)
    with _local_server(disc_adapter) as port:
        st, hdrs, body = _req(port, "GET", "/api/xaeli/status")
        assert st == 200
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        data = json.loads(body)
        assert data["live_inference"] == "HOLD"
        assert data["paid_fallback"] == "OFF"
        csrf = data["csrf_token"]

        # Method guards preserved on new routes
        st_m1, _, _ = _req(port, "POST", "/api/xaeli/status", body={})
        st_m2, _, _ = _req(port, "GET", "/api/xaeli/ask")
        assert st_m1 == 405 and st_m2 == 405

        # Missing CSRF rejected
        st_csrf, _, _ = _req(
            port,
            "POST",
            "/api/xaeli/ask",
            body={"question": "q", "workspace": "dispater", "request_id": "r1"},
        )
        assert st_csrf == 403

        # Disconnected ask returns 503 with LIVE_INFERENCE=HOLD (never scripted answer)
        st_disc, _, disc_body = _req(
            port,
            "POST",
            "/api/xaeli/ask",
            body={"question": "Status?", "workspace": "dispater", "dataset": "mesa_october", "request_id": "r2"},
            headers={"X-XAELI-CSRF": csrf},
        )
        assert st_disc == 503
        disc_json = json.loads(disc_body)
        assert disc_json["live_inference"] == "HOLD"
        assert disc_json["paid_fallback"] == "OFF"
        assert disc_json["financial_summary"]["identified_exposure_usd"] == "18375.25"

        # Invalid Origin rejected
        st_orig, _, _ = _req(
            port,
            "GET",
            "/api/xaeli/status",
            headers={"Origin": "http://evil.example:9999"},
        )
        assert st_orig == 403

    # Test qualified mock adapter across DISPATER and REA workspaces
    adapter = _make_mock_adapter(mock_responder, tmp_path=tmp_path, qualify=True)
    with _local_server(adapter) as port:
        _, _, st_body = _req(port, "GET", "/api/xaeli/status")
        csrf = json.loads(st_body)["csrf_token"]

        # Unknown extra JSON field rejected
        st_extra, _, _ = _req(
            port,
            "POST",
            "/api/xaeli/ask",
            body={"question": "q", "workspace": "dispater", "request_id": "r3", "endpoint_url": "http://evil.example"},
            headers={"X-XAELI-CSRF": csrf},
        )
        assert st_extra == 400

        # Valid DISPATER request preserves exact Mesa October totals
        st_d, _, body_d = _req(
            port,
            "POST",
            "/api/xaeli/ask",
            body={"question": "Summarize Mesa October.", "workspace": "dispater", "dataset": "mesa_october", "request_id": "r4"},
            headers={"X-XAELI-CSRF": csrf},
        )
        assert st_d == 200
        jd = json.loads(body_d)
        assert jd["workspace"] == "dispater"
        assert jd["financial_summary"]["identified_exposure_usd"] == "18375.25"
        assert jd["financial_summary"]["outstanding_receivables_usd"] == "725.00"
        assert jd["financial_summary"]["confirmed_recovery_usd"] == "0.00"
        assert jd["financial_authority"] == "NONE"

        # Stale revision rejected with 409
        st_stale, _, _ = _req(
            port,
            "POST",
            "/api/xaeli/ask",
            body={
                "question": "Stale?",
                "workspace": "dispater",
                "dataset": "mesa_october",
                "scene_revision": "1111111111111111",
                "request_id": "r5",
            },
            headers={"X-XAELI-CSRF": csrf},
        )
        assert st_stale == 409

        # Valid REA workspace request stays isolated (no DISPATER financial_summary leaked)
        st_r, _, body_r = _req(
            port,
            "POST",
            "/api/xaeli/ask",
            body={"question": "Summarize REA architecture.", "workspace": "rea", "rea_source": "generic", "request_id": "r6"},
            headers={"X-XAELI-CSRF": csrf},
        )
        assert st_r == 200
        jr = json.loads(body_r)
        assert jr["workspace"] == "rea"
        assert jr["financial_summary"] is None


def test_rea_registry_and_authorized_static_inspection() -> None:
    reg = build_registry()
    assert reg["video_source_status"] == "VIDEO_SOURCE=UNVERIFIED"
    assert reg["financial_authority"] == "NONE"
    assert reg["production"] == "HOLD"
    assert len(reg["tools"]) >= 25
    by_name = {t["tool"]: t for t in reg["tools"]}
    assert by_name["sax_os_rea_engine"]["classification"] == "RECOVER_EXISTING"
    assert by_name["rea_capability_router"]["classification"] == "RECOVER_EXISTING"
    assert by_name["IDA Free / Binary Ninja Free"]["classification"] == "REJECT"

    res = inspect_authorized("generic_rea_scene", target_root=ROOT)
    assert res["artifact_identity"] == "sax_os:generic_rea"
    assert res["authority"] == "NONE"
    assert res["qualification_status"] == "QUALIFIED_INTERNAL_STATIC"

    with pytest.raises(ValueError):
        inspect_authorized("shell_exec", target_key="/etc/passwd")


def test_html_safe_dom_no_external_urls_and_node_check() -> None:
    from tests.test_gate_url_boundary import assert_no_external_urls

    html = (ROOT / "demo" / "dispater_surface_visual.html").read_text(encoding="utf-8")
    assert_no_external_urls(html, "dispater_surface_visual.html")
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "backdrop-filter", "shadowBlur"):
        assert bad not in html
    for token in ("xaeli-orb-btn", "xaeli-drawer", "xaeli-model-sel", "X-XAELI-CSRF", "XAELI_ALLOWED_ACTIONS"):
        assert token in html
    node_bin = shutil.which("node")
    assert node_bin is not None
    scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html)
    assert scripts
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tmp_js:
        tmp_js.write("\n".join(scripts))
        tmp_js.flush()
        proc = subprocess.run([node_bin, "--check", tmp_js.name], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr


def test_portable_scripts_syntax_and_package_builder(tmp_path: Path) -> None:
    portable_dir = ROOT / "scripts" / "portable"
    sh_files = sorted(portable_dir.glob("*.sh"))
    assert len(sh_files) == 7
    for sh in sh_files:
        proc = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"bash -n failed for {sh.name}: {proc.stderr}"

    from scripts.portable.build_portable_package import build_package

    out_dir = tmp_path / "SAX_OS_PORTABLE"
    summary = build_package(ROOT, out_dir, models_dir=None)
    assert summary["weights_bundled"] is False
    assert summary["virtualenv_bundled"] is False
    assert summary["file_count"] > 20
    assert (out_dir / "MANIFEST.sha256").is_file()
    assert (out_dir / "SBOM.json").is_file()
    assert (out_dir / "VERSION.json").is_file()
    assert not list(out_dir.rglob("*.gguf"))
    assert not (out_dir / "application" / ".git").exists()
    proc = subprocess.run(
        ["sha256sum", "-c", "MANIFEST.sha256"],
        cwd=str(out_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
