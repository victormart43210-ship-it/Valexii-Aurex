"""Synthetic recovery tests for the fenced FIFO queue primitive."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from aurex import fenced_worker
from aurex.database import create_job, get_db, list_evidence


def test_fifo_filters_nonlocal_jobs(tmp_path: Path) -> None:
    db = str(tmp_path / "jobs.sqlite")
    create_job(db, "unsupported", "benchmark", {})
    create_job(db, "paid", "regression_scan", {}, reservation_usd=1)
    create_job(db, "b", "regression_scan", {})
    create_job(db, "a", "regression_scan", {})
    create_job(db, "cancelled", "regression_scan", {})
    assert fenced_worker.cancel_job(db, "cancelled") is not None
    with closing(get_db(db)) as conn, conn:
        conn.execute("UPDATE jobs SET created_at='2026-01-01T00:00:00+00:00'")
    first = fenced_worker.claim_next_regression_job(db, "worker-1")
    second = fenced_worker.claim_next_regression_job(db, "worker-2")
    assert first is not None and first["id"] == "a"
    assert second is not None and second["id"] == "b"
    assert first["lease_generation"] == 1
    assert first["lease_token"] != second["lease_token"]
    assert fenced_worker.claim_next_regression_job(db, "worker-3") is None
    with closing(get_db(db)) as conn:
        states = dict(conn.execute("SELECT id,state FROM jobs").fetchall())
    assert states["paid"] == states["unsupported"] == "queued"
    assert states["cancelled"] == "cancelled"
    assert list_evidence(db) == []


def test_concurrent_workers_claim_each_job_at_most_once(tmp_path: Path) -> None:
    db = str(tmp_path / "jobs.sqlite")
    for i in range(8):
        create_job(db, f"job-{i}", "regression_scan", {})
    with ThreadPoolExecutor(max_workers=12) as pool:
        rows = list(pool.map(lambda i: fenced_worker.claim_next_regression_job(db, f"worker-{i}"), range(16)))
    claimed = [row for row in rows if row is not None]
    assert {row["id"] for row in claimed} == {f"job-{i}" for i in range(8)}
    assert len(claimed) == len({row["lease_token"] for row in claimed}) == 8
    assert all(row["state"] == "running" and row["lease_generation"] == 1 for row in claimed)


def test_next_claim_uses_existing_finalization_fence(tmp_path: Path) -> None:
    db = str(tmp_path / "jobs.sqlite")
    create_job(db, "job", "regression_scan", {})
    old = fenced_worker.claim_next_regression_job(db, "worker-old")
    assert old is not None
    with closing(get_db(db)) as conn, conn:
        conn.execute("UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00+00:00'")
    assert fenced_worker.claim_next_regression_job(db, "worker-next") is None
    new = fenced_worker.claim_job(db, "job", "worker-new")
    assert new is not None and new["lease_generation"] == old["lease_generation"] + 1
    obs = {"synthetic": True}
    digest = hashlib.sha256(json.dumps(obs, sort_keys=True).encode()).hexdigest()
    with pytest.raises(ValueError, match="lease invalid"):
        fenced_worker.finalize_job(db, "job", "worker-old", old["lease_token"], old["lease_generation"], obs, digest, "old-evidence")
    done = fenced_worker.finalize_job(db, "job", "worker-new", new["lease_token"], new["lease_generation"], obs, digest, "new-evidence")
    assert done["state"] == "succeeded"
    evidence = list_evidence(db)
    assert len(evidence) == 1 and evidence[0]["id"] == "new-evidence"
    assert evidence[0]["verification_status"] == "UNVERIFIED"


@pytest.mark.parametrize("worker,ttl", [(" ", 60), ("worker", True), ("worker", 1.5), ("worker", 0), ("worker", 3601)])
def test_invalid_claim_inputs_do_not_claim(tmp_path: Path, worker: str, ttl: object) -> None:
    db = str(tmp_path / "jobs.sqlite")
    create_job(db, "job", "regression_scan", {})
    with pytest.raises(ValueError):
        fenced_worker.claim_next_regression_job(db, worker, cast(int, ttl))
    with closing(get_db(db)) as conn:
        assert conn.execute("SELECT state FROM jobs WHERE id='job'").fetchone()[0] == "queued"
