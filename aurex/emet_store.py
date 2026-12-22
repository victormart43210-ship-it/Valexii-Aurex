"""Durable, idempotent persistence for EMET qualifications and IMPERIUM events.

The store reuses the repository's canonical SQLite connection (``get_db``) so a
qualification slice does not introduce a second database kernel. Persistence is
append-only and conflict-aware: replaying the same decision is idempotent, while
a different decision for the same deterministic qualification identity is
rejected rather than silently overwritten.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aurex.database import DEFAULT_DB_PATH, get_db
from aurex.emet import (
    ADVISORY_CONTRACT_VERSION,
    ADVISORY_EVENT_TYPE,
    EVENT_CONTRACT_VERSION,
    QUALIFICATION_EVENT_TYPE,
    QUALIFICATION_ID_FIELDS,
    QualificationRequest,
    QualificationResult,
    VerifierRegistry,
    canonical_request_json,
    canonical_result_json,
    event_payload,
    imperium_event_id,
    qualification_identity,
    qualify,
    request_payload,
)
from aurex.emet import CONTRACT_VERSION as QUALIFICATION_CONTRACT_VERSION
from aurex.evidence_kernel import canonical_json, digest
from aurex.fenced_worker import observation_digest

CONTRACT_VERSION = "aurex.emet.store.v1"


_REQUEST_KEYS = frozenset(field.name for field in fields(QualificationRequest))
_RESULT_KEYS = frozenset(field.name for field in fields(QualificationResult))
_REQUEST_COLUMNS = tuple(name for name in QUALIFICATION_ID_FIELDS if name != "contract")


class EmetStoreError(ValueError):
    """Raised when persisted qualification history would be corrupted."""


@dataclass(frozen=True, slots=True)
class StoredQualification:
    qualification_id: str
    decision: str
    authorization: str
    permitted_effect: str
    result_digest: str
    recorded_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "qualification_id": self.qualification_id,
            "decision": self.decision,
            "authorization": self.authorization,
            "permitted_effect": self.permitted_effect,
            "result_digest": self.result_digest,
            "recorded_at": self.recorded_at,
        }


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def _canonical_dict(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def validate_event_read_scope(tenant_id: str, limit: int) -> None:
    """Bound an event read before any connection is opened, present or absent."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id is required")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("limit must be an integer in 1..200")


class EmetStore:
    def __init__(self, db_path: str = DEFAULT_DB_PATH) -> None:
        self.db_path = db_path
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        return get_db(self.db_path)

    def _ensure_schema(self) -> None:
        conn = self._connect()
        try:
            with conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS emet_qualifications (
                        qualification_id TEXT PRIMARY KEY,
                        tenant_id TEXT NOT NULL,
                        assignment_id TEXT NOT NULL,
                        assignment_generation INTEGER NOT NULL,
                        evidence_generation INTEGER NOT NULL,
                        writer_id TEXT NOT NULL,
                        verifier_id TEXT NOT NULL,
                        base_sha TEXT NOT NULL,
                        candidate_sha TEXT NOT NULL,
                        evidence_digest TEXT NOT NULL,
                        decision TEXT NOT NULL,
                        authorization TEXT NOT NULL,
                        permitted_effect TEXT NOT NULL,
                        result_digest TEXT NOT NULL,
                        request_json TEXT NOT NULL,
                        result_json TEXT NOT NULL,
                        recorded_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS imperium_events (
                        event_id TEXT PRIMARY KEY,
                        qualification_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        contract TEXT NOT NULL,
                        tenant_id TEXT NOT NULL,
                        assignment_id TEXT NOT NULL,
                        assignment_generation INTEGER NOT NULL,
                        candidate_sha TEXT NOT NULL,
                        evidence_digest TEXT NOT NULL,
                        qualification_state TEXT NOT NULL,
                        authority_state TEXT NOT NULL,
                        permitted_effect TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        occurred_at TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        UNIQUE (qualification_id, sequence)
                    )
                    """
                )
                columns = {row["name"] for row in conn.execute("PRAGMA table_info(emet_qualifications)")}
                if "result_digest" not in columns:
                    # A legacy row cannot be independently upgraded from its own result JSON.
                    raise EmetStoreError("INCONSISTENT_QUALIFICATION")
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_emet_qualifications_assignment
                    ON emet_qualifications (tenant_id, assignment_id, assignment_generation)
                    """
                )
        finally:
            conn.close()

    @staticmethod
    def _check_observation(conn: sqlite3.Connection, request: dict[str, Any]) -> None:
        """Do not promote a caller-supplied fence or a substituted successful job."""
        try:
            EmetStore._check_observation_binding(conn, request)
        except EmetStoreError:
            raise
        except (KeyError, IndexError, ValueError, TypeError, sqlite3.Error) as error:
            raise EmetStoreError("INVALID_FENCE_EVIDENCE") from error

    @staticmethod
    def _check_observation_binding(conn: sqlite3.Connection, request: dict[str, Any]) -> None:
        lease = request["lease"]
        tests = request["test_results"]
        if not isinstance(lease, dict) or lease.get("valid") is not True or not isinstance(tests, dict):
            raise EmetStoreError("MISSING_FENCE")
        row = conn.execute(
            """SELECT j.*, e.sha256 FROM jobs j JOIN evidence_records e ON j.evidence_id=e.id
               WHERE j.id=? AND j.state='succeeded' AND e.integrity_status='RECORDED'
               AND e.capability_id=j.kind AND e.kind='offline_probe' AND e.collected_at=j.updated_at""",
            (lease["job_id"],),
        ).fetchone()
        if (
            row is None
            or row["worker_id"] != lease["worker_id"]
            or row["lease_generation"] != lease["lease_generation"]
            or row["sha256"] != request["evidence_digest"]
        ):
            raise EmetStoreError("STALE_OR_MISSING_OBSERVATION")
        checkpoint = conn.execute(
            """SELECT c.payload_json, c.sha256, a.paths_json
               FROM auesklis_checkpoints c JOIN auesklis_assignments a ON a.job_id=c.job_id
               WHERE c.job_id=? AND c.worker_id=? AND c.lease_generation=? AND c.step='ACQUIRED'
                 AND a.task_id=? AND a.generation=? AND a.writer_id=? AND a.base_sha=?""",
            (
                lease["job_id"],
                lease["worker_id"],
                lease["lease_generation"],
                request["assignment_id"],
                request["assignment_generation"],
                request["writer_id"],
                request["base_sha"],
            ),
        ).fetchone()
        if (
            not checkpoint
            or json.loads(checkpoint["paths_json"]) != list(request["authorized_paths"])
            or observation_digest(json.loads(checkpoint["payload_json"])) != checkpoint["sha256"]
            or json.loads(checkpoint["payload_json"])["lease_expires_at"] != _iso(datetime.fromisoformat(lease["expires_at"]))
            or row["updated_at"] != _iso(datetime.fromisoformat(request["evidence_observed_at"]))
        ):
            raise EmetStoreError("INVALID_FENCE_EVIDENCE")
        try:
            result_obj = json.loads(row["result_json"])
        except (ValueError, TypeError) as error:
            raise EmetStoreError("CONFLICTING_OBSERVATION") from error
        if not isinstance(result_obj, dict) or result_obj.get("evidence_id") != row["evidence_id"]:
            raise EmetStoreError("CONFLICTING_OBSERVATION")
        observation = result_obj.get("observation")
        if not isinstance(observation, dict):
            raise EmetStoreError("CONFLICTING_OBSERVATION")
        probe = observation.get("probe")
        if not isinstance(probe, dict) or probe.get("passed") is not True:
            raise EmetStoreError("CONFLICTING_OBSERVATION")
        binding = probe.get("source_binding")
        if not isinstance(binding, dict):
            raise EmetStoreError("CONFLICTING_OBSERVATION")
        if (
            observation_digest(observation) != row["sha256"]
            or observation.get("task_id") != request["assignment_id"]
            or observation.get("writer_id") != request["writer_id"]
            or observation.get("generation") != request["assignment_generation"]
            or observation.get("base_sha") != request["base_sha"]
            or binding.get("tenant") != request["tenant_id"]
            or binding.get("candidate") != request["candidate_sha"]
            or binding.get("paths") != list(request["changed_paths"])
            or binding.get("tests") != tests["results_digest"]
            or binding.get("verifier") != request["verifier_id"]
        ):
            raise EmetStoreError("CONFLICTING_OBSERVATION")

    def record(
        self,
        request: QualificationRequest,
        result: QualificationResult,
        *,
        recorded_at: datetime,
        registry: VerifierRegistry | None = None,
    ) -> StoredQualification:
        if not isinstance(request, QualificationRequest):
            raise TypeError("request must be a QualificationRequest")
        if not isinstance(result, QualificationResult):
            raise TypeError("result must be a QualificationResult")
        if result.decision == "QUALIFIED":
            if registry is None or qualify(request, registry, now=recorded_at) != result:
                raise EmetStoreError("UNVERIFIED_QUALIFICATION")
        elif (
            result.decision != "HOLD"
            or not result.reasons
            or result.authorization != "NONE"
            or result.permitted_effect != "NONE"
            or digest({k: v for k, v in result.to_dict().items() if k != "digest"}) != result.digest
        ):
            raise EmetStoreError("INVALID_QUALIFICATION_RESULT")
        qualification_id = qualification_identity(request)
        request_json = canonical_request_json(request)
        result_json = canonical_result_json(result)
        recorded = _iso(recorded_at)

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            if result.decision == "QUALIFIED":
                self._check_observation(conn, request_payload(request))
            row = conn.execute(
                "SELECT * FROM emet_qualifications WHERE qualification_id = ?",
                (qualification_id,),
            ).fetchone()
            if row is not None:
                self._checked_decision(conn, row)
                if row["request_json"] != request_json:
                    raise EmetStoreError("CONFLICTING_QUALIFICATION_REQUEST")
                if row["result_json"] != result_json:
                    raise EmetStoreError("CONFLICTING_QUALIFICATION_RESULT")
                conn.commit()
                return self._stored(row)
            conn.execute(
                """
                INSERT INTO emet_qualifications (
                    qualification_id, tenant_id, assignment_id, assignment_generation,
                    evidence_generation, writer_id, verifier_id, base_sha, candidate_sha,
                    evidence_digest, decision, authorization, permitted_effect,
                    result_digest, request_json, result_json, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    qualification_id,
                    request.tenant_id,
                    request.assignment_id,
                    request.assignment_generation,
                    request.evidence_generation,
                    request.writer_id,
                    request.verifier_id,
                    request.base_sha,
                    request.candidate_sha,
                    request.evidence_digest,
                    result.decision,
                    result.authorization,
                    result.permitted_effect,
                    result.digest,
                    request_json,
                    result_json,
                    recorded,
                ),
            )
            self._decision_event(conn, request, result, recorded)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
        return StoredQualification(
            qualification_id=qualification_id,
            decision=result.decision,
            authorization=result.authorization,
            permitted_effect=result.permitted_effect,
            result_digest=result.digest,
            recorded_at=recorded,
        )

    def append_event(
        self,
        request: QualificationRequest,
        result: QualificationResult,
        *,
        occurred_at: datetime,
    ) -> dict[str, Any]:
        qualification_id = qualification_identity(request)
        _iso(occurred_at)
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM emet_qualifications WHERE qualification_id = ?", (qualification_id,)
            ).fetchone()
            if row is None:
                raise EmetStoreError("QUALIFICATION_NOT_RECORDED")
            stored = self._checked_decision(conn, row)
            if row["request_json"] != canonical_request_json(request) or row[
                "result_json"
            ] != canonical_result_json(result):
                raise EmetStoreError("CONFLICTING_EVENT")
            return dict(stored["events"][0])

    @staticmethod
    def _decision_event(
        conn: sqlite3.Connection,
        request: QualificationRequest,
        result: QualificationResult,
        recorded: str,
    ) -> dict[str, Any]:
        event = event_payload(
            request,
            result,
            qualification_id=qualification_identity(request),
            occurred_at=datetime.fromisoformat(recorded),
            sequence=1,
        )
        EmetStore._insert_event(conn, event)
        return event

    @staticmethod
    def _checked_qualification(row: sqlite3.Row) -> tuple[dict[str, Any], dict[str, Any]]:
        """Verify the complete persisted binding, including both copies of the digest."""
        try:
            request = json.loads(row["request_json"])
            result = json.loads(row["result_json"])
            if (
                not isinstance(request, dict) or request.keys() != _REQUEST_KEYS
                or not isinstance(result, dict) or result.keys() != _RESULT_KEYS
            ):
                raise EmetStoreError("INCONSISTENT_QUALIFICATION")
            seed = {key: request[key] for key in QUALIFICATION_ID_FIELDS}
            expected = digest({k: v for k, v in result.items() if k != "digest"})
            consistent = (
                request["contract"] == result["contract"] == QUALIFICATION_CONTRACT_VERSION
                and row["qualification_id"] == "emet_q_" + digest(seed)[:32]
                and row["request_json"] == canonical_json(request).decode()
                and row["result_json"] == canonical_json(result).decode()
                and row["result_digest"] == result["digest"] == expected
                and all(row[key] == request[key] for key in _REQUEST_COLUMNS)
                and row["decision"] == result["decision"] in ("HOLD", "QUALIFIED")
                and row["authorization"] == result["authorization"] == "NONE"
                and row["permitted_effect"] == result["permitted_effect"] == "NONE"
            )
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise EmetStoreError("INCONSISTENT_QUALIFICATION") from error
        if not consistent:
            raise EmetStoreError("INCONSISTENT_QUALIFICATION")
        return request, result

    @staticmethod
    def _expected_qualification_event(row: sqlite3.Row) -> dict[str, Any]:
        qualification_id = row["qualification_id"]
        return {
            "contract": EVENT_CONTRACT_VERSION,
            "event_id": imperium_event_id(
                qualification_id,
                contract=EVENT_CONTRACT_VERSION,
                event_type=QUALIFICATION_EVENT_TYPE,
            ),
            "event_type": QUALIFICATION_EVENT_TYPE,
            "tenant_id": row["tenant_id"],
            "assignment_id": row["assignment_id"],
            "assignment_generation": row["assignment_generation"],
            "source_identity": {
                "base_sha": row["base_sha"],
                "writer_id": row["writer_id"],
                "verifier_id": row["verifier_id"],
            },
            "candidate_sha": row["candidate_sha"],
            "evidence_digest": row["evidence_digest"],
            "qualification_state": row["decision"],
            "authority_state": row["authorization"],
            "permitted_effect": row["permitted_effect"],
            "qualification_id": qualification_id,
            "qualification_digest": row["result_digest"],
            "sequence": 1,
            "occurred_at": row["recorded_at"],
        }

    @staticmethod
    def _checked_event_in_store(conn: sqlite3.Connection, event: dict[str, Any]) -> None:
        contract = event.get("contract")
        event_type = event.get("event_type")
        if contract == ADVISORY_CONTRACT_VERSION and event_type == ADVISORY_EVENT_TYPE:
            EmetStore._check_advisory(conn, event)
            return
        if contract != EVENT_CONTRACT_VERSION or event_type != QUALIFICATION_EVENT_TYPE:
            raise EmetStoreError("INCONSISTENT_EVENT")
        try:
            row = conn.execute(
                "SELECT * FROM emet_qualifications WHERE qualification_id = ?",
                (event.get("qualification_id"),),
            ).fetchone()
        except sqlite3.OperationalError as error:
            raise EmetStoreError("INCONSISTENT_EVENT") from error
        if row is None:
            raise EmetStoreError("INCONSISTENT_EVENT")
        request, result = EmetStore._checked_qualification(row)
        if result["decision"] == "QUALIFIED":
            EmetStore._check_observation(conn, request)
        if event != EmetStore._expected_qualification_event(row):
            raise EmetStoreError("INCONSISTENT_EVENT")

    @staticmethod
    def _checked_event(row: sqlite3.Row) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload_json"])
        except (ValueError, TypeError) as error:
            raise EmetStoreError("INCONSISTENT_EVENT") from error
        if (
            not isinstance(payload, dict)
            or any(payload.get(k) != row[k] for k in row.keys() if k != "payload_json")
            or payload.get("authority_state") != "NONE"
            or payload.get("permitted_effect") != "NONE"
        ):
            raise EmetStoreError("INCONSISTENT_EVENT")
        try:
            expected = imperium_event_id(
                payload["qualification_id"],
                contract=payload["contract"],
                event_type=payload["event_type"],
            )
        except (KeyError, TypeError, ValueError) as error:
            raise EmetStoreError("INCONSISTENT_EVENT") from error
        if payload.get("event_id") != expected:
            raise EmetStoreError("INCONSISTENT_EVENT")
        return payload

    @staticmethod
    def _insert_event(conn: sqlite3.Connection, event: dict[str, Any]) -> None:
        """Caller owns the transaction containing the decision or fenced observation."""
        qualification_id = event["qualification_id"]
        existing = conn.execute(
            "SELECT * FROM imperium_events WHERE event_id = ?", (event["event_id"],)
        ).fetchone()
        if existing is not None:
            if EmetStore._checked_event(existing) != event:
                raise EmetStoreError("CONFLICTING_EVENT")
            return
        payload_json = _canonical_dict(event)
        conn.execute(
            """
            INSERT INTO imperium_events (
                event_id, qualification_id, event_type, contract, tenant_id,
                assignment_id, assignment_generation, candidate_sha, evidence_digest,
                qualification_state, authority_state, permitted_effect, sequence,
                occurred_at, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_id"],
                qualification_id,
                event["event_type"],
                event["contract"],
                event["tenant_id"],
                event["assignment_id"],
                event["assignment_generation"],
                event["candidate_sha"],
                event["evidence_digest"],
                event["qualification_state"],
                event["authority_state"],
                event["permitted_effect"],
                event["sequence"],
                event["occurred_at"],
                payload_json,
            ),
        )

    def get(self, qualification_id: str) -> StoredQualification | None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            row = conn.execute(
                "SELECT * FROM emet_qualifications WHERE qualification_id = ?",
                (qualification_id,),
            ).fetchone()
            if row is None:
                return None
            self._checked_decision(conn, row)
            return self._stored(row)

    def find(
        self,
        tenant_id: str,
        assignment_id: str,
        assignment_generation: int,
    ) -> list[StoredQualification]:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT * FROM emet_qualifications "
                "WHERE tenant_id = ? AND assignment_id = ? AND assignment_generation = ? "
                "ORDER BY recorded_at ASC, qualification_id ASC",
                (tenant_id, assignment_id, assignment_generation),
            ).fetchall()
            for row in rows:
                self._checked_decision(conn, row)
            return [self._stored(row) for row in rows]

    def events(self, qualification_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT * FROM imperium_events WHERE qualification_id = ? ORDER BY sequence ASC",
                (qualification_id,),
            ).fetchall()
            events = [self._checked_event(row) for row in rows]
            for event in events:
                self._checked_event_in_store(conn, event)
            return events

    def list_events(self, tenant_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return verified IMPERIUM events scoped strictly to ``tenant_id``."""
        return self.read_events(self.db_path, tenant_id, limit=limit)

    @classmethod
    def read_events(cls, db_path: str, tenant_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Use one read-only snapshot without running schema initialization."""
        validate_event_read_scope(tenant_id, limit)
        uri = Path(db_path).absolute().as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("BEGIN")
                if not conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='imperium_events'"
                ).fetchone():
                    return []
                rows = conn.execute(
                    "SELECT * FROM imperium_events WHERE tenant_id = ? "
                    "ORDER BY occurred_at DESC, sequence DESC, event_id ASC LIMIT ?",
                    (tenant_id, limit),
                ).fetchall()
                events = [cls._checked_event(row) for row in rows]
                for event in events:
                    cls._checked_event_in_store(conn, event)
                return events
        except sqlite3.Error as error:
            raise EmetStoreError("DATABASE_UNAVAILABLE") from error

    @staticmethod
    def _check_advisory(conn: sqlite3.Connection, event: dict[str, Any]) -> None:
        row = conn.execute(
            """SELECT j.result_json, j.updated_at, j.evidence_id, e.kind, e.sha256 FROM jobs j
               JOIN evidence_records e ON j.evidence_id=e.id
               WHERE j.id=? AND j.lease_generation=? AND j.state='succeeded'
                 AND e.integrity_status='RECORDED' AND e.capability_id=j.kind
                 AND e.collected_at=j.updated_at AND j.worker_id='dispater'
                 AND ((j.kind='dispater.synthetic.v1' AND e.kind='synthetic_csv')
                   OR (j.kind='dispater.synthetic.xlsx.v1' AND e.kind='synthetic_xlsx'))""",
            (event["assignment_id"], event["assignment_generation"]),
        ).fetchone()
        if row is None:
            raise EmetStoreError("INCONSISTENT_EVENT")
        try:
            result = json.loads(row["result_json"])
            observation = result["observation"]
            finding, = observation["report"]["findings"]
            params = observation["params"]
            prefix = "emet_ax_" if row["kind"] == "synthetic_xlsx" else "emet_a_"
            valid = (
                observation_digest(observation) == row["sha256"] == event["evidence_digest"]
                and result["evidence_id"] == row["evidence_id"] == "ev-" + event["assignment_id"]
                and event["qualification_id"] == prefix + digest(event["assignment_id"])
                and event["dataset_type"] == "SYNTHETIC" and event["sequence"] == 1
                and row["updated_at"] == event["occurred_at"]
                and params["tenant"] == event["tenant_id"]
                and params["authorization"] == event["authorization_id"]
                and params["reviewer"] == event["reviewer_id"]
                and params["rules"] == event["rule_sha256"]
                and observation["sources"] == event["sources"]
                and digest(finding) == event["candidate_sha"]
                and finding["finding_id"] == event["finding_id"]
                and finding["exposure_usd"] == event["exposure"]
                and event["currency"] == "USD"
                and event["confirmed_recovery"] == "0.00"
                and event["human_review_required"] is True
                and event["qualification_state"] == "QUALIFIED_ADVISORY"
                and "source_identity" not in event
            )
        except (TypeError, KeyError, ValueError) as error:
            raise EmetStoreError("INCONSISTENT_EVENT") from error
        if not valid:
            raise EmetStoreError("INCONSISTENT_EVENT")

    @classmethod
    def _checked_decision(
        cls, conn: sqlite3.Connection, row: sqlite3.Row
    ) -> dict[str, Any]:
        request, result = cls._checked_qualification(row)
        events = [
            cls._checked_event(event)
            for event in conn.execute(
                "SELECT * FROM imperium_events WHERE qualification_id=?",
                (row["qualification_id"],),
            )
        ]
        if events != [cls._expected_qualification_event(row)]:
            raise EmetStoreError("INCONSISTENT_EVENT")
        if result["decision"] == "QUALIFIED":
            cls._check_observation(conn, request)
        return {
            "qualification_id": row["qualification_id"],
            "request": request,
            "result": result,
            "recorded_at": row["recorded_at"],
            "events": events,
        }

    def replay(self, *, scope: tuple[str, str, int] | None = None) -> list[dict[str, Any]]:
        # Read the complete decision and its event from the same SQLite snapshot.
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            where = (
                " WHERE tenant_id=? AND assignment_id=? AND assignment_generation=?"
                if scope is not None
                else ""
            )
            rows = conn.execute(
                "SELECT * FROM emet_qualifications" + where
                + " ORDER BY recorded_at ASC, qualification_id ASC",
                scope if scope is not None else (),
            )
            return [self._checked_decision(conn, row) for row in rows]

    @staticmethod
    def _stored(row: sqlite3.Row) -> StoredQualification:
        return StoredQualification(
            qualification_id=row["qualification_id"],
            decision=row["decision"],
            authorization=row["authorization"],
            permitted_effect=row["permitted_effect"],
            result_digest=row["result_digest"],
            recorded_at=row["recorded_at"],
        )
