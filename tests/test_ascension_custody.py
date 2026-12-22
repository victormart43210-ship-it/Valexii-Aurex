"""Adversarial checks against the pinned Phase V boundary."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest
from test_emet_integration import NOW, _analysis, _registry, _run, _test_evidence
from test_emet_qualification import _decide, _request

from aurex.ascension import replay_qualification_slice
from aurex.emet import SpecialistEvidence
from aurex.emet_store import EmetStore, EmetStoreError
from tools import rea_dependency_graph as graph


@pytest.mark.parametrize(
    "paths,code", [("../bad.py", "INVALID_ASSIGNMENT_PATH"), (["../bad.py"], "INVALID_PATH")]
)
def test_assignment_container_and_member_errors(paths: object, code: str) -> None:
    with pytest.raises(graph.DependencyGraphError) as error:
        graph.cross_assignment_conflicts({}, {"assignment": paths})  # type: ignore[dict-item]
    assert error.value.code == code


@pytest.mark.parametrize("case", ["scope", "revoked", "writer", "issuer", "custom"])
def test_denied_before_callback(tmp_path: Path, case: str) -> None:
    calls: list[dict[str, object]] = []

    def callback(params: dict[str, object]) -> dict[str, object]:
        calls.append(params)
        return {"passed": True}

    result = _run(
        tmp_path / "db",
        changed_paths=("other.py",) if case == "scope" else ("aurex/emet.py",),
        registry=_registry(revoked=case == "revoked"),
        verifier_id="writer-1" if case == "writer" else "verifier-1",
        test_results=_test_evidence(issued_by="writer-1") if case == "issuer" else None,
        execution=callback,
        candidate_analysis=_analysis(),
    )
    assert not calls
    assert result["decision"] == "HOLD"


def test_replay_scoped_and_bound_to_analysis(tmp_path: Path) -> None:
    path = tmp_path / "db"
    assert _run(path, candidate_analysis=_analysis())["decision"] == "QUALIFIED"
    replay = replay_qualification_slice(
        str(path), tenant_id="other", assignment_id="TASK-001", assignment_generation=1
    )
    assert replay["full_replay"] == []
    changed = _run(path, candidate_analysis=replace(_analysis(), digest="a" * 64))
    assert changed["decision"] == "HOLD"
    assert len(EmetStore(str(path)).replay()) == 1


def test_replay_requires_original_observation(tmp_path: Path) -> None:
    path = tmp_path / "db"
    _run(path, candidate_analysis=_analysis())
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "UPDATE jobs SET result_json=json_set(result_json, '$.observation.probe.passed', 0)"
        )
    assert _run(path, candidate_analysis=_analysis())["decision"] == "HOLD"


def test_event_cannot_upgrade_held_request(tmp_path: Path) -> None:
    store = EmetStore(str(tmp_path / "db"))
    request = _request(lease=None)
    held = _decide(request)
    store.record(request, held, recorded_at=NOW)
    with pytest.raises(EmetStoreError):
        store.append_event(request, _decide(_request()), occurred_at=NOW)
    with pytest.raises(EmetStoreError):
        store.record(
            _request(assignment_id="other"), replace(held, authorization="PAY"), recorded_at=NOW
        )


def test_event_failure_rolls_back_decision(tmp_path: Path) -> None:
    path = tmp_path / "db"
    store = EmetStore(str(path))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TRIGGER reject_event BEFORE INSERT ON imperium_events BEGIN SELECT RAISE(ABORT,'stop'); END"
        )
    with pytest.raises(sqlite3.IntegrityError):
        _run(path, candidate_analysis=_analysis())
    assert store.replay() == []


def test_concurrent_record_has_one_event(tmp_path: Path) -> None:
    store = EmetStore(str(tmp_path / "db"))
    request = _request(lease=None)
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(
            pool.map(lambda _: store.record(request, _decide(request), recorded_at=NOW), range(8))
        )
    assert len(set(rows)) == 1
    assert len(store.events(rows[0].qualification_id)) == 1


def test_specialist_input_and_counts_are_binding() -> None:
    for status, source in [("EXECUTED", "c"), ("OUTPUT_VERIFIED", "b")]:
        item = SpecialistEvidence("parser", status, source * 64, "d" * 64)
        assert (
            _decide(
                _request(required_specialists=("parser",), specialist_executions=(item,))
            ).decision
            == "HOLD"
        )
    assert _decide(_request(test_results=_test_evidence(passed=True))).decision == "HOLD"


def test_qualified_record_requires_fenced_observation(tmp_path: Path) -> None:
    from test_emet_qualification import _registry as registrations

    request = _request()
    with pytest.raises(EmetStoreError):
        EmetStore(str(tmp_path / "db")).record(
            request, _decide(request), recorded_at=NOW, registry=registrations()
        )


def test_replay_refuses_revoked_storage_integrity(tmp_path: Path) -> None:
    path = tmp_path / "db"
    _run(path, candidate_analysis=_analysis())
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE evidence_records SET integrity_status='REVOKED'")
    assert _run(path, candidate_analysis=_analysis())["decision"] == "HOLD"


def test_missing_analysis_never_leaves_executable_job(tmp_path: Path) -> None:
    path = tmp_path / "db"
    assert _run(path)["decision"] == "HOLD"
    if path.exists():
        with closing(sqlite3.connect(path)) as conn:
            assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_replay_rejects_substituted_checkpoint(tmp_path: Path) -> None:
    path = tmp_path / "db"
    _run(path, candidate_analysis=_analysis())
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE auesklis_checkpoints SET sha256='bad' WHERE step='ACQUIRED'")
    assert _run(path, candidate_analysis=_analysis())["decision"] == "HOLD"
