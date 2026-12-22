"""Product-neutral SAX.OS Core REA Visual Engine (VALEXII).

100% Python standard library. Fail-closed, deterministic, strictly read-only.
Zero binary execution, zero subprocesses, zero DISPATER accounting math.

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface.
- Products: DISPATER, MEDAURUS (product-neutral core under umbrella VALEXII).
- Pipeline: Evidence -> Qualification -> Reality -> Authority -> Effect.
- UNKNOWN / UNAVAILABLE / missing evidence never defaults to PASS or SAFE.
- Strict separation between OBSERVED_ARTIFACT and CANDIDATE_HYPOTHESIS.
- Locks: INDEPENDENT_ACCEPTANCE=HOLD | PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE |
  COMPLIANCE_AUTHORITY=NONE | PERMITTED_EFFECT=NONE | MERGE=NONE | PUSH=NONE |
  PAID_FALLBACK=OFF.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

SAX_OS_REA_SCENE_SCHEMA = "sax.os.rea_visual_scene.v1"
SELF_REA_FAMIX_SCHEMA = "sax.os.self_rea_famix.v1"
AI_TO_AI_HANDOFF_SCHEMA = "sax.os.rea_ai_handoff.v1"
REA_EVIDENCE_ADAPTER_KIND = "REA_EVIDENCE_EXPORT_JSON"
REA_COMPARE_ADAPTER_KIND = "REA_COMPARE_DIFF_JSON"
SEARCH_INDEX_SCHEMA = "valexii.dispater.surface.search_index.v1"
SEARCH_EMPTY_STATE = "NO_MATCH_IN_OBSERVED_SCENE"
MAX_SEARCH_TOKENS = 32
MAX_SEARCH_RESULTS = 10
MAX_SELF_REA_MODULES = 48
MAX_SELF_REA_CALLS_PER_MODULE = 12
MAX_REA_EVIDENCE_ITEMS = 48
AMELIORATION_BUCKETS: tuple[str, ...] = (
    "KEEP_DETERMINISTIC",
    "AI_TRIAGE_DRAFT",
    "ELIMINATE_DUPLICATE",
    "HOLD_MISSING_PROOF",
)
FAMIX_ENTITY_TYPES: tuple[str, ...] = (
    "FAMIX.Namespace",
    "FAMIX.Module",
    "FAMIX.Class",
    "FAMIX.Function",
    "FAMIX.Import",
    "FAMIX.Contract",
    "FAMIX.Inhibitor",
)
FAMIX_RELATION_TYPES: tuple[str, ...] = (
    "FAMIX.ImportCoupling",
    "FAMIX.Invocation",
    "FAMIX.AmeliorationProposal",
)
SEARCH_RANKING_TIERS: tuple[str, ...] = (
    "EXACT_IDENTIFIER",
    "EXACT_PROVENANCE_REF",
    "IDENTIFIER_PREFIX",
    "FINDING_CLASSIFICATION",
    "ADAPTER_OR_GOVERNANCE_STATE",
    "GENERAL_TOKEN",
)

ALLOWED_LENSES: tuple[str, ...] = ("generic", "dispater", "medaurus")
LAYERS: tuple[str, ...] = ("intake", "audit", "gate", "surface")
OBSERVATION_CLASSES: tuple[str, ...] = ("OBSERVED_ARTIFACT", "CANDIDATE_HYPOTHESIS")
TELEMETRY_CLASSES: tuple[str, ...] = (
    "DERIVED_RELATIONSHIP",
    "OBSERVED_EVENT",
    "PRESENTATION_INTERPOLATION",
)
ASSEMBLY_STAGES: tuple[str, ...] = (
    "ASSEMBLED",
    "AXIAL_SPLIT",
    "ISOLATED_CHAIN",
    "HOLD_QUARANTINE",
)
PROJECTION_PLANES: tuple[str, ...] = ("XZ", "XY", "YZ")
CUTAWAY_AXES: tuple[str, ...] = ("X", "Y", "Z")
LOD_TIERS: tuple[str, ...] = ("LOD0_CHASSIS", "LOD1_CHAMBER", "LOD2_DETAIL")

HOLD_INHIBITORS: tuple[str, ...] = (
    "HOLD",
    "INDEPENDENT_ACCEPTANCE_HOLD",
    "PRODUCTION_HOLD",
    "BINARY_EXECUTION_FORBIDDEN",
    "EXTERNAL_TOOL_NOT_EXECUTED",
    "UNQUALIFIED_HYPOTHESIS_HOLD",
    "MISSING_EVIDENCE_HOLD",
    "HOLD_LICENSE_REVIEW",
    "UNVERIFIED_BEHAVIOR_HOLD",
)

COMPARISON_RECOMMENDATION_ACTIONS: tuple[str, ...] = (
    "RETAIN",
    "EVALUATE_ADAPTATION",
    "COMBINE_SELECTIVELY",
    "CONSOLIDATE",
    "INVESTIGATE",
    "QUARANTINE",
)
ALLOWED_REA_SCENARIOS: tuple[str, ...] = (
    "oss_rea_adaptation",
    "medaurus_containment",
)
MEDAURUS_CONTAINMENT_HULL = "OCTAGONAL_LATCHED_CONTAINMENT"
SCENARIO_PACK_SCHEMA = "valexii.sax_os.scenario_pack.v1"
MNEMOSYNE_RECORD_SCHEMA = "valexii.sax_os.mnemosyne_record.v1"
DEFAULT_SCENARIOS_DIR = Path(__file__).resolve().parents[1] / "examples" / "industrial_synthetic" / "scenarios"

GOVERNANCE_LOCKS: dict[str, str] = {
    "INDEPENDENT_ACCEPTANCE": "HOLD",
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "MERGE": "NONE",
    "PUSH": "NONE",
    "PAID_FALLBACK": "OFF",
    "STATUS": "ADVISORY_ONLY",
}

MAX_MANIFEST_BYTES = 1_048_576  # 1 MiB strict static JSON manifest cap
MAX_SOURCE_FILE_BYTES = 524_288  # 512 KiB per static source file
MAX_SCAN_FILES = 48
MAX_MANIFEST_ENTITIES = 48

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
        "releases",
        "dist",
        "build",
    }
)
_SKIP_SUFFIXES: tuple[str, ...] = (".egg-info",)

_GENERIC_SOURCE_EXTS: frozenset[str] = frozenset({".py"})
_MEDAURUS_SOURCE_EXTS: frozenset[str] = frozenset({".py", ".kt", ".java", ".xml"})
_TOKEN_RE = re.compile(r"[a-z0-9_.:/-]+")


def canonical_digest(payload: Any) -> str:
    """Deterministic SHA-256 over canonical sorted-key JSON (no NaN/Inf)."""
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _depth_key(pos: list[float]) -> float:
    return round(pos[0] * 0.62 - pos[1] * 0.34 + pos[2] * 0.71, 4)


def _projection_hint_for_entity(
    *,
    layer: str,
    primitive: str,
    observation_class: str,
    wireframe: bool,
) -> dict[str, str]:
    """Return deterministic, read-only 2.75D cutaway/LOD presentation metadata."""
    if wireframe or primitive == "chamber":
        lod_tier = "LOD0_CHASSIS"
    elif primitive in ("latch", "plate"):
        lod_tier = "LOD1_CHAMBER"
    else:
        lod_tier = "LOD2_DETAIL"

    if observation_class == "CANDIDATE_HYPOTHESIS":
        plane = "XY"
        cutaway_axis = "Z"
    elif layer in ("gate", "surface"):
        plane = "XY"
        cutaway_axis = "X"
    else:
        plane = "XZ"
        cutaway_axis = "X"

    return {
        "plane": plane,
        "cutaway_axis": cutaway_axis,
        "lod_tier": lod_tier,
        "telemetry_class": "PRESENTATION_INTERPOLATION",
    }


def _safe_str(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _extract_tokens(*values: Any) -> list[str]:
    seen: set[str] = set()
    tokens: list[str] = []
    for val in values:
        if val is None:
            continue
        if isinstance(val, (list, tuple, set)):
            for item in val:
                for tok in _TOKEN_RE.findall(str(item).lower()):
                    if tok not in seen:
                        seen.add(tok)
                        tokens.append(tok)
                        if len(tokens) >= MAX_SEARCH_TOKENS:
                            return tokens
        else:
            for tok in _TOKEN_RE.findall(str(val).lower()):
                if tok not in seen:
                    seen.add(tok)
                    tokens.append(tok)
                    if len(tokens) >= MAX_SEARCH_TOKENS:
                        return tokens
    return tokens


def _camera_presets() -> dict[str, dict[str, Any]]:
    return {
        "overview": {
            "id": "overview",
            "label": "Overview",
            "projection": "orthographic",
            "position": [15.5, 13.5, 22.0],
            "target": [0.0, 0.0, 0.0],
            "orientation": {
                "yaw_deg": -33.0,
                "pitch_deg": 27.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 0.94,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "intake_artifacts": {
            "id": "intake_artifacts",
            "label": "Observed",
            "projection": "orthographic",
            "position": [-2.0, 8.2, 14.5],
            "target": [-8.2, 0.2, 0.0],
            "orientation": {
                "yaw_deg": -24.0,
                "pitch_deg": 25.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.32,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "audit_hypotheses": {
            "id": "audit_hypotheses",
            "label": "Hypotheses",
            "projection": "orthographic",
            "position": [7.0, 9.0, 15.0],
            "target": [0.0, 0.2, 0.0],
            "orientation": {
                "yaw_deg": -26.0,
                "pitch_deg": 27.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.32,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "gate_interlock": {
            "id": "gate_interlock",
            "label": "Gate HOLD",
            "projection": "orthographic",
            "position": [16.5, 8.2, 13.5],
            "target": [8.4, 0.2, 0.0],
            "orientation": {
                "yaw_deg": -36.0,
                "pitch_deg": 26.0,
                "roll_deg": 0.0,
                "up": [0.0, 1.0, 0.0],
            },
            "zoom": 1.42,
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
    }


def _iter_static_source_files(root: Path, lens: str) -> tuple[list[Path], bool]:
    """Deterministically collect bounded static source files under target_root."""
    allowed_exts = _MEDAURUS_SOURCE_EXTS if lens == "medaurus" else _GENERIC_SOURCE_EXTS
    collected: list[Path] = []
    truncated = False

    def _walk(current: Path) -> None:
        nonlocal truncated
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        dirs: list[Path] = []
        files: list[Path] = []
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in _SKIP_DIRS or entry.name.endswith(_SKIP_SUFFIXES):
                    continue
                if entry.name.startswith("."):
                    continue
                dirs.append(entry)
            elif entry.is_file():
                if entry.suffix.lower() in allowed_exts:
                    files.append(entry)
        for fpath in files:
            if len(collected) >= MAX_SCAN_FILES:
                truncated = True
                return
            collected.append(fpath)
        for dpath in dirs:
            if truncated:
                return
            _walk(dpath)

    _walk(root)
    return collected, truncated


def _analyze_python_ast(rel_posix: str, raw_bytes: bytes) -> dict[str, Any]:
    """Static stdlib AST summary of a single Python source file (zero execution)."""
    file_hash = sha256_bytes(raw_bytes)
    if len(raw_bytes) > MAX_SOURCE_FILE_BYTES:
        return {
            "rel_path": rel_posix,
            "file_sha256": file_hash,
            "byte_size": len(raw_bytes),
            "parse_status": "OVERSIZED_SKIPPED_HOLD",
            "line_count": 0,
            "classes": [],
            "functions": [],
            "imports": [],
        }
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "rel_path": rel_posix,
            "file_sha256": file_hash,
            "byte_size": len(raw_bytes),
            "parse_status": "NON_UTF8_HOLD",
            "line_count": 0,
            "classes": [],
            "functions": [],
            "imports": [],
        }

    line_count = text.count("\n") + (1 if text else 0)
    try:
        tree = ast.parse(text, filename=rel_posix)
    except SyntaxError as exc:
        return {
            "rel_path": rel_posix,
            "file_sha256": file_hash,
            "byte_size": len(raw_bytes),
            "parse_status": "SYNTAX_ERROR_HOLD",
            "syntax_error_line": exc.lineno or 0,
            "line_count": line_count,
            "classes": [],
            "functions": [],
            "imports": [],
        }

    classes: list[str] = []
    functions: list[str] = []
    imports_set: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node.name)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports_set.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports_set.add(node.module)
            for alias in node.names:
                if alias.name and alias.name != "*":
                    imports_set.add(f"{node.module}.{alias.name}")

    return {
        "rel_path": rel_posix,
        "file_sha256": file_hash,
        "byte_size": len(raw_bytes),
        "parse_status": "PARSED_AST_OBSERVED",
        "line_count": line_count,
        "classes": sorted(classes)[:24],
        "functions": sorted(functions)[:32],
        "imports": sorted(imports_set)[:32],
    }


def _analyze_medaurus_static_file(rel_posix: str, raw_bytes: bytes) -> dict[str, Any]:
    """Read-only static inspection for MEDAURUS Android artifacts (.xml/.kt/.java)."""
    file_hash = sha256_bytes(raw_bytes)
    suffix = Path(rel_posix).suffix.lower()
    result: dict[str, Any] = {
        "rel_path": rel_posix,
        "file_sha256": file_hash,
        "byte_size": len(raw_bytes),
        "artifact_kind": suffix.lstrip(".").upper(),
        "parse_status": "HASHED_STATIC_ARTIFACT",
        "permissions": [],
        "exported_components": [],
    }
    if len(raw_bytes) > MAX_SOURCE_FILE_BYTES:
        result["parse_status"] = "OVERSIZED_SKIPPED_HOLD"
        return result
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        result["parse_status"] = "NON_UTF8_HOLD"
        return result

    result["line_count"] = text.count("\n") + (1 if text else 0)
    if suffix == ".xml":
        try:
            root_el = ET.fromstring(text)
        except ET.ParseError:
            result["parse_status"] = "XML_PARSE_ERROR_HOLD"
            return result
        result["parse_status"] = "PARSED_XML_OBSERVED"
        result["xml_root_tag"] = root_el.tag.rsplit("}", 1)[-1]
        perms: list[str] = []
        exported: list[dict[str, str]] = []
        for elem in root_el.iter():
            tag = elem.tag.rsplit("}", 1)[-1]
            name_val = ""
            exported_val = ""
            for attr_k, attr_v in elem.attrib.items():
                local_k = attr_k.rsplit("}", 1)[-1]
                if local_k == "name":
                    name_val = attr_v
                elif local_k == "exported":
                    exported_val = attr_v.lower()
            if tag == "uses-permission" and name_val:
                perms.append(name_val)
            elif tag in ("activity", "service", "receiver", "provider") and exported_val == "true":
                exported.append({"component_type": tag, "name": name_val or "UNNAMED"})
        result["permissions"] = sorted(set(perms))[:32]
        result["exported_components"] = sorted(
            exported, key=lambda c: (c["component_type"], c["name"])
        )[:24]
    elif suffix in (".kt", ".java"):
        class_names = sorted(set(re.findall(r"\b(?:class|interface|object)\s+([A-Za-z_][A-Za-z0-9_]*)", text)))
        result["parse_status"] = "SCANNED_JVM_SOURCE_OBSERVED"
        result["declared_types"] = class_names[:24]
    return result


def _detect_manifest_kind(data: Any) -> str:
    """Classify a static JSON manifest; fail closed on unrecognized schemas."""
    if isinstance(data, list):
        for item in data[:10]:
            if isinstance(item, Mapping):
                fm3 = str(item.get("FM3") or item.get("fm3") or item.get("type") or "")
                if fm3.upper().startswith("FAMIX"):
                    return "famix"
                if any(
                    k in item
                    for k in ("delta_kind", "diff_kind", "change_type", "baseline_ref", "candidate_ref")
                ):
                    return "rea_compare"
                if any(
                    k in item
                    for k in ("evidence_id", "evidence_sha256", "artifact_sha256", "evidence_kind")
                ):
                    return "rea_evidence"
                if any(k in item for k in ("from", "to", "from_addr", "to_addr", "xrefs", "refs", "offset", "addr")):
                    return "xref"
        raise ValueError(
            "Unsupported list manifest format; expected Moose/FAMIX, rizin/Ghidra xref, "
            "REA evidence-export, or rea-compare diff JSON"
        )

    if not isinstance(data, Mapping):
        raise ValueError("Manifest JSON root must be an object or array")

    explicit = str(
        data.get("adapter")
        or data.get("format")
        or data.get("schema")
        or data.get("tool")
        or ""
    ).lower()
    if any(tok in explicit for tok in ("rea-compare", "rea_compare", "compare_diff", "rea.compare")) or (
        "rea" in explicit and ("compare" in explicit or "diff" in explicit)
    ):
        return "rea_compare"
    if any(
        tok in explicit
        for tok in ("rea-evidence", "rea_evidence", "evidence_export", "evidence-export", "rea.evidence")
    ) or ("rea" in explicit and ("evidence" in explicit or "export" in explicit or "bundle" in explicit)):
        return "rea_evidence"
    if any(tok in explicit for tok in ("famix", "moose", "mse")):
        return "famix"
    if any(tok in explicit for tok in ("rizin", "radare", "ghidra", "xref")):
        return "xref"

    if "entities" in data and isinstance(data["entities"], list):
        for item in data["entities"][:10]:
            if isinstance(item, Mapping):
                tval = str(item.get("FM3") or item.get("fm3") or item.get("type") or "")
                if tval.upper().startswith("FAMIX"):
                    return "famix"
    if any(k in data for k in ("invocations", "accesses", "inheritances", "famix_version")):
        return "famix"
    if any(k in data for k in ("xrefs", "references")) or (
        isinstance(data.get("functions"), list)
        and any(
            isinstance(f, Mapping) and any(ak in f for ak in ("addr", "address", "offset", "entry_point"))
            for f in data["functions"][:10]
        )
    ):
        return "xref"
    if any(k in data for k in ("compare_diffs", "deltas", "diffs")) or (
        any(
            k in data
            for k in (
                "baseline_sha256",
                "candidate_sha256",
                "baseline_bundle",
                "candidate_bundle",
                "left_bundle",
                "right_bundle",
            )
        )
        and any(k in data for k in ("added", "removed", "changed", "modified", "changes", "diffs", "deltas"))
    ):
        return "rea_compare"
    if (
        any(k in data for k in ("evidence_items", "evidence_bundle", "observed_artifacts", "inferred_links"))
        or ("evidence" in data and isinstance(data["evidence"], list))
        or (
            "artifacts" in data
            and isinstance(data["artifacts"], list)
            and any(k in data for k in ("bundle_id", "target", "rea_version", "inferred_links", "links", "claims"))
        )
    ):
        return "rea_evidence"

    raise ValueError(
        "Unrecognized static manifest JSON; expected Moose/FAMIX, rizin/Ghidra xref, "
        "REA evidence-export, or rea-compare diff schema"
    )


def _ingest_famix_manifest(
    filename: str,
    file_hash: str,
    data: Any,
) -> dict[str, Any]:
    """Parse a static Moose/FAMIX-style JSON export (zero execution)."""
    raw_entities: list[Mapping[str, Any]] = []
    raw_relations: list[Mapping[str, Any]] = []

    if isinstance(data, list):
        for item in data:
            if not isinstance(item, Mapping):
                continue
            ftype = _safe_str(item.get("FM3") or item.get("fm3") or item.get("type"), "FAMIX.Entity")
            if ftype.endswith(("Invocation", "Access", "Inheritance", "Reference")):
                raw_relations.append(item)
            else:
                raw_entities.append(item)
    elif isinstance(data, Mapping):
        for key in ("entities", "nodes", "elements", "classes", "methods"):
            val = data.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, Mapping):
                        ftype = _safe_str(
                            item.get("FM3") or item.get("fm3") or item.get("type"),
                            "FAMIX.Class" if key == "classes" else "FAMIX.Method" if key == "methods" else "FAMIX.Entity",
                        )
                        if ftype.endswith(("Invocation", "Access", "Inheritance", "Reference")):
                            raw_relations.append(item)
                        else:
                            raw_entities.append({**item, "_inferred_type": ftype})
        for key in ("relations", "edges", "invocations", "accesses", "inheritances", "references"):
            val = data.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, Mapping):
                        raw_relations.append({**item, "_rel_bucket": key})

    observed: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_entities[:MAX_MANIFEST_ENTITIES]):
        ftype = _safe_str(
            item.get("FM3") or item.get("fm3") or item.get("type") or item.get("_inferred_type"),
            "FAMIX.Entity",
        )
        raw_id = _safe_str(item.get("id") or item.get("uid") or item.get("name"), f"ent_{idx + 1}")
        name = _safe_str(item.get("name") or item.get("qualifiedName"), raw_id)
        anchor = item.get("sourceAnchor") or item.get("source_anchor") or item.get("file") or ""
        if isinstance(anchor, Mapping):
            anchor_str = _safe_str(anchor.get("fileName") or anchor.get("path") or anchor.get("ref"))
        else:
            anchor_str = _safe_str(anchor)
        observed.append(
            {
                "raw_id": raw_id,
                "name": name,
                "famix_type": ftype,
                "source_anchor": anchor_str,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
            }
        )
    observed.sort(key=lambda e: (e["famix_type"], e["name"], e["raw_id"]))

    candidates: list[dict[str, Any]] = []
    for idx, rel in enumerate(raw_relations[:MAX_MANIFEST_ENTITIES]):
        rtype = _safe_str(
            rel.get("FM3") or rel.get("fm3") or rel.get("type") or rel.get("_rel_bucket"),
            "FAMIX.Relation",
        )
        src = _safe_str(
            rel.get("sender")
            or rel.get("from")
            or rel.get("source")
            or rel.get("subclass")
            or rel.get("accessor"),
            f"src_{idx + 1}",
        )
        dst = _safe_str(
            rel.get("receiver")
            or rel.get("candidates")
            or rel.get("to")
            or rel.get("target")
            or rel.get("superclass")
            or rel.get("variable"),
            f"dst_{idx + 1}",
        )
        candidates.append(
            {
                "rel_id": _safe_str(rel.get("id"), f"famix_rel_{idx + 1}"),
                "relation_type": rtype,
                "from_ref": src,
                "to_ref": dst,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "CANDIDATE_HYPOTHESIS",
            }
        )
    candidates.sort(key=lambda r: (r["relation_type"], r["from_ref"], r["to_ref"], r["rel_id"]))

    return {
        "adapter_kind": "MOOSE_FAMIX_JSON",
        "filename": filename,
        "file_sha256": file_hash,
        "binary_execution_performed": False,
        "observed_entities": observed,
        "candidate_relations": candidates,
    }


def _ingest_xref_manifest(
    filename: str,
    file_hash: str,
    data: Any,
) -> dict[str, Any]:
    """Parse a static rizin/Ghidra xref JSON manifest (strictly zero binary execution)."""
    tool_name = "RIZIN_OR_GHIDRA_STATIC_JSON"
    raw_funcs: list[Mapping[str, Any]] = []
    raw_xrefs: list[Mapping[str, Any]] = []

    if isinstance(data, list):
        for item in data:
            if not isinstance(item, Mapping):
                continue
            if any(k in item for k in ("from", "to", "from_addr", "to_addr", "ref_type", "xref_type")):
                raw_xrefs.append(item)
            else:
                raw_funcs.append(item)
    elif isinstance(data, Mapping):
        raw_tool = _safe_str(data.get("tool") or data.get("exporter") or data.get("source_tool"))
        if raw_tool:
            tool_name = raw_tool.upper()
        for key in ("functions", "symbols", "entries"):
            val = data.get(key)
            if isinstance(val, list):
                raw_funcs.extend(x for x in val if isinstance(x, Mapping))
        for key in ("xrefs", "references", "edges", "calls"):
            val = data.get(key)
            if isinstance(val, list):
                raw_xrefs.extend(x for x in val if isinstance(x, Mapping))

    observed_symbols: list[dict[str, Any]] = []
    for idx, fn in enumerate(raw_funcs[:MAX_MANIFEST_ENTITIES]):
        addr = _safe_str(
            fn.get("addr") or fn.get("address") or fn.get("offset") or fn.get("entry_point"),
            f"0x{idx:04x}",
        )
        name = _safe_str(fn.get("name") or fn.get("symbol"), f"sub_{addr}")
        observed_symbols.append(
            {
                "symbol_name": name,
                "address": addr,
                "size_bytes": int(fn.get("size") or 0) if isinstance(fn.get("size"), int) else 0,
                "tool": tool_name,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
            }
        )
    observed_symbols.sort(key=lambda s: (s["address"], s["symbol_name"]))

    candidate_xrefs: list[dict[str, Any]] = []
    for idx, xr in enumerate(raw_xrefs[:MAX_MANIFEST_ENTITIES]):
        from_ref = _safe_str(
            xr.get("from_func") or xr.get("from_name") or xr.get("from_addr") or xr.get("from"),
            f"from_{idx + 1}",
        )
        to_ref = _safe_str(
            xr.get("to_func") or xr.get("to_name") or xr.get("to_addr") or xr.get("to"),
            f"to_{idx + 1}",
        )
        xref_type = _safe_str(xr.get("type") or xr.get("xref_type") or xr.get("ref_type"), "CALL_OR_DATA")
        candidate_xrefs.append(
            {
                "xref_id": _safe_str(xr.get("id"), f"xref_{idx + 1}"),
                "from_ref": from_ref,
                "to_ref": to_ref,
                "xref_type": xref_type.upper(),
                "hypothesis_note": _safe_str(
                    xr.get("hypothesis") or xr.get("note"),
                    "STATIC_XREF_CANDIDATE_UNVERIFIED",
                ),
                "tool": tool_name,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "CANDIDATE_HYPOTHESIS",
                "binary_execution_performed": False,
            }
        )
    candidate_xrefs.sort(key=lambda x: (x["from_ref"], x["to_ref"], x["xref_type"], x["xref_id"]))

    return {
        "adapter_kind": "RIZIN_GHIDRA_XREF_JSON",
        "tool": tool_name,
        "filename": filename,
        "file_sha256": file_hash,
        "binary_execution_performed": False,
        "observed_symbols": observed_symbols,
        "candidate_xrefs": candidate_xrefs,
    }


def _ingest_rea_evidence_manifest(
    filename: str,
    file_hash: str,
    data: Any,
) -> dict[str, Any]:
    """Parse a static REA (Reverse Engineer Anything) evidence-export JSON (zero execution)."""
    bundle_id = Path(filename).stem
    source_tool = "REA_EVIDENCE_EXPORT"
    raw_evidence: list[Mapping[str, Any]] = []
    raw_links: list[Mapping[str, Any]] = []

    if isinstance(data, list):
        for item in data:
            if not isinstance(item, Mapping):
                continue
            if any(k in item for k in ("from_ref", "to_ref", "inferred", "hypothesis", "link_kind")):
                raw_links.append(item)
            else:
                raw_evidence.append(item)
    elif isinstance(data, Mapping):
        bundle_id = _safe_str(
            data.get("bundle_id") or data.get("export_id") or data.get("id"),
            bundle_id,
        )
        raw_tool = _safe_str(data.get("tool") or data.get("exporter") or data.get("source_tool"))
        if raw_tool:
            source_tool = raw_tool.upper()
        for key in ("evidence_items", "evidence", "artifacts", "observed_artifacts"):
            val = data.get(key)
            if isinstance(val, list):
                raw_evidence.extend(x for x in val if isinstance(x, Mapping))
        for key in ("inferred_links", "links", "candidate_links", "hypotheses", "inferred_edges", "claims"):
            val = data.get(key)
            if isinstance(val, list):
                raw_links.extend(x for x in val if isinstance(x, Mapping))

    observed_evidence: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_evidence[:MAX_REA_EVIDENCE_ITEMS]):
        ev_id = _safe_str(item.get("evidence_id") or item.get("id") or item.get("uid"), f"ev_{idx + 1}")
        source_ref = _safe_str(
            item.get("source_ref")
            or item.get("path")
            or item.get("file")
            or item.get("locator")
            or item.get("anchor")
        )
        label = _safe_str(
            item.get("label") or item.get("name") or item.get("title") or source_ref,
            ev_id,
        )
        item_kind = _safe_str(
            item.get("kind") or item.get("evidence_kind") or item.get("type"),
            "EVIDENCE_ITEM",
        ).upper()
        ev_sha = _safe_str(
            item.get("sha256")
            or item.get("evidence_sha256")
            or item.get("artifact_sha256")
            or item.get("digest")
        )
        observed_evidence.append(
            {
                "evidence_id": ev_id,
                "label": label,
                "item_kind": item_kind,
                "source_ref": source_ref,
                "evidence_sha256": ev_sha,
                "bundle_id": bundle_id,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "OBSERVED_ARTIFACT",
                "binary_execution_performed": False,
            }
        )
    observed_evidence.sort(key=lambda e: (e["item_kind"], e["evidence_id"], e["source_ref"]))

    inferred_links: list[dict[str, Any]] = []
    for idx, lnk in enumerate(raw_links[:MAX_REA_EVIDENCE_ITEMS]):
        link_id = _safe_str(lnk.get("link_id") or lnk.get("id") or lnk.get("uid"), f"rea_link_{idx + 1}")
        link_kind = _safe_str(
            lnk.get("link_kind") or lnk.get("kind") or lnk.get("relation") or lnk.get("type"),
            "INFERRED_LINK",
        ).upper()
        from_ref = _safe_str(
            lnk.get("from_ref") or lnk.get("from") or lnk.get("source") or lnk.get("source_id"),
            f"src_{idx + 1}",
        )
        to_ref = _safe_str(
            lnk.get("to_ref") or lnk.get("to") or lnk.get("target") or lnk.get("target_id"),
            f"dst_{idx + 1}",
        )
        rationale = _safe_str(
            lnk.get("rationale") or lnk.get("hypothesis") or lnk.get("note") or lnk.get("summary"),
            "REA_INFERRED_LINK_UNVERIFIED",
        )
        inferred_links.append(
            {
                "link_id": link_id,
                "link_kind": link_kind,
                "from_ref": from_ref,
                "to_ref": to_ref,
                "rationale": rationale,
                "bundle_id": bundle_id,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "CANDIDATE_HYPOTHESIS",
                "hold_state": "HOLD",
                "requires_human_review": True,
                "binary_execution_performed": False,
            }
        )
    inferred_links.sort(key=lambda r: (r["link_kind"], r["from_ref"], r["to_ref"], r["link_id"]))

    result_ev: dict[str, Any] = {
        "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
        "bundle_id": bundle_id,
        "source_tool": source_tool,
        "filename": filename,
        "file_sha256": file_hash,
        "binary_execution_performed": False,
        "observed_evidence": observed_evidence,
        "inferred_links": inferred_links,
    }
    if isinstance(data, Mapping):
        raw_lic = data.get("license_governance")
        if isinstance(raw_lic, Mapping):
            self_cert = bool(raw_lic.get("self_certified_license", True))
            verified = raw_lic.get("license_verified_by_spdx_or_human") is True
            # Fail-closed: self-certified or unverified licenses are ALWAYS rejected under HOLD_LICENSE_REVIEW
            rejected = self_cert or not verified
            result_ev["license_governance"] = {
                "declared_license": _safe_str(raw_lic.get("declared_license"), "UNKNOWN"),
                "self_certified_license": self_cert,
                "license_verified_by_spdx_or_human": verified,
                "self_certified_license_rejected": rejected,
                "verdict": "HOLD_LICENSE_REVIEW" if rejected else "SPDX_VERIFIED_PENDING_HUMAN",
                "reason": _safe_str(
                    raw_lic.get("reason"),
                    "Self-certified licenses are rejected; independent SPDX review required.",
                ),
            }
        raw_beh = data.get("behavior_verification")
        if isinstance(raw_beh, Mapping):
            beh_ok = raw_beh.get("behavior_verified") is True
            result_ev["behavior_verification"] = {
                "behavior_verified": beh_ok,
                "verdict": "UNVERIFIED_BEHAVIOR_HOLD" if not beh_ok else "OBSERVED_VERIFIED_PENDING_HUMAN",
                "reason": _safe_str(
                    raw_beh.get("reason"),
                    "External behavior is unverified; zero execution permitted.",
                ),
            }
    return result_ev


def _ingest_rea_compare_manifest(
    filename: str,
    file_hash: str,
    data: Any,
) -> dict[str, Any]:
    """Parse a static rea-compare diff manifest JSON (zero execution, fail-closed)."""
    compare_id = Path(filename).stem
    baseline_bundle = ""
    candidate_bundle = ""
    baseline_sha256 = ""
    candidate_sha256 = ""
    raw_diffs: list[tuple[str, Mapping[str, Any]]] = []

    if isinstance(data, list):
        for item in data:
            if isinstance(item, Mapping):
                dk = _safe_str(
                    item.get("delta_kind") or item.get("diff_kind") or item.get("change_type") or item.get("kind"),
                    "CHANGED",
                ).upper()
                raw_diffs.append((dk, item))
    elif isinstance(data, Mapping):
        compare_id = _safe_str(
            data.get("compare_id") or data.get("diff_id") or data.get("bundle_id") or data.get("id"),
            compare_id,
        )
        baseline_bundle = _safe_str(data.get("baseline_bundle") or data.get("left_bundle") or data.get("baseline"))
        candidate_bundle = _safe_str(data.get("candidate_bundle") or data.get("right_bundle") or data.get("candidate"))
        baseline_sha256 = _safe_str(data.get("baseline_sha256") or data.get("left_sha256"))
        candidate_sha256 = _safe_str(data.get("candidate_sha256") or data.get("right_sha256"))

        for key in ("compare_diffs", "diffs", "deltas", "changes"):
            val = data.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, Mapping):
                        dk = _safe_str(
                            item.get("delta_kind")
                            or item.get("diff_kind")
                            or item.get("change_type")
                            or item.get("kind"),
                            "CHANGED",
                        ).upper()
                        raw_diffs.append((dk, item))

        for bucket_key, default_kind in (
            ("added", "ADDED"),
            ("removed", "REMOVED"),
            ("changed", "CHANGED"),
            ("modified", "CHANGED"),
        ):
            val = data.get(bucket_key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, Mapping):
                        raw_diffs.append((default_kind, item))
                    elif isinstance(item, str) and item.strip():
                        raw_diffs.append((default_kind, {"subject_ref": item.strip()}))

    observed_anchors: list[dict[str, Any]] = []
    if baseline_bundle or baseline_sha256:
        observed_anchors.append(
            {
                "anchor_id": f"{compare_id}:baseline",
                "role": "BASELINE",
                "bundle_ref": baseline_bundle or f"{compare_id}:baseline",
                "bundle_sha256": baseline_sha256,
                "compare_id": compare_id,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "OBSERVED_ARTIFACT",
                "binary_execution_performed": False,
            }
        )
    if candidate_bundle or candidate_sha256:
        observed_anchors.append(
            {
                "anchor_id": f"{compare_id}:candidate",
                "role": "CANDIDATE",
                "bundle_ref": candidate_bundle or f"{compare_id}:candidate",
                "bundle_sha256": candidate_sha256,
                "compare_id": compare_id,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "OBSERVED_ARTIFACT",
                "binary_execution_performed": False,
            }
        )
    if not observed_anchors:
        observed_anchors.append(
            {
                "anchor_id": f"{compare_id}:manifest",
                "role": "COMPARE_MANIFEST",
                "bundle_ref": filename,
                "bundle_sha256": file_hash,
                "compare_id": compare_id,
                "manifest_filename": filename,
                "manifest_sha256": file_hash,
                "observation_class": "OBSERVED_ARTIFACT",
                "binary_execution_performed": False,
            }
        )

    candidate_diffs: list[dict[str, Any]] = []
    added_count = 0
    removed_count = 0
    changed_count = 0
    for idx, (delta_kind, item) in enumerate(raw_diffs[:MAX_REA_EVIDENCE_ITEMS]):
        norm_kind = delta_kind.upper()
        if norm_kind in ("ADD", "ADDED", "NEW"):
            norm_kind = "ADDED"
            added_count += 1
        elif norm_kind in ("DEL", "DELETE", "DELETED", "REMOVED"):
            norm_kind = "REMOVED"
            removed_count += 1
        else:
            changed_count += 1
        diff_id = _safe_str(item.get("diff_id") or item.get("id") or item.get("uid"), f"diff_{idx + 1}")
        subject_ref = _safe_str(
            item.get("subject_ref")
            or item.get("subject")
            or item.get("path")
            or item.get("target")
            or item.get("name"),
            f"subject_{idx + 1}",
        )
        diff_entry: dict[str, Any] = {
            "diff_id": diff_id,
            "delta_kind": norm_kind,
            "subject_ref": subject_ref,
            "baseline_ref": _safe_str(item.get("baseline_ref") or item.get("before") or item.get("left") or baseline_bundle),
            "candidate_ref": _safe_str(item.get("candidate_ref") or item.get("after") or item.get("right") or candidate_bundle),
            "summary": _safe_str(
                item.get("summary") or item.get("reason") or item.get("note") or item.get("detail"),
                "REA_COMPARE_DELTA_UNVERIFIED",
            ),
            "compare_id": compare_id,
            "manifest_filename": filename,
            "manifest_sha256": file_hash,
            "observation_class": "CANDIDATE_HYPOTHESIS",
            "hold_state": "HOLD",
            "requires_human_review": True,
            "binary_execution_performed": False,
        }
        raw_rec = item.get("comparison_recommendation")
        if raw_rec is not None:
            norm_rec = _safe_str(raw_rec).upper()
            if norm_rec not in COMPARISON_RECOMMENDATION_ACTIONS:
                diff_entry["comparison_recommendation"] = "QUARANTINE"
                diff_entry["recommendation_fallback"] = "UNKNOWN_ACTION_QUARANTINED"
            else:
                diff_entry["comparison_recommendation"] = norm_rec
        candidate_diffs.append(diff_entry)
    candidate_diffs.sort(key=lambda d: (d["delta_kind"], d["subject_ref"], d["diff_id"]))

    result_cmp: dict[str, Any] = {
        "adapter_kind": REA_COMPARE_ADAPTER_KIND,
        "compare_id": compare_id,
        "baseline_bundle": baseline_bundle,
        "candidate_bundle": candidate_bundle,
        "baseline_sha256": baseline_sha256,
        "candidate_sha256": candidate_sha256,
        "filename": filename,
        "file_sha256": file_hash,
        "binary_execution_performed": False,
        "observed_compare_anchors": observed_anchors,
        "candidate_diffs": candidate_diffs,
        "delta_counts": {
            "total": len(candidate_diffs),
            "added": added_count,
            "removed": removed_count,
            "changed": changed_count,
        },
    }
    if isinstance(data, Mapping):
        raw_lic = data.get("license_governance")
        lic_verdict = "HOLD_LICENSE_REVIEW"
        if isinstance(raw_lic, Mapping):
            self_cert = bool(raw_lic.get("self_certified_license", True))
            verified = raw_lic.get("license_verified_by_spdx_or_human") is True
            rejected = self_cert or not verified
            lic_verdict = "HOLD_LICENSE_REVIEW" if rejected else "SPDX_VERIFIED_PENDING_HUMAN"
            result_cmp["license_governance"] = {
                "declared_license": _safe_str(raw_lic.get("declared_license"), "UNKNOWN"),
                "self_certified_license": self_cert,
                "license_verified_by_spdx_or_human": verified,
                "self_certified_license_rejected": rejected,
                "verdict": lic_verdict,
                "reason": _safe_str(
                    raw_lic.get("reason"),
                    "Self-certified licenses are rejected; independent SPDX review required.",
                ),
            }
        raw_beh = data.get("behavior_verification")
        beh_verdict = "UNVERIFIED_BEHAVIOR_HOLD"
        if isinstance(raw_beh, Mapping):
            beh_ok = raw_beh.get("behavior_verified") is True
            beh_verdict = "UNVERIFIED_BEHAVIOR_HOLD" if not beh_ok else "OBSERVED_VERIFIED_PENDING_HUMAN"
            result_cmp["behavior_verification"] = {
                "behavior_verified": beh_ok,
                "verdict": beh_verdict,
                "reason": _safe_str(
                    raw_beh.get("reason"),
                    "External behavior is unverified; zero execution permitted.",
                ),
            }
        rec_counts: dict[str, int] = {action: 0 for action in COMPARISON_RECOMMENDATION_ACTIONS}
        has_recs = False
        for d in candidate_diffs:
            rec_val = d.get("comparison_recommendation")
            if isinstance(rec_val, str) and rec_val in rec_counts:
                rec_counts[rec_val] += 1
                has_recs = True
        if has_recs:
            result_cmp["recommendation_counts"] = rec_counts
        raw_mnem = data.get("mnemosyne_record")
        if isinstance(raw_mnem, Mapping):
            mnem_core: dict[str, Any] = {
                "schema": MNEMOSYNE_RECORD_SCHEMA,
                "record_id": _safe_str(raw_mnem.get("record_id"), f"mnem:{compare_id}"),
                "memory_class": _safe_str(raw_mnem.get("memory_class"), "CANDIDATE_OSS_ADAPTATION_DOSSIER"),
                "compare_id": compare_id,
                "baseline_sha256": baseline_sha256,
                "candidate_sha256": candidate_sha256,
                "manifest_sha256": file_hash,
                "hold_state": "HOLD",
                "authority": "NONE",
                "permitted_effect": "NONE",
                "license_review_verdict": lic_verdict,
                "behavior_verification_verdict": beh_verdict,
                "recommendation_counts": rec_counts if has_recs else {},
                "summary": _safe_str(
                    raw_mnem.get("summary"),
                    "Read-only comparison memory dossier sealed under HOLD.",
                ),
                "binary_execution_performed": False,
            }
            mnem_core["record_sha256"] = canonical_digest(mnem_core)
            result_cmp["mnemosyne_record"] = mnem_core
    return result_cmp


def _ingest_manifests(
    manifest_paths: Sequence[str | Path] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Read, hash, and parse static FAMIX, xref, REA evidence-export, and rea-compare JSON manifests."""
    if not manifest_paths:
        return [], [], [], []
    famix_results: list[dict[str, Any]] = []
    xref_results: list[dict[str, Any]] = []
    rea_evidence_results: list[dict[str, Any]] = []
    rea_compare_results: list[dict[str, Any]] = []

    ordered_paths = sorted((Path(p) for p in manifest_paths), key=lambda p: (p.name, str(p)))
    for mpath in ordered_paths:
        if not mpath.exists() or not mpath.is_file():
            raise ValueError(f"Manifest path does not exist or is not a file: {mpath.name}")
        raw_bytes = mpath.read_bytes()
        if len(raw_bytes) > MAX_MANIFEST_BYTES:
            raise ValueError(
                f"Manifest {mpath.name} exceeds {MAX_MANIFEST_BYTES} byte static ingest cap"
            )
        file_hash = sha256_bytes(raw_bytes)
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Manifest {mpath.name} must be valid UTF-8 JSON") from exc

        kind = _detect_manifest_kind(parsed)
        if kind == "famix":
            famix_results.append(_ingest_famix_manifest(mpath.name, file_hash, parsed))
        elif kind == "xref":
            xref_results.append(_ingest_xref_manifest(mpath.name, file_hash, parsed))
        elif kind == "rea_evidence":
            rea_evidence_results.append(_ingest_rea_evidence_manifest(mpath.name, file_hash, parsed))
        else:
            rea_compare_results.append(_ingest_rea_compare_manifest(mpath.name, file_hash, parsed))

    return famix_results, xref_results, rea_evidence_results, rea_compare_results


def _build_ai_handoff(
    *,
    product_name: str,
    lens: str,
    famix_manifests: Sequence[Mapping[str, Any]],
    xref_manifests: Sequence[Mapping[str, Any]],
    rea_evidence_manifests: Sequence[Mapping[str, Any]],
    rea_compare_manifests: Sequence[Mapping[str, Any]],
    observed_count: int,
    candidate_count: int,
    extra_bundles: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build deterministic compact AI-to-AI handoff digest (zero DISPATER math)."""
    source_bundles: list[dict[str, Any]] = []
    bundle_sha256s: dict[str, str] = {}

    for m in rea_evidence_manifests:
        bid = str(m["bundle_id"])
        sha = str(m["file_sha256"])
        fname = str(m["filename"])
        source_bundles.append(
            {
                "bundle_id": bid,
                "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                "filename": fname,
                "bundle_sha256": sha,
                "observed_count": len(m.get("observed_evidence", [])),
                "candidate_count": len(m.get("inferred_links", [])),
                "delta_count": 0,
            }
        )
        bundle_sha256s[fname] = sha

    compare_delta_total = 0
    compare_added = 0
    compare_removed = 0
    compare_changed = 0
    for m in rea_compare_manifests:
        cid = str(m["compare_id"])
        sha = str(m["file_sha256"])
        fname = str(m["filename"])
        dc = m.get("delta_counts", {})
        dtot = int(dc.get("total", len(m.get("candidate_diffs", []))))
        compare_delta_total += dtot
        compare_added += int(dc.get("added", 0))
        compare_removed += int(dc.get("removed", 0))
        compare_changed += int(dc.get("changed", 0))
        source_bundles.append(
            {
                "bundle_id": cid,
                "adapter_kind": REA_COMPARE_ADAPTER_KIND,
                "filename": fname,
                "bundle_sha256": sha,
                "observed_count": len(m.get("observed_compare_anchors", [])),
                "candidate_count": dtot,
                "delta_count": dtot,
            }
        )
        bundle_sha256s[fname] = sha

    for m in famix_manifests:
        fname = str(m["filename"])
        sha = str(m["file_sha256"])
        source_bundles.append(
            {
                "bundle_id": Path(fname).stem,
                "adapter_kind": "MOOSE_FAMIX_JSON",
                "filename": fname,
                "bundle_sha256": sha,
                "observed_count": len(m.get("observed_entities", [])),
                "candidate_count": len(m.get("candidate_relations", [])),
                "delta_count": 0,
            }
        )
        bundle_sha256s[fname] = sha

    for m in xref_manifests:
        fname = str(m["filename"])
        sha = str(m["file_sha256"])
        source_bundles.append(
            {
                "bundle_id": Path(fname).stem,
                "adapter_kind": "RIZIN_GHIDRA_XREF_JSON",
                "filename": fname,
                "bundle_sha256": sha,
                "observed_count": len(m.get("observed_symbols", [])),
                "candidate_count": len(m.get("candidate_xrefs", [])),
                "delta_count": 0,
            }
        )
        bundle_sha256s[fname] = sha

    if extra_bundles:
        for eb in extra_bundles:
            fname = str(eb["filename"])
            sha = str(eb["bundle_sha256"])
            source_bundles.append(dict(eb))
            bundle_sha256s[fname] = sha

    source_bundles.sort(key=lambda b: (b["adapter_kind"], b["filename"], b["bundle_id"], b["bundle_sha256"]))
    sorted_sha_map = {k: bundle_sha256s[k] for k in sorted(bundle_sha256s.keys())}

    handoff_core: dict[str, Any] = {
        "schema": AI_TO_AI_HANDOFF_SCHEMA,
        "handoff_mode": "READ_ONLY_STATIC_DIGEST",
        "umbrella": "VALEXII",
        "product": product_name,
        "layer": "surface",
        "lens": lens,
        "source_bundles": source_bundles,
        "bundle_sha256s": sorted_sha_map,
        "compare_delta_summary": {
            "manifest_count": len(rea_compare_manifests),
            "delta_count": compare_delta_total,
            "added_count": compare_added,
            "removed_count": compare_removed,
            "changed_count": compare_changed,
            "observation_class": "CANDIDATE_HYPOTHESIS",
            "hold_state": "HOLD",
        },
        "observation_counts": {
            "observed_artifact_count": observed_count,
            "candidate_hypothesis_count": candidate_count,
            "hypotheses_promoted_to_pass": 0,
        },
        "lock_state": dict(GOVERNANCE_LOCKS),
        "binary_execution_performed": False,
        "mutates_dispater_totals": False,
    }
    handoff_core["handoff_sha256"] = canonical_digest(handoff_core)
    return handoff_core


def _make_entity(
    *,
    entity_id: str,
    label: str,
    layer: str,
    primitive: str,
    observation_class: str,
    telemetry_class: str,
    hold_state: str,
    position: list[float],
    size: list[float],
    exploded_offset: list[float],
    role: str,
    inspector: dict[str, Any],
    parent_id: str | None = None,
    wireframe: bool = False,
    opacity: float = 0.9,
) -> dict[str, Any]:
    return {
        "id": entity_id,
        "selection_id": entity_id,
        "label": label,
        "layer": layer,
        "primitive": primitive,
        "observation_class": observation_class,
        "telemetry_class": telemetry_class,
        "hold_state": hold_state,
        "parent_id": parent_id,
        "position": position,
        "size": size,
        "assembled_offset": [0.0, 0.0, 0.0],
        "exploded_offset": exploded_offset,
        "depth_key": _depth_key(position),
        "projection_hint": _projection_hint_for_entity(
            layer=layer,
            primitive=primitive,
            observation_class=observation_class,
            wireframe=wireframe,
        ),
        "style": {
            "role": role,
            "wireframe": wireframe,
            "opacity": opacity,
        },
        "inspector": inspector,
    }


def _build_search_index(
    entities: list[dict[str, Any]],
    filaments: list[dict[str, Any]],
) -> dict[str, Any]:
    related_map: dict[str, set[str]] = {e["id"]: set() for e in entities}
    for f in filaments:
        related_map[f["id"]] = {f["from_id"], f["to_id"]}
        if f["from_id"] in related_map:
            related_map[f["from_id"]].add(f["to_id"])
            related_map[f["from_id"]].add(f["id"])
        if f["to_id"] in related_map:
            related_map[f["to_id"]].add(f["from_id"])
            related_map[f["to_id"]].add(f["id"])

    ent_pos = {e["id"]: e["position"] for e in entities}
    entries: list[dict[str, Any]] = []

    for ent in entities:
        info = ent["inspector"]
        prov_refs: list[str] = []
        for k in (
            "rel_path",
            "source_anchor",
            "manifest_filename",
            "address",
            "source_ref",
            "bundle_id",
            "compare_id",
            "subject_ref",
        ):
            if info.get(k):
                prov_refs.append(str(info[k]))
        subject_id = _safe_str(
            info.get("rel_path")
            or info.get("evidence_id")
            or info.get("diff_id")
            or info.get("subject_ref")
            or info.get("symbol_name")
            or info.get("name")
            or info.get("bundle_id")
            or info.get("lens"),
            ent["id"],
        )
        entries.append(
            {
                "selection_id": ent["id"],
                "assembly_layer": ent["layer"],
                "entity_kind": _safe_str(info.get("kind"), ent["observation_class"]),
                "label": ent["label"],
                "subject_id": subject_id,
                "identifier_aliases": [subject_id],
                "provenance_refs": sorted(set(prov_refs)),
                "classification_terms": [ent["observation_class"], _safe_str(info.get("adapter_kind"))],
                "governance_terms": [ent["hold_state"], "HOLD", "ADVISORY_ONLY"],
                "tokens": _extract_tokens(
                    ent["id"],
                    ent["label"],
                    subject_id,
                    ent["observation_class"],
                    prov_refs,
                    info.get("adapter_kind"),
                ),
                "related_selection_ids": sorted(rid for rid in related_map.get(ent["id"], set()) if rid != ent["id"]),
                "focus_target": ent["position"],
                "telemetry_class": ent["telemetry_class"],
                "hold_state": ent["hold_state"],
            }
        )

    for fil in filaments:
        a = ent_pos.get(fil["from_id"], [0.0, 0.0, 0.0])
        b = ent_pos.get(fil["to_id"], [0.0, 0.0, 0.0])
        mid = [round((a[i] + b[i]) * 0.5, 4) for i in range(3)]
        entries.append(
            {
                "selection_id": fil["id"],
                "assembly_layer": fil["layer"],
                "entity_kind": fil["kind"],
                "label": fil["label"],
                "subject_id": fil["id"],
                "identifier_aliases": [fil["from_id"], fil["to_id"]],
                "provenance_refs": [],
                "classification_terms": [fil["observation_class"], fil["kind"]],
                "governance_terms": [fil["hold_state"], "HOLD"],
                "tokens": _extract_tokens(fil["id"], fil["label"], fil["kind"], fil["observation_class"]),
                "related_selection_ids": sorted(rid for rid in related_map.get(fil["id"], set()) if rid != fil["id"]),
                "focus_target": mid,
                "telemetry_class": fil["telemetry_class"],
                "hold_state": fil["hold_state"],
            }
        )

    entries.sort(key=lambda e: e["selection_id"])
    return {
        "schema": SEARCH_INDEX_SCHEMA,
        "revision_scope": "BUILT_ONCE_PER_SCENE_REVISION",
        "empty_state": SEARCH_EMPTY_STATE,
        "max_visible_results": MAX_SEARCH_RESULTS,
        "ranking_tiers": list(SEARCH_RANKING_TIERS),
        "entries": entries,
    }


def _sanitize_dispater_summary(summary: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Create a read-only, JSON-safe copy of optional DISPATER summary metadata."""
    if summary is None:
        return None
    if not isinstance(summary, Mapping):
        raise ValueError("dispater_summary must be a mapping when provided")
    # Pure read-only copy via canonical JSON round-trip (zero mutation, zero DISPATER math)
    copied = json.loads(json.dumps(dict(summary), sort_keys=True, allow_nan=False))
    return {
        "attached_read_only": True,
        "mutates_dispater_totals": False,
        "core_math_executed": False,
        "summary": copied,
    }


def build_sax_os_rea_scene(
    target_root: str | Path,
    lens: str = "generic",
    manifest_paths: Sequence[str | Path] | None = None,
    *,
    dispater_summary: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a deterministic, product-neutral SAX.OS REA visual scene graph.

    Parameters
    ----------
    target_root:
        Directory root inspected statically in read-only mode (zero execution).
    lens:
        One of ``"generic"``, ``"dispater"``, or ``"medaurus"``.
    manifest_paths:
        Optional sequence of paths to static Moose/FAMIX JSON exports or
        rizin/Ghidra xref JSON manifests.
    dispater_summary:
        Optional read-only metadata dictionary attached only when ``lens == "dispater"``.
        Never executes or mutates DISPATER workbook accounting.
    """
    if lens not in ALLOWED_LENSES:
        raise ValueError(f"Unsupported lens {lens!r}; allowed: {', '.join(ALLOWED_LENSES)}")

    root_path = Path(target_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise ValueError(f"target_root must be an existing directory: {target_root}")

    if dispater_summary is not None and lens != "dispater":
        raise ValueError("dispater_summary is only permitted when lens == 'dispater'")

    source_files, scan_truncated = _iter_static_source_files(root_path, lens)
    famix_manifests, xref_manifests, rea_evidence_manifests, rea_compare_manifests = _ingest_manifests(
        manifest_paths
    )

    active_inhibitors: set[str] = {
        "HOLD",
        "INDEPENDENT_ACCEPTANCE_HOLD",
        "PRODUCTION_HOLD",
        "BINARY_EXECUTION_FORBIDDEN",
        "EXTERNAL_TOOL_NOT_EXECUTED",
    }

    ast_summaries: list[dict[str, Any]] = []
    medaurus_files: list[dict[str, Any]] = []

    for fpath in source_files:
        rel_posix = fpath.relative_to(root_path).as_posix()
        raw_bytes = fpath.read_bytes()
        if fpath.suffix.lower() == ".py":
            ast_sum = _analyze_python_ast(rel_posix, raw_bytes)
            if ast_sum["parse_status"] != "PARSED_AST_OBSERVED":
                active_inhibitors.add("MISSING_EVIDENCE_HOLD")
            ast_summaries.append(ast_sum)
        elif lens == "medaurus":
            med_sum = _analyze_medaurus_static_file(rel_posix, raw_bytes)
            if med_sum["parse_status"].endswith("_HOLD"):
                active_inhibitors.add("MISSING_EVIDENCE_HOLD")
            medaurus_files.append(med_sum)

    if (
        not ast_summaries
        and not medaurus_files
        and not famix_manifests
        and not xref_manifests
        and not rea_evidence_manifests
        and not rea_compare_manifests
    ):
        active_inhibitors.add("MISSING_EVIDENCE_HOLD")

    entities: list[dict[str, Any]] = []
    filaments: list[dict[str, Any]] = []

    # ------------------------------------------------------------------
    # 01 INTAKE: Target Chassis + Observed Static Artifacts
    # ------------------------------------------------------------------
    entities.append(
        _make_entity(
            entity_id="intake:target_chassis",
            label=f"Target Root: {root_path.name}",
            layer="intake",
            primitive="chamber",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            position=[-8.8, 0.0, 0.0],
            size=[4.2, 2.2, 7.6],
            exploded_offset=[-2.4, 0.0, 0.0],
            role="intake_chassis",
            wireframe=True,
            opacity=0.22,
            inspector={
                "kind": "TARGET_ROOT_CHASSIS",
                "target_name": root_path.name,
                "lens": lens,
                "files_scanned": len(source_files),
                "scan_truncated": scan_truncated,
                "binary_execution_performed": False,
            },
        )
    )

    observed_module_ids: dict[str, str] = {}
    ast_display = ast_summaries[:12]
    for idx, mod in enumerate(ast_display):
        z_pos = round(-3.0 + (idx % 6) * 1.2, 3)
        y_pos = round(-0.4 + (idx // 6) * 1.0, 3)
        eid = f"intake:ast:{idx + 1:02d}:{mod['rel_path']}"
        mod_stem = Path(mod["rel_path"]).stem
        observed_module_ids[mod_stem] = eid
        entities.append(
            _make_entity(
                entity_id=eid,
                label=f"AST {mod['rel_path']}",
                layer="intake",
                primitive="prism",
                observation_class="OBSERVED_ARTIFACT",
                telemetry_class="OBSERVED_EVENT",
                hold_state="HOLD" if mod["parse_status"] != "PARSED_AST_OBSERVED" else "OBSERVED_ONLY",
                position=[-8.8, y_pos, z_pos],
                size=[1.35, 0.55, 0.85],
                exploded_offset=[-2.6, 0.25, z_pos * 0.15],
                role="sax_observed_artifact",
                parent_id="intake:target_chassis",
                inspector={
                    "kind": "AST_MODULE_SUMMARY",
                    "adapter_kind": "PYTHON_AST_STATIC",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "rel_path": mod["rel_path"],
                    "file_sha256": mod["file_sha256"],
                    "parse_status": mod["parse_status"],
                    "line_count": mod["line_count"],
                    "class_count": len(mod["classes"]),
                    "function_count": len(mod["functions"]),
                    "import_count": len(mod["imports"]),
                    "classes": mod["classes"],
                    "functions": mod["functions"],
                    "imports": mod["imports"],
                    "binary_execution_performed": False,
                },
            )
        )

    # MEDAURUS static artifacts (XML / Kotlin / Java) + surface hypotheses
    med_hyp_count = 0
    for idx, mf in enumerate(medaurus_files[:12]):
        z_pos = round(-2.6 + (idx % 6) * 1.05, 3)
        eid = f"intake:medaurus:{idx + 1:02d}:{mf['rel_path']}"
        entities.append(
            _make_entity(
                entity_id=eid,
                label=f"MEDAURUS {mf['rel_path']}",
                layer="intake",
                primitive="prism",
                observation_class="OBSERVED_ARTIFACT",
                telemetry_class="OBSERVED_EVENT",
                hold_state="OBSERVED_ONLY" if not mf["parse_status"].endswith("_HOLD") else "HOLD",
                position=[-6.8, 0.35, z_pos],
                size=[1.15, 0.52, 0.78],
                exploded_offset=[-2.0, 0.4, z_pos * 0.12],
                role="sax_medaurus_surface",
                parent_id="intake:target_chassis",
                inspector={
                    "kind": "MEDAURUS_STATIC_ARTIFACT",
                    "adapter_kind": "MEDAURUS_ANDROID_STATIC",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "rel_path": mf["rel_path"],
                    "file_sha256": mf["file_sha256"],
                    "artifact_kind": mf["artifact_kind"],
                    "parse_status": mf["parse_status"],
                    "permissions": mf.get("permissions", []),
                    "exported_components": mf.get("exported_components", []),
                    "binary_execution_performed": False,
                },
            )
        )
        for comp in mf.get("exported_components", [])[:6]:
            med_hyp_count += 1
            active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
            hid = f"audit:hypothesis:medaurus_exported:{med_hyp_count:02d}:{comp['name']}"
            entities.append(
                _make_entity(
                    entity_id=hid,
                    label=f"HYPOTHESIS Exported {comp['component_type']}: {comp['name']}",
                    layer="audit",
                    primitive="prism",
                    observation_class="CANDIDATE_HYPOTHESIS",
                    telemetry_class="DERIVED_RELATIONSHIP",
                    hold_state="HOLD",
                    position=[-0.2, 0.75, round(-2.4 + (med_hyp_count - 1) * 0.95, 3)],
                    size=[1.25, 0.55, 0.72],
                    exploded_offset=[0.0, 0.65, 0.4],
                    role="sax_candidate_hypothesis",
                    parent_id="audit:rea_core",
                    inspector={
                        "kind": "MEDAURUS_EXPORTED_SURFACE_HYPOTHESIS",
                        "adapter_kind": "MEDAURUS_ANDROID_STATIC",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "requires_human_review": True,
                        "component_type": comp["component_type"],
                        "name": comp["name"],
                        "rel_path": mf["rel_path"],
                        "file_sha256": mf["file_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
            filaments.append(
                {
                    "id": f"filament:medaurus_surface:{med_hyp_count:02d}",
                    "selection_id": f"filament:medaurus_surface:{med_hyp_count:02d}",
                    "label": f"{mf['rel_path']} -> Exported Surface Hypothesis ({comp['name']})",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "CANDIDATE_HYPOTHESIS_EDGE",
                    "from_id": eid,
                    "to_id": hid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "CANDIDATE_HYPOTHESIS_EDGE",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "binary_execution_performed": False,
                    },
                }
            )

    # Moose/FAMIX observed entities (intake) + candidate relations (audit)
    famix_ent_id_map: dict[str, str] = {}
    famix_obs_idx = 0
    famix_hyp_idx = 0
    for manifest in famix_manifests:
        for ent in manifest["observed_entities"][:16]:
            famix_obs_idx += 1
            eid = f"intake:famix:{famix_obs_idx:02d}:{ent['raw_id']}"
            famix_ent_id_map[ent["raw_id"]] = eid
            famix_ent_id_map[ent["name"]] = eid
            z_pos = round(-2.8 + ((famix_obs_idx - 1) % 6) * 1.1, 3)
            entities.append(
                _make_entity(
                    entity_id=eid,
                    label=f"{ent['famix_type']} {ent['name']}",
                    layer="intake",
                    primitive="prism",
                    observation_class="OBSERVED_ARTIFACT",
                    telemetry_class="OBSERVED_EVENT",
                    hold_state="OBSERVED_ONLY",
                    position=[-10.8, 0.45, z_pos],
                    size=[1.2, 0.5, 0.78],
                    exploded_offset=[-3.1, 0.35, z_pos * 0.15],
                    role="sax_famix_entity",
                    parent_id="intake:target_chassis",
                    inspector={
                        "kind": "FAMIX_OBSERVED_ENTITY",
                        "adapter_kind": "MOOSE_FAMIX_JSON",
                        "observation_class": "OBSERVED_ARTIFACT",
                        "name": ent["name"],
                        "raw_id": ent["raw_id"],
                        "famix_type": ent["famix_type"],
                        "source_anchor": ent["source_anchor"],
                        "manifest_filename": ent["manifest_filename"],
                        "file_sha256": ent["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
        for rel in manifest["candidate_relations"][:16]:
            famix_hyp_idx += 1
            active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
            hid = f"audit:hypothesis:famix:{famix_hyp_idx:02d}:{rel['rel_id']}"
            z_pos = round(-2.6 + ((famix_hyp_idx - 1) % 6) * 1.05, 3)
            entities.append(
                _make_entity(
                    entity_id=hid,
                    label=f"HYPOTHESIS {rel['relation_type']}: {rel['from_ref']} -> {rel['to_ref']}",
                    layer="audit",
                    primitive="prism",
                    observation_class="CANDIDATE_HYPOTHESIS",
                    telemetry_class="DERIVED_RELATIONSHIP",
                    hold_state="HOLD",
                    position=[-1.2, -0.35, z_pos],
                    size=[1.25, 0.48, 0.72],
                    exploded_offset=[0.0, 0.2, z_pos * 0.15],
                    role="sax_candidate_hypothesis",
                    parent_id="audit:rea_core",
                    inspector={
                        "kind": "FAMIX_CANDIDATE_RELATION",
                        "adapter_kind": "MOOSE_FAMIX_JSON",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "requires_human_review": True,
                        "relation_type": rel["relation_type"],
                        "from_ref": rel["from_ref"],
                        "to_ref": rel["to_ref"],
                        "manifest_filename": rel["manifest_filename"],
                        "file_sha256": rel["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
            src_ent_id = famix_ent_id_map.get(rel["from_ref"], "intake:target_chassis")
            filaments.append(
                {
                    "id": f"filament:famix_hypothesis:{famix_hyp_idx:02d}",
                    "selection_id": f"filament:famix_hypothesis:{famix_hyp_idx:02d}",
                    "label": f"{rel['from_ref']} -> {rel['to_ref']} [{rel['relation_type']}]",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "FAMIX_HYPOTHESIS_EDGE",
                    "from_id": src_ent_id,
                    "to_id": hid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "FAMIX_HYPOTHESIS_EDGE",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "binary_execution_performed": False,
                    },
                }
            )

    # rizin / Ghidra xref observed symbols (intake) + candidate xrefs (audit)
    xref_sym_id_map: dict[str, str] = {}
    xref_obs_idx = 0
    xref_hyp_idx = 0
    for manifest in xref_manifests:
        for sym in manifest["observed_symbols"][:16]:
            xref_obs_idx += 1
            eid = f"intake:xref_sym:{xref_obs_idx:02d}:{sym['address']}"
            xref_sym_id_map[sym["symbol_name"]] = eid
            xref_sym_id_map[sym["address"]] = eid
            z_pos = round(-2.8 + ((xref_obs_idx - 1) % 6) * 1.1, 3)
            entities.append(
                _make_entity(
                    entity_id=eid,
                    label=f"SYM {sym['symbol_name']} ({sym['address']})",
                    layer="intake",
                    primitive="prism",
                    observation_class="OBSERVED_ARTIFACT",
                    telemetry_class="OBSERVED_EVENT",
                    hold_state="OBSERVED_ONLY",
                    position=[-10.8, -0.55, z_pos],
                    size=[1.2, 0.5, 0.78],
                    exploded_offset=[-3.1, -0.35, z_pos * 0.15],
                    role="sax_xref_symbol",
                    parent_id="intake:target_chassis",
                    inspector={
                        "kind": "XREF_OBSERVED_SYMBOL",
                        "adapter_kind": "RIZIN_GHIDRA_XREF_JSON",
                        "observation_class": "OBSERVED_ARTIFACT",
                        "symbol_name": sym["symbol_name"],
                        "address": sym["address"],
                        "size_bytes": sym["size_bytes"],
                        "tool": sym["tool"],
                        "manifest_filename": sym["manifest_filename"],
                        "file_sha256": sym["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
        for xr in manifest["candidate_xrefs"][:16]:
            xref_hyp_idx += 1
            active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
            hid = f"audit:hypothesis:xref:{xref_hyp_idx:02d}:{xr['xref_id']}"
            z_pos = round(-2.6 + ((xref_hyp_idx - 1) % 6) * 1.05, 3)
            entities.append(
                _make_entity(
                    entity_id=hid,
                    label=f"XREF HYPOTHESIS {xr['from_ref']} -> {xr['to_ref']} [{xr['xref_type']}]",
                    layer="audit",
                    primitive="prism",
                    observation_class="CANDIDATE_HYPOTHESIS",
                    telemetry_class="DERIVED_RELATIONSHIP",
                    hold_state="HOLD",
                    position=[1.2, -0.35, z_pos],
                    size=[1.25, 0.48, 0.72],
                    exploded_offset=[0.3, 0.25, z_pos * 0.15],
                    role="sax_candidate_hypothesis",
                    parent_id="audit:rea_core",
                    inspector={
                        "kind": "XREF_CANDIDATE_HYPOTHESIS",
                        "adapter_kind": "RIZIN_GHIDRA_XREF_JSON",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "requires_human_review": True,
                        "from_ref": xr["from_ref"],
                        "to_ref": xr["to_ref"],
                        "xref_type": xr["xref_type"],
                        "hypothesis_note": xr["hypothesis_note"],
                        "tool": xr["tool"],
                        "manifest_filename": xr["manifest_filename"],
                        "file_sha256": xr["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
            src_sym_id = xref_sym_id_map.get(xr["from_ref"], "intake:target_chassis")
            filaments.append(
                {
                    "id": f"filament:xref_hypothesis:{xref_hyp_idx:02d}",
                    "selection_id": f"filament:xref_hypothesis:{xref_hyp_idx:02d}",
                    "label": f"Static Xref {xr['from_ref']} -> {xr['to_ref']}",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "XREF_HYPOTHESIS_EDGE",
                    "from_id": src_sym_id,
                    "to_id": hid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "XREF_HYPOTHESIS_EDGE",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "binary_execution_performed": False,
                    },
                }
            )

    # REA (Reverse Engineer Anything) evidence-export JSON & rea-compare diff manifests
    rea_evidence_id_map: dict[str, str] = {}
    rea_ev_idx = 0
    rea_link_idx = 0
    rea_anchor_idx = 0
    rea_diff_idx = 0
    if rea_evidence_manifests or rea_compare_manifests:
        entities.append(
            _make_entity(
                entity_id="intake:rea_evidence_chamber",
                label=(
                    f"REA Evidence Chamber ({len(rea_evidence_manifests)} export / "
                    f"{len(rea_compare_manifests)} compare)"
                ),
                layer="intake",
                primitive="chamber",
                observation_class="OBSERVED_ARTIFACT",
                telemetry_class="OBSERVED_EVENT",
                hold_state="HOLD",
                position=[-11.8, 0.25, 0.0],
                size=[2.6, 2.0, 7.6],
                exploded_offset=[-3.8, 0.25, 0.0],
                role="rea_evidence_chamber",
                wireframe=True,
                opacity=0.22,
                inspector={
                    "kind": "REA_EVIDENCE_CHAMBER",
                    "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                    "observation_class": "OBSERVED_ARTIFACT",
                    "evidence_manifest_count": len(rea_evidence_manifests),
                    "compare_manifest_count": len(rea_compare_manifests),
                    "bundle_ids": sorted(
                        {
                            *[str(m["bundle_id"]) for m in rea_evidence_manifests],
                            *[str(m["compare_id"]) for m in rea_compare_manifests],
                        }
                    ),
                    "binary_execution_performed": False,
                },
            )
        )

    for manifest in rea_evidence_manifests:
        lic_gov = manifest.get("license_governance")
        if isinstance(lic_gov, Mapping) and lic_gov.get("verdict") == "HOLD_LICENSE_REVIEW":
            active_inhibitors.add("HOLD_LICENSE_REVIEW")
        beh_gov = manifest.get("behavior_verification")
        if isinstance(beh_gov, Mapping) and beh_gov.get("verdict") == "UNVERIFIED_BEHAVIOR_HOLD":
            active_inhibitors.add("UNVERIFIED_BEHAVIOR_HOLD")
        for ev in manifest["observed_evidence"][:16]:
            rea_ev_idx += 1
            eid = f"intake:rea_evidence:{rea_ev_idx:02d}:{ev['evidence_id']}"
            rea_evidence_id_map[ev["evidence_id"]] = eid
            if ev["source_ref"]:
                rea_evidence_id_map[ev["source_ref"]] = eid
            z_pos = round(-2.8 + ((rea_ev_idx - 1) % 6) * 1.12, 3)
            y_pos = round(-0.35 + ((rea_ev_idx - 1) // 6) * 0.85, 3)
            entities.append(
                _make_entity(
                    entity_id=eid,
                    label=f"REA EV {ev['label']}",
                    layer="intake",
                    primitive="prism",
                    observation_class="OBSERVED_ARTIFACT",
                    telemetry_class="OBSERVED_EVENT",
                    hold_state="OBSERVED_ONLY",
                    position=[-11.8, y_pos, z_pos],
                    size=[1.22, 0.5, 0.78],
                    exploded_offset=[-3.9, 0.35, z_pos * 0.14],
                    role="sax_rea_evidence",
                    parent_id="intake:rea_evidence_chamber",
                    inspector={
                        "kind": "REA_OBSERVED_EVIDENCE",
                        "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                        "observation_class": "OBSERVED_ARTIFACT",
                        "evidence_id": ev["evidence_id"],
                        "item_kind": ev["item_kind"],
                        "source_ref": ev["source_ref"],
                        "evidence_sha256": ev["evidence_sha256"],
                        "bundle_id": ev["bundle_id"],
                        "manifest_filename": ev["manifest_filename"],
                        "file_sha256": ev["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
        for lnk in manifest["inferred_links"][:16]:
            rea_link_idx += 1
            active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
            hid = f"audit:hypothesis:rea_link:{rea_link_idx:02d}:{lnk['link_id']}"
            z_pos = round(-2.6 + ((rea_link_idx - 1) % 6) * 1.05, 3)
            entities.append(
                _make_entity(
                    entity_id=hid,
                    label=f"HYPOTHESIS {lnk['link_kind']}: {lnk['from_ref']} -> {lnk['to_ref']}",
                    layer="audit",
                    primitive="prism",
                    observation_class="CANDIDATE_HYPOTHESIS",
                    telemetry_class="DERIVED_RELATIONSHIP",
                    hold_state="HOLD",
                    position=[-1.6, 0.75, z_pos],
                    size=[1.25, 0.48, 0.72],
                    exploded_offset=[-0.2, 0.75, z_pos * 0.15],
                    role="sax_candidate_hypothesis",
                    parent_id="audit:rea_core",
                    inspector={
                        "kind": "REA_INFERRED_LINK_HYPOTHESIS",
                        "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "requires_human_review": True,
                        "link_id": lnk["link_id"],
                        "link_kind": lnk["link_kind"],
                        "from_ref": lnk["from_ref"],
                        "to_ref": lnk["to_ref"],
                        "rationale": lnk["rationale"],
                        "bundle_id": lnk["bundle_id"],
                        "manifest_filename": lnk["manifest_filename"],
                        "file_sha256": lnk["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
            src_ev_id = rea_evidence_id_map.get(lnk["from_ref"], "intake:rea_evidence_chamber")
            filaments.append(
                {
                    "id": f"filament:rea_inferred_link:{rea_link_idx:02d}",
                    "selection_id": f"filament:rea_inferred_link:{rea_link_idx:02d}",
                    "label": f"REA Link {lnk['from_ref']} -> {lnk['to_ref']} [{lnk['link_kind']}]",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "REA_INFERRED_LINK_EDGE",
                    "from_id": src_ev_id,
                    "to_id": hid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "REA_INFERRED_LINK_EDGE",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "bundle_id": lnk["bundle_id"],
                        "binary_execution_performed": False,
                    },
                }
            )

    for manifest in rea_compare_manifests:
        lic_gov = manifest.get("license_governance")
        if isinstance(lic_gov, Mapping) and lic_gov.get("verdict") == "HOLD_LICENSE_REVIEW":
            active_inhibitors.add("HOLD_LICENSE_REVIEW")
        beh_gov = manifest.get("behavior_verification")
        if isinstance(beh_gov, Mapping) and beh_gov.get("verdict") == "UNVERIFIED_BEHAVIOR_HOLD":
            active_inhibitors.add("UNVERIFIED_BEHAVIOR_HOLD")
        anchor_eid = "intake:rea_evidence_chamber"
        for anch in manifest["observed_compare_anchors"][:4]:
            rea_anchor_idx += 1
            aid = f"intake:rea_compare_anchor:{rea_anchor_idx:02d}:{anch['anchor_id']}"
            if anchor_eid == "intake:rea_evidence_chamber":
                anchor_eid = aid
            z_pos = round(1.8 + ((rea_anchor_idx - 1) % 4) * 1.15, 3)
            entities.append(
                _make_entity(
                    entity_id=aid,
                    label=f"COMPARE {anch['role']}: {anch['bundle_ref']}",
                    layer="intake",
                    primitive="plate",
                    observation_class="OBSERVED_ARTIFACT",
                    telemetry_class="OBSERVED_EVENT",
                    hold_state="OBSERVED_ONLY",
                    position=[-11.8, 0.72, z_pos],
                    size=[1.18, 0.36, 0.76],
                    exploded_offset=[-3.9, 0.85, z_pos * 0.14],
                    role="sax_rea_evidence",
                    parent_id="intake:rea_evidence_chamber",
                    inspector={
                        "kind": "REA_COMPARE_ANCHOR",
                        "adapter_kind": REA_COMPARE_ADAPTER_KIND,
                        "observation_class": "OBSERVED_ARTIFACT",
                        "compare_id": anch["compare_id"],
                        "role": anch["role"],
                        "bundle_ref": anch["bundle_ref"],
                        "bundle_sha256": anch["bundle_sha256"],
                        "manifest_filename": anch["manifest_filename"],
                        "file_sha256": anch["manifest_sha256"],
                        "binary_execution_performed": False,
                    },
                )
            )
        for diff in manifest["candidate_diffs"][:16]:
            rea_diff_idx += 1
            active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
            hid = f"audit:hypothesis:rea_diff:{rea_diff_idx:02d}:{diff['diff_id']}"
            z_pos = round(-2.4 + ((rea_diff_idx - 1) % 6) * 1.05, 3)
            diff_inspector: dict[str, Any] = {
                "kind": "REA_COMPARE_DELTA_HYPOTHESIS",
                "adapter_kind": REA_COMPARE_ADAPTER_KIND,
                "observation_class": "CANDIDATE_HYPOTHESIS",
                "qualification": "UNQUALIFIED_HYPOTHESIS",
                "requires_human_review": True,
                "diff_id": diff["diff_id"],
                "delta_kind": diff["delta_kind"],
                "subject_ref": diff["subject_ref"],
                "baseline_ref": diff["baseline_ref"],
                "candidate_ref": diff["candidate_ref"],
                "baseline_sha256": manifest["baseline_sha256"],
                "candidate_sha256": manifest["candidate_sha256"],
                "summary": diff["summary"],
                "compare_id": diff["compare_id"],
                "manifest_filename": diff["manifest_filename"],
                "file_sha256": diff["manifest_sha256"],
                "binary_execution_performed": False,
            }
            if "comparison_recommendation" in diff:
                diff_inspector["comparison_recommendation"] = diff["comparison_recommendation"]
            diff_label = (
                f"DELTA [{diff['delta_kind']}/{diff['comparison_recommendation']}] {diff['subject_ref']}"
                if "comparison_recommendation" in diff
                else f"DELTA [{diff['delta_kind']}] {diff['subject_ref']}"
            )
            entities.append(
                _make_entity(
                    entity_id=hid,
                    label=diff_label,
                    layer="audit",
                    primitive="prism",
                    observation_class="CANDIDATE_HYPOTHESIS",
                    telemetry_class="DERIVED_RELATIONSHIP",
                    hold_state="HOLD",
                    position=[1.6, 0.75, z_pos],
                    size=[1.28, 0.5, 0.74],
                    exploded_offset=[0.45, 0.9, z_pos * 0.15],
                    role="sax_rea_compare_delta",
                    parent_id="audit:rea_core",
                    inspector=diff_inspector,
                )
            )
            src_diff_id = rea_evidence_id_map.get(diff["subject_ref"], anchor_eid)
            filaments.append(
                {
                    "id": f"filament:rea_compare_delta:{rea_diff_idx:02d}",
                    "selection_id": f"filament:rea_compare_delta:{rea_diff_idx:02d}",
                    "label": f"Compare Delta [{diff['delta_kind']}] {diff['subject_ref']}",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "REA_COMPARE_DELTA_EDGE",
                    "from_id": src_diff_id,
                    "to_id": hid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "REA_COMPARE_DELTA_EDGE",
                        "delta_kind": diff["delta_kind"],
                        "compare_id": diff["compare_id"],
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "binary_execution_performed": False,
                    },
                }
            )

    # ------------------------------------------------------------------
    # 02 AUDIT: Product-Neutral REA Analysis Core & AST Import Hypotheses
    # ------------------------------------------------------------------
    entities.append(
        _make_entity(
            entity_id="audit:rea_core",
            label="SAX.OS REA Core (Product-Neutral)",
            layer="audit",
            primitive="chamber",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="DERIVED_RELATIONSHIP",
            hold_state="HOLD",
            position=[0.0, 0.0, 0.0],
            size=[4.8, 2.4, 7.6],
            exploded_offset=[0.0, 0.0, 0.0],
            role="audit_chamber",
            wireframe=True,
            opacity=0.2,
            inspector={
                "kind": "SAX_OS_REA_CORE_CHAMBER",
                "lens": lens,
                "core_dispater_math_present": False,
                "binary_execution_performed": False,
            },
        )
    )

    ast_hyp_idx = 0
    for mod in ast_display:
        mod_stem = Path(mod["rel_path"]).stem
        src_eid = observed_module_ids.get(mod_stem, "intake:target_chassis")
        if mod["imports"]:
            ast_hyp_idx += 1
            active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
            hid = f"audit:hypothesis:ast_coupling:{ast_hyp_idx:02d}:{mod_stem}"
            z_pos = round(-2.6 + ((ast_hyp_idx - 1) % 6) * 1.05, 3)
            entities.append(
                _make_entity(
                    entity_id=hid,
                    label=f"HYPOTHESIS Import Coupling: {mod_stem} ({len(mod['imports'])})",
                    layer="audit",
                    primitive="prism",
                    observation_class="CANDIDATE_HYPOTHESIS",
                    telemetry_class="DERIVED_RELATIONSHIP",
                    hold_state="HOLD",
                    position=[0.0, 0.35, z_pos],
                    size=[1.18, 0.45, 0.7],
                    exploded_offset=[0.0, 0.45, z_pos * 0.12],
                    role="sax_candidate_hypothesis",
                    parent_id="audit:rea_core",
                    inspector={
                        "kind": "AST_IMPORT_COUPLING_HYPOTHESIS",
                        "adapter_kind": "PYTHON_AST_STATIC",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "requires_human_review": True,
                        "rel_path": mod["rel_path"],
                        "file_sha256": mod["file_sha256"],
                        "imports": mod["imports"],
                        "binary_execution_performed": False,
                    },
                )
            )
            filaments.append(
                {
                    "id": f"filament:ast_to_audit:{ast_hyp_idx:02d}",
                    "selection_id": f"filament:ast_to_audit:{ast_hyp_idx:02d}",
                    "label": f"{mod['rel_path']} -> Import Coupling Hypothesis",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "PROVENANCE_FILAMENT",
                    "from_id": src_eid,
                    "to_id": hid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "AST_COUPLING_EDGE",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "binary_execution_performed": False,
                    },
                }
            )
        if ast_hyp_idx >= 6:
            break

    # ------------------------------------------------------------------
    # 03 GATE: HOLD Interlock & Observation Separation Boundary
    # ------------------------------------------------------------------
    sorted_inhibitors = sorted(active_inhibitors)
    entities.append(
        _make_entity(
            entity_id="gate:hold_interlock",
            label="Gate HOLD Interlock",
            layer="gate",
            primitive="latch",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            position=[7.4, 0.4, -1.4],
            size=[2.1, 1.3, 2.2],
            exploded_offset=[2.0, 0.2, -0.5],
            role="sax_hold_interlock",
            inspector={
                "kind": "GATE_HOLD_INTERLOCK",
                "status": "HOLD",
                "inhibitors": sorted_inhibitors,
                "governance_locks": dict(GOVERNANCE_LOCKS),
                "binary_execution_performed": False,
            },
        )
    )
    entities.append(
        _make_entity(
            entity_id="gate:observation_boundary",
            label="OBSERVED vs HYPOTHESIS Boundary",
            layer="gate",
            primitive="plate",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            position=[7.4, -0.4, 1.6],
            size=[2.1, 1.1, 2.2],
            exploded_offset=[2.0, -0.2, 0.5],
            role="stop_block",
            inspector={
                "kind": "OBSERVATION_SEPARATION_BOUNDARY",
                "invariant": "OBSERVED_ARTIFACT != CANDIDATE_HYPOTHESIS",
                "hypotheses_promoted_to_pass": 0,
                "unknown_defaults_to_pass": False,
                "status": "ENFORCED_FAIL_CLOSED",
            },
        )
    )

    filaments.append(
        {
            "id": "filament:audit_to_gate:interlock",
            "selection_id": "filament:audit_to_gate:interlock",
            "label": "SAX.OS REA Core -> Gate HOLD Interlock",
            "primitive": "filament",
            "layer": "gate",
            "kind": "GATE_LATCH_FILAMENT",
            "from_id": "audit:rea_core",
            "to_id": "gate:hold_interlock",
            "observation_class": "OBSERVED_ARTIFACT",
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "hold_state": "HOLD",
            "inspector": {
                "kind": "GATE_LATCH_FILAMENT",
                "inhibitors": sorted_inhibitors,
            },
        }
    )

    # ------------------------------------------------------------------
    # 04 SURFACE: Lens Projection Hub (generic | dispater | medaurus)
    # ------------------------------------------------------------------
    product_name = (
        "DISPATER"
        if lens == "dispater"
        else "MEDAURUS"
        if lens == "medaurus"
        else "VALEXII"
    )
    sanitized_dispater = _sanitize_dispater_summary(dispater_summary) if lens == "dispater" else None

    lens_metadata: dict[str, Any] = {
        "lens": lens,
        "product": product_name,
        "standalone": lens in ("generic", "medaurus"),
        "dispater_math_in_core": False,
        "binary_execution_performed": False,
    }
    if lens == "dispater":
        lens_metadata["dispater_summary"] = (
            sanitized_dispater
            if sanitized_dispater is not None
            else {
                "attached_read_only": False,
                "mutates_dispater_totals": False,
                "core_math_executed": False,
                "summary": None,
            }
        )
    elif lens == "medaurus":
        lens_metadata["medaurus_static_summary"] = {
            "files_inspected": len(medaurus_files),
            "exported_component_hypotheses": med_hyp_count,
            "standalone_without_dispater": True,
        }

    entities.append(
        _make_entity(
            entity_id="surface:rea_lens",
            label=f"SAX.OS REA Lens [{lens.upper()}]",
            layer="surface",
            primitive="plate",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="PRESENTATION_INTERPOLATION",
            hold_state="ADVISORY_ONLY",
            position=[11.8, 0.2, 0.0],
            size=[1.9, 1.8, 3.6],
            exploded_offset=[3.4, 0.0, 0.0],
            role="sax_lens_hub",
            inspector={
                "kind": "SAX_OS_REA_LENS_HUB",
                "lens": lens,
                "product": product_name,
                "autonomous": False,
                "human_review_required": True,
                "financial_authority": "NONE",
                "compliance_authority": "NONE",
                "permitted_effect": "NONE",
                "lens_metadata": lens_metadata,
            },
        )
    )
    filaments.append(
        {
            "id": "filament:gate_to_surface:lens",
            "selection_id": "filament:gate_to_surface:lens",
            "label": "Gate HOLD Interlock -> SAX.OS REA Surface Lens",
            "primitive": "filament",
            "layer": "surface",
            "kind": "SURFACE_INSPECTION_CONDUIT",
            "from_id": "gate:hold_interlock",
            "to_id": "surface:rea_lens",
            "observation_class": "OBSERVED_ARTIFACT",
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "hold_state": "ADVISORY_ONLY",
            "inspector": {
                "kind": "SURFACE_INSPECTION_CONDUIT",
                "permitted_effect": "NONE",
            },
        }
    )

    observed_ids = sorted(
        e["id"] for e in entities if e["observation_class"] == "OBSERVED_ARTIFACT"
    )
    candidate_ids = sorted(
        e["id"] for e in entities if e["observation_class"] == "CANDIDATE_HYPOTHESIS"
    )

    ai_handoff = _build_ai_handoff(
        product_name=product_name,
        lens=lens,
        famix_manifests=famix_manifests,
        xref_manifests=xref_manifests,
        rea_evidence_manifests=rea_evidence_manifests,
        rea_compare_manifests=rea_compare_manifests,
        observed_count=len(observed_ids),
        candidate_count=len(candidate_ids),
    )

    presets = _camera_presets()
    search_index = _build_search_index(entities, filaments)

    transitions = {
        "assembly_modes": {
            "assembled": {
                "factor": 0.0,
                "label": "Assembled",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
            "exploded": {
                "factor": 1.0,
                "label": "Exploded",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
        },
        "assembly_stages": {
            "ASSEMBLED": {
                "id": "ASSEMBLED",
                "factor": 0.0,
                "plane": "XZ",
                "cutaway_axis": "X",
                "lod_tier": "LOD0_CHASSIS",
                "label": "Assembled",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
            "AXIAL_SPLIT": {
                "id": "AXIAL_SPLIT",
                "factor": 1.0,
                "plane": "XZ",
                "cutaway_axis": "X",
                "lod_tier": "LOD1_CHAMBER",
                "label": "Axial Split",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
            "ISOLATED_CHAIN": {
                "id": "ISOLATED_CHAIN",
                "factor": 0.65,
                "plane": "XY",
                "cutaway_axis": "X",
                "lod_tier": "LOD2_DETAIL",
                "label": "Isolated Chain",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
            "HOLD_QUARANTINE": {
                "id": "HOLD_QUARANTINE",
                "factor": 0.85,
                "plane": "XY",
                "cutaway_axis": "Z",
                "lod_tier": "LOD1_CHAMBER",
                "label": "HOLD Quarantine",
                "telemetry_class": "PRESENTATION_INTERPOLATION",
            },
        },
        "replay_scrubber": {
            "tag": "DERIVED_REPLAY",
            "telemetry_class": "PRESENTATION_INTERPOLATION",
            "projection_mode": "DERIVED_REPLAY_ONLY",
            "ledger_event_steps_count": 0,
            "note": (
                "Derived 4-layer structural walk (intake -> audit -> gate -> surface). "
                "No real-time timestamps or agent heartbeats are fabricated."
            ),
            "steps": [
                {
                    "index": 0,
                    "id": "step:intake",
                    "layer": "intake",
                    "label": "1. Intake — Observed Static Artifacts & Manifests",
                    "camera_preset": "intake_artifacts",
                    "active_layers": ["intake"],
                    "replay_tag": "DERIVED_REPLAY",
                    "telemetry_class": "PRESENTATION_INTERPOLATION",
                },
                {
                    "index": 1,
                    "id": "step:audit",
                    "layer": "audit",
                    "label": "2. Audit — Candidate Hypotheses (Unqualified)",
                    "camera_preset": "audit_hypotheses",
                    "active_layers": ["intake", "audit"],
                    "replay_tag": "DERIVED_REPLAY",
                    "telemetry_class": "PRESENTATION_INTERPOLATION",
                },
                {
                    "index": 2,
                    "id": "step:gate",
                    "layer": "gate",
                    "label": "3. Gate — HOLD Inhibitors & Observation Separation",
                    "camera_preset": "gate_interlock",
                    "active_layers": ["intake", "audit", "gate"],
                    "replay_tag": "DERIVED_REPLAY",
                    "telemetry_class": "PRESENTATION_INTERPOLATION",
                },
                {
                    "index": 3,
                    "id": "step:surface",
                    "layer": "surface",
                    "label": "4. Surface — Product-Neutral REA Lens",
                    "camera_preset": "overview",
                    "active_layers": ["intake", "audit", "gate", "surface"],
                    "replay_tag": "DERIVED_REPLAY",
                    "telemetry_class": "PRESENTATION_INTERPOLATION",
                },
            ],
        },
    }

    scene_core: dict[str, Any] = {
        "schema": SAX_OS_REA_SCENE_SCHEMA,
        "umbrella": "VALEXII",
        "product": product_name,
        "layer": "surface",
        "lens": lens,
        "target_name": root_path.name,
        "governance": dict(GOVERNANCE_LOCKS),
        "inhibitors": sorted_inhibitors,
        "binary_execution_performed": False,
        "observation_separation": {
            "strict_separation": True,
            "observation_classes": list(OBSERVATION_CLASSES),
            "observed_artifact_count": len(observed_ids),
            "candidate_hypothesis_count": len(candidate_ids),
            "observed_artifact_ids": observed_ids,
            "candidate_hypothesis_ids": candidate_ids,
            "hypotheses_promoted_to_pass": 0,
        },
        "adapters": {
            "ast_module_summary": {
                "adapter_kind": "PYTHON_AST_STATIC",
                "files_scanned": len(ast_summaries),
                "scan_truncated": scan_truncated,
                "binary_execution_performed": False,
                "modules": ast_summaries,
            },
            "moose_famix_json": {
                "adapter_kind": "MOOSE_FAMIX_JSON",
                "manifest_count": len(famix_manifests),
                "binary_execution_performed": False,
                "manifests": famix_manifests,
            },
            "rizin_ghidra_xref_json": {
                "adapter_kind": "RIZIN_GHIDRA_XREF_JSON",
                "manifest_count": len(xref_manifests),
                "binary_execution_performed": False,
                "manifests": xref_manifests,
            },
            "rea_evidence_export_json": {
                "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                "manifest_count": len(rea_evidence_manifests),
                "binary_execution_performed": False,
                "manifests": rea_evidence_manifests,
            },
            "rea_compare_diff_json": {
                "adapter_kind": REA_COMPARE_ADAPTER_KIND,
                "manifest_count": len(rea_compare_manifests),
                "binary_execution_performed": False,
                "manifests": rea_compare_manifests,
            },
            "medaurus_static": {
                "adapter_kind": "MEDAURUS_ANDROID_STATIC",
                "active": lens == "medaurus",
                "files_scanned": len(medaurus_files),
                "binary_execution_performed": False,
                "artifacts": medaurus_files,
            },
        },
        "ai_handoff": ai_handoff,
        "lens_metadata": lens_metadata,
        "projection_hints": {
            "plane": "XZ",
            "cutaway_axis": "X",
            "lod_tier": "LOD0_CHASSIS",
            "supported_planes": list(PROJECTION_PLANES),
            "supported_cutaway_axes": list(CUTAWAY_AXES),
            "lod_tiers": list(LOD_TIERS),
            "assembly_stages": list(ASSEMBLY_STAGES),
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "camera": {
            "projection": "orthographic",
            "default_preset": "overview",
            "position": presets["overview"]["position"],
            "target": presets["overview"]["target"],
            "orientation": presets["overview"]["orientation"],
            "zoom": presets["overview"]["zoom"],
            "presets": presets,
        },
        "entities": entities,
        "filaments": filaments,
        "transitions": transitions,
        "search_index": search_index,
    }
    scene_core["scene_sha256"] = canonical_digest(scene_core)
    return scene_core


# ==============================================================================
# Moose/FAMIX-Grade Self-REA Engine & Tandem 3D Disassembly Frame Builder
# ==============================================================================

_SELF_REA_AI_TRIAGE_HINTS: tuple[str, ...] = (
    "rea_draft",
    "sniff",
    "qwen",
    "llm",
    "local_inference",
    "model_lab",
    "triage",
    "rag",
    "challenger",
    "experiment",
)
_SELF_REA_INTAKE_HINTS: tuple[str, ...] = (
    "intake",
    "ingest",
    "document",
    "xlsx",
    "adapter",
    "anchor",
    "envelope",
)
_SELF_REA_GATE_HINTS: tuple[str, ...] = (
    "emet",
    "gate",
    "fenced",
    "ascension",
    "policy",
    "egress",
    "guard",
    "readiness",
    "sovereign",
    "evidence",
    "provenance",
)
_SELF_REA_SURFACE_HINTS: tuple[str, ...] = (
    "surface",
    "cli",
    "api",
    "demo",
    "server",
    "web",
    "sax_os",
    "webhook",
    "staging",
    "studio",
)
_CONTRACT_NAME_SUFFIXES: tuple[str, ...] = (
    "_SCHEMA",
    "_LOCKS",
    "_CONTRACTS",
    "_INHIBITORS",
    "_STAGES",
    "_BUCKETS",
    "_LENSES",
    "_CONTRACT",
)
_MSE_TOKEN_RE = re.compile(r"\(|\)|'(?:''|[^'])*'|[A-Za-z0-9_.:/-]+")


def _classify_self_rea_layer(rel_posix: str) -> str:
    """Map a Python module path into one of the 4 canonical VALEXII layers."""
    low = rel_posix.lower()
    if any(tok in low for tok in _SELF_REA_GATE_HINTS):
        return "gate"
    if any(tok in low for tok in _SELF_REA_INTAKE_HINTS):
        return "intake"
    if any(tok in low for tok in _SELF_REA_SURFACE_HINTS):
        return "surface"
    return "audit"


def _analyze_python_self_rea_ast(rel_posix: str, raw_bytes: bytes) -> dict[str, Any]:
    """Deep static AST extraction for Moose/FAMIX self-REA (strictly zero execution)."""
    file_hash = sha256_bytes(raw_bytes)
    base: dict[str, Any] = {
        "rel_path": rel_posix,
        "module_name": rel_posix[:-3].replace("/", ".") if rel_posix.endswith(".py") else rel_posix.replace("/", "."),
        "namespace": str(Path(rel_posix).parent.as_posix()).replace("/", ".") if Path(rel_posix).parent.as_posix() != "." else "root",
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
    }
    if len(raw_bytes) > MAX_SOURCE_FILE_BYTES:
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
                        value_preview = f"{type(val_node).__name__}({len(val_node.elts) if hasattr(val_node, 'elts') else len(val_node.keys)})"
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

    base["classes"] = classes[:20]
    base["functions"] = functions[:28]
    base["imports"] = sorted(imports_set)[:32]
    base["contracts"] = contracts[:16]
    base["inhibitor_refs"] = sorted(inhibitor_refs)[:16]
    base["call_targets"] = sorted(call_targets)[:MAX_SELF_REA_CALLS_PER_MODULE]
    return base


def _mse_escape(value: Any) -> str:
    """Escape a scalar string literal for Moose MSE single-quoted syntax."""
    text = str(value).replace("\r", " ").replace("\n", " ").replace("'", "''")
    return f"'{text}'"


def export_famix_mse(famix_model: Mapping[str, Any]) -> str:
    """Serialize a Moose/FAMIX entity/relation model into deterministic MSE text."""
    lines: list[str] = ["("]
    entities = sorted(famix_model.get("entities", []), key=lambda e: int(e["mse_id"]))
    relations = sorted(famix_model.get("relations", []), key=lambda r: int(r["mse_id"]))

    for ent in entities:
        parts = [
            f"({ent['famix_type']}",
            f"(id: {int(ent['mse_id'])})",
            f"(uid {_mse_escape(ent['entity_id'])})",
            f"(name {_mse_escape(ent['name'])})",
            f"(layer {_mse_escape(ent['layer'])})",
            f"(observationClass {_mse_escape(ent['observation_class'])})",
            f"(holdState {_mse_escape(ent['hold_state'])})",
        ]
        if ent.get("parent_mse_id") is not None:
            parts.append(f"(parent (ref: {int(ent['parent_mse_id'])}))")
        if ent.get("source_anchor"):
            parts.append(f"(sourceAnchor {_mse_escape(ent['source_anchor'])})")
        if ent.get("file_sha256"):
            parts.append(f"(sha256 {_mse_escape(ent['file_sha256'])})")
        lines.append("  " + " ".join(parts) + ")")

    for rel in relations:
        parts = [
            f"({rel['famix_type']}",
            f"(id: {int(rel['mse_id'])})",
            f"(uid {_mse_escape(rel['relation_id'])})",
            f"(source (ref: {int(rel['source_mse_id'])}))",
            f"(target (ref: {int(rel['target_mse_id'])}))",
            f"(observationClass {_mse_escape(rel['observation_class'])})",
            f"(holdState {_mse_escape(rel['hold_state'])})",
        ]
        if rel.get("amelioration_bucket"):
            parts.append(f"(ameliorationBucket {_mse_escape(rel['amelioration_bucket'])})")
        if rel.get("rationale"):
            parts.append(f"(rationale {_mse_escape(rel['rationale'])})")
        lines.append("  " + " ".join(parts) + ")")

    lines.append(")")
    return "\n".join(lines) + "\n"


def parse_famix_mse(mse_text: str) -> dict[str, Any]:
    """Deterministically parse the Moose/FAMIX MSE subset back into structured JSON."""
    if not isinstance(mse_text, str) or not mse_text.strip():
        raise ValueError("MSE text must be a non-empty string")
    tokens = _MSE_TOKEN_RE.findall(mse_text)
    if not tokens or tokens[0] != "(" or tokens[-1] != ")":
        raise ValueError("Malformed MSE document: expected outer '(' ... ')' envelope")

    pos = 0
    total = len(tokens)

    def _parse_expr() -> Any:
        nonlocal pos
        if pos >= total:
            raise ValueError("Unexpected end of MSE token stream")
        tok = tokens[pos]
        if tok == "(":
            pos += 1
            items: list[Any] = []
            while pos < total and tokens[pos] != ")":
                items.append(_parse_expr())
            if pos >= total or tokens[pos] != ")":
                raise ValueError("Unclosed '(' in MSE document")
            pos += 1
            return items
        if tok == ")":
            raise ValueError("Unexpected ')' in MSE document")
        pos += 1
        if tok.startswith("'") and tok.endswith("'") and len(tok) >= 2:
            return tok[1:-1].replace("''", "'")
        if tok.isdigit():
            return int(tok)
        return tok

    parsed = _parse_expr()
    if pos != total or not isinstance(parsed, list):
        raise ValueError("Trailing tokens or invalid root structure in MSE document")

    entities: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []

    for node in parsed:
        if not isinstance(node, list) or not node or not isinstance(node[0], str):
            raise ValueError("Invalid MSE element entry")
        ftype = node[0]
        attrs: dict[str, Any] = {}
        mse_id: int | None = None
        for prop in node[1:]:
            if not isinstance(prop, list) or len(prop) < 2 or not isinstance(prop[0], str):
                raise ValueError(f"Invalid MSE property in {ftype}")
            key = prop[0]
            val = prop[1]
            if key == "id:":
                if not isinstance(val, int):
                    raise ValueError(f"Non-integer id in {ftype}")
                mse_id = val
            elif isinstance(val, list) and len(val) == 2 and val[0] == "ref:":
                attrs[key] = {"ref": int(val[1])}
            else:
                attrs[key] = val
        if mse_id is None:
            raise ValueError(f"Missing (id: N) in {ftype}")

        if ftype in FAMIX_RELATION_TYPES or ("source" in attrs and "target" in attrs):
            src_ref = attrs.get("source")
            tgt_ref = attrs.get("target")
            if not (isinstance(src_ref, dict) and isinstance(tgt_ref, dict)):
                raise ValueError(f"Relation {ftype} missing source/target ref")
            relations.append(
                {
                    "mse_id": mse_id,
                    "famix_type": ftype,
                    "relation_id": _safe_str(attrs.get("uid"), f"rel_{mse_id}"),
                    "source_mse_id": int(src_ref["ref"]),
                    "target_mse_id": int(tgt_ref["ref"]),
                    "observation_class": _safe_str(attrs.get("observationClass"), "CANDIDATE_HYPOTHESIS"),
                    "hold_state": _safe_str(attrs.get("holdState"), "HOLD"),
                    "amelioration_bucket": _safe_str(attrs.get("ameliorationBucket")),
                    "rationale": _safe_str(attrs.get("rationale")),
                }
            )
        else:
            parent_ref = attrs.get("parent")
            entities.append(
                {
                    "mse_id": mse_id,
                    "famix_type": ftype,
                    "entity_id": _safe_str(attrs.get("uid"), f"ent_{mse_id}"),
                    "name": _safe_str(attrs.get("name")),
                    "layer": _safe_str(attrs.get("layer"), "audit"),
                    "observation_class": _safe_str(attrs.get("observationClass"), "OBSERVED_ARTIFACT"),
                    "hold_state": _safe_str(attrs.get("holdState"), "HOLD"),
                    "parent_mse_id": int(parent_ref["ref"]) if isinstance(parent_ref, dict) and "ref" in parent_ref else None,
                    "source_anchor": _safe_str(attrs.get("sourceAnchor")),
                    "file_sha256": _safe_str(attrs.get("sha256")),
                }
            )

    entities.sort(key=lambda e: e["mse_id"])
    relations.sort(key=lambda r: r["mse_id"])
    return {
        "schema": SELF_REA_FAMIX_SCHEMA,
        "entity_count": len(entities),
        "relation_count": len(relations),
        "entities": entities,
        "relations": relations,
    }


def _classify_module_amelioration(
    mod: Mapping[str, Any],
    duplicate_stems: frozenset[str],
    shared_fn_modules: frozenset[str],
) -> tuple[str, str]:
    """Classify a scanned module into a CANDIDATE_HYPOTHESIS amelioration bucket."""
    rel_low = str(mod["rel_path"]).lower()
    stem = Path(rel_low).stem

    if mod["parse_status"] != "PARSED_AST_OBSERVED":
        return "HOLD_MISSING_PROOF", f"Parse status {mod['parse_status']} blocks static proof"
    if not mod["has_docstring"] and not mod["contracts"] and not mod["classes"] and not mod["functions"]:
        return "HOLD_MISSING_PROOF", "Empty or undocumented module lacks verifiable AST contract"
    if stem in duplicate_stems or mod["rel_path"] in shared_fn_modules:
        return "ELIMINATE_DUPLICATE", "Candidate overlapping module/helper stem requires human deduplication review"
    if any(hint in rel_low for hint in _SELF_REA_AI_TRIAGE_HINTS):
        return "AI_TRIAGE_DRAFT", "Draft/heuristic/inference boundary requires human triage gate"
    if not mod["has_docstring"] and not mod["contracts"]:
        return "HOLD_MISSING_PROOF", "Missing module docstring and explicit contract constants"
    return "KEEP_DETERMINISTIC", "Deterministic stdlib/AST structure candidate (still advisory HOLD)"


def _detect_duplicate_candidates(
    modules: Sequence[Mapping[str, Any]],
) -> tuple[frozenset[str], frozenset[str]]:
    """Identify candidate duplicate module stems or repeated top-level function groups."""
    stem_groups: dict[str, list[str]] = {}
    fn_sig_owners: dict[tuple[str, ...], list[str]] = {}

    for mod in modules:
        stem = Path(str(mod["rel_path"]).lower()).stem
        norm_stem = re.sub(r"(?:_?v\d+|ing|s)$", "", stem)
        if len(norm_stem) >= 6:
            stem_groups.setdefault(norm_stem, []).append(stem)
        fn_names = tuple(
            sorted(
                f["name"]
                for f in mod["functions"]
                if not f["name"].startswith("_") and f["name"] not in ("main",)
            )
        )
        if len(fn_names) >= 2:
            fn_sig_owners.setdefault(fn_names, []).append(str(mod["rel_path"]))

    dup_stems: set[str] = set()
    for stems in stem_groups.values():
        unique = sorted(set(stems))
        if len(unique) > 1:
            dup_stems.update(unique[1:])

    dup_paths: set[str] = set()
    for owners in fn_sig_owners.values():
        unique_owners = sorted(set(owners))
        if len(unique_owners) > 1:
            dup_paths.update(unique_owners[1:])

    return frozenset(dup_stems), frozenset(dup_paths)


def _iter_self_rea_python_files(root_path: Path) -> tuple[list[Path], bool, str]:
    """Collect bounded Python modules for SAX.OS self-REA (prefers aurex/ when present)."""
    aurex_dir = root_path / "aurex"
    scan_root = aurex_dir if aurex_dir.is_dir() else root_path
    scope_label = "aurex" if aurex_dir.is_dir() else root_path.name

    collected: list[Path] = []
    truncated = False

    def _walk(current: Path) -> None:
        nonlocal truncated
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        dirs: list[Path] = []
        files: list[Path] = []
        for entry in entries:
            if entry.is_symlink():
                continue
            if entry.is_dir():
                if entry.name in _SKIP_DIRS or entry.name.endswith(_SKIP_SUFFIXES) or entry.name.startswith("."):
                    continue
                dirs.append(entry)
            elif entry.is_file() and entry.suffix.lower() == ".py":
                files.append(entry)
        for fpath in files:
            if len(collected) >= MAX_SELF_REA_MODULES:
                truncated = True
                return
            collected.append(fpath)
        for dpath in dirs:
            if truncated:
                return
            _walk(dpath)

    _walk(scan_root)
    return collected, truncated, scope_label


def build_sax_os_self_rea_scene(
    target_root: str | Path,
    manifest_paths: Sequence[str | Path] | None = None,
) -> dict[str, Any]:
    """Reconstruct SAX.OS itself into a Moose/FAMIX metamodel, MSE/JSON export,
    and ordered 3D tandem disassembly frames inside ``sax.os.rea_visual_scene.v1``.

    100% Python stdlib, strictly read-only, zero subprocess/binary execution,
    zero DISPATER accounting math, zero fabricated timestamps/heartbeats.
    """
    root_path = Path(target_root).resolve()
    if not root_path.exists() or not root_path.is_dir():
        raise ValueError(f"target_root must be an existing directory: {target_root}")

    py_files, scan_truncated, scope_label = _iter_self_rea_python_files(root_path)
    famix_manifests, xref_manifests, rea_evidence_manifests, rea_compare_manifests = _ingest_manifests(
        manifest_paths
    )

    active_inhibitors: set[str] = {
        "HOLD",
        "INDEPENDENT_ACCEPTANCE_HOLD",
        "PRODUCTION_HOLD",
        "BINARY_EXECUTION_FORBIDDEN",
        "EXTERNAL_TOOL_NOT_EXECUTED",
    }

    analyzed_modules: list[dict[str, Any]] = []
    for fpath in py_files:
        rel_posix = fpath.relative_to(root_path).as_posix()
        raw_bytes = fpath.read_bytes()
        mod = _analyze_python_self_rea_ast(rel_posix, raw_bytes)
        if mod["parse_status"] != "PARSED_AST_OBSERVED":
            active_inhibitors.add("MISSING_EVIDENCE_HOLD")
        analyzed_modules.append(mod)

    if not analyzed_modules:
        active_inhibitors.add("MISSING_EVIDENCE_HOLD")

    dup_stems, shared_fn_paths = _detect_duplicate_candidates(analyzed_modules)

    # ------------------------------------------------------------------
    # Build Moose/FAMIX Metamodel (OBSERVED_ARTIFACT vs CANDIDATE_HYPOTHESIS)
    # ------------------------------------------------------------------
    famix_entities: list[dict[str, Any]] = []
    famix_relations: list[dict[str, Any]] = []
    next_mse_id = 1

    def _add_famix_entity(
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

    def _add_famix_relation(
        *,
        famix_type: str,
        relation_id: str,
        source_mse_id: int,
        target_mse_id: int,
        amelioration_bucket: str = "",
        rationale: str = "",
    ) -> int:
        nonlocal next_mse_id
        mid = next_mse_id
        next_mse_id += 1
        active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
        famix_relations.append(
            {
                "mse_id": mid,
                "famix_type": famix_type,
                "relation_id": relation_id,
                "source_mse_id": source_mse_id,
                "target_mse_id": target_mse_id,
                "observation_class": "CANDIDATE_HYPOTHESIS",
                "hold_state": "HOLD",
                "amelioration_bucket": amelioration_bucket,
                "rationale": rationale,
            }
        )
        return mid

    namespace_mse_ids: dict[str, int] = {}
    module_mse_ids: dict[str, int] = {}
    module_by_stem: dict[str, dict[str, Any]] = {}
    symbol_mse_ids: dict[str, int] = {}
    module_buckets: dict[str, tuple[str, str]] = {}

    for ns in sorted({m["namespace"] for m in analyzed_modules}):
        ns_layer = _classify_self_rea_layer(ns)
        namespace_mse_ids[ns] = _add_famix_entity(
            famix_type="FAMIX.Namespace",
            entity_id=f"famix:ns:{ns}",
            name=ns,
            layer=ns_layer,
            observation_class="OBSERVED_ARTIFACT",
            hold_state="OBSERVED_ONLY",
            source_anchor=ns.replace(".", "/"),
        )

    for mod in analyzed_modules:
        ns_mid = namespace_mse_ids[mod["namespace"]]
        mod_hold = "OBSERVED_ONLY" if mod["parse_status"] == "PARSED_AST_OBSERVED" else "HOLD"
        mod_mid = _add_famix_entity(
            famix_type="FAMIX.Module",
            entity_id=f"famix:mod:{mod['rel_path']}",
            name=mod["module_name"],
            layer=mod["layer"],
            observation_class="OBSERVED_ARTIFACT",
            hold_state=mod_hold,
            parent_mse_id=ns_mid,
            source_anchor=mod["rel_path"],
            file_sha256=mod["file_sha256"],
        )
        module_mse_ids[mod["rel_path"]] = mod_mid
        module_mse_ids[mod["module_name"]] = mod_mid
        stem = Path(mod["rel_path"]).stem
        if stem not in module_by_stem:
            module_by_stem[stem] = mod

        for cls in mod["classes"][:6]:
            cmid = _add_famix_entity(
                famix_type="FAMIX.Class",
                entity_id=f"famix:cls:{mod['rel_path']}:{cls['name']}",
                name=cls["name"],
                layer=mod["layer"],
                observation_class="OBSERVED_ARTIFACT",
                hold_state="OBSERVED_ONLY",
                parent_mse_id=mod_mid,
                source_anchor=f"{mod['rel_path']}:{cls['lineno']}",
                file_sha256=mod["file_sha256"],
            )
            symbol_mse_ids.setdefault(cls["name"], cmid)

        for fn in mod["functions"][:8]:
            fmid = _add_famix_entity(
                famix_type="FAMIX.Function",
                entity_id=f"famix:fn:{mod['rel_path']}:{fn['name']}",
                name=fn["name"],
                layer=mod["layer"],
                observation_class="OBSERVED_ARTIFACT",
                hold_state="OBSERVED_ONLY",
                parent_mse_id=mod_mid,
                source_anchor=f"{mod['rel_path']}:{fn['lineno']}",
                file_sha256=mod["file_sha256"],
            )
            symbol_mse_ids.setdefault(fn["name"], fmid)

        for imp in mod["imports"][:8]:
            _add_famix_entity(
                famix_type="FAMIX.Import",
                entity_id=f"famix:imp:{mod['rel_path']}:{imp}",
                name=imp,
                layer=mod["layer"],
                observation_class="OBSERVED_ARTIFACT",
                hold_state="OBSERVED_ONLY",
                parent_mse_id=mod_mid,
                source_anchor=mod["rel_path"],
                file_sha256=mod["file_sha256"],
            )

        for ctr in mod["contracts"][:6]:
            _add_famix_entity(
                famix_type="FAMIX.Contract",
                entity_id=f"famix:contract:{mod['rel_path']}:{ctr['name']}",
                name=ctr["name"],
                layer="gate" if "HOLD" in ctr["name"] or "LOCK" in ctr["name"] else mod["layer"],
                observation_class="OBSERVED_ARTIFACT",
                hold_state="HOLD" if "HOLD" in ctr["name"] or "LOCK" in ctr["name"] else "OBSERVED_ONLY",
                parent_mse_id=mod_mid,
                source_anchor=f"{mod['rel_path']}:{ctr['lineno']}",
                file_sha256=mod["file_sha256"],
            )

        bucket, rationale = _classify_module_amelioration(mod, dup_stems, shared_fn_paths)
        module_buckets[mod["rel_path"]] = (bucket, rationale)
        if bucket == "HOLD_MISSING_PROOF":
            active_inhibitors.add("MISSING_EVIDENCE_HOLD")

    sorted_inhibitors = sorted(active_inhibitors)
    inhibitor_mse_ids: dict[str, int] = {}
    for inh in sorted_inhibitors:
        inhibitor_mse_ids[inh] = _add_famix_entity(
            famix_type="FAMIX.Inhibitor",
            entity_id=f"famix:inhibitor:{inh}",
            name=inh,
            layer="gate",
            observation_class="OBSERVED_ARTIFACT",
            hold_state="HOLD",
            source_anchor="GOVERNANCE_LOCKS",
        )

    # Candidate relations (strictly CANDIDATE_HYPOTHESIS, hold_state=HOLD)
    coupling_pairs_seen: set[tuple[str, str]] = set()
    rel_counter = 0
    for mod in analyzed_modules:
        src_mid = module_mse_ids[mod["rel_path"]]
        # 1. Import coupling hypotheses between observed modules
        for imp in mod["imports"]:
            target_mid = module_mse_ids.get(imp)
            target_rel = None
            if target_mid is not None:
                for cand in analyzed_modules:
                    if cand["module_name"] == imp:
                        target_rel = cand["rel_path"]
                        break
            else:
                tail = imp.rsplit(".", 1)[-1]
                cand_mod = module_by_stem.get(tail)
                if cand_mod is not None and cand_mod["rel_path"] != mod["rel_path"]:
                    target_mid = module_mse_ids[cand_mod["rel_path"]]
                    target_rel = cand_mod["rel_path"]
            if target_mid is not None and target_mid != src_mid and target_rel is not None:
                pair = (mod["rel_path"], target_rel)
                if pair not in coupling_pairs_seen:
                    coupling_pairs_seen.add(pair)
                    rel_counter += 1
                    _add_famix_relation(
                        famix_type="FAMIX.ImportCoupling",
                        relation_id=f"famix:rel:import:{rel_counter:03d}",
                        source_mse_id=src_mid,
                        target_mse_id=target_mid,
                        rationale=f"Static import {mod['module_name']} -> {imp}",
                    )

        # 2. Candidate invocation edges matching known observed symbols
        inv_added = 0
        for call_name in mod["call_targets"]:
            sym_mid = symbol_mse_ids.get(call_name)
            if sym_mid is not None and sym_mid != src_mid:
                rel_counter += 1
                inv_added += 1
                _add_famix_relation(
                    famix_type="FAMIX.Invocation",
                    relation_id=f"famix:rel:call:{rel_counter:03d}",
                    source_mse_id=src_mid,
                    target_mse_id=sym_mid,
                    rationale=f"Static AST call-site candidate '{call_name}'",
                )
                if inv_added >= 3:
                    break

        # 3. Candidate amelioration proposal linked to gate HOLD inhibitor
        bucket, rationale = module_buckets[mod["rel_path"]]
        target_inh = inhibitor_mse_ids.get(
            "MISSING_EVIDENCE_HOLD" if bucket == "HOLD_MISSING_PROOF" else "HOLD",
            inhibitor_mse_ids["HOLD"],
        )
        rel_counter += 1
        _add_famix_relation(
            famix_type="FAMIX.AmeliorationProposal",
            relation_id=f"famix:rel:amelioration:{rel_counter:03d}",
            source_mse_id=src_mid,
            target_mse_id=target_inh,
            amelioration_bucket=bucket,
            rationale=rationale,
        )

    # Refresh inhibitors in case UNQUALIFIED_HYPOTHESIS_HOLD was added above
    if "UNQUALIFIED_HYPOTHESIS_HOLD" in active_inhibitors and "UNQUALIFIED_HYPOTHESIS_HOLD" not in inhibitor_mse_ids:
        inhibitor_mse_ids["UNQUALIFIED_HYPOTHESIS_HOLD"] = _add_famix_entity(
            famix_type="FAMIX.Inhibitor",
            entity_id="famix:inhibitor:UNQUALIFIED_HYPOTHESIS_HOLD",
            name="UNQUALIFIED_HYPOTHESIS_HOLD",
            layer="gate",
            observation_class="OBSERVED_ARTIFACT",
            hold_state="HOLD",
            source_anchor="GOVERNANCE_LOCKS",
        )
    sorted_inhibitors = sorted(active_inhibitors)

    famix_core = {
        "schema": SELF_REA_FAMIX_SCHEMA,
        "scope": scope_label,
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
    famix_model: dict[str, Any] = {
        **famix_core,
        "famix_sha256": canonical_digest(famix_core),
        "mse_export": mse_export,
        "mse_sha256": sha256_bytes(mse_export.encode("utf-8")),
    }

    # ------------------------------------------------------------------
    # Build 3D Mechanical Visual Scene Entities & Filaments for Self-REA
    # ------------------------------------------------------------------
    entities: list[dict[str, Any]] = []
    filaments: list[dict[str, Any]] = []

    layer_chambers: dict[str, tuple[str, list[float], list[float], list[float], str]] = {
        "intake": ("chamber:intake", [-9.2, 0.0, 0.0], [4.4, 2.6, 8.2], [-3.2, 0.0, 0.0], "intake_chassis"),
        "audit": ("chamber:audit", [-1.6, 0.0, 0.0], [5.4, 2.6, 8.2], [0.0, 0.0, 0.0], "audit_chamber"),
        "gate": ("chamber:gate", [5.8, 0.0, 0.0], [4.2, 2.6, 8.2], [2.6, 0.0, 0.0], "emet_chamber"),
        "surface": ("chamber:surface", [11.2, 0.0, 0.0], [3.8, 2.6, 8.2], [4.4, 0.0, 0.0], "surface_lens"),
    }
    for lyr in LAYERS:
        cid, pos, sz, exp, role = layer_chambers[lyr]
        entities.append(
            _make_entity(
                entity_id=cid,
                label=f"SAX.OS Layer Chamber [{lyr.upper()}]",
                layer=lyr,
                primitive="chamber",
                observation_class="OBSERVED_ARTIFACT",
                telemetry_class="OBSERVED_EVENT",
                hold_state="HOLD",
                position=pos,
                size=sz,
                exploded_offset=exp,
                role=role,
                wireframe=True,
                opacity=0.2,
                inspector={
                    "kind": "SELF_REA_LAYER_CHAMBER",
                    "famix_type": "FAMIX.Namespace",
                    "layer": lyr,
                    "amelioration_bucket": "KEEP_DETERMINISTIC",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "binary_execution_performed": False,
                },
            )
        )

    # Group analyzed modules by layer for deterministic 3D chamber placement
    layer_slots: dict[str, int] = {lyr: 0 for lyr in LAYERS}
    mod_scene_ids: dict[str, str] = {}
    mod_bucket_by_scene_id: dict[str, str] = {}
    bucket_counts: dict[str, int] = {b: 0 for b in AMELIORATION_BUCKETS}

    for mod in analyzed_modules:
        lyr = mod["layer"]
        slot = layer_slots[lyr]
        layer_slots[lyr] = slot + 1
        cid, base_pos, _, base_exp, _ = layer_chambers[lyr]
        col = slot % 2
        row = (slot // 2) % 5
        tier = slot // 10
        x_pos = round(base_pos[0] + (-0.95 if col == 0 else 0.95), 3)
        z_pos = round(-3.0 + row * 1.45, 3)
        y_pos = round(-0.55 + tier * 0.78, 3)

        bucket, rationale = module_buckets[mod["rel_path"]]
        bucket_counts[bucket] += 1

        # Distinct exploded displacement per amelioration bucket for visual 3D teardown clarity
        bucket_exp_shift = {
            "KEEP_DETERMINISTIC": [0.0, 0.0, 0.0],
            "AI_TRIAGE_DRAFT": [0.0, 1.35, 1.5],
            "ELIMINATE_DUPLICATE": [0.0, -1.35, 1.85],
            "HOLD_MISSING_PROOF": [0.0, 1.85, -1.75],
        }[bucket]

        mod_eid = f"self_rea:mod:{lyr}:{mod['rel_path']}"
        mod_scene_ids[mod["rel_path"]] = mod_eid
        mod_bucket_by_scene_id[mod_eid] = bucket
        entities.append(
            _make_entity(
                entity_id=mod_eid,
                label=f"{mod['rel_path']} [{bucket}]",
                layer=lyr,
                primitive="prism",
                observation_class="OBSERVED_ARTIFACT",
                telemetry_class="OBSERVED_EVENT",
                hold_state="OBSERVED_ONLY" if mod["parse_status"] == "PARSED_AST_OBSERVED" else "HOLD",
                position=[x_pos, y_pos, z_pos],
                size=[1.28, 0.52, 0.92],
                exploded_offset=[
                    round(base_exp[0] + bucket_exp_shift[0], 3),
                    round(base_exp[1] + bucket_exp_shift[1] + tier * 0.25, 3),
                    round(base_exp[2] + bucket_exp_shift[2] + z_pos * 0.14, 3),
                ],
                role="sax_famix_entity" if bucket == "KEEP_DETERMINISTIC" else "sax_observed_artifact",
                parent_id=cid,
                inspector={
                    "kind": "SELF_REA_FAMIX_MODULE",
                    "famix_type": "FAMIX.Module",
                    "observation_class": "OBSERVED_ARTIFACT",
                    "rel_path": mod["rel_path"],
                    "module_name": mod["module_name"],
                    "namespace": mod["namespace"],
                    "file_sha256": mod["file_sha256"],
                    "parse_status": mod["parse_status"],
                    "line_count": mod["line_count"],
                    "class_count": len(mod["classes"]),
                    "function_count": len(mod["functions"]),
                    "import_count": len(mod["imports"]),
                    "contract_count": len(mod["contracts"]),
                    "classes": [c["name"] for c in mod["classes"]],
                    "functions": [f["name"] for f in mod["functions"]],
                    "imports": mod["imports"],
                    "contracts": [c["name"] for c in mod["contracts"]],
                    "proposed_amelioration_bucket": bucket,
                    "amelioration_bucket_observation_class": "CANDIDATE_HYPOTHESIS",
                    "binary_execution_performed": False,
                },
            )
        )

        # Separate CANDIDATE_HYPOTHESIS amelioration proposal node (strictly detached & HOLD)
        prop_eid = f"audit:hypothesis:amelioration:{bucket.lower()}:{mod['rel_path']}"
        mod_bucket_by_scene_id[prop_eid] = bucket
        prop_z = round(z_pos + 3.6, 3)
        entities.append(
            _make_entity(
                entity_id=prop_eid,
                label=f"CANDIDATE {bucket}: {Path(mod['rel_path']).name}",
                layer="audit",
                primitive="plate",
                observation_class="CANDIDATE_HYPOTHESIS",
                telemetry_class="DERIVED_RELATIONSHIP",
                hold_state="HOLD",
                position=[x_pos, round(y_pos + 1.15, 3), prop_z],
                size=[1.02, 0.3, 0.56],
                exploded_offset=[
                    round(base_exp[0] * 0.8 + bucket_exp_shift[0], 3),
                    round(1.6 + bucket_exp_shift[1], 3),
                    round(1.4 + bucket_exp_shift[2], 3),
                ],
                role="sax_candidate_hypothesis",
                parent_id="chamber:audit",
                inspector={
                    "kind": "SELF_REA_AMELIORATION_HYPOTHESIS",
                    "famix_type": "FAMIX.AmeliorationProposal",
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "qualification": "UNQUALIFIED_HYPOTHESIS",
                    "requires_human_review": True,
                    "amelioration_bucket": bucket,
                    "rationale": rationale,
                    "rel_path": mod["rel_path"],
                    "file_sha256": mod["file_sha256"],
                    "binary_execution_performed": False,
                },
            )
        )
        filaments.append(
            {
                "id": f"filament:self_rea_proposal:{mod['rel_path']}",
                "selection_id": f"filament:self_rea_proposal:{mod['rel_path']}",
                "label": f"{mod['rel_path']} -> {bucket} [CANDIDATE_HYPOTHESIS]",
                "primitive": "filament",
                "layer": "audit",
                "kind": "AMELIORATION_HYPOTHESIS_EDGE",
                "from_id": mod_eid,
                "to_id": prop_eid,
                "observation_class": "CANDIDATE_HYPOTHESIS",
                "telemetry_class": "DERIVED_RELATIONSHIP",
                "hold_state": "HOLD",
                "inspector": {
                    "kind": "AMELIORATION_HYPOTHESIS_EDGE",
                    "amelioration_bucket": bucket,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "qualification": "UNQUALIFIED_HYPOTHESIS",
                    "binary_execution_performed": False,
                },
            }
        )

    # Optional static REA evidence-export & rea-compare projections in Self-REA 3D cutaway
    if rea_evidence_manifests or rea_compare_manifests:
        entities.append(
            _make_entity(
                entity_id="intake:rea_evidence_chamber",
                label=(
                    f"REA Evidence Chamber ({len(rea_evidence_manifests)} export / "
                    f"{len(rea_compare_manifests)} compare)"
                ),
                layer="intake",
                primitive="chamber",
                observation_class="OBSERVED_ARTIFACT",
                telemetry_class="OBSERVED_EVENT",
                hold_state="HOLD",
                position=[-13.2, 0.0, 0.0],
                size=[2.8, 2.2, 7.8],
                exploded_offset=[-4.4, 0.0, 0.0],
                role="rea_evidence_chamber",
                wireframe=True,
                opacity=0.22,
                inspector={
                    "kind": "REA_EVIDENCE_CHAMBER",
                    "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                    "observation_class": "OBSERVED_ARTIFACT",
                    "evidence_manifest_count": len(rea_evidence_manifests),
                    "compare_manifest_count": len(rea_compare_manifests),
                    "binary_execution_performed": False,
                },
            )
        )
        self_ev_idx = 0
        self_diff_idx = 0
        for manifest in rea_evidence_manifests:
            lic_gov = manifest.get("license_governance")
            if isinstance(lic_gov, Mapping) and lic_gov.get("verdict") == "HOLD_LICENSE_REVIEW":
                active_inhibitors.add("HOLD_LICENSE_REVIEW")
            beh_gov = manifest.get("behavior_verification")
            if isinstance(beh_gov, Mapping) and beh_gov.get("verdict") == "UNVERIFIED_BEHAVIOR_HOLD":
                active_inhibitors.add("UNVERIFIED_BEHAVIOR_HOLD")
            for ev in manifest["observed_evidence"][:10]:
                self_ev_idx += 1
                z_pos = round(-2.8 + ((self_ev_idx - 1) % 5) * 1.35, 3)
                eid = f"intake:rea_evidence:{self_ev_idx:02d}:{ev['evidence_id']}"
                mod_bucket_by_scene_id[eid] = "KEEP_DETERMINISTIC"
                entities.append(
                    _make_entity(
                        entity_id=eid,
                        label=f"REA EV {ev['label']}",
                        layer="intake",
                        primitive="prism",
                        observation_class="OBSERVED_ARTIFACT",
                        telemetry_class="OBSERVED_EVENT",
                        hold_state="OBSERVED_ONLY",
                        position=[-13.2, -0.35 + ((self_ev_idx - 1) // 5) * 0.8, z_pos],
                        size=[1.2, 0.48, 0.8],
                        exploded_offset=[-4.6, 0.25, z_pos * 0.14],
                        role="sax_rea_evidence",
                        parent_id="intake:rea_evidence_chamber",
                        inspector={
                            "kind": "REA_OBSERVED_EVIDENCE",
                            "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                            "observation_class": "OBSERVED_ARTIFACT",
                            "evidence_id": ev["evidence_id"],
                            "source_ref": ev["source_ref"],
                            "evidence_sha256": ev["evidence_sha256"],
                            "bundle_id": ev["bundle_id"],
                            "manifest_filename": ev["manifest_filename"],
                            "file_sha256": ev["manifest_sha256"],
                            "binary_execution_performed": False,
                        },
                    )
                )
        for manifest in rea_compare_manifests:
            lic_gov = manifest.get("license_governance")
            if isinstance(lic_gov, Mapping) and lic_gov.get("verdict") == "HOLD_LICENSE_REVIEW":
                active_inhibitors.add("HOLD_LICENSE_REVIEW")
            beh_gov = manifest.get("behavior_verification")
            if isinstance(beh_gov, Mapping) and beh_gov.get("verdict") == "UNVERIFIED_BEHAVIOR_HOLD":
                active_inhibitors.add("UNVERIFIED_BEHAVIOR_HOLD")
            for diff in manifest["candidate_diffs"][:10]:
                self_diff_idx += 1
                active_inhibitors.add("UNQUALIFIED_HYPOTHESIS_HOLD")
                z_pos = round(-2.8 + ((self_diff_idx - 1) % 5) * 1.35, 3)
                hid = f"audit:hypothesis:rea_diff:{self_diff_idx:02d}:{diff['diff_id']}"
                mod_bucket_by_scene_id[hid] = "HOLD_MISSING_PROOF"
                self_diff_insp: dict[str, Any] = {
                    "kind": "REA_COMPARE_DELTA_HYPOTHESIS",
                    "adapter_kind": REA_COMPARE_ADAPTER_KIND,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "qualification": "UNQUALIFIED_HYPOTHESIS",
                    "requires_human_review": True,
                    "diff_id": diff["diff_id"],
                    "delta_kind": diff["delta_kind"],
                    "subject_ref": diff["subject_ref"],
                    "baseline_ref": diff["baseline_ref"],
                    "candidate_ref": diff["candidate_ref"],
                    "compare_id": diff["compare_id"],
                    "manifest_filename": diff["manifest_filename"],
                    "file_sha256": diff["manifest_sha256"],
                    "binary_execution_performed": False,
                }
                if "comparison_recommendation" in diff:
                    self_diff_insp["comparison_recommendation"] = diff["comparison_recommendation"]
                self_diff_lbl = (
                    f"DELTA [{diff['delta_kind']}/{diff['comparison_recommendation']}] {diff['subject_ref']}"
                    if "comparison_recommendation" in diff
                    else f"DELTA [{diff['delta_kind']}] {diff['subject_ref']}"
                )
                entities.append(
                    _make_entity(
                        entity_id=hid,
                        label=self_diff_lbl,
                        layer="audit",
                        primitive="prism",
                        observation_class="CANDIDATE_HYPOTHESIS",
                        telemetry_class="DERIVED_RELATIONSHIP",
                        hold_state="HOLD",
                        position=[-1.6, 1.55, z_pos],
                        size=[1.22, 0.44, 0.72],
                        exploded_offset=[0.2, 1.75, z_pos * 0.14],
                        role="sax_rea_compare_delta",
                        parent_id="chamber:audit",
                        inspector=self_diff_insp,
                    )
                )
                filaments.append(
                    {
                        "id": f"filament:self_rea_compare_delta:{self_diff_idx:02d}",
                        "selection_id": f"filament:self_rea_compare_delta:{self_diff_idx:02d}",
                        "label": f"Compare Delta [{diff['delta_kind']}] {diff['subject_ref']}",
                        "primitive": "filament",
                        "layer": "audit",
                        "kind": "REA_COMPARE_DELTA_EDGE",
                        "from_id": "intake:rea_evidence_chamber",
                        "to_id": hid,
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "telemetry_class": "DERIVED_RELATIONSHIP",
                        "hold_state": "HOLD",
                        "inspector": {
                            "kind": "REA_COMPARE_DELTA_EDGE",
                            "delta_kind": diff["delta_kind"],
                            "compare_id": diff["compare_id"],
                            "observation_class": "CANDIDATE_HYPOTHESIS",
                            "qualification": "UNQUALIFIED_HYPOTHESIS",
                            "binary_execution_performed": False,
                        },
                    }
                )
        sorted_inhibitors = sorted(active_inhibitors)

    # Gate HOLD interlock & Surface Self-REA Hub (always active observed governance anchors)
    entities.append(
        _make_entity(
            entity_id="gate:hold_interlock",
            label="Gate HOLD Interlock (Self-REA)",
            layer="gate",
            primitive="latch",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="OBSERVED_EVENT",
            hold_state="HOLD",
            position=[6.0, 1.55, -2.6],
            size=[1.9, 0.95, 1.8],
            exploded_offset=[2.6, 0.4, -0.8],
            role="sax_hold_interlock",
            parent_id="chamber:gate",
            inspector={
                "kind": "GATE_HOLD_INTERLOCK",
                "famix_type": "FAMIX.Inhibitor",
                "status": "HOLD",
                "inhibitors": sorted_inhibitors,
                "governance_locks": dict(GOVERNANCE_LOCKS),
                "binary_execution_performed": False,
            },
        )
    )
    entities.append(
        _make_entity(
            entity_id="surface:self_rea_lens",
            label="SAX.OS Self-REA 3D Teardown Lens",
            layer="surface",
            primitive="plate",
            observation_class="OBSERVED_ARTIFACT",
            telemetry_class="PRESENTATION_INTERPOLATION",
            hold_state="ADVISORY_ONLY",
            position=[11.2, 1.55, 0.0],
            size=[1.7, 1.2, 2.8],
            exploded_offset=[4.4, 0.25, 0.0],
            role="sax_lens_hub",
            parent_id="chamber:surface",
            inspector={
                "kind": "SAX_OS_SELF_REA_LENS_HUB",
                "autonomous": False,
                "human_review_required": True,
                "financial_authority": "NONE",
                "compliance_authority": "NONE",
                "permitted_effect": "NONE",
                "famix_sha256": famix_model["famix_sha256"],
                "mse_sha256": famix_model["mse_sha256"],
            },
        )
    )

    # Coupling filaments between observed modules (CANDIDATE_HYPOTHESIS edges)
    coupling_idx = 0
    for src_rel, dst_rel in sorted(coupling_pairs_seen):
        src_eid = mod_scene_ids.get(src_rel)
        dst_eid = mod_scene_ids.get(dst_rel)
        if src_eid and dst_eid:
            coupling_idx += 1
            filaments.append(
                {
                    "id": f"filament:self_rea_import:{coupling_idx:03d}",
                    "selection_id": f"filament:self_rea_import:{coupling_idx:03d}",
                    "label": f"{src_rel} -> {dst_rel} [IMPORT_COUPLING]",
                    "primitive": "filament",
                    "layer": "audit",
                    "kind": "FAMIX_IMPORT_COUPLING",
                    "from_id": src_eid,
                    "to_id": dst_eid,
                    "observation_class": "CANDIDATE_HYPOTHESIS",
                    "telemetry_class": "DERIVED_RELATIONSHIP",
                    "hold_state": "HOLD",
                    "inspector": {
                        "kind": "FAMIX_IMPORT_COUPLING",
                        "famix_type": "FAMIX.ImportCoupling",
                        "observation_class": "CANDIDATE_HYPOTHESIS",
                        "qualification": "UNQUALIFIED_HYPOTHESIS",
                        "binary_execution_performed": False,
                    },
                }
            )
            if coupling_idx >= 64:
                break

    filaments.append(
        {
            "id": "filament:self_rea_gate_to_surface",
            "selection_id": "filament:self_rea_gate_to_surface",
            "label": "Gate HOLD Interlock -> Self-REA Surface Lens",
            "primitive": "filament",
            "layer": "surface",
            "kind": "SURFACE_INSPECTION_CONDUIT",
            "from_id": "gate:hold_interlock",
            "to_id": "surface:self_rea_lens",
            "observation_class": "OBSERVED_ARTIFACT",
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "hold_state": "ADVISORY_ONLY",
            "inspector": {
                "kind": "SURFACE_INSPECTION_CONDUIT",
                "permitted_effect": "NONE",
            },
        }
    )

    # ------------------------------------------------------------------
    # Ordered Tandem Disassembly Frames (folded into scene_sha256)
    # ------------------------------------------------------------------
    all_entity_ids = sorted(e["id"] for e in entities)
    entity_obs_map = {e["id"]: e["observation_class"] for e in entities}

    frame_specs: tuple[tuple[str, str, str, float, str, frozenset[str], bool], ...] = (
        (
            "frame:00:assembled_system",
            "01. Assembled SAX.OS Architecture",
            "KEEP_DETERMINISTIC",
            0.0,
            "NONE",
            frozenset(),
            False,
        ),
        (
            "frame:01:axial_layer_split",
            "02. Four-Layer Axial Split (intake / audit / gate / surface)",
            "KEEP_DETERMINISTIC",
            0.42,
            "X",
            frozenset(),
            False,
        ),
        (
            "frame:02:ai_triage_detachment",
            "03. AI Triage Draft Detachment",
            "AI_TRIAGE_DRAFT",
            0.68,
            "Y",
            frozenset({"AI_TRIAGE_DRAFT"}),
            False,
        ),
        (
            "frame:03:duplicate_elimination_split",
            "04. Duplicate Candidate Teardown",
            "ELIMINATE_DUPLICATE",
            0.86,
            "Z",
            frozenset({"AI_TRIAGE_DRAFT", "ELIMINATE_DUPLICATE"}),
            False,
        ),
        (
            "frame:04:hold_missing_proof_quarantine",
            "05. HOLD Missing-Proof Quarantine & Deterministic Core",
            "HOLD_MISSING_PROOF",
            1.0,
            "Z",
            frozenset({"AI_TRIAGE_DRAFT", "ELIMINATE_DUPLICATE", "HOLD_MISSING_PROOF"}),
            True,
        ),
    )

    tandem_teardown_frames: list[dict[str, Any]] = []
    for idx, (fid, stage_label, bucket, exp_factor, clip_axis, detach_buckets, detach_hypotheses) in enumerate(frame_specs):
        detached_set: set[str] = set()
        for eid in all_entity_ids:
            ent_bucket = mod_bucket_by_scene_id.get(eid)
            if ent_bucket in detach_buckets:
                detached_set.add(eid)
            elif detach_hypotheses and entity_obs_map[eid] == "CANDIDATE_HYPOTHESIS":
                detached_set.add(eid)

        active_ids = sorted(eid for eid in all_entity_ids if eid not in detached_set)
        detached_ids = sorted(detached_set)
        active_set = set(active_ids)

        reconstructed_edges = [
            {
                "edge_id": fil["id"],
                "from_id": fil["from_id"],
                "to_id": fil["to_id"],
                "kind": fil["kind"],
                "observation_class": fil["observation_class"],
                "active": (fil["from_id"] in active_set and fil["to_id"] in active_set),
            }
            for fil in sorted(filaments, key=lambda f: f["id"])
        ]

        frame_core: dict[str, Any] = {
            "frame_id": fid,
            "frame_index": idx,
            "stage_label": stage_label,
            "amelioration_bucket": bucket,
            "explode_factor": exp_factor,
            "clip_axis": clip_axis,
            "active_entities": active_ids,
            "removed_or_detached_entities": detached_ids,
            "reconstructed_edges": reconstructed_edges,
            "observation_counts": {
                "observed_active": sum(1 for eid in active_ids if entity_obs_map[eid] == "OBSERVED_ARTIFACT"),
                "candidate_active": sum(1 for eid in active_ids if entity_obs_map[eid] == "CANDIDATE_HYPOTHESIS"),
                "detached_count": len(detached_ids),
            },
            "telemetry_class": "DERIVED_RELATIONSHIP",
            "hold_state": "HOLD",
        }
        frame_core["frame_sha256"] = canonical_digest(frame_core)
        tandem_teardown_frames.append(frame_core)

    observed_ids = sorted(e["id"] for e in entities if e["observation_class"] == "OBSERVED_ARTIFACT")
    candidate_ids = sorted(e["id"] for e in entities if e["observation_class"] == "CANDIDATE_HYPOTHESIS")
    ai_handoff = _build_ai_handoff(
        product_name="VALEXII",
        lens="generic",
        famix_manifests=famix_manifests,
        xref_manifests=xref_manifests,
        rea_evidence_manifests=rea_evidence_manifests,
        rea_compare_manifests=rea_compare_manifests,
        observed_count=len(observed_ids),
        candidate_count=len(candidate_ids),
        extra_bundles=[
            {
                "bundle_id": f"self_rea:{scope_label}",
                "adapter_kind": "SELF_REA_FAMIX_MSE",
                "filename": f"sax_os_self_rea_{scope_label}.mse",
                "bundle_sha256": str(famix_model["mse_sha256"]),
                "observed_count": int(famix_model["entity_count"]),
                "candidate_count": int(famix_model["relation_count"]),
                "delta_count": 0,
            }
        ],
    )
    presets = _camera_presets()
    search_index = _build_search_index(entities, filaments)

    scene_core: dict[str, Any] = {
        "schema": SAX_OS_REA_SCENE_SCHEMA,
        "self_rea_schema": SELF_REA_FAMIX_SCHEMA,
        "umbrella": "VALEXII",
        "product": "VALEXII",
        "layer": "surface",
        "lens": "generic",
        "mode": "SELF_REA_TANDEM_3D",
        "target_name": root_path.name,
        "scan_scope": scope_label,
        "scan_truncated": scan_truncated,
        "governance": dict(GOVERNANCE_LOCKS),
        "inhibitors": sorted_inhibitors,
        "binary_execution_performed": False,
        "observation_separation": {
            "strict_separation": True,
            "observation_classes": list(OBSERVATION_CLASSES),
            "observed_artifact_count": len(observed_ids),
            "candidate_hypothesis_count": len(candidate_ids),
            "observed_artifact_ids": observed_ids,
            "candidate_hypothesis_ids": candidate_ids,
            "hypotheses_promoted_to_pass": 0,
        },
        "amelioration_summary": {
            "observation_class": "CANDIDATE_HYPOTHESIS",
            "authority_state": "HOLD",
            "buckets": list(AMELIORATION_BUCKETS),
            "counts": bucket_counts,
        },
        "famix_model": famix_model,
        "ai_handoff": ai_handoff,
        "adapters": {
            "rea_evidence_export_json": {
                "adapter_kind": REA_EVIDENCE_ADAPTER_KIND,
                "manifest_count": len(rea_evidence_manifests),
                "binary_execution_performed": False,
                "manifests": rea_evidence_manifests,
            },
            "rea_compare_diff_json": {
                "adapter_kind": REA_COMPARE_ADAPTER_KIND,
                "manifest_count": len(rea_compare_manifests),
                "binary_execution_performed": False,
                "manifests": rea_compare_manifests,
            },
        },
        "tandem_teardown_frames": tandem_teardown_frames,
        "lens_metadata": {
            "lens": "generic",
            "product": "VALEXII",
            "standalone": True,
            "self_rea": True,
            "dispater_math_in_core": False,
            "binary_execution_performed": False,
        },
        "projection_hints": {
            "plane": "XZ",
            "cutaway_axis": "X",
            "lod_tier": "LOD0_CHASSIS",
            "supported_planes": list(PROJECTION_PLANES),
            "supported_cutaway_axes": list(CUTAWAY_AXES),
            "lod_tiers": list(LOD_TIERS),
            "assembly_stages": list(ASSEMBLY_STAGES),
            "telemetry_class": "PRESENTATION_INTERPOLATION",
        },
        "camera": {
            "projection": "perspective_or_orthographic",
            "default_preset": "overview",
            "position": presets["overview"]["position"],
            "target": presets["overview"]["target"],
            "orientation": presets["overview"]["orientation"],
            "zoom": presets["overview"]["zoom"],
            "presets": presets,
        },
        "entities": entities,
        "filaments": filaments,
        "search_index": search_index,
    }
    scene_core["scene_sha256"] = canonical_digest(scene_core)
    return scene_core


def resolve_rea_scenario_paths(
    scenario_id: str,
    *,
    scenarios_dir: str | Path | None = None,
) -> tuple[dict[str, Any], Path, list[Path], str]:
    """Validate an allowlisted SAX.OS REA scenario and return its static paths."""
    cleaned = str(scenario_id or "").strip()
    if (
        not cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ".." in cleaned
        or cleaned not in ALLOWED_REA_SCENARIOS
    ):
        raise ValueError(
            f"Unsupported REA scenario {scenario_id!r}; allowed: {', '.join(ALLOWED_REA_SCENARIOS)}"
        )

    base_dir = Path(scenarios_dir).resolve() if scenarios_dir is not None else DEFAULT_SCENARIOS_DIR.resolve()
    scen_dir = (base_dir / cleaned).resolve()
    if not scen_dir.is_relative_to(base_dir) or not scen_dir.is_dir():
        raise ValueError(f"Scenario directory unavailable: {cleaned}")

    manifest_path = (scen_dir / "scenario_manifest.json").resolve()
    if not manifest_path.is_relative_to(scen_dir) or not manifest_path.is_file():
        raise ValueError(f"Scenario manifest missing: {cleaned}")
    manifest_bytes = manifest_path.read_bytes()
    manifest_sha256 = sha256_bytes(manifest_bytes)
    manifest = json.loads(manifest_bytes.decode("utf-8"))

    target_subdir = str(manifest.get("target_subdir") or "")
    if not target_subdir or "/" in target_subdir or "\\" in target_subdir or ".." in target_subdir:
        raise ValueError(f"Invalid scenario target_subdir in {cleaned}")
    target_dir = (scen_dir / target_subdir).resolve()
    if not target_dir.is_relative_to(scen_dir) or not target_dir.is_dir():
        raise ValueError(f"Scenario target directory unavailable: {cleaned}/{target_subdir}")

    manifest_paths: list[Path] = []
    for raw_name in manifest.get("manifest_files", []):
        fname = str(raw_name or "").strip()
        if not fname or "/" in fname or "\\" in fname or ".." in fname:
            raise ValueError(f"Invalid scenario manifest file: {fname}")
        fpath = (scen_dir / fname).resolve()
        if not fpath.is_relative_to(scen_dir) or not fpath.is_file():
            raise ValueError(f"Scenario manifest file missing: {fname}")
        manifest_paths.append(fpath)

    return manifest, target_dir, manifest_paths, manifest_sha256


def build_sax_os_scenario_scene(
    scenario_id: str,
    *,
    scenarios_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build a deterministic read-only SAX.OS REA scene for an allowlisted scenario."""
    manifest, target_dir, manifest_paths, manifest_sha256 = resolve_rea_scenario_paths(
        scenario_id,
        scenarios_dir=scenarios_dir,
    )
    lens = str(manifest.get("lens") or ("medaurus" if scenario_id == "medaurus_containment" else "generic"))
    scene = build_sax_os_rea_scene(
        target_dir,
        lens=lens,
        manifest_paths=manifest_paths,
    )

    scene_core = {k: v for k, v in scene.items() if k != "scene_sha256"}
    inhibitors = set(scene_core.get("inhibitors", []))

    cmp_manifests = scene_core.get("adapters", {}).get("rea_compare_diff_json", {}).get("manifests", [])
    ev_manifests = scene_core.get("adapters", {}).get("rea_evidence_export_json", {}).get("manifests", [])

    rec_counts: dict[str, int] = {action: 0 for action in COMPARISON_RECOMMENDATION_ACTIONS}
    recommendations: list[dict[str, Any]] = []
    mnemosyne_record: dict[str, Any] | None = None
    license_reviews: list[dict[str, Any]] = []
    behavior_holds: list[dict[str, Any]] = []

    for m in (*ev_manifests, *cmp_manifests):
        if isinstance(m.get("license_governance"), Mapping):
            lg = dict(m["license_governance"])
            license_reviews.append(lg)
            if lg.get("verdict") == "HOLD_LICENSE_REVIEW":
                inhibitors.add("HOLD_LICENSE_REVIEW")
        if isinstance(m.get("behavior_verification"), Mapping):
            bv = dict(m["behavior_verification"])
            behavior_holds.append(bv)
            if bv.get("verdict") == "UNVERIFIED_BEHAVIOR_HOLD":
                inhibitors.add("UNVERIFIED_BEHAVIOR_HOLD")

    for cm in cmp_manifests:
        if isinstance(cm.get("mnemosyne_record"), Mapping) and mnemosyne_record is None:
            mnemosyne_record = dict(cm["mnemosyne_record"])
        for diff in cm.get("candidate_diffs", []):
            rec = diff.get("comparison_recommendation")
            if isinstance(rec, str) and rec in rec_counts:
                rec_counts[rec] += 1
                recommendations.append(
                    {
                        "diff_id": diff["diff_id"],
                        "subject_ref": diff["subject_ref"],
                        "delta_kind": diff["delta_kind"],
                        "comparison_recommendation": rec,
                        "hold_state": "HOLD",
                    }
                )

    observed_cues: set[str] = set(inhibitors)
    if scenario_id == "medaurus_containment":
        observed_cues.update(
            {
                "OBSERVED_ARTIFACT",
                "CANDIDATE_HYPOTHESIS",
                MEDAURUS_CONTAINMENT_HULL,
                "BINARY_EXECUTION_FORBIDDEN",
            }
        )
    elif scenario_id == "oss_rea_adaptation":
        for action, cnt in rec_counts.items():
            if cnt > 0:
                observed_cues.add(action)
        if mnemosyne_record is not None:
            observed_cues.add("MNEMOSYNE_RECORD")

    scene_core["inhibitors"] = sorted(inhibitors)
    scenario_pack: dict[str, Any] = {
        "schema": SCENARIO_PACK_SCHEMA,
        "scenario_id": scenario_id,
        "title": str(manifest.get("title") or scenario_id),
        "product": str(scene_core["product"]),
        "lens": lens,
        "recommended_stage": str(manifest.get("recommended_stage") or "AXIAL_SPLIT"),
        "recommended_plane": str(manifest.get("recommended_plane") or "XZ"),
        "hull_signature": str(
            manifest.get("hull_signature")
            or (MEDAURUS_CONTAINMENT_HULL if lens == "medaurus" else "STEPPED_NAMESPACE_HULL")
        ),
        "synthetic_only": True,
        "binary_execution_performed": False,
        "manifest_sha256": manifest_sha256,
        "observed_cues": sorted(observed_cues),
        "hold_state": "HOLD",
        "authority_state": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
    }
    if scenario_id == "oss_rea_adaptation":
        scenario_pack["comparison_recommendation_actions"] = list(COMPARISON_RECOMMENDATION_ACTIONS)
        scenario_pack["recommendation_counts"] = rec_counts
        scenario_pack["comparison_recommendations"] = recommendations
        scenario_pack["license_reviews"] = license_reviews
        scenario_pack["self_certified_license_rejected"] = any(
            lr.get("self_certified_license_rejected") is True for lr in license_reviews
        )
        scenario_pack["license_review_verdict"] = (
            "HOLD_LICENSE_REVIEW"
            if any(lr.get("verdict") == "HOLD_LICENSE_REVIEW" for lr in license_reviews)
            else "HOLD_LICENSE_REVIEW"
        )
        scenario_pack["behavior_verification_verdict"] = (
            "UNVERIFIED_BEHAVIOR_HOLD"
            if any(bh.get("verdict") == "UNVERIFIED_BEHAVIOR_HOLD" for bh in behavior_holds)
            else "UNVERIFIED_BEHAVIOR_HOLD"
        )
        scenario_pack["mnemosyne_record"] = mnemosyne_record
        if mnemosyne_record is not None:
            scene_core["mnemosyne_record"] = mnemosyne_record
    elif scenario_id == "medaurus_containment":
        scenario_pack["containment_hull"] = MEDAURUS_CONTAINMENT_HULL
        scenario_pack["binary_execution_forbidden"] = True
        scenario_pack["observed_artifact_count"] = scene_core["observation_separation"]["observed_artifact_count"]
        scenario_pack["candidate_hypothesis_count"] = scene_core["observation_separation"]["candidate_hypothesis_count"]

    scene_core["scenario_pack"] = scenario_pack
    scene_core["scene_sha256"] = canonical_digest(scene_core)
    return scene_core
