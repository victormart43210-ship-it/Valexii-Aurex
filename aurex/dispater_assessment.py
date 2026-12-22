"""Local advisory workbook assessment and separately governed synthetic audit cases."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sqlite3
import stat
from collections import Counter
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from aurex.customer_sovereignty import assert_no_effect
from aurex.database import create_job, get_db
from aurex.dispater_documents import inspect_xlsx_workbook
from aurex.dispater_envelope import compute_sha256
from aurex.dispater_ingest import (
    REQUIRED,
    IngestError,
    _payment_reconciliation,
    ingest_source,
    ingest_xlsx_workbook,
    validate_workbook_scope,
)
from aurex.dispater_intelligence import (
    DUPLICATE_EXPENSE,
    OVERBILLING,
    UNDERBILLING,
    UNVERIFIED,
    RevenueLeakageEngine,
    parse_money,
    verify_receipt,
)
from aurex.dispater_intelligence import digest as record_digest
from aurex.emet import (
    ADVISORY_CONTRACT_VERSION,
    ADVISORY_EVENT_TYPE,
    VerifierRegistry,
    imperium_event_id,
    qualify_advisory,
    qualify_workbook_finding,
    qualify_workbook_source,
    require_synthetic_access,
)
from aurex.emet_store import EmetStore
from aurex.evidence_kernel import EvidenceGraph, EvidenceRecord, digest
from aurex.fenced_worker import _finalize_observation, claim_job, fail_job, observation_digest
from aurex.relationships.explain import explain_finding

TENANT = "synthetic-yard"
KIND = "dispater.synthetic.v1"
KIND_XLSX = "dispater.synthetic.xlsx.v1"
ROOT = Path(__file__).resolve().parents[1] / "examples" / "industrial_synthetic"
SOURCES = (
    ("jobs", "77a3a68b5777e4b467b619096f2c3ef44f8fee907387a465ef4a47964d44afd7"),
    ("invoices", "5d2242107f2b66b6d934589d08633aaf9117cb2f5d224f52a6c259bcdbc0aec6"),
    ("rates", "b531c50ca3e5b61903438937fa0b44ca2a54926a47375d4ae829f0a892ebd1ce"),
)
XLSX_SOURCE = (
    "industrial_assessment.xlsx",
    "9ce240a3db9f33333afc89e5405ad20101ceaf3caa19dc2dc845fc257515145a",
)
RULES: tuple[str, ...] = (
    "flat-rate.v1",
    "USD",
    "open",
    "inclusive dates",
    "rate minus billed",
    "positive cents only",
)
RULE_DIGEST = "ebf0e6f33644e6034214e285131850a659aeb7995b43d5a0f647ba369577bb19"


@dataclass(frozen=True, slots=True)
class AssessmentEvent:
    event_id: str
    qualification_id: str
    assignment_id: str
    assignment_generation: int
    candidate_sha: str
    evidence_digest: str
    occurred_at: str
    finding_id: str
    exposure: str
    sources: list[dict[str, str]]
    xaeli_explanation: dict[str, str]
    authorization_id: str
    reviewer_id: str
    rule_version: str = RULES[0]
    rule_sha256: str = RULE_DIGEST
    currency: str = RULES[1]
    contract: str = ADVISORY_CONTRACT_VERSION
    event_type: str = ADVISORY_EVENT_TYPE
    tenant_id: str = TENANT
    dataset_type: str = "SYNTHETIC"
    qualification_state: str = "QUALIFIED_ADVISORY"
    authority_state: str = "NONE"
    permitted_effect: str = "NONE"
    confirmed_recovery: str = "0.00"
    human_review_required: bool = True
    sequence: int = 1


def _read_csv(table: str) -> bytes:
    # No symlinks, device streams, archive expansion or arbitrary input paths.
    directory = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(table + ".csv", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("REGULAR_CSV_REQUIRED")
            return stream.read(4097)
    finally:
        os.close(directory)


def _cents(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,9}\.[0-9]{2}", value):
        raise ValueError("INVALID_USD")
    return int(value.replace(".", ""))


def _verify(
    raw: dict[str, bytes],
    report: dict[str, Any],
    graph: EvidenceGraph,
    registry: VerifierRegistry,
    reviewer: str,
) -> dict[str, Any]:
    """Use original rows and integer cents, independent of the engine's joins and Decimal totals."""
    rows = []
    evidence = []
    for table, expected in SOURCES:
        source = raw[table]
        if compute_sha256(source) != expected:
            raise ValueError("SOURCE_CHANGED")
        header, values = list(csv.reader(io.StringIO(source.decode("ascii")), strict=True))
        if (
            header != [table, *REQUIRED[table], "tenant_id", "currency"]
            or values[0] != "SYNTHETIC"
            or values[-2:] != [TENANT, "USD"]
        ):
            raise ValueError("UNSUPPORTED_CSV")
        row = dict(zip(REQUIRED[table], values[1:-2], strict=True))
        source_record = graph.get(table)
        if (
            source_record.content_sha256 != expected
            or source_record.source_record_id != row[REQUIRED[table][0]]
        ):
            raise ValueError("INVALID_RECORD_BINDING")
        rows.append(row)
        evidence.append({"kind": table[:-1], "record_sha256": digest(row)})
    job, invoice, rate = rows
    if (
        invoice["job_id"] != job["job_id"]
        or invoice["status"] != "open"
        or any(job[key] != rate[key] for key in ("customer_id", "service_code"))
        or not date.fromisoformat(rate["start"])
        <= date.fromisoformat(job["date"])
        <= date.fromisoformat(rate["end"])
    ):
        raise ValueError("UNSUPPORTED_RATE")
    delta = _cents(rate["amount"]) - _cents(invoice["amount"])
    amount = f"{delta // 100}.{delta % 100:02d}"
    (finding,) = report["findings"]
    summary = report["financial_summary"]
    if (
        report["tenant_id"] != TENANT
        or delta <= 0
        or finding["evidence"] != evidence
        or finding["subject"] != invoice["invoice_id"]
        or finding["code"] != "RATE_MISMATCH"
        or finding["finding_id"] != "FND-RATE_MISMATCH-" + invoice["invoice_id"]
        or finding["exposure_class"] != UNDERBILLING
        or summary["identified_exposure_usd"] != amount
        or summary["confirmed_recovery_usd"] != "0.00"
    ):
        raise ValueError("DISPUTED_REPORT")
    qualify_advisory(
        graph,
        tuple(raw),
        now=datetime.now(UTC),
        writer_id="dispater",
        reviewer_id=reviewer,
        registry=registry,
        finding=finding,
        recalculated_exposure=amount,
    )
    return dict(finding)


def assess_synthetic(
    db_path: str, grant: Mapping[str, Any], registry: VerifierRegistry
) -> AssessmentEvent:
    """Reject invalid requests before opening any source. Failures withhold the event."""

    def check_access() -> None:
        assert_no_effect()
        require_synthetic_access(grant, registry, TENANT, TENANT + ":industrial-v1", "dispater")
        if digest(RULES) != RULE_DIGEST:
            raise ValueError("RULES_CHANGED")

    check_access()
    reviewer, auth_id = grant["reviewer_id"], grant["authorization_id"]
    params = {
        "tenant": TENANT,
        "manifest": digest(SOURCES),
        "rules": RULE_DIGEST,
        "authorization": auth_id,
        "reviewer": reviewer,
    }
    job_id = "audit-" + digest((KIND, TENANT, SOURCES, RULE_DIGEST))
    store = EmetStore(db_path)
    job = create_job(db_path, job_id, KIND, params, idempotency_key=job_id)
    replay = job["state"] == "succeeded"
    lease = None if replay else claim_job(db_path, job_id, "dispater")
    if not replay and lease is None:
        raise ValueError("NO_CURRENT_LEASE")

    def read_sources() -> dict[str, bytes]:
        raw = {}
        for table, expected in SOURCES:
            check_access()
            source = _read_csv(table)
            if len(source) > 4096 or compute_sha256(source) != expected:
                raise ValueError("SOURCE_INTEGRITY")
            raw[table] = source
        return raw

    try:
        raw = read_sources()
        graph = EvidenceGraph(TENANT)
        dataset: dict[str, Any] = {
            "tenant_id": TENANT,
            "dataset_type": "SYNTHETIC_ONLY",
            "payments": [],
        }
        sources = []
        for table, source in raw.items():
            receipt = ingest_source(TENANT, table + ".csv", source, kind="csv")
            (provenance,) = receipt["provenance"]
            if (
                provenance["tenant_id"] != TENANT
                or provenance["table"] != table
                or provenance["source_filename"] != table + ".csv"
                or provenance["row"] != "2"
                or provenance["source_sha256"] != receipt["source_sha256"]
                or provenance["inferred"] is not False
            ):
                raise ValueError("INVALID_ROW_PROVENANCE")
            sources.append(provenance)
            dataset[table] = receipt["dataset"][table]
            graph.add(
                EvidenceRecord(
                    table,
                    TENANT,
                    table,
                    provenance["record_id"],
                    receipt["source_sha256"],
                    datetime.now(UTC),
                )
            )
        check_access()
        if replay:
            saved = json.loads(job["result_json"])["observation"]
            report = saved["report"]
        else:
            report = RevenueLeakageEngine(TENANT).reconcile_records(dataset)
        finding = _verify(read_sources(), report, graph, registry, reviewer)
        observation = {
            "params": params,
            "report": report,
            "sources": sources,
            "original_csv": {k: v.decode("ascii") for k, v in raw.items()},
        }
        sha = observation_digest(observation)
        qid = "emet_a_" + digest(job_id)
        projection = dict(
            finding["xaeli_explanation"],
            next="Review the original invoice and contract with a human auditor.",
        )
        with closing(get_db(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            check_access()
            if grant["reviewer_id"] != reviewer or grant["authorization_id"] != auth_id:
                raise PermissionError("GRANT_CHANGED")
            event = AssessmentEvent(
                imperium_event_id(
                    qid, contract=ADVISORY_CONTRACT_VERSION, event_type=ADVISORY_EVENT_TYPE
                ),
                qid,
                job_id,
                (lease or job)["lease_generation"],
                digest(finding),
                sha,
                job["updated_at"] if replay else datetime.now(UTC).isoformat(),
                finding["finding_id"],
                finding["exposure_usd"],
                sources,
                projection,
                auth_id,
                reviewer,
            )
            if lease is None:
                record = conn.execute(
                    """SELECT e.sha256, j.result_json FROM jobs j
                    JOIN evidence_records e ON e.id=j.evidence_id
                    WHERE j.id=? AND j.state='succeeded' AND e.integrity_status='RECORDED' AND j.evidence_id=? AND e.kind='synthetic_csv'""",
                    (job_id, "ev-" + job_id),
                ).fetchone()
                committed = conn.execute(
                    "SELECT * FROM imperium_events WHERE qualification_id=?", (qid,)
                ).fetchall()
                if (
                    not record
                    or record["sha256"] != sha
                    or json.loads(record["result_json"])["observation"] != observation
                    or len(committed) != 1
                    or store._checked_event(committed[0]) != asdict(event)
                ):
                    raise ValueError("REPLAY_CONFLICT")
            else:
                _finalize_observation(
                    conn,
                    job_id,
                    "dispater",
                    lease["lease_token"],
                    lease["lease_generation"],
                    observation,
                    sha,
                    "ev-" + job_id,
                    kind="synthetic_csv",
                    now=datetime.fromisoformat(event.occurred_at),
                )
                store._insert_event(conn, asdict(event))
        return event
    except (ValueError, OSError, csv.Error, sqlite3.Error, KeyError, TypeError):
        if lease is not None:
            fail_job(db_path, job_id, "dispater", lease["lease_token"], lease["lease_generation"])
        raise


def _read_xlsx_fixture() -> bytes:
    directory = os.open(ROOT, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(XLSX_SOURCE[0], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("REGULAR_XLSX_REQUIRED")
            return stream.read(4_000_001)
    finally:
        os.close(directory)


def synthetic_industrial_customer_assessment() -> dict[str, Any]:
    """Read-only projection of the pinned example. No verifier grant is implied."""
    assert_no_effect()
    raw = _read_xlsx_fixture()
    if compute_sha256(raw) != XLSX_SOURCE[1]:
        raise ValueError("SOURCE_INTEGRITY")
    return _workbook_assessment(TENANT, XLSX_SOURCE[0], raw)


def assess_local_workbook(
    path: Path, *, tenant_id: str = TENANT, authorize_read_only: bool = False
) -> dict[str, Any]:
    """Limit the operator grant to this one regular file. Never enqueue or write a job."""
    from aurex.dispater_xlsx import MAX_UNCOMPRESSED_BYTES

    assert_no_effect()
    if authorize_read_only is not True:
        raise PermissionError("Use --authorize-read-only to assess a synthetic workbook")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", tenant_id):
        raise IngestError("Invalid tenant identifier")
    if path.suffix.casefold() != ".xlsx" or not path.name.isprintable():
        raise IngestError("Expected a local .xlsx workbook")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise IngestError("A regular XLSX file is required")
        raw = stream.read(MAX_UNCOMPRESSED_BYTES + 1)
    return _workbook_assessment(tenant_id, path.name, raw)


def _workbook_assessment(tenant_id: str, filename: str, raw: bytes) -> dict[str, Any]:
    batch = ingest_xlsx_workbook(tenant_id, filename, raw)
    _, assessment = assess_workbook_batch(tenant_id, raw, batch)
    return assessment


def _workbook_evidence(
    batch: dict[str, Any], graph: EvidenceGraph, now: datetime
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Link fields by physical row, then bind the normalized record by kind and digest."""
    rows = {(p["table"], p["row"]): p for p in batch["provenance"]}
    records = {
        (table, record[keys[0]]): record
        for table, keys in REQUIRED.items()
        for record in batch["dataset"].get(table, [])
    }
    if len(rows) != len(records) or len(rows) != len(batch["provenance"]):
        raise IngestError("Duplicate or missing record identity")
    citations = []
    sources: dict[str, dict[str, Any]] = {}
    values: dict[tuple[str, str], dict[str, str]] = {}
    for field in batch["field_provenance"]:
        table, cell = field["sheet"], field["cell"]
        row = rows.get((table, cell.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")))
        if (
            not row or row["tenant_id"] != graph.tenant_id
            or row["source_filename"] != batch["filename"]
            or row["source_sha256"] != batch["source_sha256"]
            or field["source_sha256"] != batch["source_sha256"]
            or row["inferred"] is not False or field["inferred"] is not False
        ):
            raise IngestError("Invalid workbook provenance")
        key = (table, row["record_id"])
        record = records.get(key)
        observed = values.setdefault(key, {})
        if not record or field["field"] in observed or record.get(field["field"]) != field["value"]:
            raise IngestError("Disputed cell evidence")
        observed[field["field"]] = field["value"]
        sha = record_digest(record)
        source_key = table.removesuffix("s") + ":" + sha
        citation = {**row, **field, "cell_ref": f"{table}!{cell}", "record_sha256": sha}
        citations.append(citation)
        if source_key not in sources:
            sources[source_key] = {
                "source_filename": batch["filename"], "sheet": table, "row": row["row"],
                "record_id": row["record_id"], "record_sha256": sha, "cells": {},
                "values": record,
            }
            graph.add(EvidenceRecord(
                source_key, graph.tenant_id, table, row["record_id"], sha, now, parents=("workbook",)
            ))
        sources[source_key]["cells"][field["field"]] = cell
    if values != records:
        raise IngestError("Incomplete workbook evidence")
    return citations, sources


def assess_workbook_batch(
    tenant_id: str, raw: bytes, batch: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Keep the original engine receipt intact alongside the operator's cited findings."""
    assert_no_effect()
    validate_workbook_scope(batch)
    # Reconstruct evidence from the original workbook bytes.
    canonical = ingest_xlsx_workbook(tenant_id, batch["filename"], raw)
    for key in ("dataset", "provenance", "field_provenance", "source_sha256"):
        if batch[key] != canonical[key]:
            raise IngestError("Workbook evidence does not match original source")
    dataset = batch["dataset"]
    intel = batch["workbook_intelligence"]
    filename = batch["filename"]
    if batch["tenant_id"] != tenant_id or batch["source_sha256"] != intel["source_sha256"]:
        raise IngestError("Workbook identity mismatch")
    now = datetime.now(UTC)
    graph = EvidenceGraph(tenant_id)
    graph.add(EvidenceRecord("workbook", tenant_id, "xlsx", filename, batch["source_sha256"], now))
    source_state = qualify_workbook_source(graph, "workbook", compute_sha256(raw), now=now)
    citations, sources = _workbook_evidence(batch, graph, now)
    report = RevenueLeakageEngine(
        tenant_id, separate_receivables=True
    ).reconcile_records(dataset)
    if (
        not verify_receipt(report) or report["dataset_sha256"] != record_digest(dataset)
        or report["tenant_id"] != tenant_id or report["authority_state"] != "HOLD"
        or report["financial_summary"]["confirmed_recovery_usd"] != "0.00"
        or report["human_review_required"] is not True
    ):
        raise ValueError("DISPUTED_REPORT")
    totals = dict.fromkeys((UNDERBILLING, OVERBILLING, UNVERIFIED, DUPLICATE_EXPENSE), Decimal("0.00"))
    findings = []
    for finding in report["findings"]:
        if record_digest({k: v for k, v in finding.items() if k != "finding_sha256"}) != finding["finding_sha256"]:
            raise ValueError("DISPUTED_FINDING")
        state = qualify_workbook_finding(graph, finding, now=now)
        if finding["exposure_class"] not in totals:
            raise ValueError("DISPUTED_CLASSIFICATION")
        totals[finding["exposure_class"]] += Decimal(finding["exposure_usd"])
        refs = [sources[ref["kind"] + ":" + ref["record_sha256"]] for ref in finding["evidence"]]
        explanation = explain_finding(finding)
        findings.append({
            **finding, "source_filename": filename, "source_rows": refs,
            "emet_claim_state": state.value, "independent_verification": "NOT_VERIFIED",
            "recommended_review": explanation["workflow"]["next"], "xaeli": explanation,
        })
    summary = report["financial_summary"]
    reconciliation = _payment_reconciliation(dataset)
    job_ids = {job["job_id"] for job in dataset["jobs"]}
    invoice_counts = Counter(inv["job_id"] for inv in dataset["invoices"])
    excluded_receivables = {
        inv["invoice_id"]
        for inv in dataset["invoices"]
        if inv["job_id"] not in job_ids or invoice_counts[inv["job_id"]] > 1
    }
    expected_receivables = sum(
        (
            Decimal(row["outstanding_usd"])
            for row in reconciliation
            if row["invoice_id"] not in excluded_receivables
        ),
        Decimal("0.00"),
    )
    if (
        summary["potential_underbilling_usd"] != str(totals[UNDERBILLING])
        or summary["potential_overbilling_usd"] != str(totals[OVERBILLING])
        or summary["unverified_exposure_usd"] != str(totals[UNVERIFIED])
        or summary.get("potential_duplicate_expense_usd", "0.00") != str(totals[DUPLICATE_EXPENSE])
        or summary["identified_exposure_usd"] != str(sum(totals.values()))
        or summary.get("outstanding_receivables_usd") != str(expected_receivables)
        or summary.get("receivable_separation") != "SEPARATED"
        or summary["human_confirmed_discrepancy_usd"] != "0.00"
    ):
        raise ValueError("DISPUTED_REPORT")
    assessment = {
        "schema": "aurex.synthetic.industrial_customer_assessment.v1",
        "status": "ADVISORY_ONLY",
        "authority_state": report["authority_state"],
        "financial_authority": "NONE",
        "permitted_effect": "NONE",
        "human_review_required": report["human_review_required"],
        "dataset_type": dataset["dataset_type"],
        "tenant_id": tenant_id,
        "source_filename": filename,
        "source_sha256": batch["source_sha256"],
        "source_sha256_verified": batch["source_sha256"] == intel["source_sha256"],
        "confirmed_recovery_usd": report["financial_summary"]["confirmed_recovery_usd"],
        "workbook_citations": citations,
        "source_hashes": {
            "workbook_sha256": batch["source_sha256"],
            "dataset_sha256": report["dataset_sha256"],
            "receipt_sha256": report["receipt_sha256"],
        },
        "financial_summary": report["financial_summary"],
        "finding_count": len(report["findings"]),
        "findings": findings,
        "counts": report["counts"],
        "payment_reconciliation": reconciliation,
        "emet_evidence_state": source_state.value,
        "independent_verification": "NOT_VERIFIED",
        "evidence_roots": graph.independent_root_count(("workbook",)),
        "evidence_processor": "aurex.evidence_kernel",
        "veritas": "UNAVAILABLE",
        "model_execution": "NOT_RUN",
        "source_identity": batch["source_identity"],
        "engine_report": report,
        "workbook_intelligence": {
            key: intel[key] for key in (
                "schema", "processor", "formula_status_counts", "cache_discrepancies",
                "broken_references", "external_links_present", "worksheets",
                "missing_formulas", "inconsistent_formulas",
            )
        },
        "limits": report["limits"],
    }
    assessment["assessment_sha256"] = record_digest(assessment)
    return report, assessment


def _verify_xlsx(
    raw_xlsx: bytes,
    expected_sha: str,
    report: dict[str, Any],
    graph: EvidenceGraph,
    registry: VerifierRegistry,
    reviewer: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Independent XLSX countercalculation using separate openpyxl + XML verification."""
    if compute_sha256(raw_xlsx) != expected_sha:
        raise ValueError("SOURCE_CHANGED")
    intel = inspect_xlsx_workbook(raw_xlsx, source_sha256=expected_sha)
    if intel["external_links_present"] or intel["broken_references"]:
        raise ValueError("UNSUPPORTED_XLSX_REFERENCES")
    if intel["formula_status_counts"].get("UNKNOWN_HOLD", 0) > 0:
        raise ValueError("UNKNOWN_HOLD_FORMULA")

    # This stricter governed path can independently check two literal operands.
    import openpyxl  # type: ignore[import-untyped]

    operand = r"([0-9]{1,9}(?:\.[0-9]{1,2})?)"
    wb = openpyxl.load_workbook(
        io.BytesIO(raw_xlsx), read_only=True, data_only=False, keep_vba=False, keep_links=False
    )
    try:
        formula_map = {
            (item["sheet"], item["cell"]): item for item in intel["formula_cells"]
        }
        rows: list[dict[str, str]] = []
        evidence: list[dict[str, str]] = []
        for table in ("jobs", "invoices", "rates"):
            if table not in wb.sheetnames:
                raise ValueError("MISSING_XLSX_SHEET")
            sheet = wb[table]
            width = len(REQUIRED[table])
            if sheet.max_row != 2 or sheet.max_column != width:
                raise ValueError("UNSUPPORTED_XLSX_DIMENSIONS")
            sheet_rows = list(sheet.iter_rows(max_row=2, max_col=width, values_only=False))
            if len(sheet_rows) != 2:
                raise ValueError("UNSUPPORTED_XLSX_ROW_COUNT")
            headers = [str(c.value).strip() if c.value is not None else "" for c in sheet_rows[0]]
            if headers != list(REQUIRED[table]):
                raise ValueError("UNSUPPORTED_XLSX_HEADERS")
            row_dict: dict[str, str] = {}
            for key, cell in zip(headers, sheet_rows[1], strict=True):
                coord = str(cell.coordinate)
                f_info = formula_map.get((table, coord))
                if f_info is not None or cell.data_type == "f":
                    match = re.fullmatch(f"={operand}([+*-]){operand}", str(cell.value))
                    if key != "amount" or not match or not f_info or f_info["formula_text"] != cell.value:
                        raise ValueError("UNSUPPORTED_COUNTERCALCULATION")
                    left, op, right = match.groups()
                    a, b = parse_money(left), parse_money(right)
                    expected = {"+": a + b, "-": a - b, "*": a * b}[op]
                    if f_info["calculation_status"] == "UNKNOWN_HOLD" or f_info["verified_calculation"] is None:
                        raise ValueError("UNKNOWN_HOLD_FORMULA")
                    if Decimal(str(f_info["verified_calculation"])) != expected:
                        raise ValueError("DISPUTED_COUNTERCALCULATION")
                    row_dict[key] = f"{expected:.2f}"
                else:
                    if cell.value is None:
                        raise ValueError("MISSING_XLSX_CELL")
                    if isinstance(cell.value, bool | float | int) and key == "amount":
                        val_dec = parse_money(str(cell.value))
                        row_dict[key] = f"{val_dec}"
                    else:
                        row_dict[key] = str(cell.value).strip()
            source_record = graph.get(table)
            if (
                source_record.content_sha256 != expected_sha
                or source_record.source_record_id != row_dict[REQUIRED[table][0]]
            ):
                raise ValueError("INVALID_RECORD_BINDING")
            rows.append(row_dict)
            evidence.append({"kind": table[:-1], "record_sha256": digest(row_dict)})
    finally:
        wb.close()

    job, invoice, rate = rows
    if (
        invoice["job_id"] != job["job_id"]
        or invoice["status"] != "open"
        or any(job[key] != rate[key] for key in ("customer_id", "service_code"))
        or not date.fromisoformat(rate["start"])
        <= date.fromisoformat(job["date"])
        <= date.fromisoformat(rate["end"])
    ):
        raise ValueError("UNSUPPORTED_RATE")
    delta = _cents(rate["amount"]) - _cents(invoice["amount"])
    amount = f"{delta // 100}.{delta % 100:02d}"
    (finding,) = report["findings"]
    summary = report["financial_summary"]
    if (
        report["tenant_id"] != TENANT
        or delta <= 0
        or finding["evidence"] != evidence
        or finding["subject"] != invoice["invoice_id"]
        or finding["code"] != "RATE_MISMATCH"
        or finding["finding_id"] != "FND-RATE_MISMATCH-" + invoice["invoice_id"]
        or finding["exposure_class"] != UNDERBILLING
        or summary["identified_exposure_usd"] != amount
        or summary["potential_underbilling_usd"] != amount
        or summary["potential_overbilling_usd"] != "0.00"
        or summary["confirmed_recovery_usd"] != "0.00"
    ):
        raise ValueError("DISPUTED_REPORT")
    qualify_advisory(
        graph,
        ("jobs", "invoices", "rates"),
        now=datetime.now(UTC),
        writer_id="dispater",
        reviewer_id=reviewer,
        registry=registry,
        finding=finding,
        recalculated_exposure=amount,
    )
    return dict(finding), intel


def assess_synthetic_xlsx(
    db_path: str,
    grant: Mapping[str, Any],
    registry: VerifierRegistry,
    *,
    workbook_bytes: bytes | None = None,
    expected_sha256: str | None = None,
    filename: str = XLSX_SOURCE[0],
) -> AssessmentEvent:
    """Governed XLSX financial assessment with cell provenance and separate countercalculation."""

    def check_access() -> None:
        assert_no_effect()
        require_synthetic_access(grant, registry, TENANT, TENANT + ":industrial-v1", "dispater")
        if digest(RULES) != RULE_DIGEST:
            raise ValueError("RULES_CHANGED")

    check_access()
    if workbook_bytes is None:
        pinned_sha = XLSX_SOURCE[1]
    else:
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            raise ValueError("PINNED_SHA256_REQUIRED")
        pinned_sha = expected_sha256

    reviewer, auth_id = grant["reviewer_id"], grant["authorization_id"]
    params = {
        "tenant": TENANT,
        "manifest": digest((filename, pinned_sha)),
        "rules": RULE_DIGEST,
        "authorization": auth_id,
        "reviewer": reviewer,
    }
    job_id = "audit-xlsx-" + digest((KIND_XLSX, TENANT, filename, pinned_sha, RULE_DIGEST))
    store = EmetStore(db_path)
    job = create_job(db_path, job_id, KIND_XLSX, params, idempotency_key=job_id)
    replay = job["state"] == "succeeded"
    lease = None if replay else claim_job(db_path, job_id, "dispater")
    if not replay and lease is None:
        raise ValueError("NO_CURRENT_LEASE")

    def read_xlsx() -> bytes:
        check_access()
        data = _read_xlsx_fixture() if workbook_bytes is None else bytes(workbook_bytes)
        if len(data) > 4_000_000 or compute_sha256(data) != pinned_sha:
            raise ValueError("SOURCE_INTEGRITY")
        return data

    try:
        raw_xlsx = read_xlsx()
        receipt = ingest_xlsx_workbook(TENANT, filename, raw_xlsx)
        graph = EvidenceGraph(TENANT)
        cell_prov_by_key: dict[tuple[str, str], dict[str, Any]] = {
            (str(p.get("sheet", "")), str(p.get("field", ""))): p
            for p in receipt["field_provenance"]
        }
        sources: list[dict[str, str]] = []
        for prov in receipt["provenance"]:
            table = str(prov["table"])
            if (
                prov["tenant_id"] != TENANT
                or prov["source_filename"] != filename
                or prov["row"] != "2"
                or prov["source_sha256"] != pinned_sha
                or prov["inferred"] is not False
            ):
                raise ValueError("INVALID_ROW_PROVENANCE")
            key_field = "amount" if table in ("invoices", "rates") else REQUIRED[table][0]
            c_prov = cell_prov_by_key.get((table, key_field), {})
            sources.append(
                {
                    "tenant_id": TENANT,
                    "table": table,
                    "source_filename": filename,
                    "source_sha256": pinned_sha,
                    "row": str(prov["row"]),
                    "record_id": str(prov["record_id"]),
                    "qualification": str(prov["qualification"]),
                    "inferred": "false",
                    "sheet": table,
                    "cell": f"{table}!{c_prov.get('cell', '')}",
                    "formula_text": str(c_prov.get("formula_text") or ""),
                    "cached_value": str(c_prov.get("cached_value") or ""),
                    "verified_calculation": str(c_prov.get("verified_calculation") or ""),
                    "calculation_status": str(c_prov.get("calculation_status") or "LITERAL_CELL"),
                    "source_scope": "SINGLE_WORKBOOK_MULTI_SHEET",
                }
            )
            graph.add(
                EvidenceRecord(
                    table,
                    TENANT,
                    f"xlsx:{filename}:{table}",
                    str(prov["record_id"]),
                    pinned_sha,
                    datetime.now(UTC),
                )
            )
        check_access()
        if replay:
            saved = json.loads(job["result_json"])["observation"]
            report = saved["report"]
        else:
            report = RevenueLeakageEngine(TENANT).reconcile_records(receipt["dataset"])
        finding, intel = _verify_xlsx(read_xlsx(), pinned_sha, report, graph, registry, reviewer)
        observation = {
            "params": params,
            "report": report,
            "sources": sources,
            "workbook_intelligence": {
                "schema": intel["schema"],
                "processor": intel["processor"],
                "worksheets": intel["worksheets"],
                "defined_names": intel["defined_names"],
                "formula_status_counts": intel["formula_status_counts"],
                "cache_discrepancies": intel["cache_discrepancies"],
                "broken_references": intel["broken_references"],
                "missing_formulas": intel["missing_formulas"],
                "inconsistent_formulas": intel["inconsistent_formulas"],
                "external_links_present": intel["external_links_present"],
            },
        }
        sha = observation_digest(observation)
        qid = "emet_ax_" + digest(job_id)
        cell_refs = ", ".join(s["cell"] for s in sources)
        projection = dict(
            finding["xaeli_explanation"],
            next="Review the original XLSX workbook cells, formulas, and contract schedule with a human auditor.",
            proof=f"{finding['xaeli_explanation']['proof']}; XLSX cells [{cell_refs}] SHA:{pinned_sha[:16]}",
        )
        with closing(get_db(db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            check_access()
            if grant["reviewer_id"] != reviewer or grant["authorization_id"] != auth_id:
                raise PermissionError("GRANT_CHANGED")
            event = AssessmentEvent(
                imperium_event_id(
                    qid, contract=ADVISORY_CONTRACT_VERSION, event_type=ADVISORY_EVENT_TYPE
                ),
                qid,
                job_id,
                (lease or job)["lease_generation"],
                digest(finding),
                sha,
                job["updated_at"] if replay else datetime.now(UTC).isoformat(),
                finding["finding_id"],
                finding["exposure_usd"],
                sources,
                projection,
                auth_id,
                reviewer,
            )
            if lease is None:
                record = conn.execute(
                    """SELECT e.sha256, j.result_json FROM jobs j
                    JOIN evidence_records e ON e.id=j.evidence_id
                    WHERE j.id=? AND j.state='succeeded' AND e.integrity_status='RECORDED' AND j.evidence_id=? AND e.kind='synthetic_xlsx'""",
                    (job_id, "ev-" + job_id),
                ).fetchone()
                committed = conn.execute(
                    "SELECT * FROM imperium_events WHERE qualification_id=?", (qid,)
                ).fetchall()
                if (
                    not record
                    or record["sha256"] != sha
                    or json.loads(record["result_json"])["observation"] != observation
                    or len(committed) != 1
                    or store._checked_event(committed[0]) != asdict(event)
                ):
                    raise ValueError("REPLAY_CONFLICT")
            else:
                _finalize_observation(
                    conn,
                    job_id,
                    "dispater",
                    lease["lease_token"],
                    lease["lease_generation"],
                    observation,
                    sha,
                    "ev-" + job_id,
                    kind="synthetic_xlsx",
                    now=datetime.fromisoformat(event.occurred_at),
                )
                store._insert_event(conn, asdict(event))
        return event
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        if lease is not None:
            fail_job(db_path, job_id, "dispater", lease["lease_token"], lease["lease_generation"])
        raise
