"""Resource-bounded, deterministic, resumable Self-REA scanner (audit layer).

Addresses the single-shot 48-module cap in ``aurex/sax_os_rea_engine.py``
WITHOUT removing resource controls. Scans in bounded chunks (``chunk_size <= 48``),
enforces explicit byte/time/RAM budgets, persists tamper-evident checkpoints,
resolves cross-chunk dependencies deterministically, accounts for every
discovered/scanned/unscanned module, and never interprets unscanned entities
as removed.

100% Python stdlib. Strictly read-only against the scanned target root.
Zero source-code text emitted, zero secrets, zero binary execution.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import tempfile
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aurex.sax_os_rea_engine import (
    AMELIORATION_BUCKETS,
    FAMIX_ENTITY_TYPES,
    FAMIX_RELATION_TYPES,
    GOVERNANCE_LOCKS,
    HOLD_INHIBITORS,
    MAX_SELF_REA_MODULES,
    SELF_REA_FAMIX_SCHEMA,
    _CONTRACT_NAME_SUFFIXES,
    _classify_module_amelioration,
    _classify_self_rea_layer,
    _detect_duplicate_candidates,
    _SKIP_DIRS,
    _SKIP_SUFFIXES,
    canonical_digest,
    export_famix_mse,
    parse_famix_mse,
    sha256_bytes,
)

SELF_REA_CHECKPOINT_SCHEMA = "valexii.audit.self_rea_checkpoint.v2"
SELF_REA_RESUMABLE_EXPORT_SCHEMA = "valexii.audit.self_rea_resumable_export.v2"
APPROVED_MODULE_MANIFEST_SCHEMA = "valexii.audit.approved_module_manifest.v1"
DEFAULT_APPROVED_MODULE_MANIFEST_PATH = Path("docs") / "AUREX_APPROVED_MODULE_MANIFEST.json"

DEFAULT_MAX_TOTAL_MODULES = 512
DEFAULT_MAX_BYTES_TOTAL = 16 * 1024 * 1024
DEFAULT_MAX_ELAPSED_MS = 30_000
DEFAULT_MIN_AVAIL_RAM_MIB = 128
MAX_ALLOWED_BYTES_PER_FILE = 1 * 1024 * 1024
DEFAULT_MAX_ENTITIES_PER_KIND = 512
DEFAULT_VISUAL_CLASS_CAP = 6
DEFAULT_VISUAL_FUNCTION_CAP = 8
DEFAULT_VISUAL_IMPORT_CAP = 8
DEFAULT_VISUAL_CONTRACT_CAP = 6


class SelfREAScanError(ValueError):
    """Stable machine-readable error raised by the resumable Self-REA scanner."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class SelfREAResourceBudget:
    """Explicit resource controls governing resumable Self-REA execution."""

    chunk_size: int = MAX_SELF_REA_MODULES
    max_total_modules: int = DEFAULT_MAX_TOTAL_MODULES
    max_bytes_total: int = DEFAULT_MAX_BYTES_TOTAL
    max_elapsed_ms: int = DEFAULT_MAX_ELAPSED_MS
    min_avail_ram_mib: int = DEFAULT_MIN_AVAIL_RAM_MIB
    max_bytes_per_file: int = MAX_ALLOWED_BYTES_PER_FILE
    max_entities_per_kind: int = DEFAULT_MAX_ENTITIES_PER_KIND

    def __post_init__(self) -> None:
        for name, val, lo, hi in (
            ("chunk_size", self.chunk_size, 1, MAX_SELF_REA_MODULES),
            ("max_total_modules", self.max_total_modules, 1, 10_000),
            ("max_bytes_total", self.max_bytes_total, 1024, 256 * 1024 * 1024),
            ("max_elapsed_ms", self.max_elapsed_ms, 100, 300_000),
            ("min_avail_ram_mib", self.min_avail_ram_mib, 0, 16_384),
            ("max_bytes_per_file", self.max_bytes_per_file, 1024, 16 * 1024 * 1024),
            ("max_entities_per_kind", self.max_entities_per_kind, 1, 4096),
        ):
            if isinstance(val, bool) or not isinstance(val, int) or val < lo or val > hi:
                raise SelfREAScanError(
                    "INVALID_RESOURCE_BUDGET",
                    f"{name} must be an int in [{lo}, {hi}], got {val!r}",
                )

    def to_dict(self) -> dict[str, int]:
        return {
            "chunk_size": self.chunk_size,
            "max_total_modules": self.max_total_modules,
            "max_bytes_total": self.max_bytes_total,
            "max_elapsed_ms": self.max_elapsed_ms,
            "min_avail_ram_mib": self.min_avail_ram_mib,
            "max_bytes_per_file": self.max_bytes_per_file,
            "max_entities_per_kind": self.max_entities_per_kind,
        }


def _analyze_python_module_bounded_complete(
    rel_posix: str,
    raw_bytes: bytes,
    *,
    max_entities_per_kind: int = DEFAULT_MAX_ENTITIES_PER_KIND,
    max_bytes_per_file: int = MAX_ALLOWED_BYTES_PER_FILE,
) -> dict[str, Any]:
    """Bounded complete AST extraction separating extraction guards from UI display slices.

    Preserves all classes, functions, imports, contracts, and call targets up to
    ``max_entities_per_kind`` per category and explicitly records truncation if
    a safety bound is reached. Zero execution, zero source-code text emitted.
    """
    file_hash = sha256_bytes(raw_bytes)
    parent_posix = Path(rel_posix).parent.as_posix()
    base: dict[str, Any] = {
        "rel_path": rel_posix,
        "module_name": rel_posix[:-3].replace("/", ".") if rel_posix.endswith(".py") else rel_posix.replace("/", "."),
        "namespace": parent_posix.replace("/", ".") if parent_posix != "." else "root",
        "layer": _classify_self_rea_layer(rel_posix),
        "file_sha256": file_hash,
        "byte_size": len(raw_bytes),
        "line_count": 0,
        "parse_status": "PARSED_AST_OBSERVED",
        "has_docstring": False,
        "classes": [],
        "functions": [],
        "imports": [],
        "contracts": [],
        "inhibitor_refs": [],
        "call_targets": [],
        "extraction_truncated": False,
        "omitted_counts": {"classes": 0, "functions": 0, "imports": 0, "contracts": 0, "call_targets": 0},
    }
    if len(raw_bytes) > max_bytes_per_file:
        base["parse_status"] = "OVERSIZED_SKIPPED_HOLD"
        return base
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        base["parse_status"] = "NON_UTF8_HOLD"
        return base

    base["line_count"] = text.count("\n") + (1 if text else 0)
    try:
        tree = ast.parse(text, filename=rel_posix)
    except SyntaxError:
        base["parse_status"] = "SYNTAX_ERROR_HOLD"
        return base

    base["has_docstring"] = ast.get_docstring(tree) is not None

    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    contracts: list[dict[str, Any]] = []
    imports_set: set[str] = set()
    inhibitor_refs: set[str] = set()
    call_targets: set[str] = set()

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [
                child.name
                for child in node.body
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            bases = [
                ast.unparse(b)[:48] if hasattr(ast, "unparse") else type(b).__name__
                for b in node.bases[:4]
            ]
            classes.append(
                {
                    "name": node.name,
                    "lineno": int(node.lineno),
                    "method_count": len(methods),
                    "bases": bases,
                }
            )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(
                {
                    "name": node.name,
                    "lineno": int(node.lineno),
                    "is_async": isinstance(node, ast.AsyncFunctionDef),
                    "arg_count": len(node.args.args) + len(node.args.kwonlyargs),
                }
            )
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets: list[str] = []
            if isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        targets.append(tgt.id)
            elif isinstance(node.target, ast.Name):
                targets.append(node.target.id)
            for name in targets:
                if name.isupper() and (
                    name.endswith(_CONTRACT_NAME_SUFFIXES)
                    or name.startswith(("GOVERNANCE", "HOLD_", "ALLOWED_", "REQUIRED_", "MAX_"))
                ):
                    value_preview = ""
                    val_node = node.value
                    if isinstance(val_node, ast.Constant) and isinstance(val_node.value, (str, int, bool)):
                        value_preview = str(val_node.value)[:64]
                    elif isinstance(val_node, (ast.Tuple, ast.List, ast.Dict)):
                        value_preview = (
                            f"{type(val_node).__name__}("
                            f"{len(val_node.elts) if hasattr(val_node, 'elts') else len(val_node.keys)})"
                        )
                    contracts.append(
                        {
                            "name": name,
                            "lineno": int(node.lineno),
                            "value_preview": value_preview,
                        }
                    )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports_set.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports_set.add(node.module)
            for alias in node.names:
                if alias.name and alias.name != "*":
                    imports_set.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                call_targets.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                call_targets.add(node.func.attr)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            if val in HOLD_INHIBITORS or val in ("ADVISORY_ONLY", "PRODUCTION=HOLD", "FINANCIAL_AUTHORITY=NONE"):
                inhibitor_refs.add(val)

    classes.sort(key=lambda c: (c["name"], c["lineno"]))
    functions.sort(key=lambda f: (f["name"], f["lineno"]))
    contracts.sort(key=lambda c: (c["name"], c["lineno"]))
    imports_sorted = sorted(imports_set)
    calls_sorted = sorted(call_targets)
    inh_sorted = sorted(inhibitor_refs)

    cap = max_entities_per_kind
    omitted = {
        "classes": max(0, len(classes) - cap),
        "functions": max(0, len(functions) - cap),
        "imports": max(0, len(imports_sorted) - cap),
        "contracts": max(0, len(contracts) - cap),
        "call_targets": max(0, len(calls_sorted) - cap),
    }
    base["classes"] = classes[:cap]
    base["functions"] = functions[:cap]
    base["imports"] = imports_sorted[:cap]
    base["contracts"] = contracts[:cap]
    base["inhibitor_refs"] = inh_sorted[:cap]
    base["call_targets"] = calls_sorted[:cap]
    base["omitted_counts"] = omitted
    base["extraction_truncated"] = any(v > 0 for v in omitted.values())
    return base


def read_avail_ram_mib() -> int | None:
    """Read MemAvailable in MiB from /proc/meminfo without external dependencies."""
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None
    try:
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    return int(parts[1]) // 1024
    except OSError:
        return None
    return None


def stable_uid_sha256(entity_id: str) -> str:
    """Compute a chunk-order-independent SHA-256 identity for a FAMIX entity ID."""
    return hashlib.sha256(entity_id.encode("utf-8")).hexdigest()


def discover_self_rea_python_files(target_root: str | Path) -> dict[str, Any]:
    """Deterministically discover all non-symlink Python files under aurex/ (or root).

    Returns a sorted manifest whose ``discovery_manifest_sha256`` binds
    checkpoint continuation to the exact discovered file list.
    """
    root_path = Path(target_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise SelfREAScanError("INVALID_TARGET_ROOT", f"target_root must exist and be a directory: {target_root}")

    aurex_dir = root_path / "aurex"
    scan_root = aurex_dir if aurex_dir.is_dir() else root_path
    scope_label = "aurex" if aurex_dir.is_dir() else root_path.name

    entries_out: list[dict[str, Any]] = []
    skipped_symlinks = 0

    def _walk(current: Path) -> None:
        nonlocal skipped_symlinks
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        dirs: list[Path] = []
        files: list[Path] = []
        for child in children:
            if child.is_symlink():
                skipped_symlinks += 1
                continue
            if child.is_dir():
                if child.name in _SKIP_DIRS or child.name.endswith(_SKIP_SUFFIXES) or child.name.startswith("."):
                    continue
                dirs.append(child)
            elif child.is_file() and child.suffix.lower() == ".py":
                files.append(child)
        for fpath in files:
            rel_posix = fpath.relative_to(root_path).as_posix()
            try:
                byte_size = fpath.stat().st_size
            except OSError:
                continue
            entries_out.append({"rel_path": rel_posix, "byte_size": int(byte_size)})
        for dpath in dirs:
            _walk(dpath)

    _walk(scan_root)
    entries_out.sort(key=lambda item: item["rel_path"])

    manifest_core = {
        "target_name": root_path.name,
        "scope": scope_label,
        "total_discovered_modules": len(entries_out),
        "skipped_symlinks": skipped_symlinks,
        "files": entries_out,
    }
    return {
        **manifest_core,
        "discovery_manifest_sha256": canonical_digest(manifest_core),
    }


def verify_checkpoint(checkpoint: Mapping[str, Any]) -> None:
    """Validate structural integrity and deterministic hash seal of a checkpoint."""
    if not isinstance(checkpoint, Mapping):
        raise SelfREAScanError("INVALID_CHECKPOINT", "checkpoint must be a mapping")
    if checkpoint.get("schema") != SELF_REA_CHECKPOINT_SCHEMA:
        raise SelfREAScanError("INVALID_CHECKPOINT_SCHEMA", f"unexpected schema: {checkpoint.get('schema')!r}")
    expected = checkpoint.get("checkpoint_sha256")
    if not isinstance(expected, str) or len(expected) != 64:
        raise SelfREAScanError("INVALID_CHECKPOINT_DIGEST", "checkpoint_sha256 missing or malformed")
    core = {
        k: v
        for k, v in checkpoint.items()
        if k not in ("checkpoint_sha256", "runtime_telemetry")
    }
    actual = canonical_digest(core)
    if actual != expected:
        raise SelfREAScanError(
            "CHECKPOINT_TAMPER_DETECTED",
            f"checkpoint digest mismatch: expected {expected}, got {actual}",
        )


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".self_rea_ckpt_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True, allow_nan=False)
            fh.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _build_coverage_block(
    *,
    discovered_paths: Sequence[str],
    scanned_paths: Sequence[str],
    oversized_paths: Sequence[str],
    skipped_symlinks: int,
    stop_reason: str,
    batch_count: int,
    budget: SelfREAResourceBudget,
) -> dict[str, Any]:
    total = len(discovered_paths)
    scanned_set = set(scanned_paths)
    unscanned_paths = [p for p in discovered_paths if p not in scanned_set]
    scanned_count = len(scanned_set)
    unscanned_count = len(unscanned_paths)
    ratio = round((scanned_count / total), 6) if total > 0 else 1.0
    complete = unscanned_count == 0 and len(oversized_paths) == 0
    return {
        "total_discovered_modules": total,
        "scanned_modules": scanned_count,
        "unscanned_modules": unscanned_count,
        "oversized_skipped_modules": len(oversized_paths),
        "skipped_symlinks": skipped_symlinks,
        "coverage_ratio": ratio,
        "coverage_complete": complete,
        "scan_truncated": not complete,
        "stop_reason": stop_reason,
        "batch_count": batch_count,
        "resource_budget": budget.to_dict(),
        "unscanned_interpretation": "UNSCANNED_NOT_REMOVED",
        "unscanned_module_paths": unscanned_paths,
        "oversized_module_paths": list(oversized_paths),
    }


def scan_self_rea_chunk(
    target_root: str | Path,
    *,
    checkpoint: Mapping[str, Any] | None = None,
    budget: SelfREAResourceBudget | None = None,
    avail_ram_mib_override: int | None = None,
) -> dict[str, Any]:
    """Scan at most one resource-bounded chunk and return a sealed resumable checkpoint.

    Volatile runtime telemetry (``elapsed_ms``, ``avail_ram_mib``) is stored
    exclusively under ``runtime_telemetry`` outside ``checkpoint_sha256`` so
    identical inputs always yield byte-identical deterministic digests.
    """
    root_path = Path(target_root).resolve()
    active_budget = budget if budget is not None else SelfREAResourceBudget()
    discovery = discover_self_rea_python_files(root_path)
    discovered_entries: list[dict[str, Any]] = discovery["files"]
    discovered_paths = [e["rel_path"] for e in discovered_entries]
    total_discovered = len(discovered_paths)

    t0 = time.monotonic()
    avail_ram = avail_ram_mib_override if avail_ram_mib_override is not None else read_avail_ram_mib()

    if checkpoint is not None:
        verify_checkpoint(checkpoint)
        if checkpoint.get("discovery_manifest_sha256") != discovery["discovery_manifest_sha256"]:
            raise SelfREAScanError(
                "DISCOVERY_MANIFEST_DRIFT",
                "target tree changed since checkpoint was created; restart scan from cursor 0",
            )
        cursor = int(checkpoint["cursor_index"])
        bytes_scanned = int(checkpoint["bytes_scanned_total"])
        batch_count = int(checkpoint["batch_count"])
        modules_by_path: dict[str, dict[str, Any]] = {
            str(m["rel_path"]): dict(m) for m in checkpoint.get("modules", [])
        }
        oversized_paths: list[str] = list(checkpoint.get("oversized_module_paths", []))
    else:
        cursor = 0
        bytes_scanned = 0
        batch_count = 0
        modules_by_path = {}
        oversized_paths = []

    stop_reason = "COMPLETE" if cursor >= total_discovered else "CHUNK_COMPLETE"
    processed_this_chunk = 0
    bytes_this_chunk = 0

    if cursor < total_discovered:
        if avail_ram is not None and active_budget.min_avail_ram_mib > 0 and avail_ram < active_budget.min_avail_ram_mib:
            stop_reason = "LOW_RAM_HOLD"
        elif len(modules_by_path) >= active_budget.max_total_modules:
            stop_reason = "MAX_TOTAL_MODULES"
        else:
            batch_count += 1
            while cursor < total_discovered and processed_this_chunk < active_budget.chunk_size:
                if len(modules_by_path) >= active_budget.max_total_modules:
                    stop_reason = "MAX_TOTAL_MODULES"
                    break
                entry = discovered_entries[cursor]
                rel_posix = entry["rel_path"]
                est_size = int(entry["byte_size"])
                if est_size > active_budget.max_bytes_per_file:
                    oversized_paths.append(rel_posix)
                    cursor += 1
                    continue
                if bytes_scanned + est_size > active_budget.max_bytes_total:
                    stop_reason = "MAX_BYTES_TOTAL"
                    break
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                if processed_this_chunk > 0 and elapsed_ms >= active_budget.max_elapsed_ms:
                    stop_reason = "MAX_ELAPSED_MS"
                    break

                fpath = root_path / rel_posix
                if fpath.is_symlink() or not fpath.is_file():
                    cursor += 1
                    continue
                raw_bytes = fpath.read_bytes()
                if len(raw_bytes) > active_budget.max_bytes_per_file:
                    oversized_paths.append(rel_posix)
                    cursor += 1
                    continue
                if bytes_scanned + len(raw_bytes) > active_budget.max_bytes_total:
                    stop_reason = "MAX_BYTES_TOTAL"
                    break

                mod = _analyze_python_module_bounded_complete(
                    rel_posix,
                    raw_bytes,
                    max_entities_per_kind=active_budget.max_entities_per_kind,
                    max_bytes_per_file=active_budget.max_bytes_per_file,
                )
                mod["byte_size"] = len(raw_bytes)
                mod["stable_id"] = f"famix:mod:{rel_posix}"
                mod["uid_sha256"] = stable_uid_sha256(mod["stable_id"])
                modules_by_path[rel_posix] = mod

                bytes_scanned += len(raw_bytes)
                bytes_this_chunk += len(raw_bytes)
                processed_this_chunk += 1
                cursor += 1

            if cursor >= total_discovered:
                stop_reason = "COMPLETE"

    modules_sorted = [modules_by_path[p] for p in sorted(modules_by_path)]
    scanned_paths = [m["rel_path"] for m in modules_sorted]
    oversized_sorted = sorted(set(oversized_paths))
    next_rel_path = discovered_paths[cursor] if cursor < total_discovered else None

    coverage = _build_coverage_block(
        discovered_paths=discovered_paths,
        scanned_paths=scanned_paths,
        oversized_paths=oversized_sorted,
        skipped_symlinks=int(discovery["skipped_symlinks"]),
        stop_reason=stop_reason,
        batch_count=batch_count,
        budget=active_budget,
    )

    core: dict[str, Any] = {
        "schema": SELF_REA_CHECKPOINT_SCHEMA,
        "target_name": discovery["target_name"],
        "scope": discovery["scope"],
        "discovery_manifest_sha256": discovery["discovery_manifest_sha256"],
        "cursor_index": cursor,
        "next_rel_path": next_rel_path,
        "resume_safe": True,
        "bytes_scanned_total": bytes_scanned,
        "batch_count": batch_count,
        "stop_reason": stop_reason,
        "discovered_module_paths": discovered_paths,
        "scanned_module_paths": scanned_paths,
        "oversized_module_paths": oversized_sorted,
        "coverage": coverage,
        "modules": modules_sorted,
        "contains_source_text": False,
        "contains_secrets": False,
        "binary_execution_performed": False,
    }
    digest = canonical_digest(core)
    elapsed_total_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        **core,
        "checkpoint_sha256": digest,
        "runtime_telemetry": {
            "chunk_elapsed_ms": elapsed_total_ms,
            "chunk_modules_processed": processed_this_chunk,
            "chunk_bytes_processed": bytes_this_chunk,
            "avail_ram_mib_observed": avail_ram,
        },
    }


def _resolve_import_target(
    imp: str,
    *,
    src_mod: Mapping[str, Any],
    module_by_name: Mapping[str, Mapping[str, Any]],
    module_by_stem: Mapping[str, Mapping[str, Any]],
    scanned_package_names: frozenset[str],
    discovered_module_names: frozenset[str],
    discovered_package_names: frozenset[str],
) -> tuple[str | None, str]:
    """Classify an import string deterministically across all scanned/discovered modules."""
    if imp == src_mod["module_name"]:
        return None, "SELF_REFERENCE"
    if imp in module_by_name and module_by_name[imp]["rel_path"] != src_mod["rel_path"]:
        return str(module_by_name[imp]["rel_path"]), "RESOLVED_EXACT_MODULE"
    if imp in scanned_package_names:
        return None, "RESOLVED_PACKAGE_NAMESPACE"
    # Strip trailing symbol name (e.g. aurex.foo.Bar -> aurex.foo)
    if "." in imp:
        parent = imp.rsplit(".", 1)[0]
        if parent == src_mod["module_name"]:
            return None, "SELF_REFERENCE"
        if parent in module_by_name and module_by_name[parent]["rel_path"] != src_mod["rel_path"]:
            return str(module_by_name[parent]["rel_path"]), "RESOLVED_PARENT_MODULE"
        if parent in scanned_package_names:
            return None, "RESOLVED_PACKAGE_NAMESPACE"
        if parent in discovered_module_names or parent in discovered_package_names:
            return None, "UNSCANNED_INTERNAL_CANDIDATE"
    if imp in discovered_module_names or imp in discovered_package_names:
        return None, "UNSCANNED_INTERNAL_CANDIDATE"
    if imp.startswith("aurex."):
        return None, "MISSING_OR_EXCLUDED_INTERNAL_CANDIDATE"
    tail = imp.rsplit(".", 1)[-1]
    if tail in module_by_stem and module_by_stem[tail]["rel_path"] != src_mod["rel_path"]:
        return str(module_by_stem[tail]["rel_path"]), "RESOLVED_STEM_CANDIDATE"
    return None, "EXTERNAL_OR_STDLIB_OR_DYNAMIC"


def _package_prefixes_for_paths(paths: Sequence[str]) -> frozenset[str]:
    prefixes: set[str] = set()
    for rel_posix in paths:
        parts = rel_posix.split("/")[:-1]
        for idx in range(1, len(parts) + 1):
            prefixes.add(".".join(parts[:idx]))
    return frozenset(prefixes)


def _rel_path_to_module_name(rel_posix: str) -> str:
    stem_path = rel_posix[:-3] if rel_posix.endswith(".py") else rel_posix
    if stem_path.endswith("/__init__"):
        stem_path = stem_path[: -len("/__init__")]
    return stem_path.replace("/", ".")


def build_resumable_self_rea_export(
    checkpoint: Mapping[str, Any],
    *,
    verify_mse_roundtrip: bool = True,
) -> dict[str, Any]:
    """Build deterministic full-coverage FAMIX JSON + MSE export from a sealed checkpoint."""
    verify_checkpoint(checkpoint)
    analyzed_modules: list[dict[str, Any]] = sorted(
        (dict(m) for m in checkpoint.get("modules", [])),
        key=lambda m: str(m["rel_path"]),
    )
    coverage = dict(checkpoint["coverage"])
    discovered_paths: list[str] = list(checkpoint.get("discovered_module_paths", []))
    scanned_paths_list: list[str] = [str(m["rel_path"]) for m in analyzed_modules]
    discovered_module_names = frozenset(_rel_path_to_module_name(p) for p in discovered_paths)
    discovered_package_names = _package_prefixes_for_paths(discovered_paths)
    scanned_package_names = _package_prefixes_for_paths(scanned_paths_list)

    active_inhibitors: set[str] = {
        "HOLD",
        "INDEPENDENT_ACCEPTANCE_HOLD",
        "PRODUCTION_HOLD",
        "BINARY_EXECUTION_FORBIDDEN",
        "EXTERNAL_TOOL_NOT_EXECUTED",
    }
    if not coverage.get("coverage_complete"):
        active_inhibitors.add("PARTIAL_SCAN_COVERAGE_HOLD")
    for mod in analyzed_modules:
        if mod["parse_status"] != "PARSED_AST_OBSERVED":
            active_inhibitors.add("MISSING_EVIDENCE_HOLD")
    if not analyzed_modules:
        active_inhibitors.add("MISSING_EVIDENCE_HOLD")

    dup_stems, shared_fn_paths = _detect_duplicate_candidates(analyzed_modules)

    famix_entities: list[dict[str, Any]] = []
    famix_relations: list[dict[str, Any]] = []
    next_mse_id = 1

    def _add_entity(
        *,
        famix_type: str,
        entity_id: str,
        name: str,
        layer: str,
        observation_class: str = "OBSERVED_ARTIFACT",
        hold_state: str = "OBSERVED_ONLY",
        parent_mse_id: int | None = None,
        source_anchor: str = "",
        file_sha256: str = "",
    ) -> int:
        nonlocal next_mse_id
        mid = next_mse_id
        next_mse_id += 1
        famix_entities.append(
            {
                "mse_id": mid,
                "famix_type": famix_type,
                "entity_id": entity_id,
                "uid_sha256": stable_uid_sha256(entity_id),
                "name": name,
                "layer": layer,
                "observation_class": observation_class,
                "hold_state": hold_state,
                "parent_mse_id": parent_mse_id,
                "source_anchor": source_anchor,
                "file_sha256": file_sha256,
            }
        )
        return mid

    def _add_relation(
        *,
        famix_type: str,
        relation_id: str,
        source_mse_id: int,
        target_mse_id: int,
        amelioration_bucket: str = "",
        rationale: str = "",
        resolution_kind: str = "",
    ) -> int:
        nonlocal next_mse_id
        mid = next_mse_id
        next_mse_id += 1
        active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
        item: dict[str, Any] = {
            "mse_id": mid,
            "famix_type": famix_type,
            "relation_id": relation_id,
            "uid_sha256": stable_uid_sha256(relation_id),
            "source_mse_id": source_mse_id,
            "target_mse_id": target_mse_id,
            "observation_class": "CANDIDATE_HYPOTHESIS",
            "hold_state": "HOLD",
            "amelioration_bucket": amelioration_bucket,
            "rationale": rationale,
        }
        if resolution_kind:
            item["resolution_kind"] = resolution_kind
        famix_relations.append(item)
        return mid

    namespace_mse_ids: dict[str, int] = {}
    module_mse_ids: dict[str, int] = {}
    module_by_name: dict[str, dict[str, Any]] = {}
    module_by_stem: dict[str, dict[str, Any]] = {}
    symbol_mse_ids: dict[str, int] = {}
    module_buckets: dict[str, tuple[str, str]] = {}
    layer_counts: dict[str, int] = {}
    bucket_counts: dict[str, int] = {b: 0 for b in AMELIORATION_BUCKETS}

    for ns in sorted({m["namespace"] for m in analyzed_modules}):
        namespace_mse_ids[ns] = _add_entity(
            famix_type="FAMIX.Namespace",
            entity_id=f"famix:ns:{ns}",
            name=ns,
            layer=_classify_self_rea_layer(ns),
            source_anchor=ns.replace(".", "/"),
        )

    visual_presentation_summaries: dict[str, dict[str, Any]] = {}
    extraction_truncated_modules: list[str] = []
    total_omitted_entities = 0
    for mod in analyzed_modules:
        rel_path = mod["rel_path"]
        layer = mod["layer"]
        layer_counts[layer] = layer_counts.get(layer, 0) + 1
        ns_mid = namespace_mse_ids[mod["namespace"]]
        mod_hold = "OBSERVED_ONLY" if mod["parse_status"] == "PARSED_AST_OBSERVED" else "HOLD"
        mod_mid = _add_entity(
            famix_type="FAMIX.Module",
            entity_id=f"famix:mod:{rel_path}",
            name=mod["module_name"],
            layer=layer,
            hold_state=mod_hold,
            parent_mse_id=ns_mid,
            source_anchor=rel_path,
            file_sha256=mod["file_sha256"],
        )
        module_mse_ids[rel_path] = mod_mid
        module_by_name[mod["module_name"]] = mod
        stem = Path(rel_path).stem
        if stem not in module_by_stem:
            module_by_stem[stem] = mod

        if mod.get("extraction_truncated"):
            extraction_truncated_modules.append(rel_path)
            omitted_map = mod.get("omitted_counts", {})
            if isinstance(omitted_map, Mapping):
                total_omitted_entities += sum(int(v) for v in omitted_map.values())

        # Emit ALL bounded-extracted entities (no [:6]/[:8] slicing that displaces symbols on diff).
        # Separate visual presentation preview caps cleanly from extraction completeness.
        vis_cls_ids: list[str] = []
        vis_fn_ids: list[str] = []
        vis_imp_ids: list[str] = []
        vis_ctr_ids: list[str] = []

        for idx, cls in enumerate(mod["classes"]):
            eid = f"famix:cls:{rel_path}:{cls['name']}"
            cmid = _add_entity(
                famix_type="FAMIX.Class",
                entity_id=eid,
                name=cls["name"],
                layer=layer,
                parent_mse_id=mod_mid,
                source_anchor=f"{rel_path}:{cls['lineno']}",
                file_sha256=mod["file_sha256"],
            )
            symbol_mse_ids.setdefault(cls["name"], cmid)
            if idx < DEFAULT_VISUAL_CLASS_CAP:
                vis_cls_ids.append(eid)

        for idx, fn in enumerate(mod["functions"]):
            eid = f"famix:fn:{rel_path}:{fn['name']}"
            fmid = _add_entity(
                famix_type="FAMIX.Function",
                entity_id=eid,
                name=fn["name"],
                layer=layer,
                parent_mse_id=mod_mid,
                source_anchor=f"{rel_path}:{fn['lineno']}",
                file_sha256=mod["file_sha256"],
            )
            symbol_mse_ids.setdefault(fn["name"], fmid)
            if idx < DEFAULT_VISUAL_FUNCTION_CAP:
                vis_fn_ids.append(eid)

        for idx, imp in enumerate(mod["imports"]):
            eid = f"famix:imp:{rel_path}:{imp}"
            _add_entity(
                famix_type="FAMIX.Import",
                entity_id=eid,
                name=imp,
                layer=layer,
                parent_mse_id=mod_mid,
                source_anchor=rel_path,
                file_sha256=mod["file_sha256"],
            )
            if idx < DEFAULT_VISUAL_IMPORT_CAP:
                vis_imp_ids.append(eid)

        for idx, ctr in enumerate(mod["contracts"]):
            eid = f"famix:contract:{rel_path}:{ctr['name']}"
            _add_entity(
                famix_type="FAMIX.Contract",
                entity_id=eid,
                name=ctr["name"],
                layer="gate" if "HOLD" in ctr["name"] or "LOCK" in ctr["name"] else layer,
                hold_state="HOLD" if "HOLD" in ctr["name"] or "LOCK" in ctr["name"] else "OBSERVED_ONLY",
                parent_mse_id=mod_mid,
                source_anchor=f"{rel_path}:{ctr['lineno']}",
                file_sha256=mod["file_sha256"],
            )
            if idx < DEFAULT_VISUAL_CONTRACT_CAP:
                vis_ctr_ids.append(eid)

        visual_hidden = (
            max(0, len(mod["classes"]) - DEFAULT_VISUAL_CLASS_CAP)
            + max(0, len(mod["functions"]) - DEFAULT_VISUAL_FUNCTION_CAP)
            + max(0, len(mod["imports"]) - DEFAULT_VISUAL_IMPORT_CAP)
            + max(0, len(mod["contracts"]) - DEFAULT_VISUAL_CONTRACT_CAP)
        )
        visual_presentation_summaries[rel_path] = {
            "preview_class_ids": vis_cls_ids,
            "preview_function_ids": vis_fn_ids,
            "preview_import_ids": vis_imp_ids,
            "preview_contract_ids": vis_ctr_ids,
            "visual_truncated_count": visual_hidden,
            "extracted_counts": {
                "classes": len(mod["classes"]),
                "functions": len(mod["functions"]),
                "imports": len(mod["imports"]),
                "contracts": len(mod["contracts"]),
            },
        }

        bucket, rationale = _classify_module_amelioration(mod, dup_stems, shared_fn_paths)
        module_buckets[rel_path] = (bucket, rationale)
        bucket_counts[bucket] = bucket_counts.get(bucket, 0) + 1
        if bucket == "HOLD_MISSING_PROOF":
            active_inhibitors.add("MISSING_EVIDENCE_HOLD")

    inhibitor_mse_ids: dict[str, int] = {}
    for inh in sorted(active_inhibitors | {"UNQUALIFIED_HYPOTHESIS_HOLD"}):
        inhibitor_mse_ids[inh] = _add_entity(
            famix_type="FAMIX.Inhibitor",
            entity_id=f"famix:inhibitor:{inh}",
            name=inh,
            layer="gate",
            hold_state="HOLD",
            source_anchor="GOVERNANCE_LOCKS",
        )

    coupling_pairs_seen: set[tuple[str, str]] = set()
    resolution_counts: dict[str, int] = {
        "RESOLVED_EXACT_MODULE": 0,
        "RESOLVED_PARENT_MODULE": 0,
        "RESOLVED_PACKAGE_NAMESPACE": 0,
        "RESOLVED_STEM_CANDIDATE": 0,
        "SELF_REFERENCE": 0,
        "UNSCANNED_INTERNAL_CANDIDATE": 0,
        "MISSING_OR_EXCLUDED_INTERNAL_CANDIDATE": 0,
        "EXTERNAL_OR_STDLIB_OR_DYNAMIC": 0,
    }
    unresolved_internal: list[dict[str, str]] = []
    rel_counter = 0

    for mod in analyzed_modules:
        src_rel = mod["rel_path"]
        src_mid = module_mse_ids[src_rel]
        for imp in mod["imports"]:
            target_rel, res_kind = _resolve_import_target(
                imp,
                src_mod=mod,
                module_by_name=module_by_name,
                module_by_stem=module_by_stem,
                scanned_package_names=scanned_package_names,
                discovered_module_names=discovered_module_names,
                discovered_package_names=discovered_package_names,
            )
            resolution_counts[res_kind] = resolution_counts.get(res_kind, 0) + 1
            if target_rel is not None:
                pair = (src_rel, target_rel)
                if pair not in coupling_pairs_seen:
                    coupling_pairs_seen.add(pair)
                    rel_counter += 1
                    _add_relation(
                        famix_type="FAMIX.ImportCoupling",
                        relation_id=f"famix:rel:import:{src_rel}->{target_rel}",
                        source_mse_id=src_mid,
                        target_mse_id=module_mse_ids[target_rel],
                        rationale=f"Static import {mod['module_name']} -> {imp}",
                        resolution_kind=res_kind,
                    )
            elif res_kind in ("UNSCANNED_INTERNAL_CANDIDATE", "MISSING_OR_EXCLUDED_INTERNAL_CANDIDATE"):
                unresolved_internal.append(
                    {
                        "source_rel_path": src_rel,
                        "import_spec": imp,
                        "resolution_kind": res_kind,
                        "observation_class": "MISSING_EVIDENCE",
                    }
                )

        inv_added = 0
        for call_name in mod["call_targets"]:
            sym_mid = symbol_mse_ids.get(call_name)
            if sym_mid is not None and sym_mid != src_mid:
                rel_counter += 1
                inv_added += 1
                _add_relation(
                    famix_type="FAMIX.Invocation",
                    relation_id=f"famix:rel:call:{src_rel}:{call_name}",
                    source_mse_id=src_mid,
                    target_mse_id=sym_mid,
                    rationale=f"Static AST call-site candidate '{call_name}'",
                )
                if inv_added >= 3:
                    break

        bucket, rationale = module_buckets[src_rel]
        target_inh = inhibitor_mse_ids.get(
            "MISSING_EVIDENCE_HOLD" if bucket == "HOLD_MISSING_PROOF" else "HOLD",
            inhibitor_mse_ids["HOLD"],
        )
        rel_counter += 1
        _add_relation(
            famix_type="FAMIX.AmeliorationProposal",
            relation_id=f"famix:rel:amelioration:{src_rel}",
            source_mse_id=src_mid,
            target_mse_id=target_inh,
            amelioration_bucket=bucket,
            rationale=rationale,
        )

    famix_core = {
        "schema": SELF_REA_FAMIX_SCHEMA,
        "scope": checkpoint["scope"],
        "entity_types": list(FAMIX_ENTITY_TYPES),
        "relation_types": list(FAMIX_RELATION_TYPES),
        "amelioration_buckets": list(AMELIORATION_BUCKETS),
        "entity_count": len(famix_entities),
        "relation_count": len(famix_relations),
        "entities": famix_entities,
        "relations": famix_relations,
        "binary_execution_performed": False,
    }
    mse_export = export_famix_mse(famix_core)
    mse_roundtrip_ok = False
    if verify_mse_roundtrip:
        parsed = parse_famix_mse(mse_export)
        mse_roundtrip_ok = (
            int(parsed.get("entity_count", -1)) == len(famix_entities)
            and int(parsed.get("relation_count", -1)) == len(famix_relations)
        )

    famix_model = {
        **famix_core,
        "famix_sha256": canonical_digest(famix_core),
        "mse_export": mse_export,
        "mse_sha256": sha256_bytes(mse_export.encode("utf-8")),
        "mse_roundtrip_verified": mse_roundtrip_ok,
    }

    # Build lightweight stable entity index for diffing & MACRO/MESO/MICRO visualization
    entities_index = [
        {
            "id": e["entity_id"],
            "uid_sha256": e["uid_sha256"],
            "famix_type": e["famix_type"],
            "name": e["name"],
            "layer": e["layer"],
            "observation_class": e["observation_class"],
            "hold_state": e["hold_state"],
            "source_anchor": e["source_anchor"],
            "file_sha256": e["file_sha256"],
        }
        for e in famix_entities
    ]
    filaments_index = [
        {
            "from_id": famix_entities[r["source_mse_id"] - 1]["entity_id"],
            "to_id": famix_entities[r["target_mse_id"] - 1]["entity_id"],
            "famix_type": r["famix_type"],
            "observation_class": r["observation_class"],
            "hold_state": r["hold_state"],
            "amelioration_bucket": r["amelioration_bucket"],
            "resolution_kind": r.get("resolution_kind", ""),
        }
        for r in famix_relations
    ]

    export_core: dict[str, Any] = {
        "schema": SELF_REA_RESUMABLE_EXPORT_SCHEMA,
        "target_name": checkpoint["target_name"],
        "scan_scope": checkpoint["scope"],
        "scan_truncated": bool(coverage["scan_truncated"]),
        "checkpoint_sha256": checkpoint["checkpoint_sha256"],
        "discovery_manifest_sha256": checkpoint["discovery_manifest_sha256"],
        "coverage": coverage,
        "governance": dict(GOVERNANCE_LOCKS),
        "inhibitors": sorted(active_inhibitors | {"UNQUALIFIED_HYPOTHESIS_HOLD"}),
        "observation_separation": {
            "strict_separation": True,
            "observed_entity_count": len(famix_entities),
            "candidate_relation_count": len(famix_relations),
            "hypotheses_promoted_to_pass": 0,
        },
        "layer_module_counts": dict(sorted(layer_counts.items())),
        "amelioration_counts": bucket_counts,
        "dependency_resolution": {
            "counts": resolution_counts,
            "unique_module_coupling_edges": len(coupling_pairs_seen),
            "unresolved_internal_count": len(unresolved_internal),
            "unresolved_internal": sorted(
                unresolved_internal,
                key=lambda item: (item["source_rel_path"], item["import_spec"], item["resolution_kind"]),
            )[:128],
        },
        "entities": entities_index,
        "filaments": filaments_index,
        "extraction_completeness": {
            "per_module_display_slice_removed": True,
            "visual_presentation_separated": True,
            "extraction_truncated_module_count": len(extraction_truncated_modules),
            "extraction_truncated_module_paths": sorted(extraction_truncated_modules),
            "total_omitted_entities_by_safety_guard": total_omitted_entities,
        },
        "visual_presentation": {
            "presentation_caps": {
                "classes_per_module": DEFAULT_VISUAL_CLASS_CAP,
                "functions_per_module": DEFAULT_VISUAL_FUNCTION_CAP,
                "imports_per_module": DEFAULT_VISUAL_IMPORT_CAP,
                "contracts_per_module": DEFAULT_VISUAL_CONTRACT_CAP,
            },
            "modules_with_visual_preview_cap": sum(
                1 for v in visual_presentation_summaries.values() if v["visual_truncated_count"] > 0
            ),
            "total_visual_preview_hidden": sum(
                v["visual_truncated_count"] for v in visual_presentation_summaries.values()
            ),
            "note": "Visual preview limits affect UI density only; full bounded extraction is exported in entities and MSE.",
            "by_module": visual_presentation_summaries,
        },
        "famix_model": famix_model,
        "contains_source_text": False,
        "contains_secrets": False,
        "binary_execution_performed": False,
    }
    export_core["export_sha256"] = canonical_digest(export_core)
    return export_core


def run_resumable_self_rea_scan(
    target_root: str | Path,
    *,
    budget: SelfREAResourceBudget | None = None,
    max_chunks: int | None = None,
    checkpoint_path: str | Path | None = None,
    avail_ram_mib_override: int | None = None,
    verify_mse_roundtrip: bool = True,
) -> dict[str, Any]:
    """Run bounded resumable Self-REA chunks until complete, max_chunks, or resource stop."""
    active_budget = budget if budget is not None else SelfREAResourceBudget()
    ckpt_file = Path(checkpoint_path) if checkpoint_path is not None else None
    checkpoint: dict[str, Any] | None = None

    if ckpt_file is not None and ckpt_file.is_file():
        checkpoint = json.loads(ckpt_file.read_text(encoding="utf-8"))
        verify_checkpoint(checkpoint)

    t0 = time.monotonic()
    chunks_run = 0
    chunk_telemetry: list[dict[str, Any]] = []

    while True:
        if max_chunks is not None and chunks_run >= max_chunks:
            break
        checkpoint = scan_self_rea_chunk(
            target_root,
            checkpoint=checkpoint,
            budget=active_budget,
            avail_ram_mib_override=avail_ram_mib_override,
        )
        chunks_run += 1
        chunk_telemetry.append(dict(checkpoint.get("runtime_telemetry", {})))
        if ckpt_file is not None:
            _atomic_write_json(ckpt_file, checkpoint)
        stop = checkpoint["stop_reason"]
        if stop != "CHUNK_COMPLETE":
            break

    assert checkpoint is not None
    export = build_resumable_self_rea_export(
        checkpoint,
        verify_mse_roundtrip=verify_mse_roundtrip,
    )
    export["runtime_telemetry"] = {
        "total_elapsed_ms": round((time.monotonic() - t0) * 1000.0, 2),
        "chunks_executed_this_call": chunks_run,
        "chunk_telemetry": chunk_telemetry,
    }
    return export


def verify_with_treesitter_cache(
    target_root: str | Path,
    cache: Any | None = None,
    *,
    allow_ast_fallback: bool = True,
    max_files: int = DEFAULT_MAX_TOTAL_MODULES,
) -> dict[str, Any]:
    """Cross-verify discovered Python modules via Tree-sitter with incremental cache reuse.

    Leaves existing AST-based Self-REA exports intact while adding real upstream
    Tree-sitter syntax checks, stable entity IDs, cache invalidation, and explicit
    fallback reporting.
    """
    from aurex.audit_treesitter import IncrementalSyntaxCache, probe_treesitter_runtime

    root_path = Path(target_root).resolve()
    discovery = discover_self_rea_python_files(root_path)
    ts_cache = cache if cache is not None else IncrementalSyntaxCache()
    probe = probe_treesitter_runtime()

    events = {"HIT": 0, "MISS": 0, "INVALIDATED": 0}
    syntax_error_files: list[str] = []
    ast_fallback_files: list[str] = []
    ts_parsed = 0
    total_classes = 0
    total_functions = 0
    live_paths: list[str] = []

    for entry in discovery["files"][:max_files]:
        rel_posix = str(entry["rel_path"])
        fpath = root_path / rel_posix
        if fpath.is_symlink() or not fpath.is_file():
            continue
        live_paths.append(rel_posix)
        raw = fpath.read_bytes()
        facts, evt = ts_cache.get_or_extract(
            raw,
            rel_path=rel_posix,
            language="python",
            allow_ast_fallback=allow_ast_fallback,
        )
        events[evt] = events.get(evt, 0) + 1
        if facts.get("parser_backend") == "tree_sitter":
            ts_parsed += 1
        else:
            ast_fallback_files.append(rel_posix)
        if facts.get("has_error"):
            syntax_error_files.append(rel_posix)
        total_classes += len(facts.get("classes", []))
        total_functions += len(facts.get("functions", []))

    pruned = ts_cache.prune_missing(live_paths)
    sealed_cache = ts_cache.export_sealed()
    return {
        "schema": "valexii.audit.self_rea_treesitter_verification.v1",
        "runtime_probe": probe,
        "files_checked": len(live_paths),
        "files_parsed_treesitter": ts_parsed,
        "ast_fallback_files": ast_fallback_files,
        "syntax_error_files": syntax_error_files,
        "total_classes_observed": total_classes,
        "total_functions_observed": total_functions,
        "cache_events": events,
        "cache_stats": ts_cache.stats(),
        "pruned_stale_entries": pruned,
        "cache_sha256": sealed_cache["cache_sha256"],
        "contains_source_text": False,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


SELF_REA_SCOPED_REPORT_SCHEMA = "valexii.audit.self_rea_scoped_report.v1"
SELF_REA_SCOPES: tuple[str, ...] = ("runtime", "tests", "scripts", "frontend")
_FRONTEND_DIRS: tuple[str, ...] = ("demo", "dispater-web", "docs/surface")
_FRONTEND_SUFFIXES: frozenset[str] = frozenset({".html", ".js", ".ts", ".mjs", ".css"})


def _classify_frontend_language(suffix: str) -> str:
    return {
        ".html": "html",
        ".js": "javascript",
        ".mjs": "javascript",
        ".ts": "typescript",
        ".css": "css",
    }.get(suffix.lower(), "unknown")


def discover_self_rea_scope_files(
    target_root: str | Path,
    scope: str,
) -> dict[str, Any]:
    """Deterministically discover eligible and excluded files for one named Self-REA scope."""
    if scope not in SELF_REA_SCOPES:
        raise SelfREAScanError("INVALID_SCAN_SCOPE", f"scope must be one of {SELF_REA_SCOPES}, got {scope!r}")
    root_path = Path(target_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise SelfREAScanError("INVALID_TARGET_ROOT", f"target_root must exist and be a directory: {target_root}")

    if scope == "runtime":
        base = discover_self_rea_python_files(root_path)
        return {
            **base,
            "scope": "runtime",
            "source_dir": "aurex",
            "eligible_files": list(base["files"]),
            "excluded_files": [],
        }

    scan_dirs: list[Path]
    allowed_suffixes: frozenset[str]
    if scope == "tests":
        scan_dirs = [root_path / "tests"]
        allowed_suffixes = frozenset({".py"})
    elif scope == "scripts":
        scan_dirs = [root_path / "scripts"]
        allowed_suffixes = frozenset({".py"})
    else:
        scan_dirs = [root_path / rel for rel in _FRONTEND_DIRS]
        allowed_suffixes = _FRONTEND_SUFFIXES

    eligible: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    skipped_symlinks = 0

    def _walk_scope(current: Path) -> None:
        nonlocal skipped_symlinks
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        dirs: list[Path] = []
        for child in children:
            rel_posix = child.relative_to(root_path).as_posix()
            if child.is_symlink():
                skipped_symlinks += 1
                excluded.append({"rel_path": rel_posix, "reason": "SYMLINK_EXCLUDED"})
                continue
            if child.is_dir():
                if child.name in _SKIP_DIRS or child.name.endswith(_SKIP_SUFFIXES) or child.name.startswith("."):
                    excluded.append({"rel_path": rel_posix, "reason": "IGNORED_DIRECTORY"})
                    continue
                dirs.append(child)
            elif child.is_file():
                if child.suffix.lower() not in allowed_suffixes:
                    excluded.append({"rel_path": rel_posix, "reason": f"NON_SCOPE_SUFFIX:{child.suffix.lower() or 'none'}"})
                    continue
                try:
                    byte_size = int(child.stat().st_size)
                except OSError:
                    excluded.append({"rel_path": rel_posix, "reason": "STAT_FAILED"})
                    continue
                eligible.append({"rel_path": rel_posix, "byte_size": byte_size})
        for dpath in dirs:
            _walk_scope(dpath)

    for sdir in scan_dirs:
        if sdir.is_dir() and not sdir.is_symlink():
            _walk_scope(sdir)
        elif sdir.is_symlink():
            skipped_symlinks += 1
            excluded.append({"rel_path": sdir.relative_to(root_path).as_posix(), "reason": "SYMLINK_EXCLUDED"})

    eligible.sort(key=lambda item: item["rel_path"])
    excluded.sort(key=lambda item: item["rel_path"])
    manifest_core = {
        "target_name": root_path.name,
        "scope": scope,
        "total_discovered_modules": len(eligible),
        "skipped_symlinks": skipped_symlinks,
        "files": eligible,
    }
    return {
        **manifest_core,
        "eligible_files": eligible,
        "excluded_files": excluded,
        "discovery_manifest_sha256": canonical_digest(manifest_core),
    }


def _analyze_python_scope(
    root_path: Path,
    scope: str,
    discovery: Mapping[str, Any],
    budget: SelfREAResourceBudget,
    *,
    runtime_discovery: Mapping[str, Any] | None = None,
    module_cache: _ScopedModuleCache | None = None,
) -> dict[str, Any]:
    """Bounded AST analysis for non-runtime Python scopes (tests/, scripts/)."""
    eligible: list[dict[str, Any]] = list(discovery["eligible_files"])
    analyzed: list[dict[str, Any]] = []
    deferred: list[dict[str, str]] = []
    excluded: list[dict[str, str]] = list(discovery["excluded_files"])
    bytes_total = 0
    truncated = False
    t0 = time.monotonic()

    internal_mod_names = {
        entry["rel_path"][:-3].replace("/", "."): entry["rel_path"]
        for entry in eligible
        if entry["rel_path"].endswith(".py")
    }
    runtime_disc = runtime_discovery if runtime_discovery is not None else discover_self_rea_python_files(root_path)
    for rentry in runtime_disc["files"]:
        rp = rentry["rel_path"]
        if rp.endswith(".py"):
            internal_mod_names[rp[:-3].replace("/", ".")] = rp

    stable_entities: list[dict[str, Any]] = []
    observed_relations: list[dict[str, str]] = []
    inferred_relations: list[dict[str, str]] = []
    unresolved_refs: list[dict[str, str]] = []
    class_count = 0
    func_count = 0
    extraction_truncated_count = 0

    for entry in eligible:
        rel_posix = entry["rel_path"]
        if len(analyzed) >= budget.max_total_modules:
            deferred.append({"rel_path": rel_posix, "reason": "MAX_TOTAL_MODULES"})
            truncated = True
            continue
        est_size = int(entry["byte_size"])
        if est_size > budget.max_bytes_per_file:
            excluded.append({"rel_path": rel_posix, "reason": "OVERSIZED_FILE_HOLD"})
            continue
        if bytes_total + est_size > budget.max_bytes_total:
            deferred.append({"rel_path": rel_posix, "reason": "MAX_BYTES_TOTAL"})
            truncated = True
            continue
        if analyzed and (time.monotonic() - t0) * 1000.0 >= budget.max_elapsed_ms:
            deferred.append({"rel_path": rel_posix, "reason": "MAX_ELAPSED_MS"})
            truncated = True
            continue

        fpath = root_path / rel_posix
        if fpath.is_symlink() or not fpath.is_file():
            excluded.append({"rel_path": rel_posix, "reason": "SYMLINK_OR_MISSING"})
            continue
        raw = fpath.read_bytes()
        if module_cache is not None:
            mod = module_cache.get_or_analyze(
                rel_posix,
                raw,
                max_entities_per_kind=budget.max_entities_per_kind,
                max_bytes_per_file=budget.max_bytes_per_file,
            )
        else:
            mod = _analyze_python_module_bounded_complete(
                rel_posix,
                raw,
                max_entities_per_kind=budget.max_entities_per_kind,
                max_bytes_per_file=budget.max_bytes_per_file,
            )
        bytes_total += len(raw)
        analyzed.append(mod)
        if mod["extraction_truncated"]:
            extraction_truncated_count += 1
        class_count += len(mod["classes"])
        func_count += len(mod["functions"])
        mod_id = f"self_rea:{scope}:mod:{rel_posix}"
        stable_entities.append({"id": mod_id, "kind": "Module", "name": mod["module_name"], "file_sha256": mod["file_sha256"]})
        for imp in mod["imports"]:
            if imp in internal_mod_names:
                observed_relations.append({"from": mod_id, "to": internal_mod_names[imp], "kind": "EXACT_IMPORT"})
            elif imp.startswith(("aurex.", "tests.", "scripts.")):
                parent_mod = imp.rsplit(".", 1)[0]
                if parent_mod in internal_mod_names:
                    inferred_relations.append({"from": mod_id, "to": internal_mod_names[parent_mod], "kind": "PARENT_NAMESPACE_CANDIDATE"})
                else:
                    unresolved_refs.append({"from": mod_id, "target": imp, "kind": "UNRESOLVED_INTERNAL_CANDIDATE"})

    cov_ratio = round(len(analyzed) / len(eligible), 6) if eligible else 1.0
    scope_core = {
        "scope": scope,
        "parser_availability": {"python_ast": True, "tree_sitter": False},
        "eligible_count": len(eligible),
        "analyzed_count": len(analyzed),
        "deferred_count": len(deferred),
        "excluded_count": len(excluded),
        "class_count": class_count,
        "function_count": func_count,
        "extraction_truncated_modules": extraction_truncated_count,
        "scan_truncated": truncated,
        "unscanned_interpretation": "UNSCANNED_NOT_REMOVED",
        "coverage_ratio": cov_ratio,
        "discovery_manifest_sha256": discovery["discovery_manifest_sha256"],
        "entity_count": len(stable_entities),
        "observed_relation_count": len(observed_relations),
        "inferred_relation_count": len(inferred_relations),
        "unresolved_internal_ref_count": len(unresolved_refs),
        "entities": stable_entities,
        "deferred_files": deferred,
        "excluded_files": excluded,
        "unresolved_refs_sample": unresolved_refs[:50],
    }
    return {
        **scope_core,
        "checkpoint_sha256": canonical_digest(scope_core),
    }


def _analyze_frontend_scope(
    root_path: Path,
    discovery: Mapping[str, Any],
    budget: SelfREAResourceBudget,
) -> dict[str, Any]:
    """Bounded static metadata scan for authorized HTML/JS/TS/MJS/CSS assets."""
    import re as _re

    eligible: list[dict[str, Any]] = list(discovery["eligible_files"])
    excluded: list[dict[str, str]] = list(discovery["excluded_files"])
    deferred: list[dict[str, str]] = []
    entities: list[dict[str, Any]] = []
    observed_relations: list[dict[str, str]] = []
    inferred_relations: list[dict[str, str]] = []
    unresolved_refs: list[dict[str, str]] = []
    bytes_total = 0
    truncated = False

    ts_probe: dict[str, Any] = {"available": False}
    ts_extract = None
    try:
        from aurex.audit_treesitter import extract_syntax_facts, probe_treesitter_runtime

        ts_probe = probe_treesitter_runtime()
        ts_extract = extract_syntax_facts
    except Exception:
        pass

    api_route_re = _re.compile(r"/api/[a-z0-9_/-]+")
    script_src_re = _re.compile(r"""(?:src|href)=["']([^"']+)["']""", _re.IGNORECASE)
    import_re = _re.compile(r"""from\s+["']([^"']+)["']""")
    func_count = 0
    class_count = 0

    for entry in eligible:
        rel_posix = entry["rel_path"]
        est_size = int(entry["byte_size"])
        if len(entities) >= budget.max_total_modules:
            deferred.append({"rel_path": rel_posix, "reason": "MAX_TOTAL_MODULES"})
            truncated = True
            continue
        if est_size > budget.max_bytes_per_file:
            excluded.append({"rel_path": rel_posix, "reason": "OVERSIZED_FILE_HOLD"})
            continue
        if bytes_total + est_size > budget.max_bytes_total:
            deferred.append({"rel_path": rel_posix, "reason": "MAX_BYTES_TOTAL"})
            truncated = True
            continue
        fpath = root_path / rel_posix
        if fpath.is_symlink() or not fpath.is_file():
            excluded.append({"rel_path": rel_posix, "reason": "SYMLINK_OR_MISSING"})
            continue
        raw = fpath.read_bytes()
        bytes_total += len(raw)
        lang = _classify_frontend_language(fpath.suffix)
        text = raw.decode("utf-8", errors="replace")
        file_sha = sha256_bytes(raw)
        ent_id = f"self_rea:frontend:asset:{rel_posix}"
        parser_used = "stdlib_static_metadata"
        local_funcs = 0
        local_classes = 0
        if lang in {"javascript", "typescript"} and ts_extract is not None and ts_probe.get("grammars", {}).get(lang, {}).get("available"):
            facts = ts_extract(raw, rel_path=rel_posix, language=lang, allow_ast_fallback=False)
            parser_used = str(facts.get("parser_backend", parser_used))
            local_funcs = len(facts.get("functions", []))
            local_classes = len(facts.get("classes", []))
            func_count += local_funcs
            class_count += local_classes
        entities.append(
            {
                "id": ent_id,
                "kind": "FrontendAsset",
                "name": rel_posix,
                "language": lang,
                "parser_backend": parser_used,
                "file_sha256": file_sha,
                "byte_size": len(raw),
                "functions_observed": local_funcs,
                "classes_observed": local_classes,
            }
        )
        for route in sorted(set(api_route_re.findall(text))):
            inferred_relations.append({"from": ent_id, "to": route, "kind": "API_ROUTE_REFERENCE"})
        for ref in sorted(set(script_src_re.findall(text) + import_re.findall(text))):
            if ref.startswith(("http://", "https://")):
                unresolved_refs.append({"from": ent_id, "target": "EXTERNAL_URL_REDACTED", "kind": "EXTERNAL_REF"})
            elif ref.startswith(("./", "../", "/")):
                observed_relations.append({"from": ent_id, "to": ref[:128], "kind": "LOCAL_ASSET_REF"})

    cov_ratio = round(len(entities) / len(eligible), 6) if eligible else 1.0
    scope_core = {
        "scope": "frontend",
        "parser_availability": {
            "stdlib_static_metadata": True,
            "tree_sitter_javascript": bool(ts_probe.get("grammars", {}).get("javascript", {}).get("available")),
            "tree_sitter_typescript": bool(ts_probe.get("grammars", {}).get("typescript", {}).get("available")),
        },
        "eligible_count": len(eligible),
        "analyzed_count": len(entities),
        "deferred_count": len(deferred),
        "excluded_count": len(excluded),
        "class_count": class_count,
        "function_count": func_count,
        "extraction_truncated_modules": 0,
        "scan_truncated": truncated,
        "unscanned_interpretation": "UNSCANNED_NOT_REMOVED",
        "coverage_ratio": cov_ratio,
        "discovery_manifest_sha256": discovery["discovery_manifest_sha256"],
        "entity_count": len(entities),
        "observed_relation_count": len(observed_relations),
        "inferred_relation_count": len(inferred_relations),
        "unresolved_internal_ref_count": len(unresolved_refs),
        "entities": entities,
        "deferred_files": deferred,
        "excluded_files": excluded,
        "api_routes_referenced": sorted({r["to"] for r in inferred_relations}),
    }
    return {
        **scope_core,
        "checkpoint_sha256": canonical_digest(scope_core),
    }


SELF_REA_SCOPED_CACHE_SCHEMA = "valexii.audit.self_rea_scoped_cache.v1"
_SCOPED_PARSER_VERSION = "stdlib_ast_bounded_v2"


class _ScopedModuleCache:
    """Tamper-evident content-hash cache for scoped Self-REA AST & runtime export reuse."""

    def __init__(
        self,
        modules: Mapping[str, Mapping[str, Any]] | None = None,
        runtime_cache: Mapping[str, Any] | None = None,
    ) -> None:
        self.modules: dict[str, dict[str, Any]] = {
            str(k): dict(v) for k, v in (modules or {}).items() if isinstance(v, Mapping)
        }
        self.runtime_cache: dict[str, Any] | None = dict(runtime_cache) if isinstance(runtime_cache, Mapping) else None
        self.hits = 0
        self.misses = 0
        self.invalidations = 0
        self.runtime_export_hit = False
        self.dirty = False
        self._live_paths: set[str] = set()

    def get_or_analyze(
        self,
        rel_posix: str,
        raw_bytes: bytes,
        *,
        max_entities_per_kind: int,
        max_bytes_per_file: int,
    ) -> dict[str, Any]:
        self._live_paths.add(rel_posix)
        fhash = sha256_bytes(raw_bytes)
        bsize = len(raw_bytes)
        existing = self.modules.get(rel_posix)
        if existing is not None:
            if (
                existing.get("file_sha256") == fhash
                and existing.get("byte_size") == bsize
                and existing.get("max_entities_per_kind") == max_entities_per_kind
                and existing.get("max_bytes_per_file") == max_bytes_per_file
                and existing.get("parser_version") == _SCOPED_PARSER_VERSION
                and isinstance(existing.get("parsed"), Mapping)
            ):
                self.hits += 1
                return dict(existing["parsed"])
            self.invalidations += 1
        else:
            self.misses += 1

        parsed = _analyze_python_module_bounded_complete(
            rel_posix,
            raw_bytes,
            max_entities_per_kind=max_entities_per_kind,
            max_bytes_per_file=max_bytes_per_file,
        )
        self.modules[rel_posix] = {
            "file_sha256": fhash,
            "byte_size": bsize,
            "max_entities_per_kind": max_entities_per_kind,
            "max_bytes_per_file": max_bytes_per_file,
            "parser_version": _SCOPED_PARSER_VERSION,
            "parsed": parsed,
        }
        self.dirty = True
        return dict(parsed)

    def prune_unseen(self) -> list[str]:
        removed = sorted(k for k in self.modules if k not in self._live_paths)
        for k in removed:
            del self.modules[k]
            self.dirty = True
        return removed

    def try_get_runtime_result(
        self,
        discovery_manifest_sha256: str,
        budget_dict: Mapping[str, int],
    ) -> tuple[dict[str, Any], str] | None:
        rc = self.runtime_cache
        if not isinstance(rc, Mapping):
            return None
        if (
            rc.get("discovery_manifest_sha256") == discovery_manifest_sha256
            and rc.get("budget") == dict(budget_dict)
            and rc.get("parser_version") == _SCOPED_PARSER_VERSION
            and isinstance(rc.get("rt_core"), Mapping)
            and isinstance(rc.get("mse_export"), str)
        ):
            self.runtime_export_hit = True
            return dict(rc["rt_core"]), rc["mse_export"]
        return None

    def set_runtime_result(
        self,
        discovery_manifest_sha256: str,
        budget_dict: Mapping[str, int],
        rt_core: Mapping[str, Any],
        mse_export: str,
    ) -> None:
        self.runtime_cache = {
            "discovery_manifest_sha256": discovery_manifest_sha256,
            "budget": dict(budget_dict),
            "parser_version": _SCOPED_PARSER_VERSION,
            "rt_core": dict(rt_core),
            "mse_export": mse_export,
        }
        self.dirty = True

    def export_sealed(self) -> dict[str, Any]:
        core: dict[str, Any] = {
            "schema": SELF_REA_SCOPED_CACHE_SCHEMA,
            "modules": {k: self.modules[k] for k in sorted(self.modules)},
            "runtime_cache": self.runtime_cache,
        }
        return {**core, "cache_sha256": canonical_digest(core)}

    def save(self, path: Path) -> str:
        payload = self.export_sealed()
        _atomic_write_json(path, payload)
        return str(payload["cache_sha256"])

    @classmethod
    def load(cls, path: Path) -> _ScopedModuleCache:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, Mapping) or data.get("schema") != SELF_REA_SCOPED_CACHE_SCHEMA:
            raise SelfREAScanError("SCOPED_CACHE_INVALID_SCHEMA", "unexpected scoped cache schema")
        core = {
            "schema": data["schema"],
            "modules": data.get("modules", {}),
            "runtime_cache": data.get("runtime_cache"),
        }
        if canonical_digest(core) != data.get("cache_sha256"):
            raise SelfREAScanError("SCOPED_CACHE_TAMPER_DETECTED", "cache_sha256 integrity mismatch")
        return cls(modules=core["modules"], runtime_cache=core["runtime_cache"])


def run_scoped_self_rea_audit(
    target_root: str | Path,
    *,
    budget: SelfREAResourceBudget | None = None,
    scopes: Sequence[str] = SELF_REA_SCOPES,
    cache_path: str | Path | None = None,
) -> dict[str, Any]:
    """Run independent scoped Self-REA coverage across runtime, tests, scripts, and frontend.

    Preserves the historical runtime-only (`aurex/`) identity and digest separately
    without mixing test or script function counts into production runtime metrics.
    When ``cache_path`` is supplied, uses a SHA-256-sealed content-hash cache so
    warm runs skip redundant AST parsing and MSE re-parsing while preserving 100%
    discovery accounting, tamper rejection, and identical deterministic digests.
    """
    root_path = Path(target_root).resolve()
    active_budget = budget if budget is not None else SelfREAResourceBudget()
    requested = tuple(scopes)
    for sc in requested:
        if sc not in SELF_REA_SCOPES:
            raise SelfREAScanError("INVALID_SCAN_SCOPE", f"unknown scope: {sc!r}")

    cache_file = Path(cache_path) if cache_path is not None else None
    module_cache: _ScopedModuleCache | None = None
    cache_loaded = False
    if cache_file is not None:
        if cache_file.is_file():
            module_cache = _ScopedModuleCache.load(cache_file)
            cache_loaded = True
        else:
            module_cache = _ScopedModuleCache()

    runtime_discovery = (
        discover_self_rea_python_files(root_path)
        if any(sc in requested for sc in ("runtime", "tests", "scripts"))
        else None
    )

    scope_reports: dict[str, dict[str, Any]] = {}
    runtime_famix_mse = ""

    if "runtime" in requested:
        assert runtime_discovery is not None
        rt_hit = (
            module_cache.try_get_runtime_result(
                runtime_discovery["discovery_manifest_sha256"],
                active_budget.to_dict(),
            )
            if module_cache is not None
            else None
        )
        rt_content_verified = False
        if rt_hit is not None and module_cache is not None:
            rt_all_match = True
            for rentry in runtime_discovery["files"]:
                rel_p = str(rentry["rel_path"])
                fpath = root_path / rel_p
                if fpath.is_symlink() or not fpath.is_file():
                    rt_all_match = False
                    break
                raw_b = fpath.read_bytes()
                prev = module_cache.modules.get(rel_p)
                if (
                    prev is None
                    or prev.get("file_sha256") != sha256_bytes(raw_b)
                    or prev.get("byte_size") != len(raw_b)
                    or prev.get("max_entities_per_kind") != active_budget.max_entities_per_kind
                    or prev.get("max_bytes_per_file") != active_budget.max_bytes_per_file
                ):
                    rt_all_match = False
                    break
                module_cache._live_paths.add(rel_p)
            if rt_all_match:
                rt_content_verified = True
            else:
                module_cache.runtime_export_hit = False
                rt_hit = None

        if rt_hit is not None and rt_content_verified:
            rt_core, runtime_famix_mse = rt_hit
            scope_reports["runtime"] = {**rt_core, "checkpoint_sha256": canonical_digest(rt_core)}
        else:
            runtime_export = run_resumable_self_rea_scan(root_path, budget=active_budget, verify_mse_roundtrip=True)
            rt_famix = runtime_export["famix_model"]
            rt_cov = runtime_export["coverage"]
            rt_dep = runtime_export["dependency_resolution"]
            rt_dep_counts = rt_dep["counts"]
            rt_entities = runtime_export["entities"]
            rt_type_counts: dict[str, int] = {}
            for ent in rt_entities:
                ft = str(ent.get("famix_type", "Unknown"))
                rt_type_counts[ft] = rt_type_counts.get(ft, 0) + 1
            rt_core = {
                "scope": "runtime",
                "source_dir": "aurex",
                "parser_availability": {"python_ast": True},
                "eligible_count": rt_cov["total_discovered_modules"],
                "analyzed_count": rt_cov["scanned_modules"],
                "deferred_count": rt_cov["unscanned_modules"],
                "excluded_count": rt_cov["oversized_skipped_modules"] + rt_cov["skipped_symlinks"],
                "class_count": rt_type_counts.get("FAMIX.Class", 0),
                "function_count": rt_type_counts.get("FAMIX.Function", 0),
                "extraction_truncated_modules": runtime_export["extraction_completeness"]["extraction_truncated_module_count"],
                "scan_truncated": rt_cov["scan_truncated"],
                "unscanned_interpretation": rt_cov["unscanned_interpretation"],
                "coverage_ratio": rt_cov["coverage_ratio"],
                "runtime_export_sha256": runtime_export["export_sha256"],
                "runtime_mse_sha256": rt_famix["mse_sha256"],
                "mse_roundtrip_verified": rt_famix["mse_roundtrip_verified"],
                "entity_count": len(rt_entities),
                "entity_counts_by_type": dict(sorted(rt_type_counts.items())),
                "observed_relation_count": int(rt_dep_counts.get("RESOLVED_EXACT_MODULE", 0)),
                "inferred_relation_count": (
                    int(rt_dep_counts.get("RESOLVED_PARENT_MODULE", 0))
                    + int(rt_dep_counts.get("RESOLVED_STEM_CANDIDATE", 0))
                    + int(rt_dep_counts.get("RESOLVED_PACKAGE_NAMESPACE", 0))
                ),
                "dependency_resolution_counts": dict(sorted(rt_dep_counts.items())),
                "unresolved_internal_ref_count": int(rt_dep["unresolved_internal_count"]),
            }
            runtime_famix_mse = runtime_export["famix_model"]["mse_export"]
            if module_cache is not None:
                for rentry in runtime_discovery["files"]:
                    rel_p = str(rentry["rel_path"])
                    fpath = root_path / rel_p
                    if not fpath.is_symlink() and fpath.is_file():
                        rb = fpath.read_bytes()
                        module_cache.modules[rel_p] = {
                            "file_sha256": sha256_bytes(rb),
                            "byte_size": len(rb),
                            "max_entities_per_kind": active_budget.max_entities_per_kind,
                            "max_bytes_per_file": active_budget.max_bytes_per_file,
                            "parser_version": _SCOPED_PARSER_VERSION,
                        }
                        module_cache._live_paths.add(rel_p)
                module_cache.set_runtime_result(
                    runtime_discovery["discovery_manifest_sha256"],
                    active_budget.to_dict(),
                    rt_core,
                    runtime_famix_mse,
                )
            scope_reports["runtime"] = {**rt_core, "checkpoint_sha256": canonical_digest(rt_core)}

    if "tests" in requested:
        t_disc = discover_self_rea_scope_files(root_path, "tests")
        scope_reports["tests"] = _analyze_python_scope(
            root_path,
            "tests",
            t_disc,
            active_budget,
            runtime_discovery=runtime_discovery,
            module_cache=module_cache,
        )

    if "scripts" in requested:
        s_disc = discover_self_rea_scope_files(root_path, "scripts")
        scope_reports["scripts"] = _analyze_python_scope(
            root_path,
            "scripts",
            s_disc,
            active_budget,
            runtime_discovery=runtime_discovery,
            module_cache=module_cache,
        )

    if "frontend" in requested:
        f_disc = discover_self_rea_scope_files(root_path, "frontend")
        scope_reports["frontend"] = _analyze_frontend_scope(root_path, f_disc, active_budget)

    cache_telemetry: dict[str, Any] | None = None
    if module_cache is not None and cache_file is not None:
        pruned = module_cache.prune_unseen() if requested == SELF_REA_SCOPES else []
        cache_sha = module_cache.save(cache_file) if (module_cache.dirty or not cache_loaded) else None
        cache_telemetry = {
            "cache_loaded": cache_loaded,
            "cache_hits": module_cache.hits,
            "cache_misses": module_cache.misses,
            "cache_invalidations": module_cache.invalidations,
            "runtime_export_cache_hit": module_cache.runtime_export_hit,
            "pruned_entries": pruned,
            "cache_saved": cache_sha is not None,
            "cache_sha256": cache_sha,
        }

    report_core: dict[str, Any] = {
        "schema": SELF_REA_SCOPED_REPORT_SCHEMA,
        "target_name": root_path.name,
        "scopes_executed": list(requested),
        "runtime_metrics_isolated_from_tests_and_scripts": True,
        "contains_source_text": False,
        "contains_secrets": False,
        "scopes": scope_reports,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    report_core["report_sha256"] = canonical_digest(report_core)
    out: dict[str, Any] = {
        **report_core,
        "runtime_famix_mse": runtime_famix_mse,
    }
    if cache_telemetry is not None:
        out["cache_telemetry"] = cache_telemetry
    return out


def _reject_json_constant(token: str) -> Any:
    raise SelfREAScanError("MALFORMED_MANIFEST", f"non-standard JSON constant rejected: {token!r}")


def _validate_manifest_module_path(raw: Any) -> str:
    if not isinstance(raw, str) or not raw:
        raise SelfREAScanError("INVALID_MANIFEST_PATH_ENTRY", "approved_modules entries must be non-empty strings")
    if "\x00" in raw or "\\" in raw or raw.startswith("/") or "//" in raw:
        raise SelfREAScanError("INVALID_MANIFEST_PATH_ENTRY", f"unsafe path syntax: {raw!r}")
    parts = raw.split("/")
    if parts[0] != "aurex" or len(parts) < 2 or not raw.endswith(".py"):
        raise SelfREAScanError("INVALID_MANIFEST_PATH_ENTRY", f"must be repo-relative aurex/**/*.py path: {raw!r}")
    for part in parts:
        if not part or part in (".", ".."):
            raise SelfREAScanError("INVALID_MANIFEST_PATH_ENTRY", f"traversal segment rejected: {raw!r}")
        if part == "vendor":
            raise SelfREAScanError("INVALID_MANIFEST_PATH_ENTRY", f"vendor contamination rejected in manifest: {raw!r}")
        if part == "__pycache__" or part.startswith("."):
            raise SelfREAScanError("INVALID_MANIFEST_PATH_ENTRY", f"hidden/cache segment rejected: {raw!r}")
    return raw


def load_and_verify_approved_module_manifest(manifest_path: str | Path) -> dict[str, Any]:
    """Load and cryptographically validate docs/AUREX_APPROVED_MODULE_MANIFEST.json fail-closed."""
    mpath = Path(manifest_path)
    if mpath.is_symlink():
        raise SelfREAScanError("INVALID_MANIFEST_PATH", f"manifest path must not be a symlink: {manifest_path}")
    if not mpath.exists() or not mpath.is_file():
        raise SelfREAScanError("MANIFEST_UNAVAILABLE", f"approved module manifest not found: {manifest_path}")
    try:
        raw_text = mpath.read_text(encoding="utf-8")
        data = json.loads(raw_text, parse_constant=_reject_json_constant)
    except SelfREAScanError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SelfREAScanError("MALFORMED_MANIFEST", f"failed to parse manifest JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise SelfREAScanError("MALFORMED_MANIFEST", "manifest root must be a JSON object")
    if data.get("schema") != APPROVED_MODULE_MANIFEST_SCHEMA:
        raise SelfREAScanError("INVALID_MANIFEST_SCHEMA", f"unexpected manifest schema: {data.get('schema')!r}")

    manifest_version = data.get("manifest_version")
    if not isinstance(manifest_version, str) or not manifest_version.strip():
        raise SelfREAScanError("MALFORMED_MANIFEST", "manifest_version must be a non-empty string")
    base_git_anchor = data.get("base_git_anchor")
    if not isinstance(base_git_anchor, str) or not base_git_anchor.strip():
        raise SelfREAScanError("MALFORMED_MANIFEST", "base_git_anchor must be a non-empty string")

    raw_modules = data.get("approved_modules")
    if not isinstance(raw_modules, list) or not raw_modules:
        raise SelfREAScanError("MALFORMED_MANIFEST", "approved_modules must be a non-empty list")
    validated_modules = [_validate_manifest_module_path(entry) for entry in raw_modules]
    if len(set(validated_modules)) != len(validated_modules):
        raise SelfREAScanError("MALFORMED_MANIFEST", "approved_modules contains duplicate paths")
    if validated_modules != sorted(validated_modules):
        raise SelfREAScanError("MALFORMED_MANIFEST", "approved_modules must be canonically sorted")

    expected_count = data.get("expected_count")
    if isinstance(expected_count, bool) or not isinstance(expected_count, int):
        raise SelfREAScanError("MALFORMED_MANIFEST", "expected_count must be an integer")
    if expected_count != len(validated_modules):
        raise SelfREAScanError(
            "MANIFEST_COUNT_MISMATCH",
            f"expected_count={expected_count} does not match len(approved_modules)={len(validated_modules)}",
        )

    expected_sha = data.get("manifest_sha256")
    if (
        not isinstance(expected_sha, str)
        or len(expected_sha) != 64
        or any(ch not in "0123456789abcdef" for ch in expected_sha)
    ):
        raise SelfREAScanError("INVALID_MANIFEST_DIGEST", "manifest_sha256 must be 64 lowercase hex chars")
    core = {k: v for k, v in data.items() if k != "manifest_sha256"}
    actual_sha = canonical_digest(core)
    if actual_sha != expected_sha:
        raise SelfREAScanError(
            "MANIFEST_TAMPER_DETECTED",
            f"manifest_sha256 mismatch: expected {expected_sha}, got {actual_sha}",
        )
    return data


def verify_approved_module_manifest(
    target_root: str | Path,
    manifest_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate discovered aurex/**/*.py modules against the governed module manifest.

    Raises ``SelfREAScanError`` on missing/malformed/tampered manifests or invalid
    target roots. Reports exact ``unexpected_paths``, ``missing_paths``,
    ``symlink_paths``, ``vendor_paths``, and ``discovered_count``, failing closed
    whenever any drift, symlink injection, or vendor contamination is detected.
    """
    root_path = Path(target_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise SelfREAScanError("INVALID_TARGET_ROOT", f"target_root must exist and be a directory: {target_root}")
    mpath = Path(manifest_path) if manifest_path is not None else (root_path / DEFAULT_APPROVED_MODULE_MANIFEST_PATH)
    manifest = load_and_verify_approved_module_manifest(mpath)

    aurex_dir = root_path / "aurex"
    if aurex_dir.is_symlink():
        raise SelfREAScanError("INVALID_TARGET_ROOT", "aurex directory must not be a symlink")
    if not aurex_dir.exists() or not aurex_dir.is_dir():
        raise SelfREAScanError("INVALID_TARGET_ROOT", f"aurex directory missing under {root_path}")

    discovered_paths: list[str] = []
    symlink_paths: list[str] = []
    vendor_paths: list[str] = []

    def _collect_vendor(vdir: Path) -> None:
        try:
            children = sorted(vdir.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for child in children:
            rel_posix = child.relative_to(root_path).as_posix()
            if child.is_symlink():
                symlink_paths.append(rel_posix)
                continue
            if child.is_dir():
                _collect_vendor(child)
            elif child.is_file() and child.suffix.lower() == ".py":
                vendor_paths.append(rel_posix)

    def _walk_strict(current: Path) -> None:
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for child in children:
            rel_posix = child.relative_to(root_path).as_posix()
            if child.is_symlink():
                symlink_paths.append(rel_posix)
                continue
            if child.is_dir():
                if child.name == "vendor":
                    vendor_paths.append(rel_posix)
                    _collect_vendor(child)
                    continue
                if child.name in _SKIP_DIRS or child.name.endswith(_SKIP_SUFFIXES) or child.name.startswith("."):
                    continue
                _walk_strict(child)
            elif child.is_file() and child.suffix.lower() == ".py":
                discovered_paths.append(rel_posix)

    _walk_strict(aurex_dir)

    discovered_sorted = sorted(set(discovered_paths))
    symlink_sorted = sorted(set(symlink_paths))
    vendor_sorted = sorted(set(vendor_paths))
    approved_modules: list[str] = list(manifest["approved_modules"])
    approved_set = set(approved_modules)
    discovered_set = set(discovered_sorted)

    unexpected_paths = sorted(discovered_set - approved_set)
    missing_paths = sorted(approved_set - discovered_set)
    expected_count = int(manifest["expected_count"])
    discovered_count = len(discovered_sorted)

    if symlink_sorted:
        status = "FAIL_CLOSED_SYMLINK_DETECTED"
    elif vendor_sorted:
        status = "FAIL_CLOSED_VENDOR_CONTAMINATION"
    elif unexpected_paths or missing_paths or discovered_count != expected_count:
        status = "FAIL_CLOSED_INVENTORY_DRIFT"
    else:
        status = "VERIFIED_EXACT_MATCH"

    return {
        "schema": APPROVED_MODULE_MANIFEST_SCHEMA,
        "manifest_version": manifest["manifest_version"],
        "base_git_anchor": manifest["base_git_anchor"],
        "manifest_sha256": manifest["manifest_sha256"],
        "ok": status == "VERIFIED_EXACT_MATCH",
        "status": status,
        "expected_count": expected_count,
        "discovered_count": discovered_count,
        "unexpected_paths": unexpected_paths,
        "missing_paths": missing_paths,
        "symlink_paths": symlink_sorted,
        "vendor_paths": vendor_sorted,
        "approved_modules": approved_modules,
    }


# =============================================================================
# V41 OPERATION IMPLOSION — 100% FULL-SYSTEM SELF-REA, BOUNDARY & CYCLE
# DETECTOR, CROSS-STACK CONTRACT VERIFIER, AND EXTERNAL-SYSTEM REA ADAPTER
# (100% Python stdlib, exact Decimal metrics, read-only, zero GPL/AGPL)
# =============================================================================

FULL_SYSTEM_SELF_REA_SCHEMA = "valexii.audit.full_system_self_rea.v1"
EXTERNAL_SYSTEM_REA_SCHEMA = "valexii.audit.external_system_rea.v1"
CROSS_STACK_ROUTE_SCHEMA = "valexii.audit.cross_stack_routes.v1"
SELF_REA_ADAPTER_HOOKS_SCHEMA = "valexii.audit.self_rea_adapter_hooks.v1"

CANONICAL_LAYER_ORDER: tuple[str, ...] = ("intake", "audit", "gate", "surface")
_CANONICAL_LAYER_RANK: dict[str, int] = {name: idx for idx, name in enumerate(CANONICAL_LAYER_ORDER)}
_EXTERNAL_LANG_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
}
_EXTERNAL_SKIP_DIRS: frozenset[str] = frozenset(
    set(_SKIP_DIRS) | {"node_modules", "target", "dist", "build", ".venv", "venv", "vendor", ".git"}
)


def _v41_governance_locks() -> dict[str, Any]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "STATUS": "ADVISORY_ONLY",
        "PERMITTED_EFFECT": "NONE",
        "AUTO_APPLY_ALLOWED": False,
        "AUTO_CLEAR_ALLOWED": False,
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def _v41_pct_str(num: int, den: int) -> str:
    from decimal import Decimal, ROUND_HALF_EVEN

    if den <= 0:
        return "100.00"
    val = (Decimal(num) * Decimal("100")) / Decimal(den)
    return f"{val.quantize(Decimal('0.01'), rounding=ROUND_HALF_EVEN):.2f}"


def build_self_rea_adapter_hooks() -> dict[str, Any]:
    """Register the 5 permissive OptiPlex Self-REA / External-REA hooks (zero GPL/AGPL)."""
    specs = (
        ("tach", "MIT", "gauge-sh/tach", "gate", "Enforce strict Python 4-layer dependency boundaries and cycle bans"),
        ("scip", "Apache-2.0", "sourcegraph/scip", "audit", "Normalized cross-language symbol/reference index interchange"),
        ("stack_graphs", "MIT/Apache-2.0", "github/stack-graphs", "audit", "Incremental cross-file name resolution across polyglot repos"),
        ("archunit", "Apache-2.0", "TNG/ArchUnit", "gate", "Declarative architecture rule verification for Java/JVM targets"),
        ("archi", "MIT", "archimatetool/archi", "surface", "ArchiMate layered architecture model export hook"),
    )
    hooks = [
        {
            "hook_id": hook_id,
            "spdx_license": spdx_license,
            "origin": origin,
            "layer": layer,
            "purpose": purpose,
            "status": "ABSENT_HOOK_ONLY",
            "enabled": False,
            "gpl_agpl_rejected": True,
            "execution_authority": "NONE",
        }
        for hook_id, spdx_license, origin, layer, purpose in specs
    ]
    return {
        "schema": SELF_REA_ADAPTER_HOOKS_SCHEMA,
        "hook_count": len(hooks),
        "gpl_agpl_rejected": True,
        "hooks": hooks,
    }


def _is_type_checking_guard(test: ast.expr) -> bool:
    """Return True for `if TYPE_CHECKING:` or `if typing.TYPE_CHECKING:` guards."""
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
    return False


def _resolve_relative_import(pkg_parts: Sequence[str], level: int, module: str | None) -> str:
    """Resolve relative Python import against package parts deterministically."""
    if level <= 0:
        return module or ""
    up = level - 1
    if up <= len(pkg_parts):
        base = list(pkg_parts[: len(pkg_parts) - up])
    else:
        base = []
    if module:
        base.extend(part for part in module.split(".") if part)
    return ".".join(base)


def _extract_runtime_imports_ast(tree: ast.AST, rel_posix: str) -> tuple[list[str], list[str], int]:
    """Extract Python imports while ignoring `if TYPE_CHECKING:` blocks.

    Returns (runtime_imports_sorted, type_checking_imports_sorted, ignored_block_count).
    """
    is_init = rel_posix.endswith("/__init__.py") or rel_posix == "__init__.py"
    parts = rel_posix[:-3].split("/") if rel_posix.endswith(".py") else rel_posix.split("/")
    pkg_parts = parts[:-1] if (not is_init or len(parts) > 1) else []
    if is_init:
        pkg_parts = parts[:-1]

    runtime_imports: set[str] = set()
    tc_imports: set[str] = set()
    ignored_blocks = 0

    def _add_import_node(node: ast.stmt, target: set[str]) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name:
                    target.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base_mod = _resolve_relative_import(pkg_parts, int(node.level or 0), node.module)
            if base_mod:
                target.add(base_mod)
            for alias in node.names:
                if alias.name and alias.name != "*":
                    if base_mod:
                        target.add(f"{base_mod}.{alias.name}")
                    else:
                        target.add(alias.name)

    def _walk_body(stmts: Sequence[ast.stmt], in_tc: bool) -> None:
        nonlocal ignored_blocks
        for stmt in stmts:
            if isinstance(stmt, ast.If) and _is_type_checking_guard(stmt.test):
                ignored_blocks += 1
                _walk_body(stmt.body, True)
                _walk_body(stmt.orelse, in_tc)
                continue
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                _add_import_node(stmt, tc_imports if in_tc else runtime_imports)
                continue
            for field_name in ("body", "orelse", "finalbody"):
                child = getattr(stmt, field_name, None)
                if isinstance(child, list) and child and isinstance(child[0], ast.stmt):
                    _walk_body(child, in_tc)
            handlers = getattr(stmt, "handlers", None)
            if isinstance(handlers, list):
                for h in handlers:
                    if isinstance(h, ast.ExceptHandler):
                        _walk_body(h.body, in_tc)

    if isinstance(tree, ast.Module):
        _walk_body(tree.body, False)
    return sorted(runtime_imports), sorted(tc_imports), ignored_blocks


def _find_import_cycles_tarjan(
    nodes: Sequence[str],
    adj: Mapping[str, Sequence[str]],
    *,
    max_cycles: int = 128,
) -> dict[str, Any]:
    """Deterministic Tarjan SCC + bounded canonical cycle extractor (pure stdlib)."""
    sorted_nodes = sorted(set(nodes))
    index_counter = 0
    indices: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    sccs: list[list[str]] = []

    # Iterative Tarjan to avoid recursion-limit issues on large external repos
    for root_node in sorted_nodes:
        if root_node in indices:
            continue
        call_stack: list[tuple[str, int]] = [(root_node, 0)]
        indices[root_node] = lowlink[root_node] = index_counter
        index_counter += 1
        stack.append(root_node)
        on_stack.add(root_node)

        while call_stack:
            v, ni = call_stack[-1]
            neighbors = adj.get(v, ())
            if ni < len(neighbors):
                call_stack[-1] = (v, ni + 1)
                w = neighbors[ni]
                if w not in indices:
                    indices[w] = lowlink[w] = index_counter
                    index_counter += 1
                    stack.append(w)
                    on_stack.add(w)
                    call_stack.append((w, 0))
                elif w in on_stack:
                    if indices[w] < lowlink[v]:
                        lowlink[v] = indices[w]
            else:
                call_stack.pop()
                if call_stack:
                    parent = call_stack[-1][0]
                    if lowlink[v] < lowlink[parent]:
                        lowlink[parent] = lowlink[v]
                if lowlink[v] == indices[v]:
                    comp: list[str] = []
                    while True:
                        w = stack.pop()
                        on_stack.remove(w)
                        comp.append(w)
                        if w == v:
                            break
                    if len(comp) > 1 or v in adj.get(v, ()):
                        sccs.append(sorted(comp))

    sccs.sort(key=lambda c: (len(c), c[0]))

    # Extract deterministic representative cycles within each SCC (Johnson-lite bounded DFS)
    seen_cycles: set[tuple[str, ...]] = set()
    cycles: list[list[str]] = []
    for comp in sccs:
        comp_set = set(comp)
        comp_cycles_found = 0
        for start in comp:
            if len(cycles) >= max_cycles or comp_cycles_found >= 12:
                break
            dfs_stack: list[tuple[str, list[str]]] = [(start, [start])]
            visited_paths = 0
            while dfs_stack and visited_paths < 256 and len(cycles) < max_cycles and comp_cycles_found < 12:
                curr, path = dfs_stack.pop()
                visited_paths += 1
                if len(path) > 8:
                    continue
                for nxt in reversed(adj.get(curr, ())):
                    if nxt not in comp_set:
                        continue
                    if nxt == start and len(path) >= 2:
                        min_idx = path.index(min(path))
                        canon = tuple(path[min_idx:] + path[:min_idx])
                        if canon not in seen_cycles:
                            seen_cycles.add(canon)
                            cycles.append(list(canon) + [canon[0]])
                            comp_cycles_found += 1
                            if len(cycles) >= max_cycles or comp_cycles_found >= 12:
                                break
                    elif nxt not in path and nxt > start:
                        dfs_stack.append((nxt, [*path, nxt]))

    cycles.sort(key=lambda c: (len(c), c[0]))
    return {
        "scc_count": len(sccs),
        "sccs": sccs,
        "cycle_count": len(cycles),
        "cycles": cycles,
    }


def _evaluate_layer_boundaries(
    edges: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """Tach / ArchUnit-style strict 4-layer dependency contract checker.

    Enforces ``intake -> audit -> gate -> surface``:
    - Forbids reverse edges (e.g. ``surface -> gate``, ``audit -> intake``).
    - Forbids layer skips from ``intake -> surface``.
    - Forbids direct ``surface -> database`` bypassing ``gate``.
    """
    findings: list[dict[str, str]] = []
    by_kind: dict[str, int] = {
        "REVERSE_LAYER_EDGE": 0,
        "FORBIDDEN_LAYER_SKIP": 0,
        "DATABASE_GATE_BYPASS": 0,
    }
    for edge in sorted(edges, key=lambda e: (e["source"], e["target"])):
        src = edge["source"]
        dst = edge["target"]
        src_layer = edge["source_layer"]
        dst_layer = edge["target_layer"]
        sr = _CANONICAL_LAYER_RANK.get(src_layer, 1)
        dr = _CANONICAL_LAYER_RANK.get(dst_layer, 1)

        violation_kind = ""
        rationale = ""
        severity = "WARNING"
        if src_layer == "surface" and (
            dst == "aurex/database.py" or dst.endswith("/database.py") or dst.endswith("/database.ts")
        ):
            violation_kind = "DATABASE_GATE_BYPASS"
            severity = "HIGH"
            rationale = f"Surface module '{src}' imports database '{dst}' directly, bypassing gate layer."
        elif src_layer == "intake" and dst_layer == "surface":
            violation_kind = "FORBIDDEN_LAYER_SKIP"
            severity = "HIGH"
            rationale = f"Intake module '{src}' imports surface module '{dst}' directly, skipping audit and gate."
        elif sr > dr:
            violation_kind = "REVERSE_LAYER_EDGE"
            severity = "HIGH" if (sr - dr) >= 2 else "WARNING"
            rationale = f"Reverse layer dependency: {src_layer} ('{src}') -> {dst_layer} ('{dst}')."

        if violation_kind:
            by_kind[violation_kind] = by_kind.get(violation_kind, 0) + 1
            fid = f"LAYER-{stable_uid_sha256(f'{violation_kind}:{src}->{dst}')[:10].upper()}"
            findings.append(
                {
                    "finding_id": fid,
                    "code": "LAYER_VIOLATION_HOLD",
                    "violation_kind": violation_kind,
                    "severity": severity,
                    "source_module": src,
                    "target_module": dst,
                    "source_layer": src_layer,
                    "target_layer": dst_layer,
                    "rationale": rationale,
                    "hold_state": "HOLD",
                }
            )

    return {
        "rule_contract": "intake -> audit -> gate -> surface",
        "violation_count": len(findings),
        "by_kind": by_kind,
        "findings": findings,
    }


def _extract_get_only_routes_ast(server_path: Path) -> list[str]:
    """Extract literal route strings from `_GET_ONLY_ROUTES` via stdlib AST (zero import)."""
    if not server_path.is_file() or server_path.is_symlink():
        return []
    try:
        tree = ast.parse(server_path.read_text(encoding="utf-8"), filename=str(server_path))
    except (OSError, UnicodeDecodeError, SyntaxError):
        return []
    routes: set[str] = set()
    for node in tree.body:
        target_names: list[str] = []
        val: ast.expr | None = None
        if isinstance(node, ast.Assign):
            target_names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            val = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_names = [node.target.id]
            val = node.value
        if "_GET_ONLY_ROUTES" not in target_names or val is None:
            continue
        if isinstance(val, ast.Call) and isinstance(val.func, ast.Name) and val.func.id in ("frozenset", "set") and val.args:
            seq = val.args[0]
            if isinstance(seq, (ast.Set, ast.List, ast.Tuple)):
                for elt in seq.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        routes.add(elt.value)
        elif isinstance(val, (ast.Set, ast.List, ast.Tuple)):
            for elt in val.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    routes.add(elt.value)
    return sorted(routes)


def verify_cross_stack_routes(repo_root: str | Path) -> dict[str, Any]:
    """Verify every `/api/imperium/...` path referenced in HTML/JS exists in `_GET_ONLY_ROUTES`."""
    import re as _re

    root_path = Path(repo_root).resolve()
    html_path = root_path / "demo" / "dispater_surface_visual.html"
    server_path = root_path / "aurex" / "surface_visual_server.py"

    route_re = _re.compile(r"/api/imperium/[a-z0-9_-]+")
    html_routes: list[str] = []
    html_readable = False
    if html_path.is_file() and not html_path.is_symlink():
        try:
            html_text = html_path.read_text(encoding="utf-8")
            html_routes = sorted(set(route_re.findall(html_text)))
            html_readable = True
        except (OSError, UnicodeDecodeError):
            html_readable = False

    server_all_routes = _extract_get_only_routes_ast(server_path)
    server_imperium_routes = sorted(r for r in server_all_routes if r.startswith("/api/imperium/"))
    server_set = set(server_all_routes)

    verified = sorted(r for r in html_routes if r in server_set)
    dead = sorted(r for r in html_routes if r not in server_set)
    unreferenced = sorted(r for r in server_imperium_routes if r not in set(html_routes))
    all_ok = html_readable and bool(server_imperium_routes) and len(dead) == 0

    if not html_readable or not server_imperium_routes:
        health = "MISSING_EVIDENCE_HOLD"
    elif dead:
        health = "DEAD_ROUTE_HOLD"
    else:
        health = "HEALTHY"

    return {
        "schema": CROSS_STACK_ROUTE_SCHEMA,
        "html_path": "demo/dispater_surface_visual.html",
        "server_path": "aurex/surface_visual_server.py",
        "html_readable": html_readable,
        "html_route_count": len(html_routes),
        "server_imperium_route_count": len(server_imperium_routes),
        "verified_count": len(verified),
        "dead_route_count": len(dead),
        "verified_ratio": f"{len(verified)}/{len(html_routes)}",
        "route_health": health,
        "all_html_routes_verified": all_ok,
        "html_routes": html_routes,
        "server_imperium_routes": server_imperium_routes,
        "verified_routes": verified,
        "dead_html_routes": dead,
        "unreferenced_server_routes": unreferenced,
    }


def run_full_system_self_rea(repo_root: str | Path) -> dict[str, Any]:
    """Scan ALL aurex/**/*.py modules via stdlib AST (eliminating 30/48 truncation).

    Performs:
    - Full recursive coverage accounting (e.g. ``coverage_ratio = "172/172"``;
      flags ``PARTIAL_COVERAGE_HOLD`` if any module is unreadable or unparseable).
    - Circular import loop detection ignoring ``if TYPE_CHECKING:`` blocks.
    - Tach / ArchUnit-style 4-layer dependency boundary validation.
    - Cross-stack Python <-> HTML/JS ``/api/imperium/...`` route verification.
    - Registers the 5 permissive OptiPlex hooks (zero GPL/AGPL).
    """
    root_path = Path(repo_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise SelfREAScanError("INVALID_TARGET_ROOT", f"repo_root must exist and be a directory: {repo_root}")

    discovery = discover_self_rea_python_files(root_path)
    discovered_files: list[dict[str, Any]] = list(discovery["files"])
    discovered_count = len(discovered_files)

    modules_raw: list[dict[str, Any]] = []
    unreadable_paths: list[str] = []
    module_by_name: dict[str, str] = {}
    pkg_names: set[str] = set()
    layer_of: dict[str, str] = {}
    total_tc_blocks_ignored = 0

    for entry in discovered_files:
        rel_posix = str(entry["rel_path"])
        mod_name = _rel_path_to_module_name(rel_posix)
        exact_mod_name = rel_posix[:-3].replace("/", ".") if rel_posix.endswith(".py") else rel_posix.replace("/", ".")
        layer = _classify_self_rea_layer(rel_posix)
        layer_of[rel_posix] = layer
        module_by_name[mod_name] = rel_posix
        module_by_name[exact_mod_name] = rel_posix
        for idx in range(1, len(rel_posix.split("/")) - 1):
            pkg_names.add(".".join(rel_posix.split("/")[:idx]))

        fpath = root_path / rel_posix
        parse_status = "PARSED_AST_OBSERVED"
        file_sha = ""
        line_count = 0
        byte_size = int(entry["byte_size"])
        class_count = 0
        func_count = 0
        runtime_imports: list[str] = []
        tc_imports: list[str] = []
        tc_blocks = 0

        if fpath.is_symlink() or not fpath.is_file():
            parse_status = "UNREADABLE_SYMLINK_OR_MISSING_HOLD"
            unreadable_paths.append(rel_posix)
        else:
            try:
                raw = fpath.read_bytes()
                byte_size = len(raw)
                file_sha = sha256_bytes(raw)
                text = raw.decode("utf-8")
                line_count = text.count("\n") + (1 if text else 0)
                tree = ast.parse(text, filename=rel_posix)
                for node in tree.body:
                    if isinstance(node, ast.ClassDef):
                        class_count += 1
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        func_count += 1
                runtime_imports, tc_imports, tc_blocks = _extract_runtime_imports_ast(tree, rel_posix)
                total_tc_blocks_ignored += tc_blocks
            except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                parse_status = f"UNREADABLE_{type(exc).__name__.upper()}_HOLD"
                unreadable_paths.append(rel_posix)

        modules_raw.append(
            {
                "module_id": rel_posix,
                "rel_path": rel_posix,
                "module_name": exact_mod_name,
                "layer": layer,
                "file_sha256": file_sha,
                "byte_size": byte_size,
                "line_count": line_count,
                "class_count": class_count,
                "function_count": func_count,
                "parse_status": parse_status,
                "imports": runtime_imports,
                "type_checking_imports_excluded": tc_imports,
                "type_checking_imports_excluded_count": len(tc_imports),
                "type_checking_blocks_ignored": tc_blocks,
            }
        )

    # Resolve internal runtime dependency edges (ignoring TYPE_CHECKING imports)
    edges_set: set[tuple[str, str]] = set()
    adj: dict[str, set[str]] = {m["rel_path"]: set() for m in modules_raw}
    fan_in_map: dict[str, int] = {m["rel_path"]: 0 for m in modules_raw}
    fan_out_map: dict[str, int] = {m["rel_path"]: 0 for m in modules_raw}

    for mod in modules_raw:
        src = mod["rel_path"]
        for imp in mod["imports"]:
            dst: str | None = None
            if imp in module_by_name and module_by_name[imp] != src:
                dst = module_by_name[imp]
            elif "." in imp:
                parent = imp.rsplit(".", 1)[0]
                if parent in module_by_name and module_by_name[parent] != src:
                    dst = module_by_name[parent]
            if dst is not None and (src, dst) not in edges_set:
                edges_set.add((src, dst))
                adj[src].add(dst)
                fan_out_map[src] += 1
                fan_in_map[dst] += 1

    sorted_edges_tuples = sorted(edges_set)
    adj_sorted = {k: sorted(v) for k, v in sorted(adj.items())}
    circular = _find_import_cycles_tarjan(list(layer_of.keys()), adj_sorted)
    circular["type_checking_blocks_ignored_count"] = total_tc_blocks_ignored

    edge_dicts_base = [
        {
            "source": src,
            "target": dst,
            "source_layer": layer_of[src],
            "target_layer": layer_of[dst],
        }
        for src, dst in sorted_edges_tuples
    ]
    boundaries = _evaluate_layer_boundaries(edge_dicts_base)
    violation_edge_keys = {(f["source_module"], f["target_module"]) for f in boundaries["findings"]}
    cycle_edge_keys: set[tuple[str, str]] = set()
    for cyc in circular["cycles"]:
        for idx in range(len(cyc) - 1):
            cycle_edge_keys.add((cyc[idx], cyc[idx + 1]))

    edges_out: list[dict[str, Any]] = []
    for e in edge_dicts_base:
        key = (e["source"], e["target"])
        is_viol = key in violation_edge_keys
        is_cyc = key in cycle_edge_keys
        edges_out.append(
            {
                **e,
                "is_layer_violation": is_viol,
                "is_circular": is_cyc,
                "edge_status": "LAYER_VIOLATION_HOLD" if is_viol else ("CIRCULAR_IMPORT_HOLD" if is_cyc else "OK"),
            }
        )

    modules_out: list[dict[str, Any]] = []
    layer_counts: dict[str, int] = {ln: 0 for ln in CANONICAL_LAYER_ORDER}
    for mod in sorted(modules_raw, key=lambda m: m["rel_path"]):
        mid = mod["rel_path"]
        layer_counts[mod["layer"]] = layer_counts.get(mod["layer"], 0) + 1
        modules_out.append(
            {
                **mod,
                "fan_in": fan_in_map.get(mid, 0),
                "fan_out": fan_out_map.get(mid, 0),
                "internal_targets": adj_sorted.get(mid, []),
            }
        )

    scanned_count = discovered_count - len(unreadable_paths)
    coverage_complete = len(unreadable_paths) == 0 and discovered_count > 0
    coverage_status = "COMPLETE" if coverage_complete else "PARTIAL_COVERAGE_HOLD"
    cross_stack = verify_cross_stack_routes(root_path)

    core: dict[str, Any] = {
        "schema": FULL_SYSTEM_SELF_REA_SCHEMA,
        "target_name": root_path.name,
        "scope": discovery["scope"],
        "discovered_count": discovered_count,
        "scanned_count": scanned_count,
        "unreadable_count": len(unreadable_paths),
        "unreadable_paths": sorted(unreadable_paths),
        "skipped_symlinks": int(discovery["skipped_symlinks"]),
        "coverage_ratio": f"{scanned_count}/{discovered_count}",
        "coverage_pct": _v41_pct_str(scanned_count, discovered_count),
        "coverage_complete": coverage_complete,
        "coverage_status": coverage_status,
        "truncation_removed": True,
        "layer_counts": layer_counts,
        "edge_count": len(edges_out),
        "circular_imports": circular,
        "layer_violations": boundaries,
        "cross_stack_routes": cross_stack,
        "adapter_hooks": build_self_rea_adapter_hooks(),
        "modules": modules_out,
        "edges": edges_out,
        "contains_source_text": False,
        "contains_secrets": False,
        "binary_execution_performed": False,
        "governance_locks": _v41_governance_locks(),
        "AUTO_APPLY_ALLOWED": False,
        "RECOVERY_USD": "0.00",
    }
    return {**core, "scan_sha256": canonical_digest(core)}


def _extract_polyglot_imports(lang: str, text: str, rel_posix: str) -> tuple[list[str], int]:
    """Bounded static import extraction for Python, JS/TS, Go, Rust, and Java."""
    import re as _re

    if lang == "python":
        try:
            tree = ast.parse(text, filename=rel_posix)
        except SyntaxError:
            return [], 0
        rt_imps, _tc_imps, tc_blocks = _extract_runtime_imports_ast(tree, rel_posix)
        return rt_imps, tc_blocks

    found: set[str] = set()
    if lang in ("javascript", "typescript"):
        for pat in (
            r"""\bimport\s+(?:[^'"]+\s+from\s+)?['"]([^'"]+)['"]""",
            r"""\bexport\s+[^'"]*\s+from\s+['"]([^'"]+)['"]""",
            r"""\brequire\s*\(\s*['"]([^'"]+)['"]\s*\)""",
        ):
            for match in _re.findall(pat, text):
                found.add(match.strip())
    elif lang == "go":
        for match in _re.findall(r"""\bimport\s+["]([^"]+)["]""", text):
            found.add(match.strip())
        for block in _re.findall(r"""\bimport\s*\((.*?)\)""", text, flags=_re.DOTALL):
            for match in _re.findall(r"""["]([^"]+)["]""", block):
                found.add(match.strip())
    elif lang == "rust":
        for match in _re.findall(r"""\buse\s+([A-Za-z0-9_:]+)""", text):
            found.add(match.strip().rstrip(";"))
        for match in _re.findall(r"""\bmod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;""", text):
            found.add(match.strip())
    elif lang == "java":
        for match in _re.findall(r"""\bimport\s+(?:static\s+)?([A-Za-z0-9_.*]+)\s*;""", text):
            found.add(match.strip())
    return sorted(found), 0


def _resolve_external_import(
    lang: str,
    imp: str,
    src_rel: str,
    all_paths: frozenset[str],
    by_stem: Mapping[str, list[str]],
    by_modname: Mapping[str, str],
) -> str | None:
    """Best-effort deterministic internal target resolution for polyglot repos."""
    if lang == "python":
        if imp in by_modname and by_modname[imp] != src_rel:
            return by_modname[imp]
        if "." in imp:
            parent = imp.rsplit(".", 1)[0]
            if parent in by_modname and by_modname[parent] != src_rel:
                return by_modname[parent]
        return None

    if lang in ("javascript", "typescript") and imp.startswith("."):
        src_dir = Path(src_rel).parent
        norm_base = Path(os.path.normpath((src_dir / imp).as_posix())).as_posix()
        for cand in (
            norm_base,
            f"{norm_base}.ts",
            f"{norm_base}.tsx",
            f"{norm_base}.js",
            f"{norm_base}.mjs",
            f"{norm_base}.jsx",
            f"{norm_base}/index.ts",
            f"{norm_base}/index.js",
        ):
            if cand in all_paths and cand != src_rel:
                return cand
        return None

    tail = imp.replace("::", ".").replace("/", ".").rsplit(".", 1)[-1]
    if tail == "*":
        parts = imp.replace("::", ".").replace("/", ".").split(".")
        tail = parts[-2] if len(parts) >= 2 else ""
    if tail and tail in by_stem:
        cands = [p for p in by_stem[tail] if p != src_rel]
        if len(cands) == 1:
            return cands[0]
    return None


def scan_external_system_architecture(
    target_dir: str | Path,
    max_files: int = 200,
) -> dict[str, Any]:
    """Read-only, bounded, symlink-safe REA scanner for any external repository.

    Supports Python, JS/TS, Go, Rust, and Java, normalizing files into the 4
    canonical layers (``intake``, ``audit``, ``gate``, ``surface``) compatible
    with SCIP / Stack-Graphs / ArchiMate adapters.
    """
    if isinstance(max_files, bool) or not isinstance(max_files, int) or max_files < 1 or max_files > 1000:
        raise SelfREAScanError("INVALID_MAX_FILES", f"max_files must be int in [1, 1000], got {max_files!r}")

    raw_target = Path(target_dir)
    if raw_target.is_symlink() or not raw_target.exists() or not raw_target.is_dir():
        raise SelfREAScanError("INVALID_TARGET_DIR", f"target_dir must be a non-symlink directory: {target_dir}")
    root_path = raw_target.resolve()

    eligible: list[tuple[str, Path, str]] = []
    skipped_symlinks = 0
    unreadable_paths: list[str] = []

    def _walk(cur: Path) -> None:
        nonlocal skipped_symlinks
        try:
            children = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        dirs: list[Path] = []
        for child in children:
            if child.is_symlink():
                skipped_symlinks += 1
                continue
            try:
                resolved = child.resolve()
                resolved.relative_to(root_path)
            except (OSError, ValueError):
                skipped_symlinks += 1
                continue
            if child.is_dir():
                if child.name in _EXTERNAL_SKIP_DIRS or child.name.startswith("."):
                    continue
                dirs.append(child)
            elif child.is_file():
                lang = _EXTERNAL_LANG_BY_SUFFIX.get(child.suffix.lower())
                if lang is not None:
                    eligible.append((child.relative_to(root_path).as_posix(), child, lang))
        for d in dirs:
            _walk(d)

    _walk(root_path)
    eligible.sort(key=lambda item: item[0])
    discovered_count = len(eligible)
    selected = eligible[:max_files]
    truncated = discovered_count > max_files

    all_paths = frozenset(rel for rel, _p, _l in selected)
    by_stem: dict[str, list[str]] = {}
    by_modname: dict[str, str] = {}
    for rel, _p, lang in selected:
        stem = Path(rel).stem
        by_stem.setdefault(stem, []).append(rel)
        if lang == "python":
            by_modname[_rel_path_to_module_name(rel)] = rel
            by_modname[rel[:-3].replace("/", ".")] = rel

    nodes: list[dict[str, Any]] = []
    lang_counts: dict[str, int] = {}
    layer_counts: dict[str, int] = {ln: 0 for ln in CANONICAL_LAYER_ORDER}
    layer_of: dict[str, str] = {}
    raw_imports_by_node: dict[str, tuple[str, list[str]]] = {}
    tc_ignored_total = 0

    for rel, fpath, lang in selected:
        lang_counts[lang] = lang_counts.get(lang, 0) + 1
        layer = _classify_self_rea_layer(rel)
        layer_of[rel] = layer
        layer_counts[layer] = layer_counts.get(layer, 0) + 1
        try:
            raw = fpath.read_bytes()
            if len(raw) > MAX_ALLOWED_BYTES_PER_FILE:
                unreadable_paths.append(rel)
                continue
            text = raw.decode("utf-8", errors="strict")
            file_sha = sha256_bytes(raw)
        except (OSError, UnicodeDecodeError):
            unreadable_paths.append(rel)
            continue
        imps, tc_ignored = _extract_polyglot_imports(lang, text, rel)
        tc_ignored_total += tc_ignored
        raw_imports_by_node[rel] = (lang, imps)
        nodes.append(
            {
                "module_id": rel,
                "rel_path": rel,
                "language": lang,
                "layer": layer,
                "file_sha256": file_sha,
                "byte_size": len(raw),
                "import_count": len(imps),
            }
        )

    edges_set: set[tuple[str, str]] = set()
    adj: dict[str, set[str]] = {n["module_id"]: set() for n in nodes}
    for src, (lang, imps) in raw_imports_by_node.items():
        for imp in imps:
            dst = _resolve_external_import(lang, imp, src, all_paths, by_stem, by_modname)
            if dst is not None and dst in adj and (src, dst) not in edges_set:
                edges_set.add((src, dst))
                adj[src].add(dst)

    adj_sorted = {k: sorted(v) for k, v in sorted(adj.items())}
    edge_dicts = [
        {
            "source": s,
            "target": d,
            "source_layer": layer_of[s],
            "target_layer": layer_of[d],
        }
        for s, d in sorted(edges_set)
    ]
    cycles = _find_import_cycles_tarjan(list(adj.keys()), adj_sorted)
    cycles["type_checking_blocks_ignored_count"] = tc_ignored_total
    boundaries = _evaluate_layer_boundaries(edge_dicts)

    scanned_count = len(nodes)
    complete = (not truncated) and len(unreadable_paths) == 0
    core: dict[str, Any] = {
        "schema": EXTERNAL_SYSTEM_REA_SCHEMA,
        "target_name": root_path.name,
        "read_only": True,
        "max_files": max_files,
        "discovered_count": discovered_count,
        "scanned_count": scanned_count,
        "unreadable_count": len(unreadable_paths),
        "unreadable_paths": sorted(unreadable_paths),
        "skipped_symlinks": skipped_symlinks,
        "scan_truncated": truncated,
        "coverage_ratio": f"{scanned_count}/{discovered_count}",
        "coverage_pct": _v41_pct_str(scanned_count, discovered_count),
        "coverage_status": "COMPLETE" if complete else "PARTIAL_COVERAGE_HOLD",
        "language_counts": dict(sorted(lang_counts.items())),
        "layer_counts": layer_counts,
        "normalized_formats": ["SCIP", "STACK_GRAPHS", "ARCHIMATE"],
        "edge_count": len(edge_dicts),
        "circular_imports": cycles,
        "layer_violations": boundaries,
        "nodes": nodes,
        "edges": edge_dicts,
        "adapter_hooks": build_self_rea_adapter_hooks(),
        "contains_source_text": False,
        "binary_execution_performed": False,
        "governance_locks": _v41_governance_locks(),
        "AUTO_APPLY_ALLOWED": False,
    }
    return {**core, "scan_sha256": canonical_digest(core)}
