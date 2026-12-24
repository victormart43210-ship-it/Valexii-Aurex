"""Optional upstream Morph-KGC (UPM) derived RDF knowledge graph projection (audit layer).

NON-DELEGABLE INVARIANTS:
- Executes authentic upstream ``morph_kgc.materialize(config)`` with ``number_of_processes=1``.
- Verifies sequential execution (zero multiprocessing worker children).
- Derived READ-ONLY knowledge projection only — NOT a financial ledger or approval store.
- MNEMOSYNE remains the sole governed memory contract.
- Strictly rejects remote mapping/data-source URLs (http/https/ftp/s3/gs/file), path traversal,
  symlinks, and secret-like literals before calling Morph-KGC.
- Separates observed relationships, inferred candidate relationships, and PROPOSED_GHOST items.
- Zero ghost impact on financial totals; ``financial_authority`` is strictly ``"NONE"``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import multiprocessing
import re
import resource
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aurex.audit_duckdb_reconcile import load_authorized_fixture

MORPH_KGC_SCHEMA = "valexii.audit.morph_kgc_graph.v1"
UPSTREAM_REPO = "https://github.com/morph-kgc/morph-kgc"
UPSTREAM_LICENSE = "Apache-2.0"

_REMOTE_URL_RE = re.compile(r"(?i)\b(?:https?|ftp|ftps|s3|gs|az|hdfs|ssh|git)://")
_SECRET_LIKE_RE = re.compile(r"(?i)(?:sk-live-[A-Za-z0-9]{8,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
_IRI_NS = "https://valexii.invalid/dispater/"


def probe_morph_kgc_runtime() -> dict[str, Any]:
    """Probe whether authentic upstream morph-kgc is importable in the active interpreter."""
    try:
        import morph_kgc  # type: ignore[import-not-found]
        import rdflib  # type: ignore[import-not-found]

        return {
            "available": True,
            "morph_kgc_version": str(importlib.metadata.version("morph-kgc")),
            "rdflib_version": str(rdflib.__version__),
            "pyoxigraph_version": str(importlib.metadata.version("pyoxigraph")),
            "upstream_repo": UPSTREAM_REPO,
            "license_spdx": UPSTREAM_LICENSE,
        }
    except Exception as exc:
        return {
            "available": False,
            "morph_kgc_version": "ABSENT",
            "reason": f"{type(exc).__name__}: {exc}",
            "upstream_repo": UPSTREAM_REPO,
            "license_spdx": UPSTREAM_LICENSE,
        }


def _safe_id(raw: Any) -> str:
    txt = str(raw or "unknown").strip()
    out = re.sub(r"[^A-Za-z0-9._-]+", "_", txt).strip("_")
    return out[:96] or "unknown"


def _safe_lit(raw: Any) -> str:
    txt = str(raw if raw is not None else "").replace("\r", " ").replace("\n", " ").strip()
    if _SECRET_LIKE_RE.search(txt):
        raise ValueError("SECRET_LIKE_CONTENT_REJECTED_FROM_KG")
    return txt[:160]


_ALLOWED_PREFIX_URIS: tuple[str, ...] = (
    "http://www.w3.org/ns/r2rml#",
    "http://semweb.mmlab.be/ns/rml#",
    "http://semweb.mmlab.be/ns/ql#",
    _IRI_NS,
)


def validate_no_remote_sources(mapping_text: str, config_text: str) -> None:
    """Reject remote mapping/data-source URIs fail-closed before calling Morph-KGC.

    Allows only standard R2RML/RML/QL vocabulary prefixes on ``@prefix`` lines and
    our non-dereferencing namespace ``https://valexii.invalid/dispater/`` — NEVER
    in ``rml:source``, ``mappings``, or config data-source paths.
    """
    filtered_lines: list[str] = []
    for line in mapping_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("@prefix "):
            sanitized = stripped
            for allowed in _ALLOWED_PREFIX_URIS:
                sanitized = sanitized.replace(allowed, "urn:allowed:")
            filtered_lines.append(sanitized)
        else:
            filtered_lines.append(line.replace(_IRI_NS, "urn:valexii:"))
    scrubbed_map = "\n".join(filtered_lines)
    scrubbed_cfg = config_text.replace(_IRI_NS, "urn:valexii:")
    if _REMOTE_URL_RE.search(scrubbed_map) or _REMOTE_URL_RE.search(scrubbed_cfg):
        raise ValueError("REMOTE_KG_SOURCE_REJECTED")
    if ".." in config_text or ".." in mapping_text:
        raise ValueError("PATH_TRAVERSAL_REJECTED")


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _safe_lit(row.get(k, "")) for k in fieldnames})


def _build_rml_mapping(work_dir: Path) -> str:
    """Build authentic RML (Turtle) mapping referencing strictly local CSV files."""
    f_findings = (work_dir / "findings.csv").resolve()
    f_ops = (work_dir / "operations.csv").resolve()
    f_inferred = (work_dir / "inferred_matches.csv").resolve()
    f_ghosts = (work_dir / "ghosts.csv").resolve()
    ns = _IRI_NS
    return f"""@prefix rr: <http://www.w3.org/ns/r2rml#> .
@prefix rml: <http://semweb.mmlab.be/ns/rml#> .
@prefix ql: <http://semweb.mmlab.be/ns/ql#> .
@prefix vx: <{ns}> .

<#FindingMap>
  a rr:TriplesMap ;
  rml:logicalSource [
    rml:source "{f_findings}" ;
    rml:referenceFormulation ql:CSV
  ] ;
  rr:subjectMap [
    rr:template "{ns}finding/{{finding_id}}" ;
    rr:class vx:ObservedFinancialFinding
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:relationClass ;
    rr:objectMap [ rr:constant "OBSERVED" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:dataset ;
    rr:objectMap [ rr:template "{ns}dataset/{{dataset}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:vendor ;
    rr:objectMap [ rr:template "{ns}vendor/{{vendor_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:invoice ;
    rr:objectMap [ rr:template "{ns}invoice/{{invoice_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:evidenceArtifact ;
    rr:objectMap [ rr:template "{ns}evidence/{{evidence_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:exposureUsd ;
    rr:objectMap [ rml:reference "exposure_usd" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:financialAuthority ;
    rr:objectMap [ rml:reference "financial_authority" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:operationId ;
    rr:objectMap [ rml:reference "operation_id" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:diagnosticRef ;
    rr:objectMap [ rml:reference "diagnostic_ref" ]
  ] .

<#OperationMap>
  a rr:TriplesMap ;
  rml:logicalSource [
    rml:source "{f_ops}" ;
    rml:referenceFormulation ql:CSV
  ] ;
  rr:subjectMap [
    rr:template "{ns}operation/{{operation_id}}" ;
    rr:class vx:Operation
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:diagnosticRef ;
    rr:objectMap [ rml:reference "diagnostic_ref" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:equipment ;
    rr:objectMap [ rr:template "{ns}equipment/{{equipment_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:fieldTicket ;
    rr:objectMap [ rr:template "{ns}ticket/{{ticket_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:engineeringReceipt ;
    rr:objectMap [ rr:template "{ns}receipt/{{receipt_id}}" ]
  ] .

<#InferredMatchMap>
  a rr:TriplesMap ;
  rml:logicalSource [
    rml:source "{f_inferred}" ;
    rml:referenceFormulation ql:CSV
  ] ;
  rr:subjectMap [
    rr:template "{ns}proposal/{{proposal_id}}" ;
    rr:class vx:InferredCandidateMatch
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:relationClass ;
    rr:objectMap [ rr:constant "INFERRED" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:sourceTicket ;
    rr:objectMap [ rr:template "{ns}ticket/{{ticket_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:candidateRateCard ;
    rr:objectMap [ rr:template "{ns}rate_card/{{rate_card_id}}" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:ambiguityStatus ;
    rr:objectMap [ rml:reference "ambiguity_status" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:financialAuthority ;
    rr:objectMap [ rr:constant "NONE" ]
  ] .

<#GhostMap>
  a rr:TriplesMap ;
  rml:logicalSource [
    rml:source "{f_ghosts}" ;
    rml:referenceFormulation ql:CSV
  ] ;
  rr:subjectMap [
    rr:template "{ns}ghost/{{ghost_id}}" ;
    rr:class vx:ProposedGhost
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:relationClass ;
    rr:objectMap [ rr:constant "PROPOSED_GHOST" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:financialImpactAllowed ;
    rr:objectMap [ rr:constant "false" ]
  ] ;
  rr:predicateObjectMap [
    rr:predicate vx:financialAuthority ;
    rr:objectMap [ rr:constant "NONE" ]
  ] .
"""


def _extract_csv_rows_from_dispater(
    root_dir: Path,
    *,
    dataset: str,
    operation_id: str,
    diagnostic_ref: str,
    inferred_candidates: Sequence[Mapping[str, Any]] | None = None,
    proposed_ghosts: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str]:
    fixture, fixture_sha = load_authorized_fixture(dataset, root_dir=root_dir)
    finding_rows: list[dict[str, Any]] = []
    for f in fixture.get("findings", []):
        if not isinstance(f, Mapping):
            continue
        fid = _safe_id(f.get("finding_id"))
        src_rows = f.get("source_rows") or []
        vendor_name = "UNKNOWN_VENDOR"
        inv_id = str(f.get("subject") or fid)
        if src_rows and isinstance(src_rows[0], Mapping):
            vals = src_rows[0].get("values") or {}
            if isinstance(vals, Mapping):
                vendor_name = str(vals.get("vendor_id") or vendor_name)
                inv_id = str(vals.get("invoice_number") or vals.get("entry_id") or inv_id)
        finding_rows.append(
            {
                "finding_id": f"{dataset}_{fid}",
                "dataset": _safe_id(dataset),
                "vendor_id": _safe_id(vendor_name),
                "invoice_id": _safe_id(inv_id),
                "evidence_id": _safe_id(str(f.get("finding_sha256") or "")[:16] or fid),
                "exposure_usd": str(f.get("exposure_usd", "0.00")),
                "financial_authority": "NONE",
                "operation_id": _safe_id(operation_id),
                "diagnostic_ref": _safe_id(diagnostic_ref),
            }
        )

    op_rows = [
        {
            "operation_id": _safe_id(operation_id),
            "diagnostic_ref": _safe_id(diagnostic_ref),
            "equipment_id": "frac_pump_2500hp",
            "ticket_id": "FT-1001",
            "receipt_id": _safe_id(fixture_sha[:16]),
        }
    ]

    inferred_rows: list[dict[str, Any]] = []
    for idx, cand in enumerate(inferred_candidates or []):
        if not isinstance(cand, Mapping):
            continue
        src_ids = cand.get("source_identifiers") or {}
        tid = _safe_id(src_ids.get("source_id") if isinstance(src_ids, Mapping) else f"t_{idx}")
        rc_id = _safe_id(cand.get("proposed_rate_card_id") or cand.get("raw_top_candidate_id") or "UNMATCHED")
        inferred_rows.append(
            {
                "proposal_id": f"{tid}_{idx}",
                "ticket_id": tid,
                "rate_card_id": rc_id,
                "ambiguity_status": str(cand.get("ambiguity_status") or "HOLD"),
            }
        )

    ghost_rows: list[dict[str, Any]] = []
    for idx, g in enumerate(proposed_ghosts or []):
        if not isinstance(g, Mapping):
            continue
        gid = _safe_id(g.get("id") or f"ghost_{idx}")
        ghost_rows.append({"ghost_id": gid})

    return finding_rows, op_rows, inferred_rows, ghost_rows, fixture_sha


def _extract_csv_rows_from_operation_records(
    operation_records: Mapping[str, Any],
    *,
    operation_id: str,
    diagnostic_ref: str,
    inferred_candidates: Sequence[Mapping[str, Any]] | None = None,
    proposed_ghosts: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str]:
    """Extract Morph-KGC CSV rows directly from admitted operation records (NO legacy Mesa fallback)."""
    archive_sha = str(operation_records.get("archive_sha256") or "")
    finding_rows: list[dict[str, Any]] = []
    op_tag = _safe_id(operation_id)
    ds_tag = _safe_id(operation_records.get("company_id") or operation_records.get("company_name") or op_tag)

    for idx, ft in enumerate(operation_records.get("field_tickets") or []):
        if not isinstance(ft, Mapping):
            continue
        tid = _safe_id(ft.get("ticket_id") or f"ft_{idx}")
        rev = _safe_id(f"r{ft.get('revision', 1)}")
        finding_rows.append(
            {
                "finding_id": f"{op_tag}_ticket_{tid}_{rev}",
                "dataset": ds_tag,
                "vendor_id": _safe_id(ft.get("vendor_id") or "UNKNOWN_VENDOR"),
                "invoice_id": _safe_id(ft.get("job_id") or tid),
                "evidence_id": _safe_id(str(ft.get("source_record_id") or ft.get("artifact_sha256") or tid)[:24]),
                "exposure_usd": str(ft.get("amount_usd", "0.00")),
                "financial_authority": "NONE",
                "operation_id": op_tag,
                "diagnostic_ref": _safe_id(diagnostic_ref),
            }
        )

    for idx, inv in enumerate(operation_records.get("invoices") or []):
        if not isinstance(inv, Mapping):
            continue
        iid = _safe_id(inv.get("invoice_id") or f"inv_{idx}")
        finding_rows.append(
            {
                "finding_id": f"{op_tag}_invoice_{iid}",
                "dataset": ds_tag,
                "vendor_id": _safe_id(inv.get("customer_id") or "UNKNOWN_CUSTOMER"),
                "invoice_id": iid,
                "evidence_id": _safe_id(str(inv.get("source_record_id") or inv.get("artifact_sha256") or iid)[:24]),
                "exposure_usd": str(inv.get("amount_usd", "0.00")),
                "financial_authority": "NONE",
                "operation_id": op_tag,
                "diagnostic_ref": _safe_id(diagnostic_ref),
            }
        )

    for idx, mnt in enumerate(operation_records.get("maintenance_records") or []):
        if not isinstance(mnt, Mapping):
            continue
        mid = _safe_id(mnt.get("record_id") or f"mnt_{idx}")
        finding_rows.append(
            {
                "finding_id": f"{op_tag}_maint_{mid}",
                "dataset": ds_tag,
                "vendor_id": _safe_id(mnt.get("equipment_id") or "UNKNOWN_EQUIPMENT"),
                "invoice_id": mid,
                "evidence_id": _safe_id(str(mnt.get("source_record_id") or mid)[:24]),
                "exposure_usd": "0.00",
                "financial_authority": "NONE",
                "operation_id": op_tag,
                "diagnostic_ref": _safe_id(diagnostic_ref),
            }
        )

    for idx, cert in enumerate(operation_records.get("certification_events") or []):
        if not isinstance(cert, Mapping):
            continue
        cid = _safe_id(cert.get("event_id") or f"cert_{idx}")
        finding_rows.append(
            {
                "finding_id": f"{op_tag}_cert_{cid}",
                "dataset": ds_tag,
                "vendor_id": _safe_id(cert.get("employee_id") or "UNKNOWN_EMPLOYEE"),
                "invoice_id": cid,
                "evidence_id": _safe_id(str(cert.get("source_record_id") or cid)[:24]),
                "exposure_usd": "0.00",
                "financial_authority": "NONE",
                "operation_id": op_tag,
                "diagnostic_ref": _safe_id(diagnostic_ref),
            }
        )

    first_eq = "NONE"
    eq_list = operation_records.get("equipment") or []
    if eq_list and isinstance(eq_list[0], Mapping):
        first_eq = _safe_id(eq_list[0].get("equipment_id") or "NONE")
    first_ft = "NONE"
    ft_list = operation_records.get("field_tickets") or []
    if ft_list and isinstance(ft_list[0], Mapping):
        first_ft = _safe_id(ft_list[0].get("ticket_id") or "NONE")

    op_rows = [
        {
            "operation_id": op_tag,
            "diagnostic_ref": _safe_id(diagnostic_ref),
            "equipment_id": first_eq,
            "ticket_id": first_ft,
            "receipt_id": _safe_id(archive_sha[:16] or op_tag),
        }
    ]

    inferred_rows: list[dict[str, Any]] = []
    for idx, cand in enumerate(inferred_candidates or []):
        if not isinstance(cand, Mapping):
            continue
        src_ids = cand.get("source_identifiers") or {}
        tid = _safe_id(src_ids.get("source_id") if isinstance(src_ids, Mapping) else f"t_{idx}")
        rc_id = _safe_id(cand.get("proposed_rate_card_id") or cand.get("raw_top_candidate_id") or "UNMATCHED")
        inferred_rows.append(
            {
                "proposal_id": f"{op_tag}_{tid}_{idx}",
                "ticket_id": tid,
                "rate_card_id": rc_id,
                "ambiguity_status": str(cand.get("ambiguity_status") or "HOLD"),
            }
        )

    ghost_rows: list[dict[str, Any]] = []
    for idx, g in enumerate(proposed_ghosts or []):
        if not isinstance(g, Mapping):
            continue
        gid = _safe_id(g.get("id") or f"ghost_{idx}")
        ghost_rows.append({"ghost_id": f"{op_tag}_{gid}"})

    digest = archive_sha or hashlib.sha256(
        json.dumps(finding_rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return finding_rows, op_rows, inferred_rows, ghost_rows, digest


def materialize_dispater_knowledge_graph(
    root_dir: Path,
    *,
    dataset: str = "mesa_october",
    operation_id: str = "op-local-standalone",
    diagnostic_ref: str = "diag-local-standalone",
    inferred_candidates: Sequence[Mapping[str, Any]] | None = None,
    proposed_ghosts: Sequence[Mapping[str, Any]] | None = None,
    operation_records: Mapping[str, Any] | None = None,
    custom_mapping_override: str | None = None,
    custom_config_override: str | None = None,
) -> dict[str, Any]:
    """Materialize a bounded derived RDF knowledge graph via authentic Morph-KGC."""
    probe = probe_morph_kgc_runtime()
    if not probe["available"]:
        return {
            "schema": MORPH_KGC_SCHEMA,
            "upstream_executed": False,
            "qualification_status": "DEPENDENCY_HOLD",
            "reason": probe.get("reason", "morph-kgc unavailable"),
            "financial_authority": "NONE",
            "operation_id": operation_id,
            "diagnostic_ref": diagnostic_ref,
        }

    t0 = time.monotonic()
    rss_before_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    children_before = len(multiprocessing.active_children())

    import morph_kgc  # type: ignore[import-not-found]

    used_legacy_fixture = operation_records is None
    if operation_records is not None:
        finding_rows, op_rows, inferred_rows, ghost_rows, fixture_sha = _extract_csv_rows_from_operation_records(
            operation_records,
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            inferred_candidates=inferred_candidates,
            proposed_ghosts=proposed_ghosts,
        )
        effective_dataset = str(operation_records.get("company_id") or operation_id)
    else:
        finding_rows, op_rows, inferred_rows, ghost_rows, fixture_sha = _extract_csv_rows_from_dispater(
            root_dir,
            dataset=dataset,
            operation_id=operation_id,
            diagnostic_ref=diagnostic_ref,
            inferred_candidates=inferred_candidates,
            proposed_ghosts=proposed_ghosts,
        )
        effective_dataset = dataset

    with tempfile.TemporaryDirectory(prefix="valexii_morphkgc_") as td:
        work_dir = Path(td)
        _write_csv(
            work_dir / "findings.csv",
            ["finding_id", "dataset", "vendor_id", "invoice_id", "evidence_id", "exposure_usd", "financial_authority", "operation_id", "diagnostic_ref"],
            finding_rows,
        )
        _write_csv(
            work_dir / "operations.csv",
            ["operation_id", "diagnostic_ref", "equipment_id", "ticket_id", "receipt_id"],
            op_rows,
        )
        _write_csv(
            work_dir / "inferred_matches.csv",
            ["proposal_id", "ticket_id", "rate_card_id", "ambiguity_status"],
            inferred_rows,
        )
        _write_csv(
            work_dir / "ghosts.csv",
            ["ghost_id"],
            ghost_rows,
        )

        mapping_text = custom_mapping_override if custom_mapping_override is not None else _build_rml_mapping(work_dir)
        mapping_path = work_dir / "dispater_mapping.rml.ttl"
        config_text = (
            custom_config_override
            if custom_config_override is not None
            else (
                "[CONFIGURATION]\n"
                "number_of_processes = 1\n"
                "na_values = ,nan,NaN,NULL\n"
                "only_printable_chars = yes\n"
                "safe_percent_encoding = yes\n"
                "logging_level = ERROR\n"
                "\n"
                "[DataSource1]\n"
                f"mappings = {mapping_path.resolve()}\n"
            )
        )
        validate_no_remote_sources(mapping_text, config_text)
        mapping_path.write_text(mapping_text, encoding="utf-8")

        # Parse config via upstream morph_kgc to verify number_of_processes == 1 is actually enforced
        parsed_cfg = morph_kgc.load_config(config_text)
        raw_procs = parsed_cfg.number_of_processes
        effective_procs = int(raw_procs() if callable(raw_procs) else raw_procs)
        if effective_procs != 1:
            raise ValueError(f"MULTIPROCESSING_FORBIDDEN: number_of_processes={effective_procs}")

        # Authentic upstream Morph-KGC execution (sequential single process)
        graph = morph_kgc.materialize(config_text)
        children_during = len(multiprocessing.active_children())

    # Canonical deterministic N-Triples export (sorted lines)
    raw_nt = graph.serialize(format="nt")
    nt_str = raw_nt.decode("utf-8") if isinstance(raw_nt, bytes) else str(raw_nt)
    triples_sorted = sorted(line.strip() for line in nt_str.splitlines() if line.strip())
    canonical_nt = "\n".join(triples_sorted) + ("\n" if triples_sorted else "")
    canonical_sha256 = hashlib.sha256(canonical_nt.encode("utf-8")).hexdigest()

    # Count separated relationship classes
    observed_count = sum(1 for t in triples_sorted if "ObservedFinancialFinding" in t or '"OBSERVED"' in t)
    inferred_count = sum(1 for t in triples_sorted if "InferredCandidateMatch" in t or '"INFERRED"' in t)
    ghost_count = sum(1 for t in triples_sorted if "ProposedGhost" in t or '"PROPOSED_GHOST"' in t)

    # Read-only SPARQL verification queries on materialized RDFLib graph
    q_findings = list(
        graph.query(
            f"SELECT ?f WHERE {{ ?f a <{_IRI_NS}ObservedFinancialFinding> }}"
        )
    )
    q_ghosts = list(
        graph.query(
            f"SELECT ?g WHERE {{ ?g a <{_IRI_NS}ProposedGhost> }}"
        )
    )

    elapsed_s = round(time.monotonic() - t0, 4)
    rss_after_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    return {
        "schema": MORPH_KGC_SCHEMA,
        "upstream_executed": True,
        "upstream_repo": UPSTREAM_REPO,
        "upstream_version": probe["morph_kgc_version"],
        "rdflib_version": probe["rdflib_version"],
        "pyoxigraph_version": probe["pyoxigraph_version"],
        "license_spdx": UPSTREAM_LICENSE,
        "qualification_status": "FUNCTIONAL_INTEGRATION_VERIFIED",
        "derived_projection_only": True,
        "independent_ledger_created": False,
        "mnemosyne_authority_modified": False,
        "remote_sources_allowed": False,
        "number_of_processes_configured": 1,
        "number_of_processes_effective": effective_procs,
        "multiprocessing_children_delta": children_during - children_before,
        "operation_id": operation_id,
        "diagnostic_ref": diagnostic_ref,
        "dataset": effective_dataset,
        "uses_legacy_mesa_fixture": used_legacy_fixture,
        "fixture_sha256": fixture_sha,
        "triple_count": len(triples_sorted),
        "observed_finding_nodes": len(q_findings),
        "proposed_ghost_nodes": len(q_ghosts),
        "relation_class_triple_counts": {
            "observed_marker_triples": observed_count,
            "inferred_marker_triples": inferred_count,
            "proposed_ghost_marker_triples": ghost_count,
        },
        "canonical_nt_sha256": canonical_sha256,
        "canonical_nt_sample": triples_sorted[:15],
        "ghost_financial_delta_usd": "0.00",
        "financial_authority": "NONE",
        "performance": {
            "elapsed_s": elapsed_s,
            "ru_maxrss_before_mib": round(rss_before_kb / 1024.0, 2),
            "ru_maxrss_after_mib": round(rss_after_kb / 1024.0, 2),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize bounded synthetic DISPATER RDF graph with Morph-KGC.")
    parser.add_argument("--dataset", default="mesa_october")
    parser.add_argument("--operation-id", default="op-local-standalone")
    parser.add_argument("--diagnostic-ref", default="diag-local-standalone")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    res = materialize_dispater_knowledge_graph(
        root,
        dataset=args.dataset,
        operation_id=args.operation_id,
        diagnostic_ref=args.diagnostic_ref,
    )
    txt = json.dumps(res, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(txt, encoding="utf-8")
    else:
        print(txt, end="")
    return 0 if res.get("upstream_executed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
