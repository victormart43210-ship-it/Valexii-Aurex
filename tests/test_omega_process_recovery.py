"""Real process recovery gate for the existing synthetic DISPATER API.

No customer records, provider calls, external endpoints or deployment.
A successful run proves only this disposable loopback scenario.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def api_process(env: dict[str, str], log_path: Path) -> Iterator[httpx.Client]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "aurex.api:app",
             "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
            cwd=ROOT, env=env, stdout=log, stderr=log,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}",
                trust_env=False, timeout=3, follow_redirects=False,
            ) as client:
                deadline = time.monotonic() + 15
                while True:
                    assert process.poll() is None, "API exited during startup"
                    try:
                        if client.get("/health").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    assert time.monotonic() < deadline, "API startup timed out"
                    time.sleep(0.1)
                yield client
                assert process.poll() is None, "API exited during qualification"
        finally:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def test_audit_survives_api_restart_with_same_receipt(tmp_path: Path) -> None:
    token_a, token_b = secrets.token_urlsafe(40), secrets.token_urlsafe(40)
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}
    grants = {
        hashlib.sha256(token_a.encode()).hexdigest(): ["tenant-a"],
        hashlib.sha256(token_b.encode()).hexdigest(): ["tenant-b"],
    }
    # Explicit environment allowlist; never inherit provider or production keys.
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "PYTHONPATH": str(ROOT),
        "PYTHONDONTWRITEBYTECODE": "1",
        "AUREX_SERVICE_TOKEN": token_a,
        "AUREX_DB_PATH": str(tmp_path / "jobs.sqlite3"),
        "AUREX_DISPATER_DB": str(tmp_path / "audit.sqlite3"),
        "AUREX_DISPATER_TENANT_GRANTS": json.dumps(grants),
        "AUREX_DISPATER_RECEIPT_KEYS": json.dumps({"test": secrets.token_hex(32)}),
        "AUREX_DISPATER_RECEIPT_ACTIVE_KID": "test",
        "AUREX_DISPATER_ANCHOR_KEYS": json.dumps({"test": secrets.token_hex(32)}),
        "AUREX_DISPATER_ANCHOR_ACTIVE_KID": "test",
        "AUREX_LLM_ENABLED": "false",
        "AUREX_LLM_ALLOW_BILLING": "false",
        "AUREX_DEPLOYMENT_SCOPE": "sandbox",
    }
    if "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    snapshot = {
        "tenant_id": "tenant-a", "dataset_type": "SYNTHETIC_ONLY",
        "jobs": [{"job_id": "J1", "customer_id": "C1", "service_code": "S",
                  "date": "2026-03-01"}],
        "rates": [{"rate_id": "R1", "customer_id": "C1", "service_code": "S",
                   "start": "2026-01-01", "end": "2026-12-31", "amount": "100.00"}],
        "invoices": [{"invoice_id": "I1", "job_id": "J1",
                      "amount": "110.00", "status": "open"}],
        "payments": [],
    }
    with api_process(env, tmp_path / "first.log") as client:
        response = client.post("/v1/dispater/reconciliation", headers=headers_a, json=snapshot)
        assert response.status_code == 200, response.text
        first = response.json()
        assert first["authority_state"] == "HOLD"
        assert first["financial_summary"]["identified_exposure_usd"] == "10.00"
        assert first["financial_summary"]["confirmed_recovery_usd"] == "0.00"
        path = f"/v1/dispater/runs/{first['run_id']}"
        query = {"tenant_id": "tenant-a"}
        stored = client.get(path, headers=headers_a, params=query)
        assert stored.status_code == 200
        assert stored.json()["receipt_sha256"] == first["receipt_sha256"]

    assert (tmp_path / "audit.sqlite3").is_file()
    with api_process(env, tmp_path / "second.log") as client:
        stored = client.get(path, headers=headers_a, params=query)
        assert stored.status_code == 200, stored.text
        second = stored.json()
        assert second["run_id"] == first["run_id"]
        assert second["receipt_sha256"] == first["receipt_sha256"]
        assert second["financial_summary"] == first["financial_summary"]
        assert client.get(path, headers=headers_b, params=query).status_code == 403
        assert client.get(path, params=query).status_code in {401, 403}
        replay = client.post("/v1/dispater/reconciliation", headers=headers_a, json=snapshot)
        assert replay.status_code == 200, replay.text
        assert replay.json()["run_id"] == first["run_id"]
        assert replay.json()["receipt_sha256"] == first["receipt_sha256"]
        history = client.get("/v1/dispater/runs", headers=headers_a, params=query)
        assert history.status_code == 200
        assert history.json()["count"] == 1
