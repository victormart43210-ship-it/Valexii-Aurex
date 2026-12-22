"""Typed SCRIPTOR engineering assignment contract.

SCRIPTOR is a REA software-recovery writer role. An assignment records the exact
base commit, one bounded generation, the writer, and the only relative paths the
writer may touch. It is a fail-closed validation contract: it grants no
authority, performs no I/O, and never executes or contacts anything.

The module deliberately uses only the standard library and immutable values so
AUESKLIS can validate assignments before EMET or a writer acts on them.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

CONTRACT_VERSION = "aurex.scriptor.assignment.v1"

MAX_IDENTIFIER_LENGTH = 128
MAX_GENERATION = 10_000
MAX_PATHS = 64
MAX_PATH_LENGTH = 256
MAX_RETRY_ATTEMPTS = 5
MAX_BACKOFF_MS = 60_000

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*\Z")
_COMMIT_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DRIVE_PATH = re.compile(r"[A-Za-z]:")
_REQUIRED_FIELDS = frozenset(
    {"task_id", "writer_id", "base_sha", "generation", "paths", "retry"}
)
_OPTIONAL_FIELDS = frozenset({"contract"})
_RETRY_FIELDS = frozenset({"max_attempts", "backoff_ms"})


class AssignmentError(ValueError):
    """A stable, machine-readable rejection of an engineering assignment."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Bounded retry budget for one assignment generation."""

    max_attempts: int
    backoff_ms: int


@dataclass(frozen=True, slots=True)
class EngineeringAssignment:
    """A validated assignment; it carries no production or financial authority."""

    task_id: str
    writer_id: str
    base_sha: str
    generation: int
    paths: tuple[str, ...]
    retry: RetryPolicy
    contract: str = CONTRACT_VERSION
    authority: str = "NONE"
    production: str = "HOLD"


def validate_assignment(
    payload: Mapping[str, object] | EngineeringAssignment,
    *,
    authorized_scope: Iterable[str] | None = None,
    prior: EngineeringAssignment | None = None,
) -> EngineeringAssignment:
    """Validate and return an immutable assignment.

    ``authorized_scope`` entries are exact relative file paths or directory
    prefixes ending in ``/``. When supplied, every assigned path must fall
    inside that ceiling. ``prior`` binds a retry to the same task, writer, base
    SHA and path set: only the next generation is accepted, and paths may shrink
    but never expand.
    """
    if isinstance(payload, EngineeringAssignment):
        assignment = _validate_typed(payload)
    elif isinstance(payload, Mapping):
        assignment = _parse_mapping(payload)
    else:
        raise AssignmentError(
            "INVALID_ASSIGNMENT", "assignment must be a mapping or EngineeringAssignment"
        )

    if authorized_scope is not None:
        _validate_authorized_scope(assignment, authorized_scope)
    if prior is not None:
        _validate_prior(assignment, prior)
    return assignment


def _validate_typed(assignment: EngineeringAssignment) -> EngineeringAssignment:
    if assignment.contract != CONTRACT_VERSION:
        raise AssignmentError(
            "CONTRACT_VERSION_UNSUPPORTED",
            f"expected {CONTRACT_VERSION!r}, got {assignment.contract!r}",
        )
    if assignment.authority != "NONE" or assignment.production != "HOLD":
        raise AssignmentError(
            "AUTHORITY_REFUSED", "assignments cannot carry authority or leave production HOLD"
        )
    _identifier(assignment.task_id, "INVALID_TASK_ID", "task id")
    _identifier(assignment.writer_id, "INVALID_WRITER_ID", "writer id")
    _base_sha(assignment.base_sha)
    _generation(assignment.generation)
    _paths(assignment.paths)
    _retry_values(assignment.retry.max_attempts, assignment.retry.backoff_ms)
    return assignment


def _parse_mapping(payload: Mapping[str, object]) -> EngineeringAssignment:
    unknown = set(payload) - _REQUIRED_FIELDS - _OPTIONAL_FIELDS
    if unknown:
        raise AssignmentError("UNKNOWN_FIELD", f"unexpected fields: {sorted(unknown)!r}")

    contract = payload.get("contract", CONTRACT_VERSION)
    if contract != CONTRACT_VERSION:
        raise AssignmentError(
            "CONTRACT_VERSION_UNSUPPORTED", f"expected {CONTRACT_VERSION!r}, got {contract!r}"
        )

    task_id = payload.get("task_id")
    writer_id = payload.get("writer_id")
    base_sha = payload.get("base_sha")
    generation = payload.get("generation")
    paths = payload.get("paths")
    retry = payload.get("retry")

    validated_task_id = _identifier(task_id, "INVALID_TASK_ID", "task id")
    validated_writer_id = _identifier(writer_id, "INVALID_WRITER_ID", "writer id")
    validated_base_sha = _base_sha(base_sha)
    validated_generation = _generation(generation)
    validated_paths = _paths(paths)
    validated_retry = _retry(retry)

    return EngineeringAssignment(
        task_id=validated_task_id,
        writer_id=validated_writer_id,
        base_sha=validated_base_sha,
        generation=validated_generation,
        paths=validated_paths,
        retry=validated_retry,
    )


def _identifier(value: object, code: str, label: str) -> str:
    if not isinstance(value, str):
        raise AssignmentError(
            code,
            f"{label} must be 1..{MAX_IDENTIFIER_LENGTH} printable identifier characters",
        )
    if not 1 <= len(value) <= MAX_IDENTIFIER_LENGTH or _IDENTIFIER.fullmatch(value) is None:
        raise AssignmentError(
            code,
            f"{label} must be 1..{MAX_IDENTIFIER_LENGTH} printable identifier characters",
        )
    return value


def _base_sha(value: object) -> str:
    if not isinstance(value, str):
        raise AssignmentError("INVALID_BASE_SHA", "an exact 40-character lowercase Git SHA is required")
    if _COMMIT_SHA.fullmatch(value) is None:
        raise AssignmentError("INVALID_BASE_SHA", "an exact 40-character lowercase Git SHA is required")
    return value


def _generation(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise AssignmentError(
            "INVALID_GENERATION", f"generation must be an integer in 1..{MAX_GENERATION}"
        )
    if not 1 <= value <= MAX_GENERATION:
        raise AssignmentError(
            "INVALID_GENERATION", f"generation must be an integer in 1..{MAX_GENERATION}"
        )
    return value


def _paths(value: object) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)) or not value or len(value) > MAX_PATHS:
        raise AssignmentError(
            "INVALID_PATHS", f"paths must be a non-empty list or tuple of at most {MAX_PATHS} entries"
        )

    validated: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise AssignmentError("INVALID_PATHS", "every authorized path must be a string")
        path = _relative_path(item, allow_directory=False)
        if path in seen:
            raise AssignmentError("DUPLICATE_PATH", f"duplicate authorized path: {path!r}")
        seen.add(path)
        validated.append(path)
    return tuple(validated)


def _retry(value: object) -> RetryPolicy:
    if not isinstance(value, Mapping) or set(value) != _RETRY_FIELDS:
        raise AssignmentError(
            "INVALID_RETRY", "retry must contain exactly max_attempts and backoff_ms"
        )
    return _retry_values(value["max_attempts"], value["backoff_ms"])


def _retry_values(max_attempts: object, backoff_ms: object) -> RetryPolicy:
    if isinstance(max_attempts, bool) or not isinstance(max_attempts, int):
        raise AssignmentError(
            "INVALID_RETRY", f"max_attempts must be an integer in 1..{MAX_RETRY_ATTEMPTS}"
        )
    if not 1 <= max_attempts <= MAX_RETRY_ATTEMPTS:
        raise AssignmentError(
            "INVALID_RETRY", f"max_attempts must be an integer in 1..{MAX_RETRY_ATTEMPTS}"
        )
    if isinstance(backoff_ms, bool) or not isinstance(backoff_ms, int):
        raise AssignmentError(
            "INVALID_RETRY", f"backoff_ms must be an integer in 0..{MAX_BACKOFF_MS}"
        )
    if not 0 <= backoff_ms <= MAX_BACKOFF_MS:
        raise AssignmentError(
            "INVALID_RETRY", f"backoff_ms must be an integer in 0..{MAX_BACKOFF_MS}"
        )
    return RetryPolicy(max_attempts=max_attempts, backoff_ms=backoff_ms)


def _relative_path(value: object, *, allow_directory: bool) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_PATH_LENGTH:
        raise AssignmentError(
            "INVALID_PATH", f"path must be a string of 1..{MAX_PATH_LENGTH} characters"
        )
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise AssignmentError("INVALID_PATH", "path contains a control character")
    if value.startswith("/") or value.startswith("\\") or _DRIVE_PATH.match(value):
        raise AssignmentError("ABSOLUTE_PATH", f"absolute path is not allowed: {value!r}")
    if "\\" in value:
        raise AssignmentError("INVALID_PATH", "only forward-slash relative paths are allowed")
    if value.startswith("~"):
        raise AssignmentError("INVALID_PATH", "home-relative paths are not allowed")

    candidate = value[:-1] if allow_directory and value.endswith("/") else value
    if not candidate or candidate.endswith("/"):
        raise AssignmentError("INVALID_PATH", f"malformed relative path: {value!r}")

    segments = candidate.split("/")
    if any(segment == ".." for segment in segments):
        raise AssignmentError("TRAVERSAL_PATH", f"parent traversal is not allowed: {value!r}")
    if any(segment in ("", ".") for segment in segments):
        raise AssignmentError("INVALID_PATH", f"path is not normalized: {value!r}")
    if posixpath.normpath(candidate) != candidate:
        raise AssignmentError("INVALID_PATH", f"path is not normalized: {value!r}")
    return value


def _validate_authorized_scope(
    assignment: EngineeringAssignment, scope: Iterable[str]
) -> None:
    if isinstance(scope, (str, bytes)):
        raise AssignmentError("INVALID_SCOPE", "authorized scope must be a collection of paths")

    entries: list[str] = []
    seen: set[str] = set()
    for item in scope:
        try:
            entry = _relative_path(item, allow_directory=True)
        except AssignmentError as error:
            raise AssignmentError("INVALID_SCOPE", f"invalid scope entry: {item!r}") from error
        if entry in seen:
            raise AssignmentError("INVALID_SCOPE", f"duplicate scope entry: {entry!r}")
        seen.add(entry)
        entries.append(entry)

    for path in assignment.paths:
        if not any(_inside(path, entry) for entry in entries):
            raise AssignmentError(
                "SCOPE_EXPANSION", f"path {path!r} is outside the authorized scope"
            )


def _inside(path: str, entry: str) -> bool:
    if entry.endswith("/"):
        return len(path) > len(entry) and path.startswith(entry)
    return path == entry


def _validate_prior(
    assignment: EngineeringAssignment, prior: EngineeringAssignment
) -> None:
    if not isinstance(prior, EngineeringAssignment):
        raise AssignmentError("INVALID_PRIOR", "prior must be an EngineeringAssignment")
    if (assignment.task_id, assignment.writer_id, assignment.base_sha) != (
        prior.task_id,
        prior.writer_id,
        prior.base_sha,
    ):
        raise AssignmentError(
            "ASSIGNMENT_LINEAGE_MISMATCH", "task, writer and exact base SHA must not change"
        )
    if assignment.generation != prior.generation + 1:
        raise AssignmentError(
            "INVALID_GENERATION", "a retry must advance exactly one generation"
        )
    if not set(assignment.paths).issubset(prior.paths):
        raise AssignmentError(
            "SCOPE_EXPANSION", "a retry may shrink the authorized path set but never expand it"
        )
