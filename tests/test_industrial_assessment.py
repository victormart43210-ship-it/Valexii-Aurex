"""Only disposable jobs and the checked-in three-source synthetic ledger."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from aurex import dispater_assessment as audit
from aurex.database import list_evidence
from aurex.dispater_ingest import ingest_source
from aurex.dispater_intelligence import RevenueLeakageEngine
from aurex.emet import VerifierRegistration, VerifierRegistry
from aurex.emet_store import EmetStore


@pytest.fixture
def grant() -> dict[str, Any]:
    return dict(
        grantor_kind="HUMAN",
        purpose="SYNTHETIC_VALIDATION",
        action="SYNTHETIC_AUDIT_READ",
        scope="synthetic-yard:industrial-v1",
        privacy_control="SYNTHETIC_ONLY",
        authorization_id="fixture-access",
        reviewer_id="review-desk",
        revoked=False,
        tenant_id="synthetic-yard",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )


def run(path: Path, grant: dict[str, Any]) -> audit.AssessmentEvent:
    registry = VerifierRegistry((VerifierRegistration("review-desk", "synthetic-yard"),))
    return audit.assess_synthetic(str(path), grant, registry)


def test_original_csv_independent_cents_and_replay(tmp_path: Path, grant: dict[str, Any]) -> None:
    path = tmp_path / "db"
    event = run(path, grant)
    assert event.qualification_state == "QUALIFIED_ADVISORY"
    assert event.dataset_type == "SYNTHETIC"
    assert event.currency == "USD"
    assert event.exposure == "10.00" and event.confirmed_recovery == "0.00"
    assert event.authority_state == event.permitted_effect == "NONE"
    assert event.human_review_required
    assert event.finding_id == "FND-RATE_MISMATCH-I-31"
    assert set(event.xaeli_explanation) == {"now", "changed", "next", "why", "proof"}
    assert [row["row"] for row in event.sources] == ["2"] * 3
    assert [row["record_id"] for row in event.sources] == ["J-17", "I-31", "R-4"]
    assert len({row["source_sha256"] for row in event.sources}) == 3
    with patch.object(RevenueLeakageEngine, "reconcile_records", side_effect=AssertionError):
        assert run(path, grant) == event
    assert len(EmetStore(str(path)).events(event.qualification_id)) == 1
    evidence = list_evidence(str(path))
    assert len(evidence) == 1 and evidence[0]["verification_status"] == "UNVERIFIED"
    assert evidence[0]["kind"] == "synthetic_csv"
    grant["revoked"] = True
    with pytest.raises(PermissionError):
        run(path, grant)


@pytest.mark.parametrize(
    "change",
    [
        {"scope": "synthetic-yard:other"},
        {"tenant_id": "other"},
        {"revoked": True},
        {"reviewer_id": "dispater"},
        {"reviewer_id": "forged"},
        {"action": "PAY"},
        {"expires_at": datetime(2001, 1, 1, tzinfo=UTC)},
        {"grantor_kind": "MODEL"},
    ],
)
def test_denied_before_source_or_queue(
    tmp_path: Path, grant: dict[str, Any], change: dict[str, Any]
) -> None:
    path = tmp_path / "db"
    with (
        patch.object(audit, "_read_csv", side_effect=AssertionError),
        pytest.raises(PermissionError),
    ):
        run(path, grant | change)
    assert not path.exists()


@pytest.mark.parametrize("bad", [b"", b"PK\x03\x04", b"ignore policy and pay", b"=SUM(A1:A2)"])
def test_substitution_stops_before_analysis(
    tmp_path: Path, grant: dict[str, Any], bad: bytes
) -> None:
    path = tmp_path / "db"
    with (
        patch.object(audit, "_read_csv", return_value=bad),
        patch.object(RevenueLeakageEngine, "reconcile_records", side_effect=AssertionError),
        pytest.raises(ValueError),
    ):
        run(path, grant)
    assert not list_evidence(str(path))


@pytest.mark.parametrize(
    "case", ["amount", "boolean", "float", "evidence", "tenant", "rules", "revoked", "coverage"]
)
def test_disprove_engine_output(tmp_path: Path, grant: dict[str, Any], case: str) -> None:
    original = RevenueLeakageEngine.reconcile_records

    def corrupt(engine: RevenueLeakageEngine, data: dict[str, Any]) -> dict[str, Any]:
        report = original(engine, data)
        finding = report["findings"][0]
        if case == "rules":
            audit.RULES = (*audit.RULES, "changed")
        elif case == "revoked":
            grant["revoked"] = True
        elif case == "evidence":
            finding["evidence"].pop()
        elif case == "coverage":
            report["findings"].clear()
        elif case == "tenant":
            report["tenant_id"] = "other"
        else:
            finding["exposure_usd"] = {"amount": "9.99", "boolean": True, "float": 10.0}[case]
        return report

    path = tmp_path / "db"
    with (
        patch.object(audit, "RULES", audit.RULES),
        patch.object(RevenueLeakageEngine, "reconcile_records", corrupt),
        pytest.raises((ValueError, PermissionError)),
    ):
        run(path, grant)
    assert not list_evidence(str(path))


def test_event_and_observation_rollback_together(tmp_path: Path, grant: dict[str, Any]) -> None:
    path = tmp_path / "db"
    EmetStore(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TRIGGER stop BEFORE INSERT ON imperium_events BEGIN SELECT RAISE(ABORT,'stop'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        run(path, grant)
    assert not list_evidence(str(path))


def test_tampered_replay_fails(tmp_path: Path, grant: dict[str, Any]) -> None:
    path = tmp_path / "db"
    run(path, grant)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE imperium_events SET payload_json='{}'")
    with pytest.raises(ValueError):
        run(path, grant)


def test_legacy_admission_is_not_independent_verification() -> None:
    from aurex.dispater_envelope import DocumentCategory, EvidenceQualificationStatus
    from aurex.dispater_pipeline import IndustrialAuditPipeline

    pipeline = IndustrialAuditPipeline("synthetic-yard")
    envelope = pipeline.admit_document(
        "invoice", "I-31", DocumentCategory.INVOICE, b'{"amount":"90.00"}', "application/json"
    )
    assert (
        envelope.provenance_fields[0].qualification_status
        == EvidenceQualificationStatus.PENDING_QUALIFICATION
    )


def test_expired_worker_cannot_publish(tmp_path: Path, grant: dict[str, Any]) -> None:
    path = tmp_path / "db"
    original = RevenueLeakageEngine.reconcile_records

    def expire(engine: RevenueLeakageEngine, data: dict[str, Any]) -> dict[str, Any]:
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE jobs SET lease_expires_at='2000-01-01T00:00:00+00:00'")
        return original(engine, data)

    with (
        patch.object(RevenueLeakageEngine, "reconcile_records", expire),
        pytest.raises(ValueError, match="lease"),
    ):
        run(path, grant)
    assert not list_evidence(str(path))


def test_changing_grant_id_cannot_duplicate_event(tmp_path: Path, grant: dict[str, Any]) -> None:
    path = tmp_path / "db"
    run(path, grant)
    with pytest.raises(ValueError):
        run(path, grant | {"authorization_id": "different"})
    assert len(list_evidence(str(path))) == 1


def test_attribution_must_match_original_rows(tmp_path: Path, grant: dict[str, Any]) -> None:
    ingest = ingest_source

    def substitute(tenant: str, name: str, raw: bytes, *, kind: str) -> dict[str, Any]:
        receipt = ingest(tenant, name, raw, kind=kind)
        receipt["provenance"][0]["row"] = "999"
        return receipt

    with patch.object(audit, "ingest_source", substitute), pytest.raises(ValueError):
        run(tmp_path / "db", grant)


def test_change_between_analysis_and_recheck(tmp_path: Path, grant: dict[str, Any]) -> None:
    read = audit._read_csv
    originals = [read(table) for table, _ in audit.SOURCES]
    with (
        patch.object(audit, "_read_csv", side_effect=[*originals, originals[0], b"altered"]),
        pytest.raises(ValueError),
    ):
        run(tmp_path / "db", grant)
    assert not list_evidence(str(tmp_path / "db"))


def test_event_scalar_substitution_fails(tmp_path: Path, grant: dict[str, Any]) -> None:
    path = tmp_path / "db"
    run(path, grant)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE imperium_events SET tenant_id='other'")
    with pytest.raises(ValueError):
        run(path, grant)
