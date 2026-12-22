"""Executable regression tests for the typed SCRIPTOR engineering assignment contract."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from aurex.scriptor import (
    CONTRACT_VERSION,
    MAX_BACKOFF_MS,
    MAX_GENERATION,
    MAX_PATHS,
    MAX_RETRY_ATTEMPTS,
    AssignmentError,
    EngineeringAssignment,
    RetryPolicy,
    validate_assignment,
)

VALID_SHA = "16ac27a" + "0" * 33


def _valid_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "task_id": "TASK-001",
        "writer_id": "writer-agent-7",
        "base_sha": VALID_SHA,
        "generation": 1,
        "paths": ["aurex/scriptor.py", "tests/test_scriptor.py"],
        "retry": {"max_attempts": 3, "backoff_ms": 250},
    }
    payload.update(overrides)
    return payload


def _assert_rejected(
    payload: Mapping[str, object] | EngineeringAssignment,
    code: str,
    **kwargs: Any,
) -> None:
    with pytest.raises(AssignmentError) as excinfo:
        validate_assignment(payload, **kwargs)
    assert excinfo.value.code == code


def test_valid_assignment_parses_to_typed_contract() -> None:
    raw = _valid_payload(contract=CONTRACT_VERSION)
    assignment = validate_assignment(raw)
    assert assignment == EngineeringAssignment(
        task_id="TASK-001",
        writer_id="writer-agent-7",
        base_sha=VALID_SHA,
        generation=1,
        paths=("aurex/scriptor.py", "tests/test_scriptor.py"),
        retry=RetryPolicy(max_attempts=3, backoff_ms=250),
    )
    assert assignment.contract == CONTRACT_VERSION
    assert assignment.authority == "NONE"
    assert assignment.production == "HOLD"
    assert raw["paths"] == ["aurex/scriptor.py", "tests/test_scriptor.py"]


def test_typed_assignment_is_validated_and_returned() -> None:
    assignment = EngineeringAssignment(
        task_id="TASK-002",
        writer_id="writer-agent-7",
        base_sha=VALID_SHA,
        generation=2,
        paths=("aurex/scriptor.py",),
        retry=RetryPolicy(max_attempts=1, backoff_ms=0),
    )
    result = validate_assignment(assignment)
    assert result == assignment
    assert result.paths is assignment.paths


def test_authorized_scope_accepts_exact_path_and_directory_prefix() -> None:
    scope = ("aurex/scriptor.py", "tests/")
    payload = _valid_payload(paths=["aurex/scriptor.py", "tests/test_scriptor.py"])
    assignment = validate_assignment(payload, authorized_scope=scope)
    assert assignment.paths == ("aurex/scriptor.py", "tests/test_scriptor.py")
    # A scope mapping is not retained as mutable authority.
    mutable_scope = ["tests/"]
    assert validate_assignment(
        _valid_payload(paths=["tests/test_scriptor.py"]), authorized_scope=mutable_scope
    ).paths == ("tests/test_scriptor.py",)


@pytest.mark.parametrize(
    "scope,path",
    [
        (("aurex/scriptor.py",), "aurex/other.py"),
        (("tests/",), "tests"),
        (("tests/",), "tests_evil/test_x.py"),
        (("src/",), "aurex/scriptor.py"),
    ],
)
def test_authorized_scope_rejects_unauthorized_paths(
    scope: tuple[str, ...], path: str
) -> None:
    payload = _valid_payload(paths=[path])
    _assert_rejected(payload, "SCOPE_EXPANSION", authorized_scope=scope)


def test_authorized_scope_entry_is_validated() -> None:
    _assert_rejected(
        _valid_payload(),
        "INVALID_SCOPE",
        authorized_scope=("../outside/",),
    )


def test_next_generation_may_shrink_scope_but_never_expand() -> None:
    prior = validate_assignment(_valid_payload())
    next_payload = _valid_payload(generation=2, paths=["aurex/scriptor.py"])
    next_assignment = validate_assignment(next_payload, prior=prior)
    assert next_assignment.generation == 2
    assert next_assignment.paths == ("aurex/scriptor.py",)

    expanded = _valid_payload(generation=2, paths=["aurex/scriptor.py", "aurex/api.py"])
    _assert_rejected(expanded, "SCOPE_EXPANSION", prior=prior)


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"task_id": "OTHER"}, "ASSIGNMENT_LINEAGE_MISMATCH"),
        ({"writer_id": "other-writer"}, "ASSIGNMENT_LINEAGE_MISMATCH"),
        ({"base_sha": "1" * 40}, "ASSIGNMENT_LINEAGE_MISMATCH"),
        ({"generation": 1}, "INVALID_GENERATION"),
        ({"generation": 3}, "INVALID_GENERATION"),
    ],
)
def test_prior_requires_exact_lineage_and_next_generation(
    overrides: dict[str, Any], code: str
) -> None:
    prior = validate_assignment(_valid_payload())
    _assert_rejected(_valid_payload(**overrides), code, prior=prior)


@pytest.mark.parametrize(
    "retry",
    [
        {"max_attempts": 1, "backoff_ms": 0},
        {"max_attempts": MAX_RETRY_ATTEMPTS, "backoff_ms": MAX_BACKOFF_MS},
    ],
)
def test_bounded_retry_extremes_are_accepted(retry: dict[str, int]) -> None:
    assignment = validate_assignment(_valid_payload(retry=retry))
    assert assignment.retry == RetryPolicy(
        max_attempts=retry["max_attempts"], backoff_ms=retry["backoff_ms"]
    )


@pytest.mark.parametrize("task_id", ["", "   ", "bad\nid", "x" * 129, "task/id", "task id", 7])
def test_invalid_task_id_rejected(task_id: object) -> None:
    _assert_rejected(_valid_payload(task_id=task_id), "INVALID_TASK_ID")


@pytest.mark.parametrize("writer_id", ["", "  ", "bad\x00id", "w" * 129, "writer/id", None])
def test_invalid_writer_id_rejected(writer_id: object) -> None:
    _assert_rejected(_valid_payload(writer_id=writer_id), "INVALID_WRITER_ID")


@pytest.mark.parametrize(
    "base_sha",
    [
        "",
        "16ac27a",
        "g" * 40,
        "A" * 40,
        "0" * 41,
        f" {VALID_SHA}",
        f"{VALID_SHA}\n",
        123,
    ],
)
def test_invalid_base_sha_rejected(base_sha: object) -> None:
    _assert_rejected(_valid_payload(base_sha=base_sha), "INVALID_BASE_SHA")


@pytest.mark.parametrize(
    "generation",
    [0, -1, MAX_GENERATION + 1, True, False, "1", 1.0, None],
)
def test_invalid_generation_rejected(generation: object) -> None:
    _assert_rejected(_valid_payload(generation=generation), "INVALID_GENERATION")


@pytest.mark.parametrize(
    "path",
    [
        "../secret.py",
        "a/../../b.py",
        "a/../b.py",
        "..",
        "a/..",
    ],
)
def test_traversal_paths_rejected(path: str) -> None:
    _assert_rejected(_valid_payload(paths=[path]), "TRAVERSAL_PATH")


@pytest.mark.parametrize(
    "path",
    [
        "/etc/passwd",
        "//server/share/file.py",
        "C:/Windows/win.ini",
        "c:relative.py",
        "\\\\server\\share\\file.py",
    ],
)
def test_absolute_paths_rejected(path: str) -> None:
    _assert_rejected(_valid_payload(paths=[path]), "ABSOLUTE_PATH")


@pytest.mark.parametrize(
    "path",
    [
        "",
        ".",
        "./aurex/scriptor.py",
        "aurex//scriptor.py",
        "aurex/scriptor.py/",
        "aurex\\scriptor.py",
        "aurex/\x00scriptor.py",
        "aurex/\nscriptor.py",
        "aurex/./scriptor.py",
        "~/.ssh/id_rsa",
        "a" * 300,
    ],
)
def test_malformed_relative_paths_rejected(path: str) -> None:
    _assert_rejected(_valid_payload(paths=[path]), "INVALID_PATH")


def test_duplicate_paths_rejected() -> None:
    _assert_rejected(
        _valid_payload(paths=["aurex/scriptor.py", "aurex/scriptor.py"]),
        "DUPLICATE_PATH",
    )


@pytest.mark.parametrize("paths", [None, "aurex/scriptor.py", [], ["aurex/scriptor.py", 1]])
def test_paths_container_and_members_are_typed(paths: object) -> None:
    _assert_rejected(_valid_payload(paths=paths), "INVALID_PATHS")


def test_too_many_paths_rejected() -> None:
    paths = [f"aurex/file_{index}.py" for index in range(MAX_PATHS + 1)]
    _assert_rejected(_valid_payload(paths=paths), "INVALID_PATHS")


@pytest.mark.parametrize(
    "retry,code",
    [
        (None, "INVALID_RETRY"),
        ({}, "INVALID_RETRY"),
        ({"max_attempts": 2}, "INVALID_RETRY"),
        ({"max_attempts": 2, "backoff_ms": 10, "extra": 1}, "INVALID_RETRY"),
        ({"max_attempts": 0, "backoff_ms": 10}, "INVALID_RETRY"),
        ({"max_attempts": MAX_RETRY_ATTEMPTS + 1, "backoff_ms": 10}, "INVALID_RETRY"),
        ({"max_attempts": True, "backoff_ms": 10}, "INVALID_RETRY"),
        ({"max_attempts": "2", "backoff_ms": 10}, "INVALID_RETRY"),
        ({"max_attempts": 2, "backoff_ms": -1}, "INVALID_RETRY"),
        ({"max_attempts": 2, "backoff_ms": MAX_BACKOFF_MS + 1}, "INVALID_RETRY"),
        ({"max_attempts": 2, "backoff_ms": False}, "INVALID_RETRY"),
        ({"max_attempts": 2, "backoff_ms": 10.5}, "INVALID_RETRY"),
    ],
)
def test_invalid_retry_parameters_rejected(retry: object, code: str) -> None:
    _assert_rejected(_valid_payload(retry=retry), code)


def test_unknown_top_level_field_rejected() -> None:
    payload = _valid_payload()
    payload["extra_paths"] = ["aurex/api.py"]
    _assert_rejected(payload, "UNKNOWN_FIELD")


def test_unsupported_contract_version_rejected() -> None:
    _assert_rejected(
        _valid_payload(contract="aurex.scriptor.assignment.v999"),
        "CONTRACT_VERSION_UNSUPPORTED",
    )


def test_non_mapping_payload_rejected() -> None:
    _assert_rejected("not-an-assignment", "INVALID_ASSIGNMENT")  # type: ignore[arg-type]
