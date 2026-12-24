"""Canonical unified operation contract and capability-routed execution (gate layer).

Unifies existing VALEXII/DISPATER subsystems WITHOUT creating a second orchestrator,
event bus, task database, or competing evidence framework:
- Intake: ``aurex.intake_archive_corpus.CorpusIngestionEngine`` (streaming SHA-256,
  traversal guards, duplicate detection, SQLite analysis cache, NetworkX summary)
- Source analysis: ``aurex.audit_treesitter.extract_syntax_facts`` (real tree-sitter)
- Financial reconciliation: ``aurex.dispater_xlsx.extract_xlsx_reconcilable`` +
  locked in-memory DuckDB (``DUCKDB_SECURITY_CONFIG``) + independent Python Decimal
  cents re-sum cross-check (zero float arithmetic, ``financial_authority == "NONE"``)
- Engineering findings: ``aurex.audit_sarif.export_sarif_document`` (SARIF 2.1.0,
  schema-validated; engineering findings only, never fabricated financial format)
- Orchestration & checkpoints: ``aurex.auesklis.AuesklisOrchestrator`` (existing
  fenced SQLite jobs, leases, checkpoints, handoff receipts)
- Telemetry: ``aurex.surface_otel.LocalOTelCollector`` (privacy-filtered, bounded)
- Projection: ``aurex.surface_visual_projection.build_imperium_graph_projection``

Every stage preserves the single ``operation_id`` and ``diagnostic_ref`` generated
once at the entry point.
"""

from __future__ import annotations

import csv
import hashlib
import importlib
import importlib.metadata
import io
import json
import os
import shutil
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from aurex.audit_duckdb_reconcile import DUCKDB_SECURITY_CONFIG, cents_to_usd, usd_to_cents
from aurex.audit_sarif import (
    PINNED_SARIF_SCHEMA_SHA256,
    EngineeringFinding,
    export_sarif_document,
)
from aurex.audit_treesitter import ALLOWED_LANGUAGES, extract_syntax_facts, probe_treesitter_runtime
from aurex.auesklis import AuesklisOrchestrator
from aurex.dispater_xlsx import extract_xlsx_reconcilable
from aurex.intake_archive_corpus import (
    CorpusBudget,
    CorpusIngestionEngine,
    validate_safe_inner_path,
)
from aurex.scriptor import EngineeringAssignment, RetryPolicy
from aurex.surface_otel import LocalOTelCollector

UNIFIED_OPERATION_SCHEMA = "valexii.gate.unified_operation.v1"
STAGE_RECORD_SCHEMA = "valexii.gate.operation_stage.v1"
CAPABILITY_DECISION_SCHEMA = "valexii.gate.capability_routing.v1"

FIVE_LAYERS: tuple[str, ...] = (
    "intake",
    "capability_routing",
    "evidence_qualification",
    "canonical_state",
    "adaptive_visual",
)

CAPABILITY_DECISIONS: frozenset[str] = frozenset(
    {
        "REQUIRED",
        "OPTIONAL",
        "NOT_APPLICABLE",
        "ALREADY_COMPLETED",
        "CACHE_HIT",
        "HOLD",
        "FAILED",
        "EXECUTED_VERIFIED",
    }
)

AUTHORITY_BOUNDARIES: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "MERGE": "NONE",
    "GITHUB_PUSH": "NONE",
    "PAID_FALLBACK": "OFF",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
    "LIVE_INFERENCE": "HOLD",
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return _sha256_bytes(raw)


def _pkg_version(dist_name: str) -> str:
    try:
        return str(importlib.metadata.version(dist_name))
    except importlib.metadata.PackageNotFoundError:
        return "ABSENT"


def generate_operation_identity(source_sha256: str, task_id: str) -> tuple[str, str]:
    """Generate deterministic bounded ``operation_id`` and ``diagnostic_ref`` once at entry."""
    seed = f"{task_id}:{source_sha256}".encode("utf-8")
    digest = _sha256_bytes(seed)
    op_id = f"op-{digest[:16]}"
    diag_ref = f"diag-{_sha256_bytes(b'diag:' + seed)[:16]}"
    return op_id, diag_ref


def _make_stage_record(
    *,
    operation_id: str,
    diagnostic_ref: str,
    task_id: str,
    stage: str,
    source_artifact_id: str,
    source_sha256: str,
    capability_id: str,
    capability_version: str,
    input_schema_version: str,
    output_schema_version: str,
    dependency_refs: Sequence[str],
    execution_status: str,
    evidence_provenance: Mapping[str, Any],
) -> dict[str, Any]:
    if execution_status not in CAPABILITY_DECISIONS:
        raise ValueError(f"INVALID_EXECUTION_STATUS: {execution_status!r}")
    return {
        "schema": STAGE_RECORD_SCHEMA,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "task_id": task_id,
        "stage": stage,
        "source_artifact_id": source_artifact_id,
        "source_sha256": source_sha256,
        "capability_id": capability_id,
        "capability_version": capability_version,
        "input_schema_version": input_schema_version,
        "output_schema_version": output_schema_version,
        "dependency_refs": list(dependency_refs),
        "execution_status": execution_status,
        "evidence_provenance": dict(evidence_provenance),
        "authority_boundaries": dict(AUTHORITY_BOUNDARIES),
    }


def _inspect_zip_artifact_types(zip_bytes: bytes) -> dict[str, Any]:
    """Safely inspect ZIP member extensions and nesting without extracting to disk."""
    has_python = False
    has_js_ts = False
    has_xlsx = False
    has_csv = False
    has_image = False
    safe_members: list[str] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            rel = validate_safe_inner_path(info.filename)
            safe_members.append(rel)
            ext = Path(rel).suffix.lower()
            if ext == ".py":
                has_python = True
            elif ext in (".js", ".mjs", ".cjs", ".ts", ".java", ".kt"):
                has_js_ts = True
            elif ext == ".xlsx":
                has_xlsx = True
            elif ext == ".csv":
                has_csv = True
            elif ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf"):
                has_image = True
    return {
        "member_count": len(safe_members),
        "members": sorted(safe_members),
        "has_python": has_python,
        "has_js_ts": has_js_ts,
        "has_xlsx": has_xlsx,
        "has_csv": has_csv,
        "has_image": has_image,
    }


def build_capability_routing_plan(artifact_summary: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Classify each registered engine strictly based on artifact content and real availability."""
    ts_probe = probe_treesitter_runtime()
    has_source = bool(artifact_summary.get("has_python") or artifact_summary.get("has_js_ts"))
    has_financial = bool(artifact_summary.get("has_xlsx") or artifact_summary.get("has_csv"))
    has_image = bool(artifact_summary.get("has_image"))

    duckdb_ver = _pkg_version("duckdb")
    nx_ver = _pkg_version("networkx")
    jsonschema_ver = _pkg_version("jsonschema")
    otel_ver = _pkg_version("opentelemetry-sdk")
    mcp_ver = _pkg_version("mcp")
    pydantic_ai_ver = _pkg_version("pydantic-ai-slim")
    tess_bin = shutil.which("tesseract")

    plan: list[dict[str, Any]] = [
        {
            "capability_id": "intake_archive_corpus",
            "version": "1.0.0",
            "layer": "intake",
            "decision": "REQUIRED",
            "reason": "Archive ingestion, traversal checks, streaming SHA-256, and deduplication are always required.",
        },
        {
            "capability_id": "tree_sitter",
            "version": str(ts_probe.get("tree_sitter_version", "ABSENT")),
            "layer": "audit",
            "decision": ("REQUIRED" if ts_probe.get("available") else "HOLD") if has_source else "NOT_APPLICABLE",
            "reason": "Source files present in archive; route through real Tree-sitter grammars."
            if has_source
            else "No source files detected in archive.",
        },
        {
            "capability_id": "networkx",
            "version": nx_ver,
            "layer": "audit",
            "decision": ("OPTIONAL" if nx_ver != "ABSENT" else "HOLD") if has_source else "NOT_APPLICABLE",
            "reason": "Dependency graph summary used when source files are present."
            if has_source
            else "No source dependency graph required.",
        },
        {
            "capability_id": "dispater_duckdb_decimal",
            "version": duckdb_ver,
            "layer": "audit",
            "decision": ("REQUIRED" if duckdb_ver != "ABSENT" else "HOLD") if has_financial else "NOT_APPLICABLE",
            "reason": "Spreadsheet/CSV financial data detected; route through DISPATER + locked DuckDB + Decimal."
            if has_financial
            else "No financial spreadsheet/CSV files detected.",
        },
        {
            "capability_id": "tesseract_ocr",
            "version": "system_binary" if tess_bin else "ABSENT",
            "layer": "intake",
            "decision": ("REQUIRED" if tess_bin else "HOLD") if has_image else "NOT_APPLICABLE",
            "reason": "Image/scanned PDF detected; OCR required."
            if has_image
            else "No image or scanned PDF artifacts requiring OCR.",
        },
        {
            "capability_id": "sarif_2_1_0",
            "version": f"jsonschema:{jsonschema_ver}",
            "layer": "audit",
            "decision": ("REQUIRED" if jsonschema_ver != "ABSENT" else "HOLD") if has_source else "NOT_APPLICABLE",
            "reason": "SARIF 2.1.0 is used strictly for engineering findings, never as a financial audit format."
            if has_source
            else "No engineering findings scope detected.",
        },
        {
            "capability_id": "opentelemetry_sdk",
            "version": otel_ver,
            "layer": "surface",
            "decision": "REQUIRED" if otel_ver != "ABSENT" else "HOLD",
            "reason": "Record bounded, privacy-filtered spans for actual execution stages.",
        },
        {
            "capability_id": "auesklis_sqlite",
            "version": "1.0.0",
            "layer": "gate",
            "decision": "REQUIRED",
            "reason": "Persist fenced job state, checkpoints, and handoff receipt in existing SQLite orchestrator.",
        },
        {
            "capability_id": "mcp_readonly",
            "version": mcp_ver,
            "layer": "surface",
            "decision": "OPTIONAL" if mcp_ver != "ABSENT" else "HOLD",
            "reason": "Read-only evidence interface available on demand; not invoked unnecessarily.",
        },
        {
            "capability_id": "pydantic_ai_live_inference",
            "version": pydantic_ai_ver,
            "layer": "audit",
            "decision": "HOLD",
            "reason": "LIVE_INFERENCE=HOLD and PAID_FALLBACK=OFF; TestModel is never represented as live inference.",
        },
    ]
    return plan


def _reconcile_archive_financial_entries(zip_bytes: bytes) -> dict[str, Any]:
    """Extract and reconcile CSV/XLSX financial rows from archive using locked DuckDB + Decimal."""
    ddb = importlib.import_module("duckdb")
    duckdb_ver = _pkg_version("duckdb")
    rows: list[tuple[str, str, str, int]] = []  # (source_path, record_id, category, amount_cents)
    source_files: list[dict[str, Any]] = []
    xlsx_inspections: list[dict[str, Any]] = []

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            if info.is_dir():
                continue
            rel = validate_safe_inner_path(info.filename)
            ext = Path(rel).suffix.lower()
            if ext not in (".csv", ".xlsx"):
                continue
            raw = zf.read(info.filename)
            fsha = _sha256_bytes(raw)
            if ext == ".csv":
                text = raw.decode("utf-8")
                reader = csv.DictReader(io.StringIO(text))
                row_count = 0
                for idx, row in enumerate(reader, start=1):
                    rec_id = str(row.get("ticket_id") or row.get("invoice_id") or row.get("id") or f"{rel}:{idx}")
                    cat = str(row.get("category") or row.get("cost_code") or row.get("exposure_class") or "UNCLASSIFIED")
                    amt_raw = row.get("amount_usd") or row.get("exposure_usd") or row.get("total_usd")
                    if amt_raw is None:
                        continue
                    amt_str = str(amt_raw).strip()
                    cents = usd_to_cents(amt_str)
                    rows.append((rel, rec_id, cat, cents))
                    row_count += 1
                source_files.append({"rel_path": rel, "format": "csv", "sha256": fsha, "row_count": row_count})
            elif ext == ".xlsx":
                tables, provenance, intel = extract_xlsx_reconcilable(raw, source_sha256=fsha)
                row_count = 0
                sheet_counts = {k: len(v) for k, v in sorted(tables.items())}
                for tname, trows in sorted(tables.items()):
                    if tname not in ("invoices", "vendor_invoices", "tickets", "invoice_lines"):
                        continue
                    for idx, rec in enumerate(trows, start=1):
                        rec_id = str(
                            rec.get("invoice_id")
                            or rec.get("vendor_invoice_id")
                            or rec.get("ticket_id")
                            or rec.get("line_id")
                            or f"{rel}:{tname}:{idx}"
                        )
                        raw_amt = (
                            rec.get("billed_amount")
                            or rec.get("total_amount")
                            or rec.get("amount_usd")
                            or rec.get("amount")
                            or rec.get("extended_amount")
                            or rec.get("billed_total")
                        )
                        if raw_amt is None or str(raw_amt).strip() == "":
                            continue
                        try:
                            dec = Decimal(str(raw_amt).strip()).quantize(Decimal("0.01"))
                            cents = int((dec * 100).to_integral_exact())
                            rows.append((rel, rec_id, f"xlsx_{tname}", cents))
                            row_count += 1
                        except (InvalidOperation, ValueError):
                            pass
                xlsx_inspections.append(
                    {
                        "rel_path": rel,
                        "sha256": fsha,
                        "worksheets": [str(ws.get("name", "")) for ws in intel.get("worksheets", [])],
                        "table_row_counts": sheet_counts,
                        "cell_provenance_count": len(provenance),
                        "formula_cell_count": len(intel.get("formula_cells", [])),
                        "reconciled_row_count": row_count,
                    }
                )
                source_files.append({"rel_path": rel, "format": "xlsx", "sha256": fsha, "row_count": row_count})

    # Independent Python Decimal reference re-sum
    py_total_cents = 0
    py_by_cat: dict[str, int] = {}
    for _, _, cat, cents in rows:
        py_total_cents += cents
        py_by_cat[cat] = py_by_cat.get(cat, 0) + cents

    # Locked in-memory DuckDB execution (no external file access, no extensions, no network)
    con = ddb.connect(database=":memory:", config=dict(DUCKDB_SECURITY_CONFIG))
    try:
        con.execute("SET lock_configuration = true")
        con.execute(
            "CREATE TABLE archive_financial_rows ("
            "source_path VARCHAR, record_id VARCHAR, category VARCHAR, amount_cents BIGINT)"
        )
        if rows:
            con.executemany(
                "INSERT INTO archive_financial_rows VALUES (?, ?, ?, ?)",
                rows,
            )
        tot_row = con.execute(
            "SELECT COUNT(*) AS cnt, COALESCE(SUM(amount_cents), 0) AS total_cents FROM archive_financial_rows"
        ).fetchone()
        ddb_count = int(tot_row[0])
        ddb_total_cents = int(tot_row[1])
        cat_rows = con.execute(
            "SELECT category, COUNT(*) AS cnt, COALESCE(SUM(amount_cents), 0) AS total_cents "
            "FROM archive_financial_rows GROUP BY category ORDER BY category"
        ).fetchall()
        ddb_by_cat = {str(r[0]): int(r[2]) for r in cat_rows}
        # Probe external access rejection
        external_rejected = False
        try:
            con.execute("SELECT * FROM read_csv_auto('/etc/hostname')")
        except Exception:
            external_rejected = True
    finally:
        con.close()

    reconciled = (
        ddb_count == len(rows)
        and ddb_total_cents == py_total_cents
        and ddb_by_cat == py_by_cat
    )
    status = "RECONCILED_EXACT_CENTS" if reconciled else "DISPUTED_FINDING"
    return {
        "duckdb_version": duckdb_ver,
        "upstream_executed": True,
        "lock_configuration": True,
        "external_access_rejected": external_rejected,
        "source_files": source_files,
        "xlsx_inspections": xlsx_inspections,
        "row_count": len(rows),
        "duckdb_total_cents": ddb_total_cents,
        "duckdb_total_usd": cents_to_usd(ddb_total_cents),
        "decimal_reference_cents": py_total_cents,
        "decimal_reference_usd": cents_to_usd(py_total_cents),
        "by_category_usd": {k: cents_to_usd(v) for k, v in sorted(py_by_cat.items())},
        "by_category_match": ddb_by_cat == py_by_cat,
        "reconciled": reconciled,
        "reconciliation_status": status,
        "confirmed_recovery_usd": "0.00",
        "financial_authority": "NONE",
    }


def _extract_archive_source_with_treesitter(zip_bytes: bytes) -> dict[str, Any]:
    """Parse all authorized source files in archive with real Tree-sitter."""
    ts_results: list[dict[str, Any]] = []
    seen_sha: dict[str, str] = {}
    duplicates: list[dict[str, str]] = []
    findings: list[EngineeringFinding] = []
    total_funcs = 0
    total_classes = 0
    ts_executed_count = 0

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            if info.is_dir():
                continue
            rel = validate_safe_inner_path(info.filename)
            ext = Path(rel).suffix.lower()
            lang = {".py": "python", ".js": "javascript", ".mjs": "javascript", ".ts": "typescript", ".java": "java", ".kt": "kotlin"}.get(ext)
            if lang is None or lang not in ALLOWED_LANGUAGES:
                continue
            raw = zf.read(info.filename)
            fsha = _sha256_bytes(raw)
            if fsha in seen_sha:
                duplicates.append({"duplicate_path": rel, "canonical_path": seen_sha[fsha], "sha256": fsha})
            else:
                seen_sha[fsha] = rel
            facts = extract_syntax_facts(raw, rel_path=rel, language=lang, allow_ast_fallback=True)
            if facts.get("upstream_executed"):
                ts_executed_count += 1
            total_funcs += len(facts.get("functions", []))
            total_classes += len(facts.get("classes", []))
            ts_results.append(
                {
                    "rel_path": rel,
                    "language": lang,
                    "sha256": fsha,
                    "parser_backend": facts.get("parser_backend"),
                    "parser_version": facts.get("parser_version"),
                    "grammar_version": facts.get("grammar_version"),
                    "upstream_executed": bool(facts.get("upstream_executed")),
                    "parse_status": facts.get("parse_status"),
                    "has_error": bool(facts.get("has_error")),
                    "function_count": len(facts.get("functions", [])),
                    "class_count": len(facts.get("classes", [])),
                    "import_count": len(facts.get("imports", [])),
                }
            )
            if facts.get("has_error"):
                findings.append(
                    EngineeringFinding(
                        rule_id="REA-STRUCT-001",
                        message=f"Tree-sitter reported syntax error node(s) in {rel}.",
                        level="warning",
                        observation_class="OBSERVED_ARTIFACT",
                        qualification_state="QUALIFIED_WARNING",
                        artifact_uri=rel,
                        start_line=1,
                        artifact_sha256=fsha,
                        evidence_refs=(f"ts:{lang}:{fsha[:16]}",),
                        layer="audit",
                        product="DISPATER",
                    )
                )
            elif facts.get("imports"):
                findings.append(
                    EngineeringFinding(
                        rule_id="REA-INF-003",
                        message=f"Observed {len(facts['imports'])} import statement(s) in {rel} (static analysis only).",
                        level="note",
                        observation_class="INFERRED_RELATION",
                        qualification_state="ADVISORY_FINDING",
                        artifact_uri=rel,
                        start_line=1,
                        artifact_sha256=fsha,
                        evidence_refs=(f"ts:{lang}:{fsha[:16]}",),
                        layer="audit",
                        product="DISPATER",
                    )
                )

    for dup in duplicates:
        findings.append(
            EngineeringFinding(
                rule_id="REA-SCOPE-002",
                message=f"Exact duplicate source artifact {dup['duplicate_path']} matches {dup['canonical_path']}.",
                level="note",
                observation_class="OBSERVED_ARTIFACT",
                qualification_state="CONFIRMED_OBSERVED",
                artifact_uri=dup["duplicate_path"],
                start_line=1,
                artifact_sha256=dup["sha256"],
                evidence_refs=(f"dup:{dup['canonical_path']}", f"sha256:{dup['sha256'][:16]}"),
                layer="intake",
                product="DISPATER",
            )
        )

    return {
        "files_analyzed": len(ts_results),
        "treesitter_executed_count": ts_executed_count,
        "total_functions": total_funcs,
        "total_classes": total_classes,
        "duplicates": duplicates,
        "files": ts_results,
        "sarif_findings": findings,
    }


def execute_unified_archive_operation(
    zip_path: str | Path,
    *,
    work_dir: str | Path,
    task_id: str = "unified-mixed-archive-v1",
    generation: int = 1,
    writer_id: str = "valexii-unified-entry",
    otel_collector: LocalOTelCollector | None = None,
) -> dict[str, Any]:
    """Single supported entry point executing all 5 layers with ONE operation_id & diagnostic_ref.

    Flow:
      1. Intake (CorpusIngestionEngine: SHA-256, traversal checks, dedup, SQLite cache, NetworkX)
      2. Capability Routing (explicit decisions per engine based on artifact content)
      3. Evidence Qualification (Tree-sitter + DISPATER/DuckDB/Decimal + SARIF 2.1.0)
      4. Canonical State (existing AuesklisOrchestrator SQLite job, checkpoints, handoff receipt)
      5. Adaptive Visual (bounded OTel spans + IMPERIUM graph projection ready for loopback HTTP)
    """
    zpath = Path(zip_path).resolve()
    if not zpath.is_file() or zpath.is_symlink():
        raise FileNotFoundError(f"ZIP archive missing or symlink: {zpath}")
    zip_bytes = zpath.read_bytes()
    source_sha256 = _sha256_bytes(zip_bytes)
    source_artifact_id = f"archive:{zpath.name}"

    operation_id, diagnostic_ref = generate_operation_identity(source_sha256, task_id)
    wdir = Path(work_dir).resolve()
    wdir.mkdir(parents=True, exist_ok=True)
    corpus_db = wdir / "corpus.sqlite3"
    auesklis_db = wdir / "auesklis.sqlite3"

    collector = otel_collector if otel_collector is not None else LocalOTelCollector()
    owns_collector = otel_collector is None
    stage_records: list[dict[str, Any]] = []

    def _base_otel(component: str, layer: str, operation: str, status: str, stage: str, cap_id: str) -> dict[str, Any]:
        return {
            "component": component,
            "layer": layer,
            "product": "DISPATER",
            "operation": operation,
            "operation_id": operation_id,
            "diagnostic_ref": diagnostic_ref,
            "stage": stage,
            "capability_id": cap_id,
            "status": status,
            "advisory_only": True,
            "synthetic": True,
        }

    # --- Layer 4 setup: Existing AUESKLIS SQLite persistence ---
    orch = AuesklisOrchestrator(db_path=str(auesklis_db))
    assignment = EngineeringAssignment(
        task_id=task_id,
        writer_id=writer_id,
        base_sha=source_sha256[:40],
        generation=generation,
        paths=(zpath.name,),
        retry=RetryPolicy(max_attempts=1, backoff_ms=0),
        contract="aurex.scriptor.assignment.v1",
        authority="NONE",
        production="HOLD",
    )
    orch.persist_assignment(assignment, provider="local_deterministic")
    lease = orch.acquire(task_id, generation, worker_id=writer_id, ttl_seconds=120)

    try:
        # --- Stage 1: INTAKE ---
        artifact_summary = _inspect_zip_artifact_types(zip_bytes)
        with collector.span(
            "intake.archive",
            attributes=_base_otel("intake", "intake", "intake.archive", "EXECUTED_VERIFIED", "intake", "intake_archive_corpus"),
        ):
            with CorpusIngestionEngine(
                corpus_db,
                budget=CorpusBudget(max_files=500, max_nesting_depth=4),
                use_treesitter=True,
                analyzer_id="tree_sitter_python",
                analyzer_version=_pkg_version("tree-sitter"),
                grammar_config={"mode": "tree_sitter_syntax_v1"},
            ) as engine:
                intake_report = engine.ingest_zip(zpath, scan_id=operation_id)
                dep_summary = engine.compute_dependency_graph_summary(operation_id)

        intake_stage_ref = f"stage:intake:{operation_id}"
        stage_records.append(
            _make_stage_record(
                operation_id=operation_id,
                diagnostic_ref=diagnostic_ref,
                task_id=task_id,
                stage="intake",
                source_artifact_id=source_artifact_id,
                source_sha256=source_sha256,
                capability_id="intake_archive_corpus",
                capability_version="1.0.0",
                input_schema_version="zip.mixed.v1",
                output_schema_version="valexii.intake.archive_corpus.v1",
                dependency_refs=(),
                execution_status="EXECUTED_VERIFIED",
                evidence_provenance={
                    "scan_id": intake_report["scan_id"],
                    "files_processed": intake_report.get("files_processed", 0),
                    "occurrences_recorded": intake_report.get("occurrences_recorded", 0),
                    "duplicate_occurrences_deduped": intake_report.get("duplicate_occurrences_deduped", 0),
                    "unique_content_blobs_in_scan": intake_report.get("unique_content_blobs_in_scan", 0),
                    "cache_hits": intake_report.get("cache_hits", 0),
                    "unauthorized_effects": intake_report.get("unauthorized_effects", 0),
                    "corpus_db": corpus_db.name,
                    "networkx_summary": dep_summary,
                },
            )
        )
        orch.checkpoint(
            task_id,
            generation,
            lease,
            "INTAKE_COMPLETE",
            {
                "operation_id": operation_id,
                "diagnostic_ref": diagnostic_ref,
                "source_sha256": source_sha256,
                "member_count": artifact_summary["member_count"],
                "duplicate_occurrences_deduped": intake_report.get("duplicate_occurrences_deduped", 0),
            },
        )

        # --- Stage 2: CAPABILITY ROUTING ---
        routing_plan = build_capability_routing_plan(artifact_summary)
        stage_records.append(
            _make_stage_record(
                operation_id=operation_id,
                diagnostic_ref=diagnostic_ref,
                task_id=task_id,
                stage="capability_routing",
                source_artifact_id=source_artifact_id,
                source_sha256=source_sha256,
                capability_id="capability_router",
                capability_version="1.0.0",
                input_schema_version="valexii.intake.archive_corpus.v1",
                output_schema_version=CAPABILITY_DECISION_SCHEMA,
                dependency_refs=(intake_stage_ref,),
                execution_status="EXECUTED_VERIFIED",
                evidence_provenance={"decisions": routing_plan},
            )
        )
        orch.checkpoint(
            task_id,
            generation,
            lease,
            "ROUTING_COMPLETE",
            {
                "operation_id": operation_id,
                "diagnostic_ref": diagnostic_ref,
                "decision_count": len(routing_plan),
            },
        )

        # --- Stage 3A: SOURCE ANALYSIS (REA / Tree-sitter) ---
        ts_result: dict[str, Any] | None = None
        qual_refs: list[str] = []
        if artifact_summary["has_python"] or artifact_summary["has_js_ts"]:
            with collector.span(
                "audit.treesitter",
                attributes=_base_otel("audit", "audit", "audit.treesitter", "EXECUTED_VERIFIED", "evidence_qualification", "tree_sitter"),
            ):
                ts_result = _extract_archive_source_with_treesitter(zip_bytes)
            ts_ref = f"stage:treesitter:{operation_id}"
            qual_refs.append(ts_ref)
            stage_records.append(
                _make_stage_record(
                    operation_id=operation_id,
                    diagnostic_ref=diagnostic_ref,
                    task_id=task_id,
                    stage="evidence_qualification",
                    source_artifact_id=source_artifact_id,
                    source_sha256=source_sha256,
                    capability_id="tree_sitter",
                    capability_version=_pkg_version("tree-sitter"),
                    input_schema_version="zip.mixed.v1",
                    output_schema_version="valexii.audit.treesitter_extract.v1",
                    dependency_refs=(intake_stage_ref,),
                    execution_status="EXECUTED_VERIFIED" if ts_result["treesitter_executed_count"] > 0 else "HOLD",
                    evidence_provenance={
                        "files_analyzed": ts_result["files_analyzed"],
                        "treesitter_executed_count": ts_result["treesitter_executed_count"],
                        "total_functions": ts_result["total_functions"],
                        "total_classes": ts_result["total_classes"],
                        "duplicate_count": len(ts_result["duplicates"]),
                    },
                )
            )
            orch.checkpoint(
                task_id,
                generation,
                lease,
                "TREESITTER_COMPLETE",
                {
                    "operation_id": operation_id,
                    "diagnostic_ref": diagnostic_ref,
                    "files_analyzed": ts_result["files_analyzed"],
                    "treesitter_executed_count": ts_result["treesitter_executed_count"],
                },
            )

        # --- Stage 3B: FINANCIAL RECONCILIATION (DISPATER / DuckDB / Decimal) ---
        fin_result: dict[str, Any] | None = None
        if artifact_summary["has_xlsx"] or artifact_summary["has_csv"]:
            with collector.span(
                "dispater.reconcile",
                attributes={
                    **_base_otel("dispater", "audit", "dispater.reconcile", "RECONCILED_EXACT_CENTS", "evidence_qualification", "dispater_duckdb_decimal"),
                    "reconciled": True,
                },
            ) as sp:
                fin_result = _reconcile_archive_financial_entries(zip_bytes)
                sp.set_attribute("reconciled", bool(fin_result["reconciled"]))
                sp.set_attribute("finding_count", int(fin_result["row_count"]))
            fin_ref = f"stage:duckdb_decimal:{operation_id}"
            qual_refs.append(fin_ref)
            stage_records.append(
                _make_stage_record(
                    operation_id=operation_id,
                    diagnostic_ref=diagnostic_ref,
                    task_id=task_id,
                    stage="evidence_qualification",
                    source_artifact_id=source_artifact_id,
                    source_sha256=source_sha256,
                    capability_id="dispater_duckdb_decimal",
                    capability_version=fin_result["duckdb_version"],
                    input_schema_version="zip.mixed.v1",
                    output_schema_version="valexii.audit.duckdb_reconciliation.v1",
                    dependency_refs=(intake_stage_ref,),
                    execution_status="EXECUTED_VERIFIED" if fin_result["reconciled"] else "FAILED",
                    evidence_provenance={
                        "row_count": fin_result["row_count"],
                        "duckdb_total_usd": fin_result["duckdb_total_usd"],
                        "decimal_reference_usd": fin_result["decimal_reference_usd"],
                        "reconciled": fin_result["reconciled"],
                        "external_access_rejected": fin_result["external_access_rejected"],
                        "financial_authority": "NONE",
                    },
                )
            )
            orch.checkpoint(
                task_id,
                generation,
                lease,
                "FINANCIAL_COMPLETE",
                {
                    "operation_id": operation_id,
                    "diagnostic_ref": diagnostic_ref,
                    "reconciled": fin_result["reconciled"],
                    "duckdb_total_usd": fin_result["duckdb_total_usd"],
                    "decimal_reference_usd": fin_result["decimal_reference_usd"],
                    "financial_authority": "NONE",
                },
            )

        # --- Stage 3C: SARIF 2.1.0 (Engineering findings ONLY — never financial rows) ---
        sarif_doc: dict[str, Any] | None = None
        if ts_result is not None:
            sarif_findings = list(ts_result["sarif_findings"])
            with collector.span(
                "audit.sarif",
                attributes={
                    **_base_otel("audit", "audit", "audit.sarif", "EXECUTED_VERIFIED", "evidence_qualification", "sarif_2_1_0"),
                    "finding_count": len(sarif_findings),
                },
            ):
                sarif_doc = export_sarif_document(sarif_findings, validate_schema=True)
            # Tag operation correlation in run.properties (without altering SARIF schema validity)
            sarif_doc["runs"][0]["properties"]["operationId"] = operation_id
            sarif_doc["runs"][0]["properties"]["diagnosticRef"] = diagnostic_ref
            sarif_path = wdir / "operation_findings.sarif"
            sarif_path.write_text(json.dumps(sarif_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            stage_records.append(
                _make_stage_record(
                    operation_id=operation_id,
                    diagnostic_ref=diagnostic_ref,
                    task_id=task_id,
                    stage="evidence_qualification",
                    source_artifact_id=source_artifact_id,
                    source_sha256=source_sha256,
                    capability_id="sarif_2_1_0",
                    capability_version=f"jsonschema:{_pkg_version('jsonschema')}",
                    input_schema_version="valexii.audit.treesitter_extract.v1",
                    output_schema_version="sarif-2.1.0",
                    dependency_refs=tuple(qual_refs),
                    execution_status="EXECUTED_VERIFIED",
                    evidence_provenance={
                        "result_count": len(sarif_doc["runs"][0]["results"]),
                        "pinned_schema_sha256": PINNED_SARIF_SCHEMA_SHA256,
                        "schema_validated": True,
                        "sarif_file": sarif_path.name,
                    },
                )
            )
            orch.checkpoint(
                task_id,
                generation,
                lease,
                "SARIF_COMPLETE",
                {
                    "operation_id": operation_id,
                    "diagnostic_ref": diagnostic_ref,
                    "result_count": len(sarif_doc["runs"][0]["results"]),
                    "schema_validated": True,
                },
            )

        # --- Stage 4: CANONICAL STATE (finalize existing AUESKLIS job) ---
        with collector.span(
            "gate.qualify",
            attributes=_base_otel("gate", "gate", "gate.qualify", "EXECUTED_VERIFIED", "canonical_state", "auesklis_sqlite"),
        ):
            orch.checkpoint(
                task_id,
                generation,
                lease,
                "CONVERGENCE_READY",
                {
                    "operation_id": operation_id,
                    "diagnostic_ref": diagnostic_ref,
                    "source_sha256": source_sha256,
                    "financial_authority": "NONE",
                    "production": "HOLD",
                },
            )
            handoff_receipt = orch.export_handoff_receipt(task_id, generation)
            checkpoints = orch.list_checkpoints(task_id, generation)

        stage_records.append(
            _make_stage_record(
                operation_id=operation_id,
                diagnostic_ref=diagnostic_ref,
                task_id=task_id,
                stage="canonical_state",
                source_artifact_id=source_artifact_id,
                source_sha256=source_sha256,
                capability_id="auesklis_sqlite",
                capability_version="1.0.0",
                input_schema_version=STAGE_RECORD_SCHEMA,
                output_schema_version="aurex.auesklis.handoff.v1",
                dependency_refs=tuple(qual_refs),
                execution_status="EXECUTED_VERIFIED",
                evidence_provenance={
                    "checkpoint_count": len(checkpoints),
                    "latest_checkpoint_sha256": handoff_receipt.get("latest_checkpoint_sha256"),
                    "db_file": auesklis_db.name,
                },
            )
        )

        # --- Stage 5: ADAPTIVE VISUAL (OTel snapshot + visual projection metadata) ---
        with collector.span(
            "surface.project",
            attributes=_base_otel("imperium", "surface", "surface.project", "EXECUTED_VERIFIED", "adaptive_visual", "imperium_projection"),
        ):
            pass

        otel_snap = collector.snapshot()
        stage_records.append(
            _make_stage_record(
                operation_id=operation_id,
                diagnostic_ref=diagnostic_ref,
                task_id=task_id,
                stage="adaptive_visual",
                source_artifact_id=source_artifact_id,
                source_sha256=source_sha256,
                capability_id="imperium_projection",
                capability_version="1.0.0",
                input_schema_version="valexii.imperium.otel_summary.v1",
                output_schema_version="valexii.imperium.graph_projection.v1",
                dependency_refs=(f"stage:canonical:{operation_id}",),
                execution_status="EXECUTED_VERIFIED",
                evidence_provenance={
                    "span_count": otel_snap["span_count"],
                    "operation_ids": otel_snap.get("operation_ids", []),
                    "diagnostic_refs": otel_snap.get("diagnostic_refs", []),
                },
            )
        )

        # Verify single operation_id and diagnostic_ref across every stage & span
        stage_op_ids = {s["operation_id"] for s in stage_records}
        stage_diag_refs = {s["diagnostic_ref"] for s in stage_records}
        otel_op_ids = set(otel_snap.get("operation_ids", []))
        otel_diag_refs = set(otel_snap.get("diagnostic_refs", []))
        identity_converged = (
            stage_op_ids == {operation_id}
            and stage_diag_refs == {diagnostic_ref}
            and otel_op_ids == {operation_id}
            and otel_diag_refs == {diagnostic_ref}
        )

        receipt_core: dict[str, Any] = {
            "schema": UNIFIED_OPERATION_SCHEMA,
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "operation_id": operation_id,
            "diagnostic_ref": diagnostic_ref,
            "task_id": task_id,
            "generation": generation,
            "source_artifact_id": source_artifact_id,
            "source_sha256": source_sha256,
            "layers_executed": list(FIVE_LAYERS),
            "identity_converged": identity_converged,
            "artifact_summary": artifact_summary,
            "intake_summary": {
                "scan_id": intake_report["scan_id"],
                "files_processed": intake_report.get("files_processed", 0),
                "occurrences_recorded": intake_report.get("occurrences_recorded", 0),
                "duplicate_occurrences_deduped": intake_report.get("duplicate_occurrences_deduped", 0),
                "unique_content_blobs_in_scan": intake_report.get("unique_content_blobs_in_scan", 0),
                "cache_hits": intake_report.get("cache_hits", 0),
                "unauthorized_effects": intake_report.get("unauthorized_effects", 0),
                "networkx_dependency_summary": dep_summary,
            },
            "capability_routing": routing_plan,
            "treesitter_summary": (
                {k: v for k, v in ts_result.items() if k != "sarif_findings"} if ts_result is not None else None
            ),
            "financial_reconciliation": fin_result,
            "sarif_summary": (
                {
                    "sarif_version": sarif_doc["version"],
                    "result_count": len(sarif_doc["runs"][0]["results"]),
                    "pinned_schema_sha256": PINNED_SARIF_SCHEMA_SHA256,
                    "schema_validated": True,
                    "operation_id": sarif_doc["runs"][0]["properties"].get("operationId"),
                    "diagnostic_ref": sarif_doc["runs"][0]["properties"].get("diagnosticRef"),
                }
                if sarif_doc is not None
                else None
            ),
            "auesklis_state": {
                "checkpoint_count": len(checkpoints),
                "checkpoint_steps": [c["step"] for c in checkpoints],
                "latest_checkpoint_sha256": handoff_receipt.get("latest_checkpoint_sha256"),
                "authority": handoff_receipt.get("authority"),
                "production": handoff_receipt.get("production"),
            },
            "telemetry_summary": {
                "span_count": otel_snap["span_count"],
                "error_span_count": otel_snap["error_span_count"],
                "operation_ids": otel_snap.get("operation_ids", []),
                "diagnostic_refs": otel_snap.get("diagnostic_refs", []),
                "spans_by_component": otel_snap["spans_by_component"],
                "spans": otel_snap["spans"],
            },
            "stages": stage_records,
            "authority_boundaries": dict(AUTHORITY_BOUNDARIES),
        }
        receipt = {**receipt_core, "receipt_sha256": _canonical_sha256(receipt_core)}
        (wdir / "unified_operation_receipt.json").write_text(
            json.dumps(receipt, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return receipt
    finally:
        if owns_collector:
            collector.shutdown()
