"""Governed ten-workstream open-source engineering capability adapters & sealed registry.

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface. Products: DISPATER, MEDAURUS.
- Pipeline: Evidence -> Qualification -> Reality -> Authority -> Effect.
- UNKNOWN / UNAVAILABLE / missing runtime NEVER defaults to PASS or ACTIVE_LOCAL.
- No substitute stdlib implementation is ever reported as upstream execution.
- PRODUCTION=HOLD | INDEPENDENT_ACCEPTANCE=HOLD | FINANCIAL_AUTHORITY=NONE |
  COMPLIANCE_AUTHORITY=NONE | PERMITTED_EFFECT=NONE | PAID_FALLBACK=OFF |
  GITHUB_PUSH=NONE | MERGE=NONE.
- Zero network calls, zero package installs, zero arbitrary SQL/shell/binary execution.
"""

from __future__ import annotations

import csv
import hashlib
import importlib
import importlib.metadata
import io
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

CAPABILITY_REGISTRY_SCHEMA = "valexii.sax_os.capability_registry.v1"
CAPABILITY_RESULT_SCHEMA = "valexii.sax_os.capability_result.v1"
CAPABILITY_STATUS_SCHEMA = "valexii.sax_os.capability_status.v1"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEALED_DIR = ROOT / "examples" / "industrial_synthetic" / "capability_lab"

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
    "OWNER_VISUAL_ACCEPTANCE": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "PAID_FALLBACK": "OFF",
    "GITHUB_PUSH": "NONE",
    "MERGE": "NONE",
    "DEPLOYMENT": "NONE",
    "CUSTOMER_DATA": "PROHIBITED",
    "MODEL_TRAINING": "NOT_AUTHORIZED",
    "STATUS": "ADVISORY_ONLY",
}

ALLOWED_STATUSES: tuple[str, ...] = (
    "DISCOVERED",
    "VERIFIED_LOCAL",
    "UI_WIRED",
    "ACTIVE_LOCAL",
    "HOLD",
)

# Resource & security caps
MAX_GRAPH_NODES = 256
MAX_GRAPH_EDGES = 1024
MAX_GRAPH_CYCLES = 20
MAX_OCR_IMAGE_BYTES = 4 * 1024 * 1024
MAX_OCR_DIMENSION_PX = 4096
MAX_OCR_TIMEOUT_S = 10.0
MIN_OCR_CONFIDENCE = 70.0
MAX_DISASM_BYTES = 4096
MAX_SOURCE_PARSE_BYTES = 262_144
MAX_SOLVER_TIMEOUT_MS = 5000
MAX_OTEL_SPANS = 64
JOERN_MIN_AVAIL_RAM_MIB = 2048

DUCKDB_QUERY_TEMPLATES: Mapping[str, str] = {
    "discrepancies_nonzero_v1": (
        "SELECT invoice_id, billed_cents, verified_cents, "
        "(billed_cents - verified_cents) AS delta_cents "
        "FROM synth_ledger WHERE billed_cents <> verified_cents ORDER BY invoice_id"
    ),
    "summary_totals_v1": (
        "SELECT COUNT(*) AS row_count, SUM(billed_cents) AS billed_total_cents, "
        "SUM(verified_cents) AS verified_total_cents FROM synth_ledger"
    ),
}
_DUCKDB_ALLOWED_SQL_VALUES: frozenset[str] = frozenset(DUCKDB_QUERY_TEMPLATES.values())
_NODE_ID_RE = re.compile(r"^[A-Za-z0-9_.:/@-]{1,128}$")
_INVOICE_ID_RE = re.compile(r"\bINV[-_][A-Z0-9-]{3,32}\b")
_USD_AMOUNT_RE = re.compile(r"\$\s*([0-9]{1,3}(?:,[0-9]{3})*\.[0-9]{2}|[0-9]+\.[0-9]{2})")
_OTEL_ATTR_SPECS: dict[str, dict[str, Any]] = {
    "component": {
        "type": str,
        "allowed": frozenset({"capability_lab", "surface_server", "auesklis_gate"}),
    },
    "operation": {
        "type": str,
        "allowed": frozenset({"synthetic.ok", "synthetic.fail", "capability.probe", "handoff.proposal"}),
    },
    "status": {
        "type": str,
        "allowed": frozenset({"OK", "HOLD", "ERROR", "NOT_RUN"}),
    },
    "layer": {
        "type": str,
        "allowed": frozenset({"intake", "audit", "gate", "surface"}),
    },
    "product": {
        "type": str,
        "allowed": frozenset({"DISPATER", "MEDAURUS", "VALEXII"}),
    },
    "synthetic": {"type": bool},
}
_ALLOWED_OTEL_ATTR_KEYS: frozenset[str] = frozenset(_OTEL_ATTR_SPECS.keys())
_FORBIDDEN_OTEL_ATTR_RE = re.compile(
    r"(secret|token|password|passwd|api_key|prompt|source_text|ssn|dob|bank|routing|customer|email|phone|auth|cookie|credential|session|user)",
    re.IGNORECASE,
)
_FORBIDDEN_OTEL_VAL_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|Bearer\s+\S+|-----BEGIN|[^\s@]+@[^\s@]+\.[^\s@]+|\b\d{3}-\d{2}-\d{4}\b)",
    re.IGNORECASE,
)
_SAFE_ARCHES: frozenset[str] = frozenset({"x86_64", "arm64"})
_ALLOWED_IMAGE_MAGICS: tuple[tuple[str, bytes], ...] = (
    ("PNG", b"\x89PNG\r\n\x1a\n"),
    ("JPEG", b"\xff\xd8\xff"),
    ("TIFF_LE", b"II*\x00"),
    ("TIFF_BE", b"MM\x00*"),
)

# Canonical ordered catalog of all ten ELITE_002 workstreams.
CAPABILITY_SPECS: tuple[dict[str, Any], ...] = (
    {
        "order": 1,
        "id": "tree-sitter",
        "display_name": "Tree-sitter",
        "group": "REA Structural",
        "layer": "audit",
        "product": "VALEXII",
        "upstream_ref": "https://github.com/tree-sitter/py-tree-sitter",
        "license_spdx": "MIT",
        "license_notes": "Core MIT; grammar packages require separate license verification.",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED (grammar packages)"],
        "runtime_kind": "python_module",
        "python_modules": ["tree_sitter", "tree_sitter_python", "tree_sitter_javascript"],
        "os_arch": "Linux/macOS/Windows (x86_64/arm64)",
        "allowed_data": "SYNTHETIC_AND_AUTHORIZED_STATIC_SOURCE_ONLY",
        "allowed_effects": "NONE",
        "runtime_budget": {"max_bytes": MAX_SOURCE_PARSE_BYTES, "timeout_s": 5.0, "max_threads": 1},
        "expected_fixture": "Synthetic Python + JS snippet with class, function, import, and controlled change.",
        "negative_cases": ["unsupported_language", "oversized_source", "syntax_error_explicit"],
        "dell_continuation": "Install pinned tree-sitter, tree-sitter-python, tree-sitter-javascript wheels in isolated venv with hash lock; run run_tree_sitter_probe on synthetic fixtures.",
    },
    {
        "order": 2,
        "id": "networkx",
        "display_name": "NetworkX",
        "group": "Shared Intelligence",
        "layer": "audit",
        "product": "VALEXII",
        "upstream_ref": "https://github.com/networkx/networkx",
        "license_spdx": "BSD-3-Clause",
        "license_notes": "Verified local wheel metadata in authorized baseline venv (networkx==3.7).",
        "transitive_licenses": ["Python stdlib only (no mandatory runtime deps)"],
        "runtime_kind": "python_module",
        "python_modules": ["networkx"],
        "os_arch": "cross-platform (pure Python)",
        "allowed_data": "SYNTHETIC_TOPOLOGY_AND_SELF_REA_STATIC_EDGES",
        "allowed_effects": "NONE",
        "runtime_budget": {"max_nodes": MAX_GRAPH_NODES, "max_edges": MAX_GRAPH_EDGES, "max_threads": 1},
        "expected_fixture": "Known directed graph with exact shortest path A->B->D, disconnected node Z, and cycle C->E->C.",
        "negative_cases": ["invalid_node_id", "node_cap_exceeded", "missing_path_explicit", "self_loop_flagged"],
        "dell_continuation": "None required; ACTIVE_LOCAL verified on Chromebook.",
    },
    {
        "order": 3,
        "id": "duckdb",
        "display_name": "DuckDB",
        "group": "DISPATER Analysis",
        "layer": "audit",
        "product": "DISPATER",
        "upstream_ref": "https://github.com/duckdb/duckdb",
        "license_spdx": "MIT",
        "license_notes": "Core MIT; extensions require separate provenance & license verification.",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED"],
        "runtime_kind": "python_module",
        "python_modules": ["duckdb"],
        "os_arch": "Linux/macOS/Windows (x86_64/arm64)",
        "allowed_data": "SYNTHETIC_INTEGER_CENT_RECORDS_ONLY",
        "allowed_effects": "NONE",
        "runtime_budget": {"max_rows": 10000, "timeout_s": 5.0, "max_threads": 1, "external_access": False},
        "expected_fixture": "Fixed parameterized integer-cent aggregation & reconciliation over synthetic records.",
        "negative_cases": ["arbitrary_sql_rejected", "attach_copy_rejected", "remote_uri_rejected", "float_rejected"],
        "dell_continuation": "Install pinned duckdb wheel in isolated venv with hash lock; disable external_access and autoinstall/autoload extensions.",
    },
    {
        "order": 4,
        "id": "z3",
        "display_name": "Z3 Solver",
        "group": "DISPATER Analysis",
        "layer": "gate",
        "product": "DISPATER",
        "upstream_ref": "https://github.com/Z3Prover/z3",
        "license_spdx": "MIT",
        "license_notes": "Core MIT; z3-solver wheel bundles native C++ libz3.",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED"],
        "runtime_kind": "python_module",
        "python_modules": ["z3"],
        "os_arch": "Linux/macOS/Windows (x86_64/arm64)",
        "allowed_data": "SYNTHETIC_POLICY_RULE_SETS_ONLY",
        "allowed_effects": "NONE",
        "runtime_budget": {"timeout_ms": MAX_SOLVER_TIMEOUT_MS, "max_threads": 1},
        "expected_fixture": "SAT and UNSAT EMET/DISPATER rule consistency checks with unsat core rule IDs.",
        "negative_cases": ["unsat_conflict_core", "timeout_unknown_maps_to_hold", "cannot_grant_authority"],
        "dell_continuation": "Install pinned z3-solver wheel in isolated venv with hash lock; verify SAT/UNSAT/UNKNOWN->HOLD.",
    },
    {
        "order": 5,
        "id": "highs",
        "display_name": "HiGHS",
        "group": "DISPATER Analysis",
        "layer": "audit",
        "product": "DISPATER",
        "upstream_ref": "https://github.com/ERGO-Code/HiGHS",
        "license_spdx": "MIT",
        "license_notes": "Core MIT; accepts highspy or SciPy HiGHS backend (name actual runtime).",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED (numpy if scipy backend)"],
        "runtime_kind": "python_module",
        "python_modules": ["highspy"],
        "fallback_modules": ["scipy"],
        "os_arch": "Linux/macOS/Windows (x86_64/arm64)",
        "allowed_data": "SYNTHETIC_RESOURCE_ALLOCATION_ONLY",
        "allowed_effects": "NONE",
        "runtime_budget": {"timeout_s": 5.0, "max_threads": 1},
        "expected_fixture": "Tiny linear program with independently calculable optimal objective and infeasible case.",
        "negative_cases": ["infeasible_model", "unbounded_model", "malformed_bounds"],
        "dell_continuation": "Install pinned highspy wheel in isolated venv with hash lock; verify feasible & infeasible cases.",
    },
    {
        "order": 6,
        "id": "tesseract",
        "display_name": "Tesseract OCR",
        "group": "DISPATER Analysis",
        "layer": "intake",
        "product": "DISPATER",
        "upstream_ref": "https://github.com/tesseract-ocr/tesseract",
        "license_spdx": "Apache-2.0",
        "license_notes": "Debian copyright verified on disk: tesseract-ocr (Apache-2.0), tessdata_fast eng (Apache-2.0), libleptonica6 (BSD-like Leptonica license). Pillow 13.0.0 (MIT-CMU) used to render synthetic PNG fixture.",
        "transitive_licenses": [
            "tesseract-ocr 5.5.0-1+b1: Apache-2.0",
            "tesseract-ocr-eng 1:4.1.0-2: Apache-2.0",
            "libleptonica6 1.84.1-4: BSD-like (Leptonica)",
            "pillow 13.0.0: MIT-CMU (fixture generator & header check)",
        ],
        "runtime_kind": "system_cli",
        "binary_path": "/usr/bin/tesseract",
        "os_arch": "Linux x86_64",
        "allowed_data": "SYNTHETIC_INVOICE_IMAGES_ONLY_NO_CUSTOMER_SCANS",
        "allowed_effects": "NONE",
        "runtime_budget": {
            "max_bytes": MAX_OCR_IMAGE_BYTES,
            "max_dim_px": MAX_OCR_DIMENSION_PX,
            "timeout_s": MAX_OCR_TIMEOUT_S,
            "max_threads": 1,
        },
        "expected_fixture": "Synthetic PNG invoice rendered with Pillow containing INV-2026-0412 and exact USD amounts.",
        "negative_cases": ["non_image_rejected", "path_traversal_rejected", "low_confidence_quarantined", "missing_amount_not_inferred"],
        "dell_continuation": "None required; ACTIVE_LOCAL verified on Chromebook using /usr/bin/tesseract 5.5.0.",
    },
    {
        "order": 7,
        "id": "scikit-learn",
        "display_name": "scikit-learn",
        "group": "Shared Intelligence",
        "layer": "audit",
        "product": "VALEXII",
        "upstream_ref": "https://github.com/scikit-learn/scikit-learn",
        "license_spdx": "BSD-3-Clause",
        "license_notes": "Core BSD-3-Clause; NumPy/SciPy transitive deps are heavy on low-RAM Chromebook.",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED (numpy, scipy, joblib, threadpoolctl)"],
        "runtime_kind": "python_module",
        "python_modules": ["sklearn"],
        "os_arch": "Linux/macOS/Windows (x86_64/arm64)",
        "allowed_data": "SYNTHETIC_LABELED_EVAL_METRICS_NO_TRAINING",
        "allowed_effects": "NONE",
        "runtime_budget": {"max_samples": 10000, "timeout_s": 5.0, "max_threads": 1},
        "expected_fixture": "Hand-calculable binary precision/recall/F1/confusion matrix over labeled synthetic predictions (zero training/fitting).",
        "negative_cases": ["empty_labels_rejected", "length_mismatch_rejected", "invalid_label_type_rejected"],
        "dell_continuation": "On Dell with >=4 GiB RAM, install pinned scikit-learn wheel in isolated venv; run metrics-only verification (no fit/train).",
    },
    {
        "order": 8,
        "id": "capstone",
        "display_name": "Capstone",
        "group": "REA Structural",
        "layer": "audit",
        "product": "MEDAURUS",
        "upstream_ref": "https://github.com/capstone-engine/capstone",
        "license_spdx": "BSD-3-Clause",
        "license_notes": "BSD-3-Clause; exact LICENSE.TXT must be checked against installed wheel.",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED"],
        "runtime_kind": "python_module",
        "python_modules": ["capstone"],
        "os_arch": "Linux/macOS/Windows (x86_64/arm64)",
        "allowed_data": "SYNTHETIC_STATIC_BYTES_ONLY_NEVER_EXECUTE",
        "allowed_effects": "NONE",
        "runtime_budget": {"max_bytes": MAX_DISASM_BYTES, "timeout_s": 5.0, "max_threads": 1},
        "expected_fixture": "Small known x86_64 synthetic byte sequence (e.g. NOP, MOV, RET) verifying exact instruction count & offsets.",
        "negative_cases": ["unsupported_arch_rejected", "oversized_bytes_truncated_hold", "empty_bytes_rejected"],
        "dell_continuation": "Install pinned capstone wheel in isolated venv with hash lock; verify static-only disassembly without executing bytes.",
    },
    {
        "order": 9,
        "id": "opentelemetry",
        "display_name": "OpenTelemetry",
        "group": "Shared Intelligence",
        "layer": "surface",
        "product": "VALEXII",
        "upstream_ref": "https://github.com/open-telemetry/opentelemetry-python",
        "license_spdx": "Apache-2.0",
        "license_notes": "Core Apache-2.0. Existing aurex/tracing.py is stdlib-only correlation context, NOT OpenTelemetry SDK.",
        "transitive_licenses": ["UNKNOWN_UNTIL_INSTALLED (opentelemetry-api, opentelemetry-sdk)"],
        "runtime_kind": "python_module",
        "python_modules": ["opentelemetry.sdk.trace"],
        "os_arch": "cross-platform (pure Python)",
        "allowed_data": "BOUNDED_LOCAL_OPERATION_SPANS_NO_SECRETS_NO_PROMPTS",
        "allowed_effects": "NONE",
        "runtime_budget": {"max_spans": MAX_OTEL_SPANS, "network_exporter": False, "max_threads": 1},
        "expected_fixture": "InMemorySpanExporter capturing one successful and one failed synthetic operation span with no secret/prompt attributes.",
        "negative_cases": ["forbidden_attribute_rejected", "network_exporter_forbidden", "span_cap_enforced"],
        "dell_continuation": "Install pinned opentelemetry-api & opentelemetry-sdk wheels in isolated venv; wire InMemorySpanExporter only.",
    },
    {
        "order": 10,
        "id": "joern",
        "display_name": "Joern",
        "group": "REA Structural",
        "layer": "audit",
        "product": "VALEXII",
        "upstream_ref": "https://github.com/joernio/joern",
        "license_spdx": "Apache-2.0",
        "license_notes": "Upstream Apache-2.0; verify exact pinned release LICENSE/NOTICE before commercial distribution. JVM worker deferred from low-RAM Chromebook.",
        "transitive_licenses": ["JVM + Scala ecosystem — verify pinned release NOTICE on Dell"],
        "runtime_kind": "jvm_external_worker",
        "binary_name": "joern",
        "os_arch": "Linux/macOS (x86_64/arm64, JVM >=2 GiB avail RAM required)",
        "allowed_data": "TINY_SYNTHETIC_STATIC_SOURCE_ONLY",
        "allowed_effects": "NONE",
        "runtime_budget": {"min_avail_ram_mib": JOERN_MIN_AVAIL_RAM_MIB, "timeout_s": 60.0, "max_threads": 2},
        "expected_fixture": "Tiny synthetic Python/C fixture producing bounded static CPG JSON (nodes, AST/CFG/DDG edges) via isolated local worker.",
        "negative_cases": ["insufficient_ram_resource_hold", "binary_absent_hold", "no_substitute_graph"],
        "dell_continuation": "On Dell with >=4 GiB free RAM and >=2 GiB free disk, install pinned Joern release outside Git repo, verify LICENSE/NOTICE, run isolated local-only worker on tiny synthetic fixture and return sealed JSON receipt.",
    },
)

ALLOWED_CAPABILITY_IDS: tuple[str, ...] = tuple(spec["id"] for spec in CAPABILITY_SPECS)
_SPECS_BY_ID: dict[str, dict[str, Any]] = {spec["id"]: spec for spec in CAPABILITY_SPECS}


def canonical_digest(payload: Any) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_available_ram_mib() -> int | None:
    """Read Linux /proc/meminfo MemAvailable in MiB (None if unavailable)."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                return kb // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _base_result(
    cap_id: str,
    *,
    status: str,
    upstream_executed: bool,
    upstream_version: str,
    reason: str,
    observed: Mapping[str, Any] | None = None,
    negative_checks: Sequence[Mapping[str, Any]] | None = None,
    limits: Sequence[str] | None = None,
    workflow: Mapping[str, str] | None = None,
    elapsed_ms: float = 0.0,
) -> dict[str, Any]:
    spec = _SPECS_BY_ID[cap_id]
    if status not in ALLOWED_STATUSES:
        raise ValueError(f"Invalid capability status: {status}")
    payload: dict[str, Any] = {
        "schema": CAPABILITY_RESULT_SCHEMA,
        "order": spec["order"],
        "id": cap_id,
        "display_name": spec["display_name"],
        "group": spec["group"],
        "layer": spec["layer"],
        "product": spec["product"],
        "status": status,
        "upstream_executed": bool(upstream_executed),
        "upstream_version": upstream_version,
        "upstream_ref": spec["upstream_ref"],
        "license_spdx": spec["license_spdx"],
        "license_notes": spec["license_notes"],
        "transitive_licenses": list(spec["transitive_licenses"]),
        "reason": reason,
        "allowed_data": spec["allowed_data"],
        "allowed_effects": spec["allowed_effects"],
        "runtime_budget": dict(spec["runtime_budget"]),
        "observed": dict(observed or {}),
        "negative_checks": [dict(c) for c in (negative_checks or ())],
        "limits": list(limits or ()),
        "workflow": dict(
            workflow
            or {
                "now": f"{spec['display_name']} evaluated with status {status}.",
                "changed": reason,
                "next": (
                    "Independent Claude adversarial review before mainline integration."
                    if status == "ACTIVE_LOCAL"
                    else spec["dell_continuation"]
                ),
                "why": "Evidence -> Qualification -> Reality -> Authority -> Effect; unavailable never defaults to PASS.",
                "proof": f"upstream_executed={upstream_executed}; version={upstream_version}",
            }
        ),
        "governance_locks": dict(GOVERNANCE_LOCKS),
        "independent_review": "HOLD",
        "confirmed_recovery_usd": "0.00",
    }
    payload["result_sha256"] = canonical_digest(payload)
    payload["elapsed_ms"] = round(elapsed_ms, 2)
    return payload


def _not_run_check(case: str, detail: str) -> dict[str, Any]:
    return {"case": case, "status": "NOT_RUN", "passed": None, "detail": detail}


def _executed_check(case: str, passed: bool, detail: str) -> dict[str, Any]:
    return {
        "case": case,
        "status": "PASS" if passed else "FAIL",
        "passed": bool(passed),
        "detail": detail,
    }


def _try_import(module_name: str) -> Any | None:
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


# ---------------------------------------------------------------------------
# 01. TREE-SITTER (REA Structural)
# ---------------------------------------------------------------------------
def run_tree_sitter_probe(
    source_bytes: bytes | None = None,
    *,
    language: str = "python",
) -> dict[str, Any]:
    started = time.perf_counter()
    if language not in ("python", "javascript"):
        return _base_result(
            "tree-sitter",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason=f"UNSUPPORTED_LANGUAGE: {language} (allowed: python, javascript)",
            limits=["Only python and javascript grammars are allowlisted."],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )
    if source_bytes is not None and len(source_bytes) > MAX_SOURCE_PARSE_BYTES:
        return _base_result(
            "tree-sitter",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason=f"OVERSIZED_SOURCE_REJECTED: {len(source_bytes)} > {MAX_SOURCE_PARSE_BYTES}",
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    ts = _try_import("tree_sitter")
    lang_mod_name = "tree_sitter_python" if language == "python" else "tree_sitter_javascript"
    lang_mod = _try_import(lang_mod_name)
    if ts is None or lang_mod is None:
        missing = [
            name
            for name, mod in (("tree_sitter", ts), (lang_mod_name, lang_mod))
            if mod is None
        ]
        return _base_result(
            "tree-sitter",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason=f"UPSTREAM_RUNTIME_ABSENT: missing {', '.join(missing)}; no stdlib ast substitute reported as tree-sitter.",
            observed={"missing_modules": missing, "requested_language": language},
            negative_checks=[
                _not_run_check(
                    "unsupported_language",
                    "Upstream runtime absent; static guard rejects languages outside python/javascript (tested separately).",
                ),
                _not_run_check(
                    "oversized_source",
                    f"Upstream runtime absent; static guard enforces <= {MAX_SOURCE_PARSE_BYTES} bytes.",
                ),
                _not_run_check(
                    "syntax_error_explicit",
                    "Upstream runtime absent; syntax error parse test NOT_RUN.",
                ),
            ],
            limits=[
                "PyPI tree-sitter/grammar wheels not installed in authorized offline venv.",
                "Existing stdlib Python AST analysis remains in aurex/sax_os_rea_engine.py separately.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    # Qualified upstream path (runs when pinned packages are installed on Dell / optional env)
    sample = source_bytes or (
        b"import math\nclass Widget:\n    def area(self, r):\n        return math.pi * r * r\n"
        if language == "python"
        else b"export class Widget { area(r) { return Math.PI * r * r; } }\n"
    )
    parser = ts.Parser(ts.Language(lang_mod.language()))
    tree = parser.parse(sample)
    root = tree.root_node
    counts: dict[str, int] = {"classes": 0, "functions": 0, "imports": 0, "errors": 0}
    stack = [root]
    while stack:
        node = stack.pop()
        ntype = node.type
        if ntype in ("class_definition", "class_declaration"):
            counts["classes"] += 1
        elif ntype in ("function_definition", "method_definition", "function_declaration"):
            counts["functions"] += 1
        elif ntype in ("import_statement", "import_from_statement"):
            counts["imports"] += 1
        elif ntype == "ERROR" or node.is_missing:
            counts["errors"] += 1
        stack.extend(node.children)
    ver = getattr(ts, "__version__", None) or importlib.metadata.version("tree-sitter")
    return _base_result(
        "tree-sitter",
        status="ACTIVE_LOCAL",
        upstream_executed=True,
        upstream_version=str(ver),
        reason=f"Parsed {language} source with upstream tree-sitter {ver}.",
        observed={"language": language, "source_sha256": sha256_bytes(sample), "node_counts": counts, "has_error": root.has_error},
        limits=["Static syntax parse only; no dynamic call edges or execution."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 02. NETWORKX (Shared Intelligence) — REAL UPSTREAM ACTIVE_LOCAL
# ---------------------------------------------------------------------------
def run_networkx_topology(
    *,
    nodes: Sequence[str] | None = None,
    edges: Sequence[tuple[str, str]] | None = None,
    source: str | None = None,
    target: str | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    nx = _try_import("networkx")
    if nx is None:
        return _base_result(
            "networkx",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: networkx module not installed.",
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    use_nodes = list(nodes) if nodes is not None else ["A", "B", "C", "D", "E", "Z"]
    use_edges = (
        [tuple(e) for e in edges]
        if edges is not None
        else [("A", "B"), ("B", "D"), ("B", "C"), ("C", "E"), ("E", "C")]
    )
    use_source = source if source is not None else "A"
    use_target = target if target is not None else "D"

    # Strict validation & caps
    if len(use_nodes) > MAX_GRAPH_NODES:
        raise ValueError(f"NODE_CAP_EXCEEDED: {len(use_nodes)} > {MAX_GRAPH_NODES}")
    if len(use_edges) > MAX_GRAPH_EDGES:
        raise ValueError(f"EDGE_CAP_EXCEEDED: {len(use_edges)} > {MAX_GRAPH_EDGES}")
    for n in use_nodes:
        if not isinstance(n, str) or not _NODE_ID_RE.fullmatch(n):
            raise ValueError(f"INVALID_NODE_ID: {n!r}")
    for pair in use_edges:
        if len(pair) != 2:
            raise ValueError("INVALID_EDGE_TUPLE")
        u, v = pair
        if not isinstance(u, str) or not isinstance(v, str) or not _NODE_ID_RE.fullmatch(u) or not _NODE_ID_RE.fullmatch(v):
            raise ValueError(f"INVALID_EDGE_NODE_ID: {pair!r}")

    graph = nx.DiGraph()
    for n in sorted(set(use_nodes)):
        graph.add_node(n)
    self_loops: list[str] = []
    for u, v in sorted(set(use_edges)):
        if u == v:
            self_loops.append(u)
        graph.add_edge(u, v)

    components = [sorted(c) for c in nx.weakly_connected_components(graph)]
    components.sort(key=lambda c: (c[0], len(c)))

    shortest_path: list[str] | None = None
    path_state = "MISSING_TARGET_OR_SOURCE"
    if use_source in graph and use_target in graph:
        try:
            shortest_path = list(nx.shortest_path(graph, source=use_source, target=use_target))
            path_state = "PATH_FOUND"
        except nx.NetworkXNoPath:
            shortest_path = None
            path_state = "NO_PATH_EXPLICIT"

    cycles: list[list[str]] = []
    truncated_cycles = False
    for cyc in nx.simple_cycles(graph):
        if len(cycles) >= MAX_GRAPH_CYCLES:
            truncated_cycles = True
            break
        cycles.append(sorted(cyc) if len(cyc) == 1 else _canonical_cycle(cyc))
    cycles.sort()

    ver = str(getattr(nx, "__version__", importlib.metadata.version("networkx")))
    missing_path_check: list[str] | None = None
    try:
        missing_path_check = list(nx.shortest_path(graph, source=use_source, target="Z")) if ("Z" in graph and use_source in graph) else None
    except nx.NetworkXNoPath:
        missing_path_check = None

    # Compute additional degree statistics for real evidence geometry
    isolated_nodes = sorted(n for n, d in graph.degree() if d == 0)
    max_in_deg = max((d for _, d in graph.in_degree()), default=0)
    max_out_deg = max((d for _, d in graph.out_degree()), default=0)

    is_default_fixture = nodes is None and edges is None
    observed: dict[str, Any] = {
        "node_count": graph.number_of_nodes(),
        "edge_count": graph.number_of_edges(),
        "component_count": len(components),
        "components": components,
        "isolated_nodes": isolated_nodes,
        "query": {"source": use_source, "target": use_target},
        "path_state": path_state,
        "shortest_path": shortest_path,
        "cycles": cycles,
        "cycles_truncated": truncated_cycles,
        "self_loops": sorted(self_loops),
        "max_in_degree": max_in_deg,
        "max_out_degree": max_out_deg,
        "fixture_mode": "SYNTHETIC_CANONICAL" if is_default_fixture else "CUSTOM_BOUNDED",
    }

    if is_default_fixture:
        neg_checks = [
            _executed_check(
                "missing_edge_no_path_explicit",
                missing_path_check is None,
                "Disconnected node Z returns explicit no-path rather than fabricating an edge.",
            ),
            _executed_check(
                "cycle_detection_exact",
                cycles == [["C", "E"]],
                f"Detected cycles={cycles}.",
            ),
            _executed_check(
                "shortest_path_exact",
                shortest_path == ["A", "B", "D"],
                f"Shortest path {use_source}->{use_target} = {shortest_path}.",
            ),
        ]
        fixture_ok = (
            missing_path_check is None
            and cycles == [["C", "E"]]
            and shortest_path == ["A", "B", "D"]
            and isolated_nodes == ["Z"]
        )
        nx_status = "ACTIVE_LOCAL" if fixture_ok else "HOLD"
    else:
        neg_checks = [
            _executed_check(
                "custom_bounded_graph_evaluated",
                True,
                f"Evaluated custom bounded graph ({graph.number_of_nodes()}N/{graph.number_of_edges()}E).",
            )
        ]
        nx_status = "VERIFIED_LOCAL"

    return _base_result(
        "networkx",
        status=nx_status,
        upstream_executed=True,
        upstream_version=ver,
        reason=f"Verified directed topology via upstream networkx {ver}: {graph.number_of_nodes()} nodes, {graph.number_of_edges()} edges, {len(cycles)} cycle(s).",
        observed=observed,
        negative_checks=neg_checks,
        limits=[
            f"Bounded to <= {MAX_GRAPH_NODES} nodes, <= {MAX_GRAPH_EDGES} edges, <= {MAX_GRAPH_CYCLES} cycles.",
            "Static directed structure only; does not infer dynamic runtime semantics.",
        ],
        workflow={
            "now": f"NetworkX {ver} verified real directed graph operations ({graph.number_of_nodes()}N/{graph.number_of_edges()}E).",
            "changed": f"Components={len(components)}, shortest path {use_source}->{use_target}={shortest_path}, cycles={cycles}.",
            "next": "Independent Claude adversarial review; wire Self-REA dependency graph projection.",
            "why": "Stable evidence IDs and bounded DiGraph topology prevent fabricated semantic edges.",
            "proof": f"networkx=={ver} (BSD-3-Clause); path_state={path_state}; isolated={isolated_nodes}",
        },
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


def _canonical_cycle(cyc: Sequence[str]) -> list[str]:
    if not cyc:
        return []
    min_idx = min(range(len(cyc)), key=lambda i: cyc[i])
    return list(cyc[min_idx:]) + list(cyc[:min_idx])


# ---------------------------------------------------------------------------
# 03. DUCKDB (DISPATER Analysis)
# ---------------------------------------------------------------------------
def resolve_duckdb_query_template(query_id: str) -> str:
    """Resolve an approved fixed query template ID (no arbitrary SQL permitted)."""
    if not isinstance(query_id, str) or query_id not in DUCKDB_QUERY_TEMPLATES:
        raise ValueError(f"UNKNOWN_QUERY_TEMPLATE_ID: {query_id!r}")
    return DUCKDB_QUERY_TEMPLATES[query_id]


def validate_duckdb_query(sql: str) -> str:
    """Exact-membership allowlist: only verbatim fixed query templates are accepted."""
    cleaned = str(sql or "").strip()
    if not cleaned:
        raise ValueError("EMPTY_SQL_REJECTED")
    if cleaned not in _DUCKDB_ALLOWED_SQL_VALUES:
        raise ValueError("DISALLOWED_SQL_NOT_IN_FIXED_TEMPLATES")
    return cleaned


def run_duckdb_reconciliation(
    records: Sequence[Mapping[str, Any]] | None = None,
    *,
    query_id: str = "discrepancies_nonzero_v1",
) -> dict[str, Any]:
    started = time.perf_counter()
    fixed_sql = resolve_duckdb_query_template(query_id)
    validate_duckdb_query(fixed_sql)

    ddb = _try_import("duckdb")
    if ddb is None:
        return _base_result(
            "duckdb",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: duckdb module not installed; no Python sum substitute reported as DuckDB.",
            observed={
                "query_id": query_id,
                "fixed_query_validated": True,
                "external_access": False,
                "autoinstall_extensions": False,
            },
            negative_checks=[
                _not_run_check(
                    "arbitrary_sql_rejected",
                    "Upstream duckdb runtime absent; Python template allowlist tested separately.",
                ),
                _not_run_check(
                    "attach_copy_rejected",
                    "Upstream duckdb runtime absent; attach/copy execution NOT_RUN.",
                ),
                _not_run_check(
                    "remote_uri_rejected",
                    "Upstream duckdb runtime absent; remote URI execution NOT_RUN.",
                ),
            ],
            limits=[
                "duckdb wheel not installed in authorized offline venv.",
                "Exact integer-cent schema and fixed query-ID templates enforced; never grants financial recovery authority.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    rows = list(records) if records is not None else [
        {"invoice_id": "INV-1001", "billed_cents": 125000, "verified_cents": 120000},
        {"invoice_id": "INV-1002", "billed_cents": 50000, "verified_cents": 50000},
        {"invoice_id": "INV-1003", "billed_cents": 30000, "verified_cents": 32500},
    ]
    for r in rows:
        for field in ("billed_cents", "verified_cents"):
            v = r[field]
            if isinstance(v, bool) or not isinstance(v, int):
                raise ValueError(f"INTEGER_CENTS_REQUIRED: {field}={v!r}")

    con = ddb.connect(
        database=":memory:",
        config={
            "threads": 1,
            "memory_limit": "128MB",
            "max_temp_directory_size": "0B",
            "enable_external_access": False,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "allow_community_extensions": False,
            "allow_unsigned_extensions": False,
        },
    )
    try:
        con.execute("SET lock_configuration = true")
        con.execute("CREATE TABLE synth_ledger (invoice_id VARCHAR, billed_cents BIGINT, verified_cents BIGINT)")
        con.executemany(
            "INSERT INTO synth_ledger VALUES (?, ?, ?)",
            [(str(r["invoice_id"]), int(r["billed_cents"]), int(r["verified_cents"])) for r in rows],
        )
        diffs = con.execute(fixed_sql).fetchall()
    finally:
        con.close()

    ver = str(getattr(ddb, "__version__", importlib.metadata.version("duckdb")))
    if query_id == "summary_totals_v1":
        observed_payload: dict[str, Any] = {
            "query_id": query_id,
            "row_count": len(rows),
            "summary": {
                "row_count": int(diffs[0][0]) if diffs else 0,
                "billed_total_cents": int(diffs[0][1] or 0) if diffs else 0,
                "verified_total_cents": int(diffs[0][2] or 0) if diffs else 0,
            },
            "external_access": False,
            "confirmed_recovery_usd": "0.00",
        }
    else:
        observed_payload = {
            "query_id": query_id,
            "row_count": len(rows),
            "discrepancies": [
                {"invoice_id": d[0], "billed_cents": int(d[1]), "verified_cents": int(d[2]), "delta_cents": int(d[3])}
                for d in diffs
            ],
            "external_access": False,
            "confirmed_recovery_usd": "0.00",
        }
    return _base_result(
        "duckdb",
        status="ACTIVE_LOCAL",
        upstream_executed=True,
        upstream_version=ver,
        reason=f"Executed locked in-memory integer-cent template {query_id} via duckdb {ver}.",
        observed=observed_payload,
        limits=["Query discrepancy is advisory evidence only, never confirmed recovery."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 04. Z3 (DISPATER Analysis / Gate)
# ---------------------------------------------------------------------------
def run_z3_policy_check(
    *,
    timeout_ms: int = 1000,
) -> dict[str, Any]:
    started = time.perf_counter()
    if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or not (1 <= timeout_ms <= MAX_SOLVER_TIMEOUT_MS):
        raise ValueError(f"INVALID_SOLVER_TIMEOUT_MS: {timeout_ms!r}")

    z3_mod = _try_import("z3")
    if z3_mod is None:
        return _base_result(
            "z3",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: z3-solver module not installed; no Python boolean substitute reported as Z3.",
            observed={"timeout_ms": timeout_ms, "unknown_maps_to": "HOLD", "can_grant_authority": False},
            negative_checks=[
                _not_run_check(
                    "unsat_conflict_core",
                    "Upstream z3-solver runtime absent; UNSAT core check NOT_RUN.",
                ),
                _not_run_check(
                    "timeout_bounds_enforced",
                    f"Upstream z3-solver runtime absent; Python guard enforces 1..{MAX_SOLVER_TIMEOUT_MS} ms.",
                ),
            ],
            limits=[
                "z3-solver wheel not installed in authorized offline venv.",
                "Solver output is formal consistency check only, never legal compliance or authority.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    # Qualified upstream path
    s_sat = z3_mod.Solver()
    s_sat.set("timeout", timeout_ms)
    prod_hold, fin_none, effect_none = z3_mod.Bools("prod_hold fin_none effect_none")
    s_sat.assert_and_track(prod_hold, "R_PROD_HOLD")
    s_sat.assert_and_track(fin_none, "R_FIN_AUTH_NONE")
    s_sat.assert_and_track(effect_none, "R_EFFECT_NONE")
    sat_res = str(s_sat.check())

    s_unsat = z3_mod.Solver()
    s_unsat.set("timeout", timeout_ms)
    s_unsat.assert_and_track(prod_hold, "R_PROD_HOLD")
    s_unsat.assert_and_track(z3_mod.Not(prod_hold), "R_CONFLICT_RELEASE_ATTEMPT")
    unsat_res = str(s_unsat.check())
    core = sorted(str(c) for c in s_unsat.unsat_core()) if unsat_res == "unsat" else []

    ver = str(z3_mod.get_version_string())
    status = "ACTIVE_LOCAL" if (sat_res == "sat" and unsat_res == "unsat") else "HOLD"
    return _base_result(
        "z3",
        status=status,
        upstream_executed=True,
        upstream_version=ver,
        reason=f"Verified SAT ({sat_res}) and UNSAT ({unsat_res}) EMET policy sets with Z3 {ver}.",
        observed={"sat_case": sat_res, "unsat_case": unsat_res, "unsat_core": core, "can_grant_authority": False},
        limits=["UNKNOWN maps to HOLD; formal model check cannot grant authority."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 05. HIGHS (DISPATER Analysis)
# ---------------------------------------------------------------------------
def run_highs_allocation() -> dict[str, Any]:
    started = time.perf_counter()
    highspy = _try_import("highspy")
    scipy_opt = None if highspy is not None else _try_import("scipy.optimize")
    if highspy is None and scipy_opt is None:
        return _base_result(
            "highs",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: neither highspy nor scipy.optimize (HiGHS backend) is installed.",
            observed={"checked_backends": ["highspy", "scipy.optimize.linprog(highs)"]},
            limits=[
                "Neither highspy nor SciPy is installed in authorized offline venv.",
                "Advisory optimization only; zero execution/scheduling/payment effect.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    if highspy is not None:
        # Maximize 3*x + 2*y subject to x + y <= 4, x <= 2, x,y >= 0 -> opt x=2, y=2, obj=10
        h = highspy.Highs()
        h.silent()
        h.addVar(0.0, 2.0)
        h.addVar(0.0, 1e30)
        h.changeColCost(0, -3.0)
        h.changeColCost(1, -2.0)
        h.addRow(0.0, 4.0, 2, [0, 1], [1.0, 1.0])
        h.run()
        obj = -float(h.getInfo().objective_function_value)
        status_str = str(h.modelStatusToString(h.getModelStatus()))
        ver = importlib.metadata.version("highspy")
        return _base_result(
            "highs",
            status="ACTIVE_LOCAL" if abs(obj - 10.0) < 1e-6 else "HOLD",
            upstream_executed=True,
            upstream_version=f"highspy=={ver}",
            reason=f"Solved synthetic LP via highspy {ver}: status={status_str}, obj={obj:.4f}.",
            observed={"backend": "highspy", "model_status": status_str, "objective": obj, "expected_objective": 10.0},
            limits=["Advisory recommendation only; zero scheduling or payment effect."],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    res = scipy_opt.linprog(c=[-3.0, -2.0], A_ub=[[1.0, 1.0]], b_ub=[4.0], bounds=[(0.0, 2.0), (0.0, None)], method="highs")
    ver = importlib.metadata.version("scipy")
    obj = -float(res.fun) if res.success else None
    return _base_result(
        "highs",
        status="ACTIVE_LOCAL" if (res.success and obj is not None and abs(obj - 10.0) < 1e-6) else "HOLD",
        upstream_executed=True,
        upstream_version=f"scipy=={ver} (HiGHS)",
        reason=f"Solved synthetic LP via scipy.optimize HiGHS backend: success={res.success}.",
        observed={"backend": "scipy.optimize.linprog:highs", "success": bool(res.success), "objective": obj, "expected_objective": 10.0},
        limits=["Advisory recommendation only; zero scheduling or payment effect."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 06. TESSERACT OCR (DISPATER Intake) — REAL UPSTREAM ACTIVE_LOCAL
# ---------------------------------------------------------------------------
def _detect_image_magic(raw: bytes) -> str | None:
    for fmt, magic in _ALLOWED_IMAGE_MAGICS:
        if raw.startswith(magic):
            return fmt
    return None


def _tesseract_version(binary: str) -> str:
    try:
        proc = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
            env={"LC_ALL": "C", "OMP_THREAD_LIMIT": "1"},
        )
        first = (proc.stdout or proc.stderr or "").splitlines()
        return first[0][:80] if first else "UNKNOWN"
    except (OSError, subprocess.SubprocessError):
        return "UNKNOWN"


def render_synthetic_invoice_png(
    output_path: Path,
    *,
    invoice_id: str = "INV-2026-0412",
    line_amount: str = "$725.00",
    total_amount: str = "$18,375.25",
    degrade_low_confidence: bool = False,
) -> Path:
    """Render a deterministic synthetic invoice PNG using Pillow (no customer scans)."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    img = Image.new("RGB", (900, 360), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = None
    for candidate in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ):
        if Path(candidate).is_file():
            font = ImageFont.truetype(candidate, 34)
            break
    if font is None:
        font = ImageFont.load_default()

    lines = [
        "SYNTHETIC TEST INVOICE - NO CUSTOMER DATA",
        f"INVOICE ID: {invoice_id}",
        f"LINE DELTA: {line_amount}",
        f"TOTAL USD:  {total_amount}",
        "STATUS: ADVISORY ONLY",
    ]
    y = 32
    text_color = (210, 210, 210) if degrade_low_confidence else (0, 0, 0)
    for line in lines:
        draw.text((36, y), line, fill=text_color, font=font)
        y += 60

    if degrade_low_confidence:
        img = img.filter(ImageFilter.GaussianBlur(radius=4.0))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path


def _read_ocr_image_nofollow(image_path: Path, *, enforce_allowlist: bool) -> tuple[Path, bytes]:
    """Validate OCR image path without following symlinks and read bytes via O_NOFOLLOW."""
    import stat
    import tempfile

    raw_path = Path(image_path)
    if ".." in raw_path.parts:
        raise ValueError("PATH_TRAVERSAL_REJECTED")

    # Build normalized absolute path without collapsing symlinks so every ancestor is checked.
    abs_str = os.path.abspath(str(raw_path))
    if not raw_path.is_absolute():
        cwd_raw = os.environ.get("PWD")
        if cwd_raw and os.path.realpath(cwd_raw) != os.path.abspath(cwd_raw):
            raise ValueError("SYMLINK_IMAGE_REJECTED")
    abs_path = Path(abs_str)

    temp_root_raw = Path(tempfile.gettempdir())
    temp_root_resolved = temp_root_raw.resolve()
    allowed_roots = (
        (ROOT / "examples").resolve(),
        temp_root_resolved,
    )

    # Check symlink status of target and every ancestor up to root.
    if raw_path.is_symlink() or abs_path.is_symlink():
        raise ValueError("SYMLINK_IMAGE_REJECTED")
    for parent in abs_path.parents:
        if parent == Path("/"):
            continue
        if parent.is_symlink():
            raise ValueError("SYMLINK_IMAGE_REJECTED")

    resolved = abs_path.resolve(strict=False)
    if enforce_allowlist and not any(resolved.is_relative_to(ar) for ar in allowed_roots):
        raise ValueError("DISALLOWED_IMAGE_PATH")

    # Open with O_NOFOLLOW and verify regular file on descriptor (prevents TOCTOU symlink swap).
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(resolved), flags)
    except OSError as exc:
        if exc.errno == 40:  # ELOOP
            raise ValueError("SYMLINK_IMAGE_REJECTED") from exc
        if exc.errno == 2:  # ENOENT
            raise ValueError("IMAGE_NOT_FOUND") from exc
        raise ValueError(f"IMAGE_OPEN_FAILED: {exc.strerror}") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("IMAGE_NOT_REGULAR_FILE")
        if st.st_size == 0 or st.st_size > MAX_OCR_IMAGE_BYTES:
            raise ValueError(f"IMAGE_SIZE_OUT_OF_BOUNDS: {st.st_size}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_OCR_IMAGE_BYTES:
                raise ValueError(f"IMAGE_SIZE_OUT_OF_BOUNDS: {total}")
            chunks.append(chunk)
        return resolved, b"".join(chunks)
    finally:
        os.close(fd)


def run_tesseract_ocr(
    image_path: Path | None = None,
    *,
    expected_invoice_id: str = "INV-2026-0412",
    expected_amounts: Sequence[str] = ("725.00", "18375.25"),
    min_confidence: float = MIN_OCR_CONFIDENCE,
) -> dict[str, Any]:
    started = time.perf_counter()
    binary = shutil.which("tesseract") or "/usr/bin/tesseract"
    if not Path(binary).is_file() or not os.access(binary, os.X_OK):
        return _base_result(
            "tesseract",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: tesseract binary not installed.",
            negative_checks=[
                _not_run_check("non_image_rejected", "Upstream tesseract binary absent."),
                _not_run_check("symlink_rejected", "Upstream tesseract binary absent."),
                _not_run_check("low_confidence_quarantine", "Upstream tesseract binary absent."),
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    ver = _tesseract_version(binary)
    temp_dir: Path | None = None
    try:
        if image_path is None:
            import tempfile
            temp_dir = Path(tempfile.mkdtemp(prefix="valexii_ocr_"))
            target = render_synthetic_invoice_png(temp_dir / "synthetic_invoice.png")
            fixture_mode = "SYNTHETIC_GENERATED_PNG"
        else:
            target = Path(image_path)
            fixture_mode = "CALLER_SUPPLIED_IMAGE"

        resolved, raw = _read_ocr_image_nofollow(
            target,
            enforce_allowlist=(image_path is not None),
        )
        img_fmt = _detect_image_magic(raw)
        if img_fmt is None:
            raise ValueError("UNSUPPORTED_OR_INVALID_IMAGE_MAGIC")

        pil_img_mod = _try_import("PIL.Image")
        dims: dict[str, int] | None = None
        if pil_img_mod is not None:
            with pil_img_mod.open(io.BytesIO(raw)) as im:
                w, h = im.size
                if w > MAX_OCR_DIMENSION_PX or h > MAX_OCR_DIMENSION_PX:
                    raise ValueError(f"IMAGE_DIMENSION_CAP_EXCEEDED: {w}x{h}")
                dims = {"width": int(w), "height": int(h)}

        # Pass descriptor-verified bytes directly over stdin to eliminate any
        # TOCTOU file-substitution window between O_NOFOLLOW validation and tesseract open().
        env = {"LC_ALL": "C", "OMP_THREAD_LIMIT": "1", "PATH": "/usr/bin:/bin"}
        proc = subprocess.run(
            [binary, "stdin", "stdout", "-l", "eng", "--oem", "1", "--psm", "6", "tsv"],
            input=raw,
            capture_output=True,
            timeout=MAX_OCR_TIMEOUT_S,
            check=False,
            env=env,
        )
        stdout_text = proc.stdout.decode("utf-8", errors="replace") if isinstance(proc.stdout, bytes) else (proc.stdout or "")
        stderr_text = proc.stderr.decode("utf-8", errors="replace") if isinstance(proc.stderr, bytes) else (proc.stderr or "")
        if proc.returncode != 0:
            return _base_result(
                "tesseract",
                status="HOLD",
                upstream_executed=True,
                upstream_version=ver,
                reason=f"TESSERACT_NONZERO_EXIT: rc={proc.returncode}",
                observed={"stderr_preview": stderr_text[:200]},
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )

        words: list[dict[str, Any]] = []
        low_conf_words: list[dict[str, Any]] = []
        reader = csv.DictReader(io.StringIO(stdout_text), delimiter="\t")
        for row in reader:
            txt = (row.get("text") or "").strip()
            if not txt:
                continue
            try:
                conf = float(row.get("conf", "-1"))
            except ValueError:
                conf = -1.0
            if conf < 0:
                continue
            entry = {"text": txt[:80], "conf": round(conf, 2)}
            words.append(entry)
            if conf < min_confidence:
                low_conf_words.append(entry)

        joined_text = " ".join(w["text"] for w in words)
        mean_conf = round(sum(w["conf"] for w in words) / len(words), 2) if words else 0.0
        invoice_ids = sorted(set(_INVOICE_ID_RE.findall(joined_text)))
        amounts_exact: list[str] = []
        for match in _USD_AMOUNT_RE.findall(joined_text):
            try:
                dec = Decimal(match.replace(",", "")).quantize(Decimal("0.01"))
                amounts_exact.append(f"{dec:.2f}")
            except InvalidOperation:
                continue
        amounts_exact = sorted(set(amounts_exact))

        expected_norm = sorted(f"{Decimal(a).quantize(Decimal('0.01')):.2f}" for a in expected_amounts)
        exact_id_match = expected_invoice_id in invoice_ids
        exact_amounts_match = all(a in amounts_exact for a in expected_norm)
        quarantined = (not words) or (mean_conf < min_confidence) or bool(low_conf_words and (not exact_id_match or not exact_amounts_match))

        observed: dict[str, Any] = {
            "fixture_mode": fixture_mode,
            "image_format": img_fmt,
            "image_sha256": sha256_bytes(raw),
            "image_bytes": len(raw),
            "dimensions": dims,
            "word_count": len(words),
            "mean_confidence": mean_conf,
            "min_confidence_threshold": min_confidence,
            "low_confidence_word_count": len(low_conf_words),
            "quarantined": quarantined,
            "extracted_invoice_ids": invoice_ids,
            "extracted_amounts_usd": amounts_exact,
            "expected_invoice_id": expected_invoice_id,
            "expected_amounts_usd": expected_norm,
            "exact_id_match": exact_id_match,
            "exact_amounts_match": exact_amounts_match,
            "ocr_text_is_untrusted_data": True,
            "prompt_execution_forbidden": True,
            "financial_authority": "NONE",
            "confirmed_recovery_usd": "0.00",
        }

        if quarantined:
            return _base_result(
                "tesseract",
                status="HOLD",
                upstream_executed=True,
                upstream_version=ver,
                reason=f"LOW_CONFIDENCE_QUARANTINE: mean_conf={mean_conf}, words={len(words)}, id_match={exact_id_match}, amounts_match={exact_amounts_match}",
                observed=observed,
                limits=[
                    "OCR output is untrusted data, never executed as prompts or financial writes.",
                    "Missing/low-confidence digits are quarantined, never silently inferred.",
                ],
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )

        status = "ACTIVE_LOCAL" if (exact_id_match and exact_amounts_match) else "HOLD"
        return _base_result(
            "tesseract",
            status=status,
            upstream_executed=True,
            upstream_version=ver,
            reason=f"Verified synthetic invoice OCR via {ver}: id={invoice_ids}, amounts={amounts_exact}, mean_conf={mean_conf}.",
            observed=observed,
            negative_checks=[
                _executed_check(
                    "image_magic_verified_for_input",
                    img_fmt in {"PNG", "JPEG", "TIFF_LE", "TIFF_BE"},
                    f"Input matched allowed format {img_fmt}; non-image rejection tested separately in pytest.",
                ),
                _not_run_check(
                    "non_image_rejected",
                    "Negative non-image probe NOT_RUN inside happy-path call; covered by pytest.",
                ),
                _not_run_check(
                    "symlink_rejected",
                    "Negative symlink probe NOT_RUN inside happy-path call; O_NOFOLLOW active and covered by pytest.",
                ),
                _executed_check(
                    "confidence_threshold_checked",
                    mean_conf >= min_confidence and not quarantined,
                    f"Observed mean_conf={mean_conf} vs threshold={min_confidence}; low-conf quarantine tested separately in pytest.",
                ),
            ],
            limits=[
                "Synthetic PNG fixture only; customer scans prohibited.",
                "Candidate extracted fields only; zero financial write authority.",
            ],
            workflow={
                "now": f"Tesseract ({ver}) extracted {len(words)} word(s) at mean confidence {mean_conf}.",
                "changed": f"Matched invoice ID {invoice_ids} and exact Decimal amounts {amounts_exact}.",
                "next": "Independent Claude adversarial review; never ingest customer scans without authorization.",
                "why": "Low-confidence OCR digits must quarantine rather than trigger silent financial inference.",
                "proof": f"image_sha256={observed['image_sha256'][:16]}...; id_match={exact_id_match}; amounts_match={exact_amounts_match}",
            },
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )
    finally:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 07. SCIKIT-LEARN (Shared Intelligence — Evaluation Metrics Only, No Training)
# ---------------------------------------------------------------------------
def run_sklearn_metrics(
    *,
    y_true: Sequence[int] | None = None,
    y_pred: Sequence[int] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    yt = list(y_true) if y_true is not None else [1, 1, 0, 1, 0, 0]
    yp = list(y_pred) if y_pred is not None else [1, 0, 0, 1, 1, 0]
    if not yt or len(yt) != len(yp):
        raise ValueError("INVALID_LABELS: y_true and y_pred must be non-empty and equal length")
    for val in (*yt, *yp):
        if isinstance(val, bool) or val not in (0, 1):
            raise ValueError(f"INVALID_BINARY_LABEL: {val!r}")

    sklearn = _try_import("sklearn")
    if sklearn is None:
        return _base_result(
            "scikit-learn",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: scikit-learn not installed (heavy NumPy/SciPy dep deferred on low-RAM Chromebook).",
            observed={"sample_count": len(yt), "training_performed": False},
            negative_checks=[
                _not_run_check(
                    "empty_and_mismatched_labels_rejected",
                    "Upstream scikit-learn runtime absent; Python label guard tested separately.",
                ),
                _not_run_check(
                    "invalid_label_type_rejected",
                    "Upstream scikit-learn runtime absent; type guard tested separately.",
                ),
            ],
            limits=[
                "Deferred from Chromebook to avoid heavy NumPy/SciPy footprint.",
                "Metrics-only contract; MODEL_TRAINING=NOT_AUTHORIZED.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score

    ver = str(getattr(sklearn, "__version__", importlib.metadata.version("scikit-learn")))
    prec = float(precision_score(yt, yp, zero_division=0))
    rec = float(recall_score(yt, yp, zero_division=0))
    f1 = float(f1_score(yt, yp, zero_division=0))
    cm = [[int(c) for c in row] for row in confusion_matrix(yt, yp, labels=[0, 1]).tolist()]
    return _base_result(
        "scikit-learn",
        status="ACTIVE_LOCAL",
        upstream_executed=True,
        upstream_version=ver,
        reason=f"Computed evaluation metrics via scikit-learn {ver} (zero training/fitting).",
        observed={"sample_count": len(yt), "precision": round(prec, 6), "recall": round(rec, 6), "f1": round(f1, 6), "confusion_matrix": cm, "training_performed": False},
        limits=["No training, fitting, or LoRA performed; synthetic labeled fixture only."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 08. CAPSTONE (REA Structural / MEDAURUS — Static Bytes Only)
# ---------------------------------------------------------------------------
def run_capstone_disasm(
    raw_bytes: bytes | None = None,
    *,
    arch: str = "x86_64",
    base_addr: int = 0x1000,
) -> dict[str, Any]:
    started = time.perf_counter()
    if arch not in _SAFE_ARCHES:
        raise ValueError(f"UNSUPPORTED_ARCH: {arch} (allowed: {sorted(_SAFE_ARCHES)})")
    code = raw_bytes if raw_bytes is not None else b"\x90\x48\x31\xc0\xc3"  # NOP; XOR RAX,RAX; RET
    if not code:
        raise ValueError("EMPTY_BYTES_REJECTED")
    truncated = len(code) > MAX_DISASM_BYTES
    bounded = code[:MAX_DISASM_BYTES]

    cs = _try_import("capstone")
    if cs is None:
        return _base_result(
            "capstone",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: capstone module not installed; no byte execution performed.",
            observed={"arch": arch, "byte_length": len(bounded), "truncated": truncated, "binary_executed": False},
            negative_checks=[
                _not_run_check(
                    "unsupported_arch_rejected",
                    f"Upstream capstone runtime absent; Python allowlist restricted to {sorted(_SAFE_ARCHES)}.",
                ),
                _not_run_check(
                    "byte_cap_enforced",
                    f"Upstream capstone runtime absent; Python cap enforces <= {MAX_DISASM_BYTES} bytes.",
                ),
            ],
            limits=[
                "capstone wheel not installed in authorized offline venv.",
                "Strictly static disassembly; never executes target bytes or emits exploit guidance.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    cs_arch = cs.CS_ARCH_X86 if arch == "x86_64" else cs.CS_ARCH_ARM64
    cs_mode = cs.CS_MODE_64 if arch == "x86_64" else cs.CS_MODE_ARM
    md = cs.Cs(cs_arch, cs_mode)
    insns = [
        {"address": hex(ins.address), "mnemonic": ins.mnemonic, "op_str": ins.op_str, "size": ins.size}
        for ins in md.disasm(bounded, base_addr)
    ]
    ver = str(getattr(cs, "__version__", importlib.metadata.version("capstone")))
    return _base_result(
        "capstone",
        status="ACTIVE_LOCAL",
        upstream_executed=True,
        upstream_version=ver,
        reason=f"Statically disassembled {len(bounded)} byte(s) into {len(insns)} instruction(s) via capstone {ver}.",
        observed={"arch": arch, "source_sha256": sha256_bytes(bounded), "truncated": truncated, "instructions": insns[:64], "instruction_count": len(insns), "binary_executed": False},
        limits=["Static observations only; never executes target bytes."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 09. OPENTELEMETRY (Shared Intelligence — In-Memory Local Collector Only)
# ---------------------------------------------------------------------------
def validate_otel_attributes(attrs: Mapping[str, Any]) -> dict[str, str | bool]:
    """Enforce strict typed allowlisted telemetry keys and enum values (zero PII/secrets/free text)."""
    clean: dict[str, str | bool] = {}
    for k, v in attrs.items():
        ks = str(k)
        spec = _OTEL_ATTR_SPECS.get(ks)
        if _FORBIDDEN_OTEL_ATTR_RE.search(ks) or spec is None:
            raise ValueError(f"FORBIDDEN_TELEMETRY_ATTRIBUTE: {ks}")
        expected_type = spec["type"]
        if expected_type is bool:
            if not isinstance(v, bool):
                raise ValueError(f"INVALID_TELEMETRY_TYPE: {ks} expects bool")
            clean[ks] = v
            continue
        if expected_type is str:
            if not isinstance(v, str):
                raise ValueError(f"INVALID_TELEMETRY_TYPE: {ks} expects str")
            if _FORBIDDEN_OTEL_VAL_RE.search(v):
                raise ValueError(f"FORBIDDEN_TELEMETRY_VALUE: {ks}")
            allowed_vals = spec["allowed"]
            if v not in allowed_vals:
                raise ValueError(f"DISALLOWED_TELEMETRY_VALUE: {ks}")
            clean[ks] = v
            continue
        raise ValueError(f"UNSUPPORTED_TELEMETRY_SPEC: {ks}")
    return clean


def run_otel_trace_demo() -> dict[str, Any]:
    started = time.perf_counter()
    otel_sdk = _try_import("opentelemetry.sdk.trace")
    if otel_sdk is None:
        return _base_result(
            "opentelemetry",
            status="HOLD",
            upstream_executed=False,
            upstream_version="ABSENT",
            reason="UPSTREAM_RUNTIME_ABSENT: opentelemetry-sdk not installed. Existing aurex/tracing.py is stdlib correlation context only, NOT OpenTelemetry SDK.",
            observed={"stdlib_tracing_module_present": (ROOT / "aurex" / "tracing.py").is_file(), "network_exporter": False},
            negative_checks=[
                _not_run_check(
                    "forbidden_attribute_rejected",
                    "Upstream opentelemetry-sdk absent; Python typed allowlist tested separately.",
                ),
                _not_run_check(
                    "network_exporter_forbidden",
                    "Upstream opentelemetry-sdk absent; exporter probe NOT_RUN.",
                ),
            ],
            limits=[
                "opentelemetry-api / opentelemetry-sdk not installed in authorized offline venv.",
                "Network exporters are permanently forbidden; local InMemorySpanExporter only.",
            ],
            elapsed_ms=(time.perf_counter() - started) * 1000.0,
        )

    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import Status, StatusCode

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("valexii.sax_os.capability_lab")
    with tracer.start_as_current_span("synthetic.ok") as sp:
        for k, v in validate_otel_attributes({"component": "capability_lab", "synthetic": True}).items():
            sp.set_attribute(k, v)
        sp.set_status(Status(StatusCode.OK))
    with tracer.start_as_current_span("synthetic.fail") as sp:
        for k, v in validate_otel_attributes({"component": "capability_lab", "synthetic": True}).items():
            sp.set_attribute(k, v)
        sp.set_status(Status(StatusCode.ERROR, "SYNTHETIC_FAILURE"))
    spans = exporter.get_finished_spans()[:MAX_OTEL_SPANS]
    ver = importlib.metadata.version("opentelemetry-sdk")
    return _base_result(
        "opentelemetry",
        status="ACTIVE_LOCAL",
        upstream_executed=True,
        upstream_version=ver,
        reason=f"Captured {len(spans)} local in-memory span(s) via opentelemetry-sdk {ver}.",
        observed={
            "span_count": len(spans),
            "spans": [{"name": s.name, "status": s.status.status_code.name} for s in spans],
            "network_exporter": False,
        },
        limits=["In-memory local collector only; zero network export or prompt/secret capture."],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )


# ---------------------------------------------------------------------------
# 10. JOERN (REA Structural — Fail-Closed JVM Worker Contract)
# ---------------------------------------------------------------------------
def run_joern_cpg_query() -> dict[str, Any]:
    started = time.perf_counter()
    avail_ram_mib = read_available_ram_mib()
    binary = shutil.which("joern")
    reasons: list[str] = []
    if avail_ram_mib is None or avail_ram_mib < JOERN_MIN_AVAIL_RAM_MIB:
        reasons.append(f"RESOURCE_HOLD: avail_ram_mib below required {JOERN_MIN_AVAIL_RAM_MIB} MiB")
    if not binary:
        reasons.append("UPSTREAM_RUNTIME_ABSENT: joern binary not installed")
    reason_text = "; ".join(reasons) if reasons else "JVM worker execution gated behind explicit isolated Dell qualification."
    res = _base_result(
        "joern",
        status="HOLD",
        upstream_executed=False,
        upstream_version="ABSENT" if not binary else "DISCOVERED_UNQUALIFIED",
        reason=f"{reason_text}. Zero JVM/Docker launch; no substitute fabricated graph reported as Joern.",
        observed={
            "ram_sufficient": avail_ram_mib is not None and avail_ram_mib >= JOERN_MIN_AVAIL_RAM_MIB,
            "required_ram_mib": JOERN_MIN_AVAIL_RAM_MIB,
            "binary_found": bool(binary),
            "jvm_launched": False,
            "docker_launched": False,
            "adapter_contract_schema": "valexii.sax_os.joern_cpg_boundary.v1",
            "allowed_edge_types": ["AST", "CFG", "CDG", "REACHING_DEF"],
        },
        negative_checks=[
            _not_run_check(
                "insufficient_ram_resource_hold",
                "No JVM launch attempted; host RAM check evaluated without spawning Joern.",
            ),
            _not_run_check(
                "binary_absent_hold",
                "Joern binary absent; CPG worker probe NOT_RUN.",
            ),
        ],
        limits=[
            "Low-memory Chromebook host prohibits JVM/Docker launch.",
            "Deferred to Dell workstation with >=4 GiB free RAM and pinned LICENSE/NOTICE verification.",
            f"Contract invariant: blocks JVM launch when avail RAM < {JOERN_MIN_AVAIL_RAM_MIB} MiB; never emits a fabricated CPG.",
        ],
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
    )
    res["runtime_metrics"] = {"avail_ram_mib": avail_ram_mib}
    return res


_RUNNERS = {
    "tree-sitter": run_tree_sitter_probe,
    "networkx": run_networkx_topology,
    "duckdb": run_duckdb_reconciliation,
    "z3": run_z3_policy_check,
    "highs": run_highs_allocation,
    "tesseract": run_tesseract_ocr,
    "scikit-learn": run_sklearn_metrics,
    "capstone": run_capstone_disasm,
    "opentelemetry": run_otel_trace_demo,
    "joern": run_joern_cpg_query,
}


def run_capability(cap_id: str) -> dict[str, Any]:
    if cap_id not in _RUNNERS:
        raise ValueError(f"Unknown capability id: {cap_id}")
    return _RUNNERS[cap_id]()


def run_all_capabilities_and_seal(output_dir: Path = DEFAULT_SEALED_DIR) -> dict[str, Any]:
    """Run all 10 capability adapters sequentially (1 thread), seal JSON outputs + SHA-256."""
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"

    output_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    results: list[dict[str, Any]] = []
    status_counts: dict[str, int] = {st: 0 for st in ALLOWED_STATUSES}
    for cap_id in ALLOWED_CAPABILITY_IDS:
        res = run_capability(cap_id)
        results.append(res)
        status_counts[res["status"]] = status_counts.get(res["status"], 0) + 1
        item_path = output_dir / f"{cap_id}.json"
        item_path.write_text(json.dumps(res, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    ru = resource.getrusage(resource.RUSAGE_SELF)
    peak_rss_mib = round(ru.ru_maxrss / 1024.0, 2)
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

    summary_core: dict[str, Any] = {
        "schema": CAPABILITY_STATUS_SCHEMA,
        "total_capabilities": len(results),
        "status_counts": status_counts,
        "active_local_count": status_counts.get("ACTIVE_LOCAL", 0),
        "hold_count": status_counts.get("HOLD", 0),
        "python_version": sys.version.split()[0],
        "governance_locks": dict(GOVERNANCE_LOCKS),
        "independent_review": "HOLD",
        "capabilities": [
            {
                "order": r["order"],
                "id": r["id"],
                "display_name": r["display_name"],
                "group": r["group"],
                "layer": r["layer"],
                "product": r["product"],
                "status": r["status"],
                "upstream_executed": r["upstream_executed"],
                "upstream_version": r["upstream_version"],
                "license_spdx": r["license_spdx"],
                "reason": r["reason"],
                "result_sha256": r["result_sha256"],
                "workflow": r["workflow"],
            }
            for r in results
        ],
    }
    summary_core["bundle_sha256"] = canonical_digest(summary_core)
    summary_core["avail_ram_mib_at_seal"] = read_available_ram_mib()
    summary_core["peak_rss_mib"] = peak_rss_mib
    summary_core["elapsed_ms"] = elapsed_ms
    status_path = output_dir / "CAPABILITY_STATUS.json"
    status_path.write_text(json.dumps(summary_core, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return summary_core


_BUNDLE_VOLATILE_KEYS: frozenset[str] = frozenset(
    {"bundle_sha256", "avail_ram_mib_at_seal", "peak_rss_mib", "elapsed_ms"}
)
_DETAIL_VOLATILE_KEYS: frozenset[str] = frozenset(
    {"result_sha256", "elapsed_ms", "runtime_metrics"}
)


def verify_detached_ed25519_signature(
    digest_hex: str,
    *,
    detached_signature_path: Path | None = None,
    trusted_public_key_pem: bytes | None = None,
) -> dict[str, Any]:
    """Optional detached Ed25519 signature verification boundary (APEX P2).

    Never generates a candidate-controlled key and never treats an unkeyed local
    SHA-256 self-digest as independently authenticated. When no externally
    controlled trusted public key is provided, returns AUTHENTICITY_HOLD.
    """
    if detached_signature_path is None or trusted_public_key_pem is None:
        return {
            "detached_signature_status": "AUTHENTICITY_HOLD",
            "independent_authenticity_verified": False,
            "reason": "NO_EXTERNALLY_CONTROLLED_TRUSTED_PUBLIC_KEY",
        }
    sig_path = Path(detached_signature_path)
    if sig_path.is_symlink() or not sig_path.is_file():
        return {
            "detached_signature_status": "SIGNATURE_MISSING_OR_UNSAFE",
            "independent_authenticity_verified": False,
            "reason": "DETACHED_SIGNATURE_FILE_MISSING_OR_SYMLINK",
        }
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key

        pub = load_pem_public_key(trusted_public_key_pem)
        if not isinstance(pub, Ed25519PublicKey):
            raise ValueError("TRUSTED_KEY_NOT_ED25519")
        sig_bytes = sig_path.read_bytes()
        if len(sig_bytes) != 64:
            raise InvalidSignature()
        pub.verify(sig_bytes, digest_hex.encode("ascii"))
    except Exception as exc:
        raise ValueError(f"DISPUTED_CAPABILITY_SIGNATURE: {type(exc).__name__}") from exc
    return {
        "detached_signature_status": "VERIFIED_EXTERNAL_DETACHED_SIGNATURE",
        "independent_authenticity_verified": True,
        "algorithm": "Ed25519",
    }


SIGNED_RECEIPT_MANIFEST_SCHEMA = "valexii.gate.signed_receipt_manifest.v1"


def build_canonical_receipt_manifest(
    *,
    subject_id: str,
    version: int,
    payload_sha256: str,
    scope: str,
    issued_at_utc: str,
    expires_at_utc: str,
    artifacts: Sequence[Mapping[str, Any]] = (),
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a canonical in-toto/TUF-inspired receipt manifest ready for external signing.

    Never generates or stores signing keys inside the candidate.
    """
    if not isinstance(subject_id, str) or not subject_id.strip():
        raise ValueError("INVALID_MANIFEST_SUBJECT")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("INVALID_MANIFEST_VERSION")
    if not isinstance(payload_sha256, str) or len(payload_sha256) != 64:
        raise ValueError("INVALID_MANIFEST_PAYLOAD_SHA256")
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("INVALID_MANIFEST_SCOPE")
    norm_artifacts: list[dict[str, str]] = []
    for item in artifacts:
        if not isinstance(item, Mapping):
            raise ValueError("INVALID_MANIFEST_ARTIFACT")
        rel_path = str(item.get("path", "")).strip()
        digest = str(item.get("sha256", "")).strip().lower()
        if not rel_path or rel_path.startswith("/") or ".." in rel_path.split("/") or len(digest) != 64:
            raise ValueError(f"INVALID_MANIFEST_ARTIFACT_ENTRY: {rel_path!r}")
        norm_artifacts.append({"path": rel_path, "sha256": digest})
    norm_artifacts.sort(key=lambda a: a["path"])
    core: dict[str, Any] = {
        "schema": SIGNED_RECEIPT_MANIFEST_SCHEMA,
        "subject_id": subject_id.strip(),
        "version": version,
        "payload_sha256": payload_sha256.lower(),
        "scope": scope.strip(),
        "issued_at_utc": str(issued_at_utc),
        "expires_at_utc": str(expires_at_utc),
        "artifacts": norm_artifacts,
        "metadata": dict(metadata or {}),
        "governance": {
            "production": "HOLD",
            "financial_authority": "NONE",
            "independent_acceptance": "HOLD",
        },
    }
    return {**core, "manifest_sha256": canonical_digest(core)}


def verify_signed_receipt_manifest(
    manifest: Mapping[str, Any],
    *,
    actual_payload_bytes: bytes | None = None,
    signature_bytes: bytes | None = None,
    signer_key_id: str | None = None,
    trusted_identities: Mapping[str, Mapping[str, Any]] | None = None,
    required_scope: str | None = None,
    min_trusted_version: int | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Verify an externally signed receipt manifest against separately trusted identities.

    Enforces:
    - Exact canonical manifest hash match (detects tampering).
    - Optional raw payload SHA-256 cross-check (detects modified payload even
      when local manifest hashes were recomputed).
    - Ed25519 detached signature via existing ``cryptography`` boundary.
    - Separately trusted signing identity lookup (rejects unknown/untrusted keys).
    - Revocation, scope restriction, and expiry checks.
    - Version rollback protection when ``min_trusted_version`` is provided.

    Without externally controlled ``trusted_identities`` and valid signature,
    ``independent_acceptance`` strictly remains ``HOLD``.
    """
    from datetime import UTC, datetime

    if not isinstance(manifest, Mapping) or manifest.get("schema") != SIGNED_RECEIPT_MANIFEST_SCHEMA:
        raise ValueError("DISPUTED_RECEIPT_MANIFEST: invalid schema")
    claimed_manifest_sha = manifest.get("manifest_sha256")
    core = {k: v for k, v in manifest.items() if k != "manifest_sha256"}
    recomputed_manifest_sha = canonical_digest(core)
    if not isinstance(claimed_manifest_sha, str) or recomputed_manifest_sha != claimed_manifest_sha:
        raise ValueError("DISPUTED_RECEIPT_MANIFEST: manifest_sha256 mismatch")

    if actual_payload_bytes is not None:
        actual_sha = sha256_bytes(actual_payload_bytes)
        if actual_sha != str(manifest.get("payload_sha256", "")).lower():
            raise ValueError("DISPUTED_RECEIPT_PAYLOAD: actual payload hash mismatch")

    version = manifest.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("DISPUTED_RECEIPT_VERSION: invalid version")
    if min_trusted_version is not None and version < min_trusted_version:
        raise ValueError(
            f"DISPUTED_RECEIPT_ROLLBACK: version {version} < min_trusted_version {min_trusted_version}"
        )

    if required_scope is not None and str(manifest.get("scope", "")) != required_scope:
        raise ValueError(
            f"DISPUTED_RECEIPT_SCOPE: manifest scope {manifest.get('scope')!r} != {required_scope!r}"
        )

    if not trusted_identities or signature_bytes is None or not signer_key_id:
        return {
            "verified": False,
            "authenticity_status": "AUTHENTICITY_HOLD",
            "independent_acceptance": "HOLD",
            "reason": "NO_EXTERNALLY_CONTROLLED_TRUST_MATERIAL",
            "manifest_sha256": recomputed_manifest_sha,
        }

    identity = trusted_identities.get(signer_key_id)
    if not isinstance(identity, Mapping):
        raise ValueError(f"DISPUTED_SIGNER_IDENTITY: untrusted key_id {signer_key_id!r}")
    if identity.get("revoked") is True:
        raise ValueError(f"DISPUTED_SIGNER_REVOKED: key_id {signer_key_id!r} is revoked")

    allowed_scopes = set(str(s) for s in identity.get("scopes", ()))
    manifest_scope = str(manifest.get("scope", ""))
    if allowed_scopes and manifest_scope not in allowed_scopes:
        raise ValueError(
            f"DISPUTED_SIGNER_SCOPE: key_id {signer_key_id!r} not authorized for scope {manifest_scope!r}"
        )

    def _parse_ts(val: str) -> datetime:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).astimezone(UTC)

    check_now = _parse_ts(now_utc) if now_utc is not None else datetime.now(UTC)
    not_after = manifest.get("expires_at_utc")
    if isinstance(not_after, str) and check_now > _parse_ts(not_after):
        raise ValueError("DISPUTED_RECEIPT_EXPIRED: manifest expired")
    key_expires = identity.get("expires_at_utc")
    if isinstance(key_expires, str) and check_now > _parse_ts(key_expires):
        raise ValueError(f"DISPUTED_SIGNER_EXPIRED: key_id {signer_key_id!r} expired")
    key_not_before = identity.get("not_before_utc")
    if isinstance(key_not_before, str) and check_now < _parse_ts(key_not_before):
        raise ValueError(f"DISPUTED_SIGNER_NOT_YET_VALID: key_id {signer_key_id!r}")

    pub_pem = identity.get("public_key_pem")
    if not isinstance(pub_pem, (bytes, bytearray)):
        raise ValueError("DISPUTED_SIGNER_IDENTITY: missing public_key_pem bytes")

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key

        pub = load_pem_public_key(bytes(pub_pem))
        if not isinstance(pub, Ed25519PublicKey):
            raise ValueError("TRUSTED_KEY_NOT_ED25519")
        if not isinstance(signature_bytes, (bytes, bytearray)) or len(signature_bytes) != 64:
            raise InvalidSignature()
        pub.verify(bytes(signature_bytes), recomputed_manifest_sha.encode("ascii"))
    except Exception as exc:
        raise ValueError(f"DISPUTED_RECEIPT_SIGNATURE: {type(exc).__name__}") from exc

    return {
        "verified": True,
        "authenticity_status": "VERIFIED_SYNTHETIC_OR_EXTERNAL_ED25519",
        "independent_acceptance": "HOLD",
        "algorithm": "Ed25519",
        "signer_key_id": signer_key_id,
        "version": version,
        "scope": manifest_scope,
        "manifest_sha256": recomputed_manifest_sha,
        "note": "Cryptographic verification alone does not release PRODUCTION=HOLD or INDEPENDENT_ACCEPTANCE=HOLD.",
    }


def load_sealed_capability_status(
    sealed_dir: Path = DEFAULT_SEALED_DIR,
    *,
    expected_bundle_sha256: str | None = None,
    detached_signature_path: Path | None = None,
    trusted_public_key_pem: bytes | None = None,
) -> dict[str, Any]:
    """Read-only loader for sealed capability status (corruption check vs optional external pin)."""
    status_path = sealed_dir / "CAPABILITY_STATUS.json"
    if not status_path.is_file():
        return {
            "schema": CAPABILITY_STATUS_SCHEMA,
            "seal_state": "MISSING_SEALED_EVIDENCE",
            "integrity_scope": "LOCAL_CORRUPTION_DETECTION_ONLY",
            "authenticity_status": "UNVERIFIED_MISSING_BUNDLE",
            "total_capabilities": len(ALLOWED_CAPABILITY_IDS),
            "active_local_count": 0,
            "hold_count": len(ALLOWED_CAPABILITY_IDS),
            "governance_locks": dict(GOVERNANCE_LOCKS),
            "independent_review": "HOLD",
            "capabilities": [
                {
                    "order": s["order"],
                    "id": s["id"],
                    "display_name": s["display_name"],
                    "group": s["group"],
                    "layer": s["layer"],
                    "product": s["product"],
                    "status": "HOLD",
                    "upstream_executed": False,
                    "upstream_version": "UNSEALED",
                    "license_spdx": s["license_spdx"],
                    "reason": "SEALED_EVIDENCE_MISSING: run scripts/run_capability_lab.py first.",
                }
                for s in CAPABILITY_SPECS
            ],
        }
    data = json.loads(status_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid sealed CAPABILITY_STATUS.json")
    claimed = data.get("bundle_sha256")
    core = {k: v for k, v in data.items() if k not in _BUNDLE_VOLATILE_KEYS}
    if not claimed or canonical_digest(core) != claimed:
        raise ValueError("DISPUTED_CAPABILITY_BUNDLE: bundle_sha256 mismatch")
    if expected_bundle_sha256 is not None:
        if not isinstance(expected_bundle_sha256, str) or claimed != expected_bundle_sha256:
            raise ValueError("DISPUTED_CAPABILITY_BUNDLE: external pin mismatch")
        authenticity = "PINNED_EXTERNAL_DIGEST_MATCH"
    else:
        authenticity = "UNVERIFIED_UNKEYED_SELF_DIGEST"
    sig_result = verify_detached_ed25519_signature(
        str(claimed),
        detached_signature_path=detached_signature_path,
        trusted_public_key_pem=trusted_public_key_pem,
    )
    data["seal_state"] = "VERIFIED_SEALED_LOCAL"
    data["integrity_scope"] = "LOCAL_CORRUPTION_DETECTION_ONLY"
    data["authenticity_status"] = authenticity
    data["detached_signature_status"] = sig_result["detached_signature_status"]
    data["independent_authenticity_verified"] = sig_result["independent_authenticity_verified"]
    return data


def load_sealed_capability_detail(
    cap_id: str,
    sealed_dir: Path = DEFAULT_SEALED_DIR,
    *,
    expected_bundle_sha256: str | None = None,
) -> dict[str, Any]:
    """Read-only loader for one allowlisted sealed capability JSON (cross-bound to bundle)."""
    if (
        not isinstance(cap_id, str)
        or "/" in cap_id
        or "\\" in cap_id
        or ".." in cap_id
        or cap_id not in _SPECS_BY_ID
    ):
        raise ValueError(f"Unknown or invalid capability id: {cap_id}")
    item_path = (sealed_dir / f"{cap_id}.json").resolve()
    if item_path.parent != sealed_dir.resolve() or not item_path.is_file():
        return {
            "schema": CAPABILITY_RESULT_SCHEMA,
            "id": cap_id,
            "status": "HOLD",
            "seal_state": "MISSING_SEALED_EVIDENCE",
            "integrity_scope": "LOCAL_CORRUPTION_DETECTION_ONLY",
            "authenticity_status": "UNVERIFIED_MISSING_BUNDLE",
            "upstream_executed": False,
            "reason": "SEALED_EVIDENCE_MISSING: run scripts/run_capability_lab.py first.",
            "governance_locks": dict(GOVERNANCE_LOCKS),
        }
    bundle = load_sealed_capability_status(
        sealed_dir, expected_bundle_sha256=expected_bundle_sha256
    )
    if bundle.get("seal_state") != "VERIFIED_SEALED_LOCAL":
        raise ValueError(f"DISPUTED_CAPABILITY_BUNDLE: missing or unverified bundle for {cap_id}")
    bundle_entry = next(
        (c for c in bundle.get("capabilities", []) if isinstance(c, dict) and c.get("id") == cap_id),
        None,
    )
    if bundle_entry is None:
        raise ValueError(f"DISPUTED_CAPABILITY_RESULT: {cap_id} absent from CAPABILITY_STATUS.json")

    data = json.loads(item_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Malformed sealed result for {cap_id}")
    claimed = data.get("result_sha256")
    core = {k: v for k, v in data.items() if k not in _DETAIL_VOLATILE_KEYS}
    if not claimed or canonical_digest(core) != claimed:
        raise ValueError(f"DISPUTED_CAPABILITY_RESULT: result_sha256 mismatch for {cap_id}")
    if claimed != bundle_entry.get("result_sha256") or data.get("status") != bundle_entry.get("status"):
        raise ValueError(f"DISPUTED_CAPABILITY_RESULT: bundle cross-binding mismatch for {cap_id}")
    data["seal_state"] = "VERIFIED_SEALED_LOCAL"
    data["integrity_scope"] = "LOCAL_CORRUPTION_DETECTION_ONLY"
    data["authenticity_status"] = bundle["authenticity_status"]
    return data
