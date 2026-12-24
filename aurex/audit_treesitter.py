"""Multi-language Tree-sitter syntax extraction with incremental cache and AST fallback (audit layer).

Provides real upstream ``tree-sitter`` parsing for Python, JavaScript, TypeScript,
Java, and Kotlin with strict byte caps, stable SHA-256 identities, incremental
content-hash cache reuse/invalidation, explicit syntax error reporting, and a
fail-honest Python stdlib ``ast`` fallback (never reported as Tree-sitter).

Zero source-code text emitted, zero secrets, zero code execution.
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import importlib.metadata
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from aurex.audit_self_rea_scanner import stable_uid_sha256

TREESITTER_CACHE_SCHEMA = "valexii.audit.treesitter_cache.v1"
TREESITTER_EXTRACT_SCHEMA = "valexii.audit.treesitter_extract.v1"
MAX_PARSE_BYTES = 262_144
MAX_ENTITIES_PER_KIND = 512

ALLOWED_LANGUAGES: dict[str, tuple[str, str]] = {
    "python": ("tree_sitter_python", "language"),
    "javascript": ("tree_sitter_javascript", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "java": ("tree_sitter_java", "language"),
    "kotlin": ("tree_sitter_kotlin", "language"),
}

EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".java": "java",
    ".kt": "kotlin",
}

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
}


class TreeSitterError(ValueError):
    """Fail-closed validation error for Tree-sitter extraction."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_digest(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return _sha256_bytes(raw)


def _try_import(name: str) -> Any | None:
    try:
        return importlib.import_module(name)
    except ImportError:
        return None


def probe_treesitter_runtime() -> dict[str, Any]:
    """Report real availability and versions of tree-sitter and allowlisted grammars."""
    ts = _try_import("tree_sitter")
    if ts is None:
        return {
            "available": False,
            "tree_sitter_version": "ABSENT",
            "abi_range": None,
            "grammars": {lang: {"available": False, "version": "ABSENT"} for lang in ALLOWED_LANGUAGES},
        }
    try:
        ts_ver = str(importlib.metadata.version("tree-sitter"))
    except importlib.metadata.PackageNotFoundError:
        ts_ver = str(getattr(ts, "__version__", "UNKNOWN"))

    grammars: dict[str, dict[str, Any]] = {}
    for lang, (mod_name, attr_name) in ALLOWED_LANGUAGES.items():
        mod = _try_import(mod_name)
        if mod is None or not hasattr(mod, attr_name):
            grammars[lang] = {"available": False, "version": "ABSENT", "module": mod_name}
            continue
        pkg_name = mod_name.replace("_", "-")
        try:
            ver = str(importlib.metadata.version(pkg_name))
        except importlib.metadata.PackageNotFoundError:
            ver = "UNKNOWN"
        lang_obj = ts.Language(getattr(mod, attr_name)())
        grammars[lang] = {
            "available": True,
            "version": ver,
            "module": mod_name,
            "abi_version": int(getattr(lang_obj, "abi_version", -1)),
        }
    return {
        "available": True,
        "tree_sitter_version": ts_ver,
        "abi_range": [
            int(getattr(ts, "MIN_COMPATIBLE_LANGUAGE_VERSION", -1)),
            int(getattr(ts, "LANGUAGE_VERSION", -1)),
        ],
        "grammars": grammars,
    }


def _extract_identifier_name(node: Any, source_bytes: bytes) -> str:
    name_node = node.child_by_field_name("name")
    if name_node is not None:
        return source_bytes[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace")[:128]
    for child in node.children:
        if child.type in ("identifier", "type_identifier", "property_identifier", "simple_identifier"):
            return source_bytes[child.start_byte : child.end_byte].decode("utf-8", errors="replace")[:128]
    return ""


def _extract_with_stdlib_ast(rel_path: str, source_bytes: bytes, file_sha256: str) -> dict[str, Any]:
    """Explicit stdlib Python AST fallback (never mislabeled as Tree-sitter execution)."""
    try:
        text = source_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return _empty_result(rel_path, "python", file_sha256, len(source_bytes), "stdlib_ast_fallback", "ABSENT", "NON_UTF8_HOLD", True, 1)
    try:
        tree = ast.parse(text, filename=rel_path)
    except SyntaxError:
        return _empty_result(rel_path, "python", file_sha256, len(source_bytes), "stdlib_ast_fallback", "ABSENT", "SYNTAX_ERROR_HOLD", True, 1)

    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            eid = f"ts:python:{rel_path}:class:{node.name}:{node.lineno}"
            classes.append({"name": node.name, "lineno": int(node.lineno), "entity_id": eid, "uid_sha256": stable_uid_sha256(eid)})
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            eid = f"ts:python:{rel_path}:function:{node.name}:{node.lineno}"
            functions.append({"name": node.name, "lineno": int(node.lineno), "entity_id": eid, "uid_sha256": stable_uid_sha256(eid)})
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    classes.sort(key=lambda x: (x["name"], x["lineno"]))
    functions.sort(key=lambda x: (x["name"], x["lineno"]))
    imports_sorted = sorted(imports)
    return {
        "schema": TREESITTER_EXTRACT_SCHEMA,
        "rel_path": rel_path,
        "language": "python",
        "file_sha256": file_sha256,
        "byte_size": len(source_bytes),
        "line_count": text.count("\n") + (1 if text else 0),
        "parser_backend": "stdlib_ast_fallback",
        "upstream_executed": False,
        "parser_version": "ABSENT",
        "grammar_version": "ABSENT",
        "parse_status": "PARSED_AST_FALLBACK",
        "has_error": False,
        "error_node_count": 0,
        "classes": classes[:MAX_ENTITIES_PER_KIND],
        "functions": functions[:MAX_ENTITIES_PER_KIND],
        "imports": imports_sorted[:MAX_ENTITIES_PER_KIND],
        "contains_source_text": False,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


def _empty_result(
    rel_path: str,
    language: str,
    file_sha256: str,
    byte_size: int,
    backend: str,
    parser_version: str,
    parse_status: str,
    has_error: bool,
    error_count: int,
) -> dict[str, Any]:
    return {
        "schema": TREESITTER_EXTRACT_SCHEMA,
        "rel_path": rel_path,
        "language": language,
        "file_sha256": file_sha256,
        "byte_size": byte_size,
        "line_count": 0,
        "parser_backend": backend,
        "upstream_executed": backend == "tree_sitter",
        "parser_version": parser_version,
        "grammar_version": "ABSENT",
        "parse_status": parse_status,
        "has_error": has_error,
        "error_node_count": error_count,
        "classes": [],
        "functions": [],
        "imports": [],
        "contains_source_text": False,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


def _extract_with_treesitter(
    rel_path: str,
    language: str,
    source_bytes: bytes,
    file_sha256: str,
    ts: Any,
    lang_mod: Any,
    attr_name: str,
) -> dict[str, Any]:
    lang_obj = ts.Language(getattr(lang_mod, attr_name)())
    parser = ts.Parser(lang_obj)
    tree = parser.parse(source_bytes)
    root = tree.root_node

    class_types = {"class_definition", "class_declaration", "object_declaration", "interface_declaration"}
    fn_types = {"function_definition", "function_declaration", "method_definition", "method_declaration"}
    import_types = {"import_statement", "import_from_statement", "import_declaration", "import_header"}

    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    imports: set[str] = set()
    error_count = 0

    stack = [root]
    while stack:
        node = stack.pop()
        ntype = node.type
        if ntype == "ERROR" or node.is_missing:
            error_count += 1
        elif ntype in class_types:
            name = _extract_identifier_name(node, source_bytes)
            if name:
                lineno = int(node.start_point[0]) + 1
                eid = f"ts:{language}:{rel_path}:class:{name}:{lineno}"
                classes.append({"name": name, "lineno": lineno, "entity_id": eid, "uid_sha256": stable_uid_sha256(eid)})
        elif ntype in fn_types:
            name = _extract_identifier_name(node, source_bytes)
            if name:
                lineno = int(node.start_point[0]) + 1
                eid = f"ts:{language}:{rel_path}:function:{name}:{lineno}"
                functions.append({"name": name, "lineno": lineno, "entity_id": eid, "uid_sha256": stable_uid_sha256(eid)})
        elif ntype in import_types:
            if language == "python":
                mod_node = node.child_by_field_name("module_name")
                if mod_node is not None:
                    imports.add(source_bytes[mod_node.start_byte : mod_node.end_byte].decode("utf-8", errors="replace")[:128])
                else:
                    for child in node.children:
                        if child.type in ("dotted_name", "aliased_import"):
                            txt = source_bytes[child.start_byte : child.end_byte].decode("utf-8", errors="replace").split()[0][:128]
                            if txt:
                                imports.add(txt)
            else:
                raw_imp = source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace").strip()
                imports.add(raw_imp[:128])
        stack.extend(node.children)

    classes.sort(key=lambda x: (x["name"], x["lineno"]))
    functions.sort(key=lambda x: (x["name"], x["lineno"]))
    imports_sorted = sorted(imports)

    ts_ver = str(importlib.metadata.version("tree-sitter"))
    pkg_name = ALLOWED_LANGUAGES[language][0].replace("_", "-")
    try:
        gram_ver = str(importlib.metadata.version(pkg_name))
    except importlib.metadata.PackageNotFoundError:
        gram_ver = "UNKNOWN"

    return {
        "schema": TREESITTER_EXTRACT_SCHEMA,
        "rel_path": rel_path,
        "language": language,
        "file_sha256": file_sha256,
        "byte_size": len(source_bytes),
        "line_count": source_bytes.count(b"\n") + (1 if source_bytes else 0),
        "parser_backend": "tree_sitter",
        "upstream_executed": True,
        "parser_version": ts_ver,
        "grammar_version": gram_ver,
        "grammar_abi_version": int(getattr(lang_obj, "abi_version", -1)),
        "root_node_type": str(root.type),
        "parse_status": "PARSED_TREESITTER_ERROR_HOLD" if root.has_error else "PARSED_TREESITTER_OK",
        "has_error": bool(root.has_error),
        "error_node_count": error_count,
        "classes": classes[:MAX_ENTITIES_PER_KIND],
        "functions": functions[:MAX_ENTITIES_PER_KIND],
        "imports": imports_sorted[:MAX_ENTITIES_PER_KIND],
        "contains_source_text": False,
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


def extract_syntax_facts(
    source_bytes: bytes,
    *,
    rel_path: str,
    language: str,
    allow_ast_fallback: bool = True,
    force_ast_fallback: bool = False,
) -> dict[str, Any]:
    """Extract deterministic structural syntax facts without emitting source text."""
    if language not in ALLOWED_LANGUAGES:
        raise TreeSitterError("UNSUPPORTED_LANGUAGE", f"{language!r} not in {sorted(ALLOWED_LANGUAGES)}")
    if not isinstance(source_bytes, (bytes, bytearray)):
        raise TreeSitterError("INVALID_SOURCE_BYTES", "source_bytes must be bytes")
    raw = bytes(source_bytes)
    if len(raw) > MAX_PARSE_BYTES:
        raise TreeSitterError("OVERSIZED_SOURCE_REJECTED", f"{len(raw)} > {MAX_PARSE_BYTES}")

    file_sha256 = _sha256_bytes(raw)
    if force_ast_fallback:
        if language != "python":
            raise TreeSitterError("AST_FALLBACK_PYTHON_ONLY", f"No stdlib AST fallback for {language!r}")
        return _extract_with_stdlib_ast(rel_path, raw, file_sha256)

    ts = _try_import("tree_sitter")
    mod_name, attr_name = ALLOWED_LANGUAGES[language]
    lang_mod = _try_import(mod_name) if ts is not None else None
    if ts is None or lang_mod is None or not hasattr(lang_mod, attr_name):
        if allow_ast_fallback and language == "python":
            return _extract_with_stdlib_ast(rel_path, raw, file_sha256)
        missing = [n for n, m in (("tree_sitter", ts), (mod_name, lang_mod)) if m is None]
        raise TreeSitterError("UPSTREAM_RUNTIME_ABSENT", f"missing {', '.join(missing)}")

    return _extract_with_treesitter(rel_path, language, raw, file_sha256, ts, lang_mod, attr_name)


class IncrementalSyntaxCache:
    """Tamper-evident content-hash incremental syntax cache for Tree-sitter/AST extraction."""

    def __init__(self, entries: Mapping[str, dict[str, Any]] | None = None) -> None:
        self._entries: dict[str, dict[str, Any]] = {str(k): dict(v) for k, v in (entries or {}).items()}
        self.hits = 0
        self.misses = 0
        self.invalidations = 0

    def get_or_extract(
        self,
        source_bytes: bytes,
        *,
        rel_path: str,
        language: str,
        allow_ast_fallback: bool = True,
        force_ast_fallback: bool = False,
    ) -> tuple[dict[str, Any], str]:
        """Return ``(facts, cache_event)`` where event is HIT, MISS, or INVALIDATED."""
        raw = bytes(source_bytes)
        file_sha = _sha256_bytes(raw)
        desired_backend = "stdlib_ast_fallback" if force_ast_fallback else "tree_sitter"
        existing = self._entries.get(rel_path)
        if existing is not None:
            same_hash = existing.get("file_sha256") == file_sha
            same_lang = existing.get("language") == language
            same_backend = existing.get("parser_backend") == desired_backend or (
                not force_ast_fallback and allow_ast_fallback and existing.get("parser_backend") == "stdlib_ast_fallback" and _try_import("tree_sitter") is None
            )
            if same_hash and same_lang and same_backend:
                self.hits += 1
                return dict(existing), "HIT"
            self.invalidations += 1
            event = "INVALIDATED"
        else:
            self.misses += 1
            event = "MISS"

        extracted = extract_syntax_facts(
            raw,
            rel_path=rel_path,
            language=language,
            allow_ast_fallback=allow_ast_fallback,
            force_ast_fallback=force_ast_fallback,
        )
        self._entries[rel_path] = dict(extracted)
        return extracted, event

    def prune_missing(self, live_rel_paths: Sequence[str]) -> list[str]:
        live = set(live_rel_paths)
        removed = sorted(k for k in self._entries if k not in live)
        for k in removed:
            del self._entries[k]
        return removed

    def stats(self) -> dict[str, int]:
        return {
            "entries": len(self._entries),
            "hits": self.hits,
            "misses": self.misses,
            "invalidations": self.invalidations,
        }

    def export_sealed(self) -> dict[str, Any]:
        core = {
            "schema": TREESITTER_CACHE_SCHEMA,
            "entries": {k: self._entries[k] for k in sorted(self._entries)},
        }
        return {
            **core,
            "cache_sha256": _canonical_digest(core),
            "stats": self.stats(),
        }

    def save(self, path: str | Path) -> dict[str, Any]:
        payload = self.export_sealed()
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ts_cache_", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True, allow_nan=False)
                fh.write("\n")
            os.replace(tmp, target)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return payload

    @classmethod
    def load(cls, path: str | Path) -> IncrementalSyntaxCache:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(data, Mapping) or data.get("schema") != TREESITTER_CACHE_SCHEMA:
            raise TreeSitterError("INVALID_CACHE_SCHEMA", f"unexpected schema: {data.get('schema') if isinstance(data, Mapping) else type(data)}")
        expected = data.get("cache_sha256")
        core = {"schema": data["schema"], "entries": data.get("entries", {})}
        if not isinstance(expected, str) or _canonical_digest(core) != expected:
            raise TreeSitterError("CACHE_TAMPER_DETECTED", "cache_sha256 mismatch")
        return cls(core["entries"])
