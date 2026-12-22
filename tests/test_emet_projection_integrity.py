"""Adversarial checks for the EMET read-only projection boundary.

Synthetic records only. No network, no credentials, no state outside tmp_path.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from test_ascension_vii_convergence import _grant

from aurex import dispater_assessment as audit
from aurex.emet import (
    ADVISORY_CONTRACT_VERSION,
    ADVISORY_EVENT_TYPE,
    EVENT_CONTRACT_VERSION,
    QUALIFICATION_EVENT_TYPE,
    VerifierRegistration,
    VerifierRegistry,
    imperium_event_id,
)
from aurex.emet_store import EmetStore, EmetStoreError
from aurex.evidence_kernel import digest
from aurex.relationships.explain import explain_qualification_event, project_imperium_events


def _registry() -> VerifierRegistry:
    return VerifierRegistry((VerifierRegistration("review-desk", audit.TENANT),))


def _seed_event(db: str) -> dict[str, Any]:
    audit.assess_synthetic(db, _grant(), _registry())
    events = EmetStore.read_events(db, audit.TENANT)
    assert len(events) == 1
    return events[0]


def test_absent_database_is_explicit_and_never_created(tmp_path: Path) -> None:
    missing = tmp_path / "never-created.db"
    projection = project_imperium_events(str(missing), audit.TENANT)
    assert projection["database_state"] == "ABSENT"
    assert projection["count"] == 0
    assert projection["events"] == []
    assert projection["authority"] == "NONE"
    assert projection["financial_authority"] == "NONE"
    assert projection["production"] == "HOLD"
    assert not missing.exists()

    directory = project_imperium_events(str(tmp_path), audit.TENANT)
    assert directory["database_state"] == "ABSENT"
    assert directory["count"] == 0

    with pytest.raises(ValueError, match="tenant_id"):
        project_imperium_events(str(missing), "")
    with pytest.raises(ValueError, match="limit"):
        project_imperium_events(str(missing), audit.TENANT, limit=0)
    assert not missing.exists()


def test_present_database_without_events_is_not_absent(tmp_path: Path) -> None:
    db = tmp_path / "empty.db"
    with closing(sqlite3.connect(db)) as conn:
        assert project_imperium_events(str(db), audit.TENANT)["count"] == 0
        assert not conn.execute("SELECT name FROM sqlite_master").fetchall()
    assert project_imperium_events(str(db), audit.TENANT)["database_state"] == "PRESENT"


def test_corrupt_database_is_not_projected_as_empty(tmp_path: Path) -> None:
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"not a sqlite database")
    with pytest.raises(EmetStoreError, match="DATABASE_UNAVAILABLE"):
        project_imperium_events(str(db), audit.TENANT)


def test_event_identity_helper_is_deterministic_and_contract_bound() -> None:
    qualification_id = "emet_q_" + "a" * 32
    decided = imperium_event_id(
        qualification_id, contract=EVENT_CONTRACT_VERSION, event_type=QUALIFICATION_EVENT_TYPE
    )
    advisory = imperium_event_id(
        qualification_id, contract=ADVISORY_CONTRACT_VERSION, event_type=ADVISORY_EVENT_TYPE
    )
    assert decided == imperium_event_id(
        qualification_id, contract=EVENT_CONTRACT_VERSION, event_type=QUALIFICATION_EVENT_TYPE
    )
    assert advisory == imperium_event_id(
        qualification_id, contract=ADVISORY_CONTRACT_VERSION, event_type=ADVISORY_EVENT_TYPE
    )
    assert decided != advisory
    with pytest.raises(ValueError, match="UNKNOWN_EVENT_IDENTITY"):
        imperium_event_id(qualification_id, contract="not-a-contract", event_type="not-a-type")
    with pytest.raises(ValueError, match="INVALID_EVENT_IDENTITY"):
        imperium_event_id("", contract=EVENT_CONTRACT_VERSION, event_type=QUALIFICATION_EVENT_TYPE)


def test_persisted_event_id_must_be_bound_to_qualification(tmp_path: Path) -> None:
    db = str(tmp_path / "identity.db")
    event = _seed_event(db)
    forged = "emet_ev_" + "f" * 64
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE imperium_events SET event_id=?, payload_json=json_set(payload_json, '$.event_id', ?) "
            "WHERE qualification_id=?",
            (forged, forged, event["qualification_id"]),
        )
    with pytest.raises(EmetStoreError, match="INCONSISTENT_EVENT"):
        EmetStore.read_events(db, audit.TENANT)
    with pytest.raises(EmetStoreError, match="INCONSISTENT_EVENT"):
        project_imperium_events(db, audit.TENANT)


def test_explanation_rejects_unbound_event_identity(tmp_path: Path) -> None:
    db = str(tmp_path / "explanation.db")
    event = _seed_event(db)
    projection = explain_qualification_event(event)
    assert projection["event_id"] == event["event_id"]
    assert projection["source_event_sha256"] == digest(event)
    assert explain_qualification_event(dict(event)) == projection

    forged = dict(event)
    forged["event_id"] = "emet_ev_" + "0" * 64
    with pytest.raises(ValueError, match="not bound"):
        explain_qualification_event(forged)
    assert projection["source_event_sha256"] != digest(forged)

    substituted = dict(event)
    substituted["qualification_id"] = "emet_q_" + "b" * 32
    with pytest.raises(ValueError, match="not bound"):
        explain_qualification_event(substituted)

    unrecognized = dict(event)
    unrecognized["contract"] = "not-a-contract"
    with pytest.raises(ValueError, match="not recoverable"):
        explain_qualification_event(unrecognized)

    tenantless = dict(event)
    tenantless["tenant_id"] = "   "
    with pytest.raises(ValueError, match="tenant identity"):
        explain_qualification_event(tenantless)


def test_projection_binding_tracks_the_verified_event(tmp_path: Path) -> None:
    db = str(tmp_path / "binding.db")
    event = _seed_event(db)
    first = project_imperium_events(db, audit.TENANT)
    assert first == project_imperium_events(db, audit.TENANT)
    assert first["database_state"] == "PRESENT"
    assert first["events"][0]["source_event_sha256"] == digest(event)

    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE imperium_events SET payload_json=json_set(payload_json, '$.xaeli_explanation.proof', ?) "
            "WHERE qualification_id=?",
            ("FABRICATED PROOF", event["qualification_id"]),
        )
    changed = project_imperium_events(db, audit.TENANT)
    assert changed["events"][0]["source_event_sha256"] != first["events"][0]["source_event_sha256"]
    assert changed["events"][0]["workflow"]["proof"] == "FABRICATED PROOF"
    assert changed["events"][0]["authority"] == "NONE"


@pytest.mark.parametrize(
    "tamper",
    [
        "ALTER TABLE emet_qualifications DROP COLUMN result_digest",
        "UPDATE emet_qualifications SET result_digest=''",
        "UPDATE emet_qualifications SET result_digest=lower(hex(zeroblob(32)))",
        "UPDATE emet_qualifications SET result_json=json_remove(result_json, '$.digest')",
        "UPDATE emet_qualifications SET result_json=json_set(result_json, '$.reasons', 'changed')",
        "UPDATE emet_qualifications SET authorization='PAY'",
        "UPDATE emet_qualifications SET tenant_id='other'",
    ],
)
def test_inconsistent_qualification_fails_closed(tmp_path: Path, tamper: str) -> None:
    from test_emet_integration import _analysis, _run

    path = tmp_path / "qualification.db"
    qualified = _run(path, candidate_analysis=_analysis())
    store = EmetStore(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(tamper)
    with pytest.raises(EmetStoreError, match="^INCONSISTENT_QUALIFICATION$"):
        store.replay()
    with pytest.raises(EmetStoreError, match="^INCONSISTENT_QUALIFICATION$"):
        store.get(qualified["qualification_id"])
    with pytest.raises(EmetStoreError, match="^INCONSISTENT_QUALIFICATION$"):
        store.list_events("local-tenant")


@pytest.mark.parametrize(
    "tamper",
    [
        "DELETE FROM imperium_events",
        "UPDATE imperium_events SET payload_json=json_remove(payload_json,'$.qualification_digest')",
        "UPDATE imperium_events SET payload_json=json_set(payload_json,'$.qualification_digest','bad')",
    ],
)
def test_replay_requires_matching_decision_event(tmp_path: Path, tamper: str) -> None:
    from test_emet_integration import _analysis, _run

    path = tmp_path / "events.db"
    _run(path, candidate_analysis=_analysis())
    store = EmetStore(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(tamper)
    assert store.replay(scope=("other", "TASK-001", 1)) == []
    with pytest.raises(EmetStoreError, match="^INCONSISTENT_EVENT$"):
        store.replay(scope=("local-tenant", "TASK-001", 1))


@pytest.mark.parametrize("tamper", [
    "UPDATE evidence_records SET integrity_status='REVOKED'",
    "UPDATE evidence_records SET capability_id='substituted'",
    "UPDATE jobs SET result_json=json_set(result_json, '$.evidence_id', 'substituted')",
    "UPDATE auesklis_checkpoints SET payload_json='invalid' WHERE step='ACQUIRED'",
])
def test_qualified_reads_recheck_custody(tmp_path: Path, tamper: str) -> None:
    from test_emet_integration import _analysis, _run

    path = tmp_path / "custody.db"
    decision = _run(path, candidate_analysis=_analysis())
    store = EmetStore(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        assert conn.execute(tamper).rowcount
    with pytest.raises(EmetStoreError):
        store.replay()
    with pytest.raises(EmetStoreError):
        store.get(decision["qualification_id"])
    with pytest.raises(EmetStoreError):
        store.list_events("local-tenant")


def test_legacy_schema_requires_original_digest_on_reopen(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    EmetStore(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("ALTER TABLE emet_qualifications DROP COLUMN result_digest")
    with pytest.raises(EmetStoreError, match="INCONSISTENT_QUALIFICATION"):
        EmetStore(str(path))


def test_replay_cannot_recreate_a_deleted_qualification_event(tmp_path: Path) -> None:
    from test_emet_integration import _analysis, _run

    path = tmp_path / "lost-event.db"
    _run(path, candidate_analysis=_analysis())
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DELETE FROM imperium_events")
    assert _run(path, candidate_analysis=_analysis())["decision"] == "HOLD"
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT count(*) FROM imperium_events").fetchone()[0] == 0
