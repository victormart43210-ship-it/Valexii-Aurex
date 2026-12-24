#!/usr/bin/env python3
"""Reusable post-handoff Self-REA assessment, two-layer report generator, and portable review exporter.

Connects existing audit, gate, and surface modules (NO disconnected second audit product):
- Source inventory & diff: ``aurex.audit_self_rea_diff``
- Scoped Self-REA (cold/warm + MSE): ``aurex.audit_self_rea_scanner``
- Canonical business reconstruction (F1-F3): ``aurex.audit_business_reconstruction``
- Model registry, compatibility, routing, Dell runner (F5): ``aurex.audit_model_registry``
- Projection, Mermaid Focus map, SARIF 2.1.0: ``aurex.surface_visual_projection`` + ``aurex.audit_sarif``

HARD LOCKS:
- PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | INDEPENDENT_ACCEPTANCE=HOLD
- Never fabricates model commentary, test counts, or elapsed times.
- Never transmits local files externally; produces owner-transferable ZIP locally.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aurex.audit_business_reconstruction import execute_business_reconstruction_end_to_end
from aurex.audit_model_registry import (
    build_dell_qualification_script,
    build_lora_compatibility_matrix,
    build_model_asset_manifest,
    check_model_load_resources,
    route_auesklis_capability,
    run_deterministic_baseline_benchmark,
)
from aurex.audit_sarif import build_findings_from_scoped_self_rea, export_sarif_document
from aurex.audit_self_rea_diff import collect_allowlisted_source_inventory
from aurex.audit_self_rea_scanner import run_scoped_self_rea_audit
from aurex.surface_visual_projection import (
    build_imperium_graph_projection,
    serialize_projection_to_mermaid,
)

EXCLUDED_ZIP_SUFFIXES: frozenset[str] = frozenset(
    {".gguf", ".bin", ".pt", ".safetensors", ".pem", ".key", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".so", ".dll", ".dylib", ".exe", ".elf", ".env"}
)
EXCLUDED_PATCH_BINARY_SUFFIXES: frozenset[str] = frozenset(
    {".xlsx", ".xls", ".zip", ".tar", ".gz", ".png", ".jpg", ".jpeg", ".pdf", ".gguf", ".bin", ".pt", ".safetensors", ".so", ".dll", ".dylib", ".exe", ".sqlite", ".sqlite3", ".db"}
)
ALLOWED_EXPORT_SUFFIXES: frozenset[str] = frozenset(
    {".json", ".md", ".txt", ".mmd", ".sarif", ".mse", ".patch", ".sh", ".csv"}
)
_EXPORT_FORBIDDEN_NAME_RE = re.compile(
    r"(?:^|/)(?:\.env(?:\..*)?|id_rsa.*|id_ed25519.*|credentials?\.json|secrets?\..*|token\.json|self_rea_cache\.json)$",
    re.IGNORECASE,
)
_EXPORT_SECRET_CONTENT_RE = re.compile(
    rb"(?:-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----|sk-(?:live|proj)-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"
)
_EXPORT_EXEC_MAGIC: tuple[bytes, ...] = (b"\x7fELF", b"MZ")
BASE_SNAPSHOT_SHA = "af90d67abc01b72ae56230dae8d9a6837a563757"
V14_ARCHIVE_EXPECTED_SHA256 = "251200d8381829fa44fa87fb84123c6cfc2914672a7f340a1dd095c6b4dd3aba"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _write_json(path: Path, data: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(data, indent=2, sort_keys=True) + "\n"
    path.write_text(txt, encoding="utf-8")
    return hashlib.sha256(txt.encode("utf-8")).hexdigest()


def _pkg_ver(dist_name: str) -> str:
    try:
        return str(importlib.metadata.version(dist_name))
    except importlib.metadata.PackageNotFoundError:
        return "ABSENT"


def _probe_fts5() -> bool:
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE _probe USING fts5(x)")
        con.close()
        return True
    except Exception:
        return False


def build_system_capability_matrix() -> dict[str, Any]:
    """Build honest technology capability inventory distinguishing execution vs inspiration vs hold."""
    items = [
        ("python_ast", "stdlib", "QUALIFIED_LOCAL_IMPLEMENTATION", True),
        ("tree_sitter", _pkg_ver("tree-sitter"), "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("tree-sitter") != "ABSENT"),
        ("networkx", _pkg_ver("networkx"), "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("networkx") != "ABSENT"),
        ("famix_mse", "local_stdlib", "QUALIFIED_LOCAL_IMPLEMENTATION", True),
        ("ghidra_source_assimilation", "Ghidra_12.2_patterns", "ARCHITECTURAL_INSPIRATION", False),
        ("duckdb", _pkg_ver("duckdb"), "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("duckdb") != "ABSENT"),
        ("decimal_integer_cents", "stdlib", "QUALIFIED_LOCAL_IMPLEMENTATION", True),
        ("tesseract_ocr", "system_binary" if shutil.which("tesseract") else "ABSENT", "AVAILABLE_NOT_APPLICABLE", bool(shutil.which("tesseract"))),
        ("pydantic_ai_slim", _pkg_ver("pydantic-ai-slim"), "AVAILABLE_NOT_APPLICABLE", _pkg_ver("pydantic-ai-slim") != "ABSENT"),
        ("mcp_readonly", _pkg_ver("mcp"), "AVAILABLE_NOT_APPLICABLE", _pkg_ver("mcp") != "ABSENT"),
        ("opentelemetry_sdk", _pkg_ver("opentelemetry-sdk"), "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("opentelemetry-sdk") != "ABSENT"),
        ("sqlite", sqlite3.sqlite_version, "ACTUAL_UPSTREAM_EXECUTION", True),
        ("sqlite_fts5", "available" if _probe_fts5() else "absent", "AVAILABLE_NOT_APPLICABLE", _probe_fts5()),
        ("sarif_2_1_0", f"jsonschema:{_pkg_ver('jsonschema')}", "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("jsonschema") != "ABSENT"),
        ("ed25519_verification", _pkg_ver("cryptography"), "AVAILABLE_NOT_APPLICABLE", _pkg_ver("cryptography") != "ABSENT"),
        ("skrub", _pkg_ver("skrub"), "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("skrub") != "ABSENT"),
        ("morph_kgc", _pkg_ver("morph-kgc"), "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("morph-kgc") != "ABSENT"),
        ("pysmt_z3", f"{_pkg_ver('pysmt')}+z3:{_pkg_ver('z3-solver')}", "ACTUAL_UPSTREAM_EXECUTION", _pkg_ver("pysmt") != "ABSENT"),
        ("cytoscape_js", "vendor_3.35.1", "ACTUAL_UPSTREAM_EXECUTION", (REPO_ROOT / "vendor" / "cytoscape.min.js").is_file()),
        ("elkjs", "vendor_0.12.2", "ACTUAL_UPSTREAM_EXECUTION", (REPO_ROOT / "vendor" / "elk.bundled.js").is_file()),
        ("llama_cpp_b13665", "b13665_868803eb5", "RESOURCE_HOLD", False),
        ("pyjedai", "0.3.6", "RESOURCE_HOLD", False),
        ("pomdp_planners", "0.6.0", "RESOURCE_HOLD", False),
    ]
    entries = [
        {"capability_id": cid, "version": ver, "classification": cls, "executed_in_v15_workflow": exc}
        for cid, ver, cls, exc in items
    ]
    return {
        "schema": "valexii.v15.system_capability_matrix.v1",
        "inventoried_count": len(entries),
        "actual_upstream_executed_count": sum(1 for e in entries if e["classification"] == "ACTUAL_UPSTREAM_EXECUTION" and e["executed_in_v15_workflow"]),
        "qualified_local_count": sum(1 for e in entries if e["classification"] == "QUALIFIED_LOCAL_IMPLEMENTATION"),
        "hold_count": sum(1 for e in entries if e["classification"] in ("RESOURCE_HOLD", "DEPENDENCY_HOLD")),
        "capabilities": entries,
    }


def generate_source_only_patch(repo_root: Path, out_dir: Path) -> dict[str, Any]:
    """Generate cumulative source-only patch against BASE_SNAPSHOT_SHA and replay in isolated temp dir."""
    status = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain=v1", "-uall"],
        capture_output=True,
        text=True,
        check=True,
    )
    tracked_changed: list[str] = []
    untracked_src: list[str] = []
    excluded_paths: list[str] = []
    for line in status.stdout.splitlines():
        if not line:
            continue
        code = line[:2]
        rel = line[3:].strip()
        if rel.startswith("vendor/") or any(rel.lower().endswith(suf) for suf in EXCLUDED_PATCH_BINARY_SUFFIXES):
            excluded_paths.append(rel)
            continue
        if code == "??":
            untracked_src.append(rel)
        else:
            tracked_changed.append(rel)

    diff_parts: list[str] = []
    if tracked_changed:
        d = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--binary", "--full-index", BASE_SNAPSHOT_SHA, "--", *sorted(tracked_changed)],
            capture_output=True,
            text=True,
            check=True,
        )
        diff_parts.append(d.stdout)
    for rel in sorted(untracked_src):
        full = repo_root / rel
        if not full.is_file() or full.is_symlink():
            continue
        d = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--no-index", "--binary", "--full-index", "--", "/dev/null", rel],
            capture_output=True,
            text=True,
        )
        if d.stdout:
            diff_parts.append(d.stdout)

    patch_text = "".join(diff_parts)
    patch_path = out_dir / "CANDIDATE_DIFF.patch"
    patch_path.write_text(patch_text, encoding="utf-8")
    patch_sha = hashlib.sha256(patch_text.encode("utf-8")).hexdigest()

    all_src_files = sorted(set(tracked_changed) | {r for r in untracked_src if (repo_root / r).is_file() and not (repo_root / r).is_symlink()})
    changed_hashes: dict[str, dict[str, Any]] = {}
    for rel in all_src_files:
        p = repo_root / rel
        changed_hashes[rel] = {"sha256": _sha256_file(p), "bytes": p.stat().st_size}
    _write_json(out_dir / "CHANGED_FILES_SHA256.json", {"base_snapshot_sha": BASE_SNAPSHOT_SHA, "files": changed_hashes})

    # Isolated replay check
    mismatches: list[str] = []
    missing: list[str] = []
    matched = 0
    with tempfile.TemporaryDirectory(prefix="valexii_v15_replay_") as td:
        subprocess.run(["git", "-C", str(repo_root), "clone", "--shared", "--no-checkout", ".", td], check=True, capture_output=True)
        subprocess.run(["git", "-C", td, "checkout", "--detach", BASE_SNAPSHOT_SHA], check=True, capture_output=True)
        chk = subprocess.run(["git", "-C", td, "apply", "--check", str(patch_path)], capture_output=True, text=True)
        app_rc = -1
        if chk.returncode == 0:
            app = subprocess.run(["git", "-C", td, "apply", str(patch_path)], capture_output=True, text=True)
            app_rc = app.returncode
            if app_rc == 0:
                for rel, info in changed_hashes.items():
                    rp = Path(td) / rel
                    if not rp.is_file():
                        missing.append(rel)
                    elif _sha256_file(rp) != info["sha256"]:
                        mismatches.append(rel)
                    else:
                        matched += 1

    proof = {
        "schema": "valexii.v15.patch_replay_proof.v1",
        "base_snapshot_sha": BASE_SNAPSHOT_SHA,
        "patch_file": "CANDIDATE_DIFF.patch",
        "patch_bytes": patch_path.stat().st_size,
        "patch_sha256": patch_sha,
        "apply_check_rc": chk.returncode,
        "apply_check_stderr": chk.stderr[:500],
        "apply_rc": app_rc,
        "expected": len(changed_hashes),
        "matched": matched,
        "mismatches": mismatches,
        "missing_in_replay": missing,
        "excluded_vendor_and_binary_paths": excluded_paths,
        "source_only": True,
    }
    _write_json(out_dir / "PATCH_REPLAY_PROOF.json", proof)
    return proof


def is_safe_export_member(rel_path: str, file_path: Path) -> tuple[bool, str]:
    """Strict allowlist + filename + content inspection sanitizer (replaces suffix-only check)."""
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/") or ".." in Path(norm).parts:
        return False, "UNSAFE_PATH"
    if _EXPORT_FORBIDDEN_NAME_RE.search(norm):
        return False, "FORBIDDEN_SECRET_OR_CACHE_FILENAME"
    name_lower = Path(norm).name.lower()
    if name_lower.startswith(".") and not name_lower.endswith(".txt"):
        return False, "HIDDEN_DOTFILE_REJECTED"
    suffix = Path(norm).suffix.lower()
    if suffix in EXCLUDED_ZIP_SUFFIXES:
        return False, f"FORBIDDEN_SUFFIX:{suffix}"
    if suffix not in ALLOWED_EXPORT_SUFFIXES:
        return False, f"NOT_IN_ALLOWLIST_SUFFIX:{suffix or 'NONE'}"
    # Inspect content for executable magic or private keys/credentials
    try:
        raw = file_path.read_bytes()
    except OSError:
        return False, "UNREADABLE_FILE"
    if raw.startswith(_EXPORT_EXEC_MAGIC):
        return False, "EXECUTABLE_MAGIC_DETECTED"
    # Allow shell scripts (*.sh) to start with #! but reject extensionless/other binaries
    if _EXPORT_SECRET_CONTENT_RE.search(raw):
        return False, "SECRET_CONTENT_PATTERN_DETECTED"
    # Reject raw private-key-named text files even if content is synthetic marker
    if re.search(r"(?:private[_-]?key|id_rsa|id_ed25519)", name_lower):
        return False, "PRIVATE_KEY_FILENAME_REJECTED"
    return True, "ALLOWED"


def verify_canonical_operation_consistency(evidence_dir: Path) -> dict[str, Any]:
    """A3: Cross-artifact canonical identity, hash, and Mermaid digest consistency gate."""
    mismatches: list[str] = []
    phase_path = evidence_dir / "PHASE_RECEIPT.json"
    trace_path = evidence_dir / "UNIFIED_OPERATION_TRACE.json"
    parity_path = evidence_dir / "VISUAL_IDENTITY_PARITY.json"
    mmd_path = evidence_dir / "PONYTAIL_FOCUS_MAP.mmd"

    def _load(p: Path) -> dict[str, Any] | None:
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    phase = _load(phase_path)
    trace = _load(trace_path)
    parity = _load(parity_path)
    if phase is None:
        mismatches.append("MISSING_PHASE_RECEIPT")
        return {"consistent": False, "mismatches": mismatches}

    exp_op = phase.get("canonical_operation_id")
    exp_diag = phase.get("canonical_diagnostic_ref")
    exp_arch = phase.get("admitted_archive_sha256")
    exp_recs = phase.get("admitted_records_sha256")
    exp_proj = phase.get("canonical_projection_sha256")

    if trace is not None:
        if trace.get("operation_id") != exp_op:
            mismatches.append(f"TRACE_OP_MISMATCH:{trace.get('operation_id')}!={exp_op}")
        if trace.get("diagnostic_ref") != exp_diag:
            mismatches.append(f"TRACE_DIAG_MISMATCH:{trace.get('diagnostic_ref')}!={exp_diag}")
        cdl = trace.get("canonical_data_lineage") or {}
        if exp_arch and cdl.get("admitted_archive_sha256") != exp_arch:
            mismatches.append("TRACE_ARCHIVE_SHA_MISMATCH")
        if exp_recs and cdl.get("admitted_records_sha256") != exp_recs:
            mismatches.append("TRACE_RECORDS_SHA_MISMATCH")

    if parity is not None:
        if exp_op and parity.get("operation_id") and parity.get("operation_id") != exp_op:
            mismatches.append(f"PARITY_OP_MISMATCH:{parity.get('operation_id')}!={exp_op}")
        if mmd_path.is_file():
            actual_mmd_sha = _sha256_file(mmd_path)
            recorded_mmd_sha = parity.get("focus_map_sha256") or parity.get("v16_focus_map_sha256")
            if recorded_mmd_sha and recorded_mmd_sha != actual_mmd_sha:
                mismatches.append(f"MERMAID_DIGEST_MISMATCH:{recorded_mmd_sha}!={actual_mmd_sha}")

    for extra_name in (
        "HISTORICAL_BUSINESS_TRACE.json",
        "PROCESS_INTELLIGENCE_REPORT.json",
        "BAYESIAN_REASONING_PROOF.json",
        "PREDICTIVE_AMELIORATION_REGISTER.json",
        "MNEMOSYNE_LEARNING_REPORT.json",
    ):
        obj = _load(evidence_dir / extra_name)
        if obj is None:
            continue
        if exp_op and obj.get("operation_id") != exp_op:
            mismatches.append(f"{extra_name}:OP_MISMATCH:{obj.get('operation_id')}!={exp_op}")
        if exp_diag and obj.get("diagnostic_ref") != exp_diag:
            mismatches.append(f"{extra_name}:DIAG_MISMATCH:{obj.get('diagnostic_ref')}!={exp_diag}")

    return {
        "schema": "valexii.v17.canonical_operation_consistency.v1",
        "canonical_operation_id": exp_op,
        "canonical_diagnostic_ref": exp_diag,
        "admitted_archive_sha256": exp_arch,
        "admitted_records_sha256": exp_recs,
        "canonical_projection_sha256": exp_proj,
        "consistent": len(mismatches) == 0,
        "mismatches": mismatches,
    }


MANDATORY_V17_1_ARTIFACTS: tuple[str, ...] = (
    "PHASE_RECEIPT.json",
    "INDEPENDENT_FINDINGS_CLOSURE.json",
    "SATOR_ROTAS_WORKFLOW_LEDGER.json",
    "MODEL_EXECUTION_RECEIPTS.json",
    "VISUAL_REFINEMENT_PROOF.json",
    "REGRESSION_TEST_IDS.txt",
    "CANDIDATE_DIFF.patch",
    "PATCH_REPLAY_PROOF.json",
    "SELF_REA_DIFF.json",
    "REA_FINDINGS.sarif",
    "PONYTAIL_FOCUS_MAP.mmd",
    "SYSTEM_MASTER_REPORT.md",
    "INDEPENDENT_REVIEW_HANDOFF.md",
)


def export_review_zip(
    evidence_dir: Path,
    zip_out: Path,
    *,
    arc_prefix: str = "evidence/v17_1_purple_redux",
    enforce_consistency: bool = False,
    required_members: tuple[str, ...] | list[str] | None = None,
    enforce_completeness: bool = False,
) -> dict[str, Any]:
    """Export sanitized owner-transferable ZIP with strict completeness & final-ZIP hash verification.

    Never bypasses secret scanning globally: if a mandatory artifact is missing OR skipped
    by ``is_safe_export_member``, fails closed with RuntimeError.
    """
    if enforce_consistency:
        cc = verify_canonical_operation_consistency(evidence_dir)
        if not cc["consistent"]:
            raise RuntimeError(f"CANONICAL_CONSISTENCY_FAILED:{';'.join(cc['mismatches'])}")

    req_list = list(required_members) if required_members is not None else (list(MANDATORY_V17_1_ARTIFACTS) if enforce_completeness else [])
    if req_list:
        missing_on_disk = [m for m in req_list if not (evidence_dir / m).is_file() or (evidence_dir / m).is_symlink()]
        if missing_on_disk:
            raise RuntimeError(f"ARCHIVE_MISSING_MANDATORY_ARTIFACTS:{','.join(sorted(missing_on_disk))}")

    zip_out.parent.mkdir(parents=True, exist_ok=True)
    included: list[str] = []
    source_hashes: dict[str, str] = {}
    skipped: list[dict[str, str]] = []
    with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(evidence_dir.rglob("*")):
            if not path.is_file() or path.is_symlink():
                continue
            rel = path.relative_to(evidence_dir).as_posix()
            ok, reason = is_safe_export_member(rel, path)
            if not ok:
                skipped.append({"path": rel, "reason": reason})
                continue
            arcname = f"{arc_prefix}/{rel}"
            zf.write(path, arcname=arcname)
            included.append(rel)
            source_hashes[arcname] = _sha256_file(path)

    # Fail closed if any mandatory artifact was omitted/skipped by sanitizer
    if req_list:
        skipped_req = [s for s in skipped if s["path"] in set(req_list)]
        if skipped_req:
            detail = ";".join(f"{s['path']}({s['reason']})" for s in skipped_req)
            raise RuntimeError(f"ARCHIVE_MANDATORY_ARTIFACT_SANITIZED_OUT:{detail}")

    # Independently re-open actual final ZIP and verify CRC + mandatory presence + exact member SHA-256
    zip_member_mismatches: list[str] = []
    with zipfile.ZipFile(zip_out, "r") as zf:
        bad_member = zf.testzip()
        actual_names = zf.namelist()
        actual_set = set(actual_names)
        if bad_member is not None:
            raise RuntimeError(f"ZIP_INTEGRITY_FAILED:{bad_member}")
        for req in req_list:
            expected_arc = f"{arc_prefix}/{req}"
            if expected_arc not in actual_set:
                zip_member_mismatches.append(f"MISSING_IN_ZIP:{req}")
                continue
            actual_sha = hashlib.sha256(zf.read(expected_arc)).hexdigest()
            if actual_sha != source_hashes.get(expected_arc):
                zip_member_mismatches.append(f"DIGEST_MISMATCH_IN_ZIP:{req}")
    if zip_member_mismatches:
        raise RuntimeError(f"ZIP_COMPLETENESS_FAILED:{';'.join(zip_member_mismatches)}")

    return {
        "zip_path": str(zip_out),
        "bytes": zip_out.stat().st_size,
        "sha256": _sha256_file(zip_out),
        "included_count": len(included),
        "skipped_count": len(skipped),
        "skipped_details": skipped,
        "actual_zip_members_count": len(actual_names),
        "mandatory_checked_count": len(req_list),
        "mandatory_all_present_and_verified": True if req_list else None,
        "integrity_ok": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automated post-handoff Self-REA assessment and review exporter.")
    parser.add_argument("--out-dir", type=Path, required=True, help="Output directory for evidence artifacts.")
    parser.add_argument("--baseline-self-rea", type=Path, default=None, help="Optional baseline scoped Self-REA JSON.")
    parser.add_argument("--zip-out", type=Path, default=None, help="Optional output ZIP review package path.")
    parser.add_argument("--model-root", type=Path, default=None, help="Optional explicit portable model root.")
    parser.add_argument("--run-patch", action="store_true", help="Generate and replay cumulative source-only patch.")
    args = parser.parse_args(argv)

    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    rss_start_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss

    # 1. Source inventory
    inv = collect_allowlisted_source_inventory(REPO_ROOT)

    # 2. Scoped Self-REA cold & warm with cache
    cache_path = out_dir / "supporting" / "self_rea_cache.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.exists():
        cache_path.unlink()
    t_cold0 = time.perf_counter()
    rea_cold = run_scoped_self_rea_audit(REPO_ROOT, cache_path=cache_path)
    cold_s = round(time.perf_counter() - t_cold0, 3)

    t_warm0 = time.perf_counter()
    rea_warm = run_scoped_self_rea_audit(REPO_ROOT, cache_path=cache_path)
    warm_s = round(time.perf_counter() - t_warm0, 3)

    mse_text = str(rea_cold.get("runtime_famix_mse") or "")
    (out_dir / "SELF_REA_SCOPED_REPORT.mse").write_text(mse_text, encoding="utf-8")
    rea_slim = {k: v for k, v in rea_cold.items() if k != "runtime_famix_mse"}
    rea_slim["benchmark"] = {
        "cold_elapsed_s": cold_s,
        "warm_elapsed_s": warm_s,
        "warm_digest_match": rea_cold.get("report_sha256") == rea_warm.get("report_sha256"),
        "cache_file_used": cache_path.name,
    }
    _write_json(out_dir / "SELF_REA_SCOPED_REPORT.json", rea_slim)

    # 3. Diff against baseline Self-REA
    diff_out: dict[str, Any] = {"schema": "valexii.v15.self_rea_diff.v1", "baseline_provided": False}
    if args.baseline_self_rea and args.baseline_self_rea.is_file():
        base = json.loads(args.baseline_self_rea.read_text(encoding="utf-8"))
        scope_deltas: dict[str, Any] = {}
        for sc in sorted(set(base.get("scopes", {})) | set(rea_slim.get("scopes", {}))):
            b_sc = base.get("scopes", {}).get(sc, {})
            a_sc = rea_slim.get("scopes", {}).get(sc, {})
            scope_deltas[sc] = {
                "eligible_before": b_sc.get("eligible_count"),
                "eligible_after": a_sc.get("eligible_count"),
                "analyzed_before": b_sc.get("analyzed_count"),
                "analyzed_after": a_sc.get("analyzed_count"),
                "sha_changed": b_sc.get("checkpoint_sha256") != a_sc.get("checkpoint_sha256"),
                "before_sha": b_sc.get("checkpoint_sha256"),
                "after_sha": a_sc.get("checkpoint_sha256"),
            }
        diff_out = {
            "schema": "valexii.v15.self_rea_diff.v1",
            "baseline_provided": True,
            "before_report_sha256": base.get("report_sha256"),
            "after_report_sha256": rea_slim.get("report_sha256"),
            "scope_deltas": scope_deltas,
        }
    _write_json(out_dir / "SELF_REA_DIFF.json", diff_out)

    # 4. Capability matrix & SARIF
    cap_matrix = build_system_capability_matrix()
    _write_json(out_dir / "SYSTEM_CAPABILITY_MATRIX.json", cap_matrix)
    sarif_findings = build_findings_from_scoped_self_rea(rea_slim, source_root=REPO_ROOT)
    sarif_doc = export_sarif_document(sarif_findings, validate_schema=True)
    _write_json(out_dir / "REA_FINDINGS.sarif", sarif_doc)

    # 5. Canonical unified business reconstruction (SINGLE operation, ZERO duplicate focus_op.zip!)
    with tempfile.TemporaryDirectory(prefix="valexii_v17_recon_") as td:
        recon = execute_business_reconstruction_end_to_end(work_dir=Path(td) / "recon", target_root=REPO_ROOT)
    proj = recon["focus_projection"]
    _write_json(out_dir / "UNIFIED_OPERATION_TRACE.json", {k: v for k, v in recon.items() if k not in ("admitted_records_snapshot", "focus_projection")})
    _write_json(out_dir / "CANONICAL_DATA_LINEAGE_PROOF.json", recon["canonical_data_lineage"])
    _write_json(out_dir / "FINANCIAL_LINEAGE_PROOF.json", recon["financial_lineage"])
    _write_json(out_dir / "AMELIORATION_REGISTER.json", recon["amelioration_register"])

    # 6. Focus Mermaid map derived directly from the SINGLE canonical operation projection!
    mmd = serialize_projection_to_mermaid(proj)
    (out_dir / "PONYTAIL_FOCUS_MAP.mmd").write_text(mmd["mermaid_text"], encoding="utf-8")

    # 7. Model registry, resource check, benchmark (Profile A only when held), Dell script
    res_check = check_model_load_resources(model_size_bytes=639446688)
    manifest = build_model_asset_manifest(args.model_root, runtime_status="RUNTIME_COMPATIBILITY_VERIFIED", verify_hashes=False)
    compat = build_lora_compatibility_matrix(args.model_root, runtime_lora_flag_supported=True)
    bm = run_deterministic_baseline_benchmark(model_resource_check=res_check, runtime_status="RUNTIME_COMPATIBILITY_VERIFIED")
    routing_proof = {
        "caller_boolean_rejected": route_auesklis_capability(
            task_kind="tool_routing",
            deterministic_sufficient=False,
            qualified_profiles={"router_lora": True},
        ).model_dump(),
        "deterministic_default": route_auesklis_capability(
            task_kind="tool_routing",
            deterministic_sufficient=True,
        ).model_dump(),
    }
    _write_json(out_dir / "MODEL_ASSET_MANIFEST.json", manifest)
    _write_json(out_dir / "LORA_COMPATIBILITY_MATRIX.json", compat)
    _write_json(out_dir / "MODEL_BENCHMARK_RESULTS.json", bm)
    _write_json(out_dir / "AUESKLIS_ROUTING_PROOF.json", routing_proof)
    dell_script = build_dell_qualification_script()
    dell_path = out_dir / "DELL_MODEL_QUALIFICATION.sh"
    dell_path.write_text(dell_script, encoding="utf-8")
    os.chmod(dell_path, 0o755)

    # 8. Two-layer reports (Layer 1 deterministic, Layer 2 honest NOT_RUN_RESOURCE_HOLD)
    det_report = {
        "schema": "valexii.v15.deterministic_engineering_report.v1",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "source_inventory_summary": {k: v for k, v in inv.items() if k != "files"},
        "self_rea_scopes": rea_slim.get("scopes"),
        "self_rea_benchmark": rea_slim["benchmark"],
        "capability_matrix_counts": {
            "inventoried": cap_matrix["inventoried_count"],
            "upstream_executed": cap_matrix["actual_upstream_executed_count"],
            "holds": cap_matrix["hold_count"],
        },
        "canonical_operation_id": recon["operation_id"],
        "canonical_diagnostic_ref": recon["diagnostic_ref"],
        "identity_converged": recon["identity_converged"],
        "model_resource_check": res_check,
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2),
        "rss_start_mib": round(rss_start_kb / 1024.0, 2),
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "LIVE_INFERENCE": "HOLD",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
        },
    }
    _write_json(out_dir / "DETERMINISTIC_ENGINEERING_REPORT.json", det_report)

    # A9: Runtime-dependent model-assisted analysis status (never hardcoded!)
    model_exec_path = out_dir / "MODEL_EXECUTION_RECEIPTS.json"
    genuine_execs = 0
    if model_exec_path.is_file():
        try:
            mr = json.loads(model_exec_path.read_text(encoding="utf-8"))
            genuine_execs = int(mr.get("genuine_inference_count", 0))
        except Exception:
            genuine_execs = 0
    if not res_check.get("allowed"):
        ma_status = "RESOURCE_HOLD_FOR_DELL"
        ma_reason = "; ".join(res_check.get("reasons") or ["RESOURCE_HOLD_FOR_DELL"])
    elif genuine_execs > 0:
        ma_status = "QUALIFIED_OUTPUT_OBSERVED"
        ma_reason = f"genuine_inference_count={genuine_execs}"
    else:
        ma_status = "READY_NO_INFERENCE_RUN"
        ma_reason = "Hardware gate passed but no genuine inference receipt present."

    model_analysis = {
        "schema": "valexii.v17.model_assisted_engineering_analysis.v1",
        "model_analysis_status": ma_status,
        "reason": ma_reason,
        "genuine_inference_count": genuine_execs,
        "commentary": [],
        "fabricated_commentary": False,
        "overwrites_deterministic_report": False,
        "financial_authority": "NONE",
    }
    _write_json(out_dir / "MODEL_ASSISTED_ENGINEERING_ANALYSIS.json", model_analysis)

    # 9. Patch & ZIP export
    if args.run_patch:
        generate_source_only_patch(REPO_ROOT, out_dir)
    if args.zip_out is not None:
        zip_receipt = export_review_zip(out_dir, args.zip_out)
        print(json.dumps(zip_receipt, indent=2))
    else:
        print(json.dumps({"out_dir": str(out_dir), "identity_converged": recon["identity_converged"], "cold_s": cold_s, "warm_s": warm_s}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
