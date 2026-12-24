"""Deterministic read-only Self-REA snapshot diff and MNEMOSYNE learned-findings export.

100% Python stdlib. Never reads .git, keys, credentials, archives, model weights,
or customer data. Emits only approved source-relative metadata and hashes — zero
source code text and zero secrets.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SELF_REA_DIFF_SCHEMA = "valexii.sax_os.self_rea_diff.v1"
SELF_REA_LEARNED_SCHEMA = "valexii.sax_os.self_rea_learned_findings.v1"

_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".github",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        "dist",
        "build",
        "vendor",
    }
)
_EXCLUDED_EXTS: frozenset[str] = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".env",
        ".gguf",
        ".bin",
        ".pt",
        ".safetensors",
        ".zip",
        ".tar",
        ".gz",
        ".sqlite",
        ".db",
    }
)
_ALLOWED_EXTS: frozenset[str] = frozenset({".py", ".html", ".js", ".mjs", ".json", ".toml", ".md"})
_ROUTE_RE = re.compile(r'["\'](/api/[a-z0-9_/\-]+)["\']')


def _canonical_digest(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def collect_allowlisted_source_inventory(root: Path) -> dict[str, Any]:
    """Build deterministic SHA-256 inventory of authorized source files (zero source text)."""
    files: dict[str, dict[str, Any]] = {}
    parse_errors: list[dict[str, Any]] = []
    excluded_count = 0
    routes_observed: set[str] = set()
    test_count = 0
    module_count = 0

    for path in sorted(root.rglob("*"), key=lambda p: p.as_posix()):
        rel_parts = path.relative_to(root).parts
        if any(part in _SKIP_DIRS for part in rel_parts):
            excluded_count += 1
            continue
        if path.is_symlink() or not path.is_file():
            continue
        suffix = path.suffix.lower()
        name_lower = path.name.lower()
        if suffix in _EXCLUDED_EXTS or name_lower.startswith(".env") or "secret" in name_lower or "credential" in name_lower:
            excluded_count += 1
            continue
        if suffix not in _ALLOWED_EXTS:
            excluded_count += 1
            continue

        rel_posix = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        entry: dict[str, Any] = {
            "sha256": digest,
            "byte_size": len(raw),
            "observation_class": "OBSERVED_ARTIFACT",
        }
        if suffix == ".py":
            if rel_posix.startswith("tests/"):
                test_count += 1
            elif rel_posix.startswith("aurex/"):
                module_count += 1
            try:
                text = raw.decode("utf-8")
                tree = ast.parse(text, filename=rel_posix)
                entry["top_level_defs"] = sum(
                    1
                    for n in tree.body
                    if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                )
                for r in _ROUTE_RE.findall(text):
                    routes_observed.add(r)
            except (UnicodeDecodeError, SyntaxError) as exc:
                parse_errors.append(
                    {
                        "rel_path": rel_posix,
                        "error_class": type(exc).__name__,
                        "observation_class": "MISSING_EVIDENCE",
                    }
                )
        elif suffix == ".html":
            try:
                text = raw.decode("utf-8")
                for r in _ROUTE_RE.findall(text):
                    routes_observed.add(r)
            except UnicodeDecodeError as exc:
                parse_errors.append(
                    {
                        "rel_path": rel_posix,
                        "error_class": type(exc).__name__,
                        "observation_class": "MISSING_EVIDENCE",
                    }
                )
        files[rel_posix] = entry

    return {
        "file_count": len(files),
        "module_count_aurex": module_count,
        "test_count": test_count,
        "excluded_count": excluded_count,
        "parse_errors": parse_errors,
        "routes_observed": sorted(routes_observed),
        "files": files,
    }


def diff_self_rea_snapshots(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    inventory_summary: Mapping[str, Any] | None = None,
    capability_status: Mapping[str, Any] | None = None,
    source_root: Path | None = None,
) -> dict[str, Any]:
    """Compare two build_sax_os_self_rea_scene payloads (A -> B) without fabricating claims."""
    before_ents = {str(e["id"]): e for e in before.get("entities", []) if isinstance(e, Mapping) and "id" in e}
    after_ents = {str(e["id"]): e for e in after.get("entities", []) if isinstance(e, Mapping) and "id" in e}

    before_fils = {
        f"{f.get('from_id') or f.get('source')}->{f.get('to_id') or f.get('target')}"
        for f in before.get("filaments", [])
        if isinstance(f, Mapping)
    }
    after_fils = {
        f"{f.get('from_id') or f.get('source')}->{f.get('to_id') or f.get('target')}"
        for f in after.get("filaments", [])
        if isinstance(f, Mapping)
    }

    before_famix = before.get("famix_model", {}) if isinstance(before.get("famix_model"), Mapping) else {}
    after_famix = after.get("famix_model", {}) if isinstance(after.get("famix_model"), Mapping) else {}

    def _famix_ids(fm: Mapping[str, Any]) -> set[str]:
        return {
            str(item.get("id") or item.get("name"))
            for item in fm.get("entities", [])
            if isinstance(item, Mapping)
        }

    bf_ids = _famix_ids(before_famix)
    af_ids = _famix_ids(after_famix)

    changed_entities: list[str] = []
    for eid in sorted(set(before_ents) & set(after_ents)):
        if _canonical_digest(before_ents[eid]) != _canonical_digest(after_ents[eid]):
            changed_entities.append(eid)

    cap_summary: dict[str, Any] = {}
    if isinstance(capability_status, Mapping):
        cap_summary = {
            "active_local_count": int(capability_status.get("active_local_count", 0)),
            "hold_count": int(capability_status.get("hold_count", 0)),
            "bundle_sha256": capability_status.get("bundle_sha256"),
        }

    before_truncated = bool(before.get("scan_truncated"))
    after_truncated = bool(after.get("scan_truncated"))
    before_cov = before.get("coverage") if isinstance(before.get("coverage"), Mapping) else None
    after_cov = after.get("coverage") if isinstance(after.get("coverage"), Mapping) else None
    if before_cov is not None and before_cov.get("coverage_complete") is False:
        before_truncated = True
    if after_cov is not None and after_cov.get("coverage_complete") is False:
        after_truncated = True
    after_unscanned: set[str] = (
        {str(p) for p in after_cov.get("unscanned_module_paths", [])}
        if after_cov is not None
        else set()
    )
    after_ext_comp = (
        after.get("extraction_completeness")
        if isinstance(after.get("extraction_completeness"), Mapping)
        else {}
    )
    after_ext_truncated_mods: set[str] = {
        str(p) for p in after_ext_comp.get("extraction_truncated_module_paths", [])
    }

    raw_removed = sorted(set(before_ents) - set(after_ents))
    entities_removed: list[str] = []
    truncation_displaced: list[str] = []
    check_root = source_root if source_root is not None else Path(__file__).resolve().parents[1]
    for eid in raw_removed:
        # Handle famix:mod:aurex/foo.py, famix:cls:aurex/foo.py:Bar, self_rea:mod:layer:aurex/foo.py,
        # and famix:ns:aurex.sub namespace entities.
        rel_part = ""
        for token in eid.split(":"):
            if token.endswith(".py"):
                rel_part = token
                break
        if rel_part and (rel_part in after_unscanned or rel_part in after_ext_truncated_mods):
            truncation_displaced.append(eid)
        elif after_truncated and rel_part.endswith(".py") and (check_root / rel_part).is_file():
            truncation_displaced.append(eid)
        elif after_truncated and eid.startswith("famix:ns:"):
            ns_dir = eid[len("famix:ns:") :].replace(".", "/")
            if any(p.startswith(ns_dir + "/") for p in after_unscanned) or (check_root / ns_dir).is_dir():
                truncation_displaced.append(eid)
            else:
                entities_removed.append(eid)
        else:
            entities_removed.append(eid)

    core: dict[str, Any] = {
        "schema": SELF_REA_DIFF_SCHEMA,
        "before_scene_sha256": before.get("scene_sha256") or before.get("export_sha256"),
        "after_scene_sha256": after.get("scene_sha256") or after.get("export_sha256"),
        "scene_changed": (
            (before.get("scene_sha256") or before.get("export_sha256"))
            != (after.get("scene_sha256") or after.get("export_sha256"))
        ),
        "scan_truncated": {"before": before_truncated, "after": after_truncated},
        "coverage": {
            "before": (
                {k: v for k, v in before_cov.items() if k != "unscanned_module_paths"}
                if before_cov is not None
                else None
            ),
            "after": (
                {k: v for k, v in after_cov.items() if k != "unscanned_module_paths"}
                if after_cov is not None
                else None
            ),
        },
        "unscanned_interpretation": "UNSCANNED_NOT_REMOVED",
        "before_mse_sha256": before_famix.get("mse_sha256"),
        "after_mse_sha256": after_famix.get("mse_sha256"),
        "counts": {
            "entities_before": len(before_ents),
            "entities_after": len(after_ents),
            "entities_delta": len(after_ents) - len(before_ents),
            "filaments_before": len(before_fils),
            "filaments_after": len(after_fils),
            "filaments_delta": len(after_fils) - len(before_fils),
            "famix_entities_before": len(before_famix.get("entities", [])),
            "famix_entities_after": len(after_famix.get("entities", [])),
            "famix_relations_before": len(before_famix.get("relations", [])),
            "famix_relations_after": len(after_famix.get("relations", [])),
        },
        "entities_added": sorted(set(after_ents) - set(before_ents)),
        "entities_removed": entities_removed,
        "truncation_displaced": truncation_displaced,
        "entities_changed": changed_entities,
        "filaments_added": sorted(after_fils - before_fils),
        "filaments_removed": sorted(before_fils - after_fils),
        "famix_entities_added": sorted(af_ids - bf_ids)[:64],
        "famix_entities_removed": sorted(bf_ids - af_ids)[:64],
        "observation_classes_preserved": [
            "OBSERVED_ARTIFACT",
            "DERIVED",
            "CANDIDATE_HYPOTHESIS",
            "MISSING_EVIDENCE",
            "QUARANTINE",
        ],
        "unresolved_dynamic_relations_note": (
            "Static AST/FAMIX reconstruction cannot prove dynamic dispatch, runtime reflection, "
            "financial correctness, or security safety."
        ),
        "contains_source_text": False,
        "contains_secrets": False,
        "inventory_summary": (
            {k: v for k, v in inventory_summary.items() if k != "files"}
            if isinstance(inventory_summary, Mapping)
            else None
        ),
        "capability_summary": cap_summary,
        "mnemosyne_learned_record": {
            "schema": SELF_REA_LEARNED_SCHEMA,
            "mode": "MEASURE_COMPARE_REVIEW",
            "autonomous_learning_claimed": False,
            "model_training_performed": False,
            "self_approval_granted": False,
            "independent_review": "HOLD",
        },
    }
    core["diff_sha256"] = _canonical_digest(core)
    return core
