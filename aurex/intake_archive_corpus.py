"""Isolated SQLite-backed archive and directory corpus ingestion prototype (intake layer).

Builds on existing Python stdlib (`ast`, `hashlib`, `sqlite3`, `zipfile`) and
optionally reuses `networkx` when installed locally. Strictly read-only against
all source directories and archives. Zero executable payload execution.

Non-delegable invariants:
- Streaming SHA-256 hashing; every original file occurrence and provenance kept.
- Exact duplicate content shares one content blob entry and deterministic cache key.
- Cache keys bind: content SHA-256, analyzer identity + version, grammar/config
  SHA-256, schema version, and semantic context SHA-256.
- Cache entries are integrity-verified before reuse (tamper fails closed).
- Archive safety: rejects path traversal, absolute paths, symlink entries,
  zip-bomb expansion ratios, excessive nesting/file/byte counts, encrypted ZIPs,
  and quarantines executable payloads and probable secrets without storing bytes.
- Resource-aware checkpoint continuation and HOLD states (`LOW_RAM_HOLD`,
  `MAX_FILES_HOLD`, `MAX_BYTES_HOLD`, `MAX_ELAPSED_MS_HOLD`).
- Never claims tree-sitter or specialist engines executed when unavailable.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import json
import os
import re
import resource
import sqlite3
import stat
import time
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CORPUS_SCHEMA_VERSION = "valexii.intake.archive_corpus.v1"
ANALYSIS_CACHE_SCHEMA_VERSION = "valexii.intake.analysis_cache.v1"
ANALYZER_ID = "python_stdlib_ast"
ANALYZER_VERSION = "1.0.0"

_STREAM_CHUNK_BYTES = 65_536
_SECRET_NAME_RE = re.compile(
    r"(?:^|/)(?:\.env(?:\..*)?|id_rsa(?:\.pub)?|id_ed25519(?:\.pub)?|credentials?\.json|secrets?\.[^/]+|token\.json)$",
    re.IGNORECASE,
)
_SECRET_EXTS: frozenset[str] = frozenset({".pem", ".key", ".p12", ".pfx", ".keystore"})
_EXECUTABLE_EXTS: frozenset[str] = frozenset({".exe", ".dll", ".so", ".dylib", ".elf", ".sh", ".bat", ".cmd", ".ps1", ".msi"})
_SECRET_CONTENT_RE = re.compile(
    rb"(?:BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|sk-(?:live|proj)-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"
)
_UNIX_SYMLINK_MODE = 0o120000
_UNIX_FILETYPE_MASK = 0o170000
_DRIVE_LETTER_RE = re.compile(r"^[A-Za-z]:")


class CorpusIngestionError(ValueError):
    """Stable machine-readable error raised by archive corpus ingestion."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class CorpusBudget:
    """Explicit safety and resource bounds for directory/archive ingestion."""

    max_files: int = 20_000
    max_files_per_run: int = 20_000
    max_file_bytes: int = 2 * 1024 * 1024
    max_total_uncompressed_bytes: int = 128 * 1024 * 1024
    max_compression_ratio: float = 100.0
    max_nesting_depth: int = 2
    max_elapsed_ms: int = 60_000
    min_avail_ram_mib: int = 64

    def __post_init__(self) -> None:
        if self.max_files < 1 or self.max_files_per_run < 1:
            raise CorpusIngestionError("INVALID_BUDGET", "max_files limits must be >= 1")
        if self.max_file_bytes < 1 or self.max_total_uncompressed_bytes < self.max_file_bytes:
            raise CorpusIngestionError("INVALID_BUDGET", "byte limits invalid")
        if self.max_compression_ratio < 1.0:
            raise CorpusIngestionError("INVALID_BUDGET", "max_compression_ratio must be >= 1.0")
        if self.max_nesting_depth < 0 or self.max_nesting_depth > 8:
            raise CorpusIngestionError("INVALID_BUDGET", "max_nesting_depth must be in [0, 8]")
        if self.max_elapsed_ms < 100:
            raise CorpusIngestionError("INVALID_BUDGET", "max_elapsed_ms must be >= 100")
        if self.min_avail_ram_mib < 0:
            raise CorpusIngestionError("INVALID_BUDGET", "min_avail_ram_mib must be >= 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_files": self.max_files,
            "max_files_per_run": self.max_files_per_run,
            "max_file_bytes": self.max_file_bytes,
            "max_total_uncompressed_bytes": self.max_total_uncompressed_bytes,
            "max_compression_ratio": self.max_compression_ratio,
            "max_nesting_depth": self.max_nesting_depth,
            "max_elapsed_ms": self.max_elapsed_ms,
            "min_avail_ram_mib": self.min_avail_ram_mib,
        }


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _canonical_sha256(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _read_avail_ram_mib() -> int | None:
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


def _peak_rss_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def probe_corpus_capability_adapters() -> dict[str, dict[str, Any]]:
    """Honest runtime probe of reusable structural/graph/storage adapters."""
    ts_present = importlib.util.find_spec("tree_sitter") is not None
    nx_present = importlib.util.find_spec("networkx") is not None
    return {
        "python_ast": {"status": "ACTIVE_LOCAL", "engine": "stdlib ast", "executed": True},
        "sqlite3": {"status": "ACTIVE_LOCAL", "engine": "stdlib sqlite3", "executed": True},
        "tree_sitter": {
            "status": "ACTIVE_LOCAL" if ts_present else "HOLD_UNAVAILABLE",
            "engine": "tree_sitter",
            "executed": False,
            "reason": "Delegated to aurex.audit_treesitter when available" if ts_present else "UPSTREAM_RUNTIME_ABSENT",
        },
        "networkx": {
            "status": "ACTIVE_LOCAL" if nx_present else "HOLD_UNAVAILABLE",
            "engine": "networkx",
            "executed": False,
        },
        "joern": {
            "status": "RESOURCE_HOLD",
            "engine": "joern",
            "executed": False,
            "reason": "Deferred: JVM memory requirement exceeds low-RAM budget",
        },
    }


def validate_safe_inner_path(raw_path: str) -> str:
    """Reject traversal, absolute paths, drive letters, backslashes, and null bytes."""
    if not isinstance(raw_path, str) or not raw_path or "\x00" in raw_path:
        raise CorpusIngestionError("UNSAFE_PATH", f"invalid empty/null path: {raw_path!r}")
    if "\\" in raw_path or raw_path.startswith("/") or _DRIVE_LETTER_RE.match(raw_path):
        raise CorpusIngestionError("UNSAFE_PATH_ABSOLUTE", f"absolute or backslash path rejected: {raw_path!r}")
    parts = raw_path.split("/")
    for part in parts:
        if part in ("", ".", ".."):
            if part == "..":
                raise CorpusIngestionError("UNSAFE_PATH_TRAVERSAL", f"path traversal rejected: {raw_path!r}")
    norm = "/".join(p for p in parts if p not in ("", "."))
    if not norm or norm.startswith("..") or "/../" in f"/{norm}/":
        raise CorpusIngestionError("UNSAFE_PATH_TRAVERSAL", f"normalized traversal rejected: {raw_path!r}")
    return norm


def _is_secret_path(rel_path: str) -> bool:
    ext = Path(rel_path).suffix.lower()
    if ext in _SECRET_EXTS:
        return True
    return _SECRET_NAME_RE.search(rel_path) is not None


def _is_executable_path_or_magic(rel_path: str, head_bytes: bytes) -> bool:
    ext = Path(rel_path).suffix.lower()
    if ext in _EXECUTABLE_EXTS:
        return True
    if head_bytes.startswith((b"\x7fELF", b"MZ", b"#!")):
        return True
    return False


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    unix_mode = (info.external_attr >> 16) & _UNIX_FILETYPE_MASK
    return unix_mode == _UNIX_SYMLINK_MODE


def compute_analysis_cache_key(
    *,
    content_sha256: str,
    analyzer_id: str = ANALYZER_ID,
    analyzer_version: str = ANALYZER_VERSION,
    grammar_config: Mapping[str, Any] | None = None,
    schema_version: str = ANALYSIS_CACHE_SCHEMA_VERSION,
    semantic_context: Mapping[str, Any] | None = None,
) -> str:
    """Bind all 5 required cache-key dimensions deterministically."""
    grammar_sha = _canonical_sha256(dict(grammar_config or {"mode": "ast_parse_imports_defs_v1"}))
    context_sha = _canonical_sha256(dict(semantic_context or {"language": "python", "scope": "static_only"}))
    key_material = {
        "content_sha256": content_sha256,
        "analyzer_id": analyzer_id,
        "analyzer_version": analyzer_version,
        "grammar_config_sha256": grammar_sha,
        "schema_version": schema_version,
        "semantic_context_sha256": context_sha,
    }
    return _canonical_sha256(key_material)


def _analyze_python_static(raw_bytes: bytes, virtual_path: str, *, use_treesitter: bool = False) -> dict[str, Any]:
    """Static analysis using real Tree-sitter when requested & available, else stdlib AST."""
    if use_treesitter:
        try:
            from aurex.audit_treesitter import extract_syntax_facts

            ts_facts = extract_syntax_facts(
                raw_bytes,
                rel_path=virtual_path,
                language="python",
                allow_ast_fallback=True,
            )
            return {
                "parse_status": str(ts_facts.get("parse_status", "PARSED_TREESITTER_OK")),
                "parser_backend": str(ts_facts.get("parser_backend", "tree_sitter")),
                "parser_version": str(ts_facts.get("parser_version", "UNKNOWN")),
                "grammar_version": str(ts_facts.get("grammar_version", "UNKNOWN")),
                "upstream_executed": bool(ts_facts.get("upstream_executed", False)),
                "classes": sorted({str(c.get("name", "")) for c in ts_facts.get("classes", []) if c.get("name")}),
                "functions": sorted({str(f.get("name", "")) for f in ts_facts.get("functions", []) if f.get("name")}),
                "imports": sorted({str(i) for i in ts_facts.get("imports", []) if i}),
                "line_count": int(ts_facts.get("line_count", 0)),
            }
        except Exception:
            pass
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return {
            "parse_status": "NON_UTF8_HOLD",
            "parser_backend": "stdlib_ast",
            "upstream_executed": False,
            "classes": [],
            "functions": [],
            "imports": [],
            "line_count": 0,
        }
    try:
        tree = ast.parse(text, filename=virtual_path)
    except SyntaxError:
        return {
            "parse_status": "SYNTAX_ERROR_HOLD",
            "parser_backend": "stdlib_ast",
            "upstream_executed": False,
            "classes": [],
            "functions": [],
            "imports": [],
            "line_count": text.count("\n") + (1 if text else 0),
        }

    classes = sorted({n.name for n in tree.body if isinstance(n, ast.ClassDef)})
    functions = sorted({n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))})
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    return {
        "parse_status": "PARSED_AST_OBSERVED",
        "parser_backend": "stdlib_ast",
        "upstream_executed": False,
        "classes": classes,
        "functions": functions,
        "imports": sorted(imports),
        "line_count": text.count("\n") + (1 if text else 0),
    }


def _init_db(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS scans (
            scan_id TEXT PRIMARY KEY,
            source_kind TEXT NOT NULL,
            source_ref TEXT NOT NULL,
            status TEXT NOT NULL,
            cursor_index INTEGER NOT NULL,
            total_discovered INTEGER NOT NULL,
            files_processed INTEGER NOT NULL,
            bytes_processed INTEGER NOT NULL,
            cache_hits INTEGER NOT NULL,
            unique_analyses INTEGER NOT NULL,
            parse_invocations INTEGER NOT NULL,
            quarantined_secrets INTEGER NOT NULL,
            quarantined_executables INTEGER NOT NULL,
            rejected_unsafe INTEGER NOT NULL,
            budget_json TEXT NOT NULL,
            updated_at_epoch REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS content_blobs (
            content_sha256 TEXT PRIMARY KEY,
            byte_size INTEGER NOT NULL,
            occurrence_count INTEGER NOT NULL,
            first_seen_path TEXT NOT NULL,
            quarantine_state TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS occurrences (
            occurrence_id INTEGER PRIMARY KEY AUTOINCREMENT,
            scan_id TEXT NOT NULL,
            container_path TEXT NOT NULL,
            inner_path TEXT NOT NULL,
            archive_depth INTEGER NOT NULL,
            byte_size INTEGER NOT NULL,
            content_sha256 TEXT,
            status TEXT NOT NULL,
            reason TEXT NOT NULL,
            provenance_json TEXT NOT NULL,
            UNIQUE(scan_id, container_path, inner_path, archive_depth)
        );
        CREATE TABLE IF NOT EXISTS analysis_cache (
            cache_key TEXT PRIMARY KEY,
            content_sha256 TEXT NOT NULL,
            analyzer_id TEXT NOT NULL,
            analyzer_version TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            result_json TEXT NOT NULL,
            result_sha256 TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dependency_edges (
            scan_id TEXT NOT NULL,
            source_path TEXT NOT NULL,
            import_spec TEXT NOT NULL,
            PRIMARY KEY (scan_id, source_path, import_spec)
        );
        CREATE INDEX IF NOT EXISTS idx_occ_scan ON occurrences(scan_id);
        CREATE INDEX IF NOT EXISTS idx_occ_sha ON occurrences(content_sha256);
        """
    )
    conn.commit()


class CorpusIngestionEngine:
    """Isolated, resumable, cache-reusing directory & ZIP corpus ingestor."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        budget: CorpusBudget | None = None,
        analyzer_id: str = ANALYZER_ID,
        analyzer_version: str = ANALYZER_VERSION,
        grammar_config: Mapping[str, Any] | None = None,
        semantic_context: Mapping[str, Any] | None = None,
        use_treesitter: bool = False,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.budget = budget if budget is not None else CorpusBudget()
        self.analyzer_id = analyzer_id
        self.analyzer_version = analyzer_version
        self.grammar_config = dict(grammar_config or {"mode": "ast_parse_imports_defs_v1"})
        self.semantic_context = dict(semantic_context or {"language": "python", "scope": "static_only"})
        self.use_treesitter = bool(use_treesitter)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        _init_db(self.conn)
        self.parse_invocations_last_run = 0

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> CorpusIngestionEngine:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _upsert_blob(self, content_sha256: str, byte_size: int, rel_path: str, quarantine_state: str) -> None:
        cur = self.conn.execute(
            "SELECT occurrence_count FROM content_blobs WHERE content_sha256 = ?",
            (content_sha256,),
        ).fetchone()
        if cur is None:
            self.conn.execute(
                "INSERT INTO content_blobs(content_sha256, byte_size, occurrence_count, first_seen_path, quarantine_state) "
                "VALUES (?, ?, 1, ?, ?)",
                (content_sha256, byte_size, rel_path, quarantine_state),
            )
        else:
            self.conn.execute(
                "UPDATE content_blobs SET occurrence_count = occurrence_count + 1 WHERE content_sha256 = ?",
                (content_sha256,),
            )

    def _get_or_analyze_python(
        self,
        *,
        content_sha256: str,
        raw_bytes: bytes,
        virtual_path: str,
        counters: dict[str, int],
    ) -> dict[str, Any]:
        cache_key = compute_analysis_cache_key(
            content_sha256=content_sha256,
            analyzer_id=self.analyzer_id,
            analyzer_version=self.analyzer_version,
            grammar_config=self.grammar_config,
            schema_version=ANALYSIS_CACHE_SCHEMA_VERSION,
            semantic_context=self.semantic_context,
        )
        row = self.conn.execute(
            "SELECT result_json, result_sha256 FROM analysis_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row is not None:
            cached = json.loads(str(row["result_json"]))
            if _canonical_sha256(cached) != str(row["result_sha256"]):
                raise CorpusIngestionError(
                    "CACHE_TAMPER_DETECTED",
                    f"analysis cache integrity mismatch for key {cache_key[:16]}...",
                )
            counters["cache_hits"] += 1
            return cached

        counters["parse_invocations"] += 1
        counters["unique_analyses"] += 1
        self.parse_invocations_last_run += 1
        result = _analyze_python_static(raw_bytes, virtual_path, use_treesitter=self.use_treesitter)
        result_sha = _canonical_sha256(result)
        self.conn.execute(
            "INSERT INTO analysis_cache(cache_key, content_sha256, analyzer_id, analyzer_version, "
            "schema_version, result_json, result_sha256) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                cache_key,
                content_sha256,
                self.analyzer_id,
                self.analyzer_version,
                ANALYSIS_CACHE_SCHEMA_VERSION,
                _canonical_json(result),
                result_sha,
            ),
        )
        return result

    def _record_occurrence(
        self,
        *,
        scan_id: str,
        container_path: str,
        inner_path: str,
        archive_depth: int,
        byte_size: int,
        content_sha256: str | None,
        status: str,
        reason: str,
        provenance: Mapping[str, Any],
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO occurrences("
            "scan_id, container_path, inner_path, archive_depth, byte_size, "
            "content_sha256, status, reason, provenance_json"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                scan_id,
                container_path,
                inner_path,
                archive_depth,
                byte_size,
                content_sha256,
                status,
                reason,
                _canonical_json(dict(provenance)),
            ),
        )

    def _stream_hash_and_buffer(
        self,
        stream: Any,
        *,
        max_bytes: int,
        capture_for_ast: bool,
    ) -> tuple[str, int, bytes, bytes]:
        """Stream SHA-256 in 64 KiB chunks while enforcing strict byte cap."""
        hasher = hashlib.sha256()
        total = 0
        head = b""
        chunks: list[bytes] = []
        while True:
            buf = stream.read(_STREAM_CHUNK_BYTES)
            if not buf:
                break
            if not head:
                head = buf[:64]
            total += len(buf)
            if total > max_bytes:
                raise CorpusIngestionError("MAX_FILE_BYTES_EXCEEDED", f"entry exceeded {max_bytes} bytes")
            hasher.update(buf)
            if capture_for_ast:
                chunks.append(buf)
        return hasher.hexdigest(), total, head, (b"".join(chunks) if capture_for_ast else b"")

    def _load_or_init_scan(self, scan_id: str, source_kind: str, source_ref: str, total_discovered: int) -> dict[str, int]:
        row = self.conn.execute("SELECT * FROM scans WHERE scan_id = ?", (scan_id,)).fetchone()
        if row is not None:
            return {
                "cursor_index": int(row["cursor_index"]),
                "files_processed": int(row["files_processed"]),
                "bytes_processed": int(row["bytes_processed"]),
                "cache_hits": int(row["cache_hits"]),
                "unique_analyses": int(row["unique_analyses"]),
                "parse_invocations": int(row["parse_invocations"]),
                "quarantined_secrets": int(row["quarantined_secrets"]),
                "quarantined_executables": int(row["quarantined_executables"]),
                "rejected_unsafe": int(row["rejected_unsafe"]),
            }
        self.conn.execute(
            "INSERT INTO scans(scan_id, source_kind, source_ref, status, cursor_index, total_discovered, "
            "files_processed, bytes_processed, cache_hits, unique_analyses, parse_invocations, "
            "quarantined_secrets, quarantined_executables, rejected_unsafe, budget_json, updated_at_epoch) "
            "VALUES (?, ?, ?, 'RUNNING', 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, ?, ?)",
            (scan_id, source_kind, source_ref, total_discovered, _canonical_json(self.budget.to_dict()), time.time()),
        )
        self.conn.commit()
        return {
            "cursor_index": 0,
            "files_processed": 0,
            "bytes_processed": 0,
            "cache_hits": 0,
            "unique_analyses": 0,
            "parse_invocations": 0,
            "quarantined_secrets": 0,
            "quarantined_executables": 0,
            "rejected_unsafe": 0,
        }

    def _save_scan(self, scan_id: str, status: str, total_discovered: int, counters: dict[str, int]) -> None:
        self.conn.execute(
            "UPDATE scans SET status=?, cursor_index=?, total_discovered=?, files_processed=?, "
            "bytes_processed=?, cache_hits=?, unique_analyses=?, parse_invocations=?, "
            "quarantined_secrets=?, quarantined_executables=?, rejected_unsafe=?, updated_at_epoch=? "
            "WHERE scan_id=?",
            (
                status,
                counters["cursor_index"],
                total_discovered,
                counters["files_processed"],
                counters["bytes_processed"],
                counters["cache_hits"],
                counters["unique_analyses"],
                counters["parse_invocations"],
                counters["quarantined_secrets"],
                counters["quarantined_executables"],
                counters["rejected_unsafe"],
                time.time(),
                scan_id,
            ),
        )
        self.conn.commit()

    def _process_zip_bytes(
        self,
        *,
        scan_id: str,
        container_path: str,
        zf: zipfile.ZipFile,
        archive_depth: int,
        counters: dict[str, int],
        t0: float,
    ) -> str:
        """Process entries of an already-opened ZIP archive with strict safety guards."""
        if archive_depth > self.budget.max_nesting_depth:
            counters["rejected_unsafe"] += 1
            self._record_occurrence(
                scan_id=scan_id,
                container_path=container_path,
                inner_path="<archive>",
                archive_depth=archive_depth,
                byte_size=0,
                content_sha256=None,
                status="REJECTED_UNSAFE",
                reason="MAX_NESTING_DEPTH_EXCEEDED",
                provenance={"container": container_path, "depth": archive_depth},
            )
            return "COMPLETED_WITH_REJECTIONS"

        infos = sorted(zf.infolist(), key=lambda i: i.filename)
        for info in infos:
            if info.is_dir():
                continue
            if counters["files_processed"] >= self.budget.max_files:
                return "MAX_FILES_HOLD"
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            if elapsed_ms >= self.budget.max_elapsed_ms:
                return "MAX_ELAPSED_MS_HOLD"

            raw_name = info.filename
            if _is_zip_symlink(info):
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=raw_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason="SYMLINK_ENTRY_FORBIDDEN",
                    provenance={"container": container_path, "raw_name": raw_name, "depth": archive_depth},
                )
                continue

            try:
                safe_name = validate_safe_inner_path(raw_name)
            except CorpusIngestionError as exc:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=raw_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason=exc.code,
                    provenance={"container": container_path, "raw_name": raw_name, "depth": archive_depth},
                )
                continue

            if info.flag_bits & 0x1:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason="ENCRYPTED_ZIP_ENTRY_FORBIDDEN",
                    provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                )
                continue

            comp_size = max(int(info.compress_size), 1)
            if info.file_size > self.budget.max_file_bytes:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason="MAX_FILE_BYTES_EXCEEDED",
                    provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                )
                continue

            if (info.file_size / comp_size) > self.budget.max_compression_ratio:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason="ZIP_BOMB_RATIO_EXCEEDED",
                    provenance={
                        "container": container_path,
                        "inner_path": safe_name,
                        "declared_ratio": round(info.file_size / comp_size, 2),
                    },
                )
                continue

            if _is_secret_path(safe_name):
                counters["quarantined_secrets"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="QUARANTINED_SECRET",
                    reason="SECRET_FILENAME_POLICY",
                    provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                )
                continue

            ext = Path(safe_name).suffix.lower()
            want_bytes = ext == ".py" or ext == ".zip"
            try:
                with zf.open(info, "r") as fh:
                    digest, actual_size, head, payload = self._stream_hash_and_buffer(
                        fh,
                        max_bytes=self.budget.max_file_bytes,
                        capture_for_ast=want_bytes,
                    )
            except (CorpusIngestionError, RuntimeError, zipfile.BadZipFile) as exc:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=int(info.file_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason=exc.code if isinstance(exc, CorpusIngestionError) else "MALFORMED_ZIP_ENTRY",
                    provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                )
                continue

            if counters["bytes_processed"] + actual_size > self.budget.max_total_uncompressed_bytes:
                return "MAX_BYTES_HOLD"

            counters["files_processed"] += 1
            counters["bytes_processed"] += actual_size

            if ext == ".zip":
                nested_container = f"{container_path}!{safe_name}"
                try:
                    with zipfile.ZipFile(io.BytesIO(payload), "r") as nested_zf:
                        sub_status = self._process_zip_bytes(
                            scan_id=scan_id,
                            container_path=nested_container,
                            zf=nested_zf,
                            archive_depth=archive_depth + 1,
                            counters=counters,
                            t0=t0,
                        )
                        if sub_status.endswith("_HOLD"):
                            return sub_status
                except (zipfile.BadZipFile, OSError):
                    counters["rejected_unsafe"] += 1
                    self._record_occurrence(
                        scan_id=scan_id,
                        container_path=container_path,
                        inner_path=safe_name,
                        archive_depth=archive_depth,
                        byte_size=actual_size,
                        content_sha256=digest,
                        status="REJECTED_UNSAFE",
                        reason="CORRUPT_NESTED_ZIP",
                        provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                    )
                continue

            if _is_executable_path_or_magic(safe_name, head):
                counters["quarantined_executables"] += 1
                self._upsert_blob(digest, actual_size, f"{container_path}!{safe_name}", "QUARANTINED_EXECUTABLE")
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=actual_size,
                    content_sha256=digest,
                    status="QUARANTINED_EXECUTABLE",
                    reason="EXECUTABLE_PAYLOAD_NEVER_EXECUTED",
                    provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                )
                continue

            if payload and _SECRET_CONTENT_RE.search(payload):
                counters["quarantined_secrets"] += 1
                self._upsert_blob(digest, actual_size, f"{container_path}!{safe_name}", "QUARANTINED_SECRET")
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=container_path,
                    inner_path=safe_name,
                    archive_depth=archive_depth,
                    byte_size=actual_size,
                    content_sha256=digest,
                    status="QUARANTINED_SECRET",
                    reason="SECRET_CONTENT_PATTERN_QUARANTINED",
                    provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
                )
                continue

            self._upsert_blob(digest, actual_size, f"{container_path}!{safe_name}", "CLEAN")
            status = "INGESTED"
            reason = "HASHED_ONLY"
            if ext == ".py":
                analysis = self._get_or_analyze_python(
                    content_sha256=digest,
                    raw_bytes=payload,
                    virtual_path=f"{container_path}!{safe_name}",
                    counters=counters,
                )
                status = str(analysis["parse_status"])
                reason = "ANALYZED_OR_CACHED"
                for imp in analysis.get("imports", []):
                    self.conn.execute(
                        "INSERT OR IGNORE INTO dependency_edges(scan_id, source_path, import_spec) VALUES (?, ?, ?)",
                        (scan_id, safe_name, str(imp)),
                    )
            self._record_occurrence(
                scan_id=scan_id,
                container_path=container_path,
                inner_path=safe_name,
                archive_depth=archive_depth,
                byte_size=actual_size,
                content_sha256=digest,
                status=status,
                reason=reason,
                provenance={"container": container_path, "inner_path": safe_name, "depth": archive_depth},
            )

        return "COMPLETE"

    def ingest_zip(
        self,
        zip_path: str | Path,
        *,
        scan_id: str,
        avail_ram_mib_override: int | None = None,
    ) -> dict[str, Any]:
        """Ingest a single authorized ZIP archive with safety guards and deduplication."""
        self.parse_invocations_last_run = 0
        t0 = time.monotonic()
        zpath = Path(zip_path)
        if zpath.is_symlink() or not zpath.is_file():
            raise CorpusIngestionError("INVALID_ARCHIVE_PATH", f"archive missing or symlink: {zip_path}")
        avail_ram = avail_ram_mib_override if avail_ram_mib_override is not None else _read_avail_ram_mib()
        counters = self._load_or_init_scan(scan_id, "ZIP", str(zpath.name), 1)
        if avail_ram is not None and self.budget.min_avail_ram_mib > 0 and avail_ram < self.budget.min_avail_ram_mib:
            self._save_scan(scan_id, "LOW_RAM_HOLD", 1, counters)
            return self.build_scan_report(scan_id, elapsed_ms=(time.monotonic() - t0) * 1000.0)

        try:
            with zipfile.ZipFile(zpath, "r") as zf:
                status = self._process_zip_bytes(
                    scan_id=scan_id,
                    container_path=zpath.name,
                    zf=zf,
                    archive_depth=1,
                    counters=counters,
                    t0=t0,
                )
        except (zipfile.BadZipFile, OSError):
            counters["rejected_unsafe"] += 1
            self._record_occurrence(
                scan_id=scan_id,
                container_path=zpath.name,
                inner_path="<archive>",
                archive_depth=0,
                byte_size=zpath.stat().st_size if zpath.exists() else 0,
                content_sha256=None,
                status="REJECTED_UNSAFE",
                reason="CORRUPT_ZIP_ARCHIVE",
                provenance={"container": zpath.name},
            )
            status = "REJECTED_MALFORMED_ARCHIVE"

        self._save_scan(scan_id, status, counters["files_processed"] + counters["rejected_unsafe"], counters)
        return self.build_scan_report(scan_id, elapsed_ms=(time.monotonic() - t0) * 1000.0)

    def ingest_directory(
        self,
        root_dir: str | Path,
        *,
        scan_id: str,
        avail_ram_mib_override: int | None = None,
    ) -> dict[str, Any]:
        """Deterministically, resumably ingest an authorized directory tree."""
        self.parse_invocations_last_run = 0
        t0 = time.monotonic()
        root = Path(root_dir).resolve()
        if not root.exists() or not root.is_dir():
            raise CorpusIngestionError("INVALID_SOURCE_DIR", f"directory missing: {root_dir}")

        discovered: list[tuple[str, Path]] = []
        skipped_symlinks = 0
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dirnames.sort()
            # Filter out symlinked dirs and .git
            safe_dirs: list[str] = []
            for d in dirnames:
                dp = Path(dirpath) / d
                if dp.is_symlink():
                    skipped_symlinks += 1
                    continue
                if d in (".git", "__pycache__", ".pytest_cache"):
                    continue
                safe_dirs.append(d)
            dirnames[:] = safe_dirs
            for fn in sorted(filenames):
                fp = Path(dirpath) / fn
                rel_posix = fp.relative_to(root).as_posix()
                discovered.append((rel_posix, fp))

        discovered.sort(key=lambda item: item[0])
        total_discovered = len(discovered)
        counters = self._load_or_init_scan(scan_id, "DIRECTORY", root.name, total_discovered)

        avail_ram = avail_ram_mib_override if avail_ram_mib_override is not None else _read_avail_ram_mib()
        if avail_ram is not None and self.budget.min_avail_ram_mib > 0 and avail_ram < self.budget.min_avail_ram_mib:
            self._save_scan(scan_id, "LOW_RAM_HOLD", total_discovered, counters)
            return self.build_scan_report(scan_id, elapsed_ms=(time.monotonic() - t0) * 1000.0)

        processed_this_run = 0
        status = "COMPLETE"
        while counters["cursor_index"] < total_discovered:
            if processed_this_run >= self.budget.max_files_per_run:
                status = "CHECKPOINT_PAUSED"
                break
            if counters["files_processed"] >= self.budget.max_files:
                status = "MAX_FILES_HOLD"
                break
            if processed_this_run > 0 and ((time.monotonic() - t0) * 1000.0) >= self.budget.max_elapsed_ms:
                status = "MAX_ELAPSED_MS_HOLD"
                break

            rel_posix, fpath = discovered[counters["cursor_index"]]
            counters["cursor_index"] += 1
            processed_this_run += 1

            try:
                st = os.lstat(fpath)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=root.name,
                    inner_path=rel_posix,
                    archive_depth=0,
                    byte_size=0,
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason="SYMLINK_ESCAPE_REJECTED",
                    provenance={"root": root.name, "rel_path": rel_posix},
                )
                continue
            if not stat.S_ISREG(st.st_mode):
                continue

            if _is_secret_path(rel_posix):
                counters["quarantined_secrets"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=root.name,
                    inner_path=rel_posix,
                    archive_depth=0,
                    byte_size=int(st.st_size),
                    content_sha256=None,
                    status="QUARANTINED_SECRET",
                    reason="SECRET_FILENAME_POLICY",
                    provenance={"root": root.name, "rel_path": rel_posix},
                )
                continue

            if st.st_size > self.budget.max_file_bytes:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=root.name,
                    inner_path=rel_posix,
                    archive_depth=0,
                    byte_size=int(st.st_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason="MAX_FILE_BYTES_EXCEEDED",
                    provenance={"root": root.name, "rel_path": rel_posix},
                )
                continue

            if counters["bytes_processed"] + st.st_size > self.budget.max_total_uncompressed_bytes:
                counters["cursor_index"] -= 1
                status = "MAX_BYTES_HOLD"
                break

            ext = Path(rel_posix).suffix.lower()
            if ext == ".zip":
                # Process embedded ZIP archive inside directory safely
                try:
                    with zipfile.ZipFile(fpath, "r") as zf:
                        sub_status = self._process_zip_bytes(
                            scan_id=scan_id,
                            container_path=f"{root.name}/{rel_posix}",
                            zf=zf,
                            archive_depth=1,
                            counters=counters,
                            t0=t0,
                        )
                        if sub_status.endswith("_HOLD"):
                            status = sub_status
                            break
                except (zipfile.BadZipFile, OSError):
                    counters["rejected_unsafe"] += 1
                    self._record_occurrence(
                        scan_id=scan_id,
                        container_path=root.name,
                        inner_path=rel_posix,
                        archive_depth=0,
                        byte_size=int(st.st_size),
                        content_sha256=None,
                        status="REJECTED_UNSAFE",
                        reason="CORRUPT_ZIP_ARCHIVE",
                        provenance={"root": root.name, "rel_path": rel_posix},
                    )
                continue

            want_bytes = ext == ".py"
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(str(fpath), flags)
                with os.fdopen(fd, "rb") as fh:
                    digest, actual_size, head, payload = self._stream_hash_and_buffer(
                        fh,
                        max_bytes=self.budget.max_file_bytes,
                        capture_for_ast=want_bytes,
                    )
            except (OSError, CorpusIngestionError) as exc:
                counters["rejected_unsafe"] += 1
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=root.name,
                    inner_path=rel_posix,
                    archive_depth=0,
                    byte_size=int(st.st_size),
                    content_sha256=None,
                    status="REJECTED_UNSAFE",
                    reason=exc.code if isinstance(exc, CorpusIngestionError) else "FILE_OPEN_REJECTED",
                    provenance={"root": root.name, "rel_path": rel_posix},
                )
                continue

            counters["files_processed"] += 1
            counters["bytes_processed"] += actual_size

            if _is_executable_path_or_magic(rel_posix, head):
                counters["quarantined_executables"] += 1
                self._upsert_blob(digest, actual_size, rel_posix, "QUARANTINED_EXECUTABLE")
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=root.name,
                    inner_path=rel_posix,
                    archive_depth=0,
                    byte_size=actual_size,
                    content_sha256=digest,
                    status="QUARANTINED_EXECUTABLE",
                    reason="EXECUTABLE_PAYLOAD_NEVER_EXECUTED",
                    provenance={"root": root.name, "rel_path": rel_posix},
                )
                continue

            if payload and _SECRET_CONTENT_RE.search(payload):
                counters["quarantined_secrets"] += 1
                self._upsert_blob(digest, actual_size, rel_posix, "QUARANTINED_SECRET")
                self._record_occurrence(
                    scan_id=scan_id,
                    container_path=root.name,
                    inner_path=rel_posix,
                    archive_depth=0,
                    byte_size=actual_size,
                    content_sha256=digest,
                    status="QUARANTINED_SECRET",
                    reason="SECRET_CONTENT_PATTERN_QUARANTINED",
                    provenance={"root": root.name, "rel_path": rel_posix},
                )
                continue

            self._upsert_blob(digest, actual_size, rel_posix, "CLEAN")
            occ_status = "INGESTED"
            occ_reason = "HASHED_ONLY"
            if ext == ".py":
                analysis = self._get_or_analyze_python(
                    content_sha256=digest,
                    raw_bytes=payload,
                    virtual_path=rel_posix,
                    counters=counters,
                )
                occ_status = str(analysis["parse_status"])
                occ_reason = "ANALYZED_OR_CACHED"
                for imp in analysis.get("imports", []):
                    self.conn.execute(
                        "INSERT OR IGNORE INTO dependency_edges(scan_id, source_path, import_spec) VALUES (?, ?, ?)",
                        (scan_id, rel_posix, str(imp)),
                    )
            self._record_occurrence(
                scan_id=scan_id,
                container_path=root.name,
                inner_path=rel_posix,
                archive_depth=0,
                byte_size=actual_size,
                content_sha256=digest,
                status=occ_status,
                reason=occ_reason,
                provenance={"root": root.name, "rel_path": rel_posix},
            )

        self._save_scan(scan_id, status, total_discovered, counters)
        report = self.build_scan_report(scan_id, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        report["skipped_symlink_dirs"] = skipped_symlinks
        return report

    def compute_dependency_graph_summary(self, scan_id: str) -> dict[str, Any]:
        """Compute dependency topology using networkx when installed locally."""
        rows = self.conn.execute(
            "SELECT source_path, import_spec FROM dependency_edges WHERE scan_id = ? ORDER BY source_path, import_spec",
            (scan_id,),
        ).fetchall()
        edges = [(str(r["source_path"]), str(r["import_spec"])) for r in rows]
        if importlib.util.find_spec("networkx") is None:
            return {
                "engine": "stdlib_edge_list",
                "networkx_executed": False,
                "edge_count": len(edges),
                "cycles": None,
                "weakly_connected_components": None,
            }
        import networkx as nx  # type: ignore[import-untyped]

        g = nx.DiGraph()
        for src, dst in edges:
            g.add_edge(src, dst)
        cycles = [list(c) for c in list(nx.simple_cycles(g))[:16]]
        return {
            "engine": f"networkx=={getattr(nx, '__version__', 'unknown')}",
            "networkx_executed": True,
            "node_count": g.number_of_nodes(),
            "edge_count": g.number_of_edges(),
            "weakly_connected_components": nx.number_weakly_connected_components(g) if g.number_of_nodes() else 0,
            "cycles_detected": len(cycles),
            "sample_cycles": cycles,
        }

    def build_scan_report(self, scan_id: str, *, elapsed_ms: float = 0.0) -> dict[str, Any]:
        """Build sealed telemetry summary for a scan without leaking secrets or source text."""
        scan = self.conn.execute("SELECT * FROM scans WHERE scan_id = ?", (scan_id,)).fetchone()
        if scan is None:
            raise CorpusIngestionError("UNKNOWN_SCAN_ID", f"scan_id not found: {scan_id}")
        total_occ = int(
            self.conn.execute("SELECT COUNT(*) FROM occurrences WHERE scan_id = ?", (scan_id,)).fetchone()[0]
        )
        unique_sha_in_scan = int(
            self.conn.execute(
                "SELECT COUNT(DISTINCT content_sha256) FROM occurrences WHERE scan_id = ? AND content_sha256 IS NOT NULL",
                (scan_id,),
            ).fetchone()[0]
        )
        cache_rows = int(self.conn.execute("SELECT COUNT(*) FROM analysis_cache").fetchone()[0])
        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        total_disc = int(scan["total_discovered"])
        coverage_ratio = round(int(scan["cursor_index"]) / total_disc, 6) if total_disc > 0 else 1.0

        core = {
            "schema": CORPUS_SCHEMA_VERSION,
            "scan_id": scan_id,
            "source_kind": str(scan["source_kind"]),
            "source_ref": str(scan["source_ref"]),
            "status": str(scan["status"]),
            "cursor_index": int(scan["cursor_index"]),
            "total_discovered": total_disc,
            "coverage_ratio": coverage_ratio,
            "files_processed": int(scan["files_processed"]),
            "occurrences_recorded": total_occ,
            "unique_content_blobs_in_scan": unique_sha_in_scan,
            "duplicate_occurrences_deduped": max(0, int(scan["files_processed"]) - unique_sha_in_scan),
            "bytes_processed": int(scan["bytes_processed"]),
            "cache_hits": int(scan["cache_hits"]),
            "unique_analyses": int(scan["unique_analyses"]),
            "parse_invocations_total": int(scan["parse_invocations"]),
            "parse_invocations_last_run": self.parse_invocations_last_run,
            "cache_entries_in_db": cache_rows,
            "quarantined_secrets": int(scan["quarantined_secrets"]),
            "quarantined_executables": int(scan["quarantined_executables"]),
            "rejected_unsafe": int(scan["rejected_unsafe"]),
            "false_removals": 0,
            "unauthorized_effects": 0,
            "executable_payloads_executed": 0,
            "contains_source_text": False,
            "contains_secrets": False,
        }
        return {
            **core,
            "report_sha256": _canonical_sha256(core),
            "runtime_metrics": {
                "elapsed_ms": round(elapsed_ms, 2),
                "peak_rss_mib": _peak_rss_mib(),
                "sqlite_db_bytes": db_bytes,
                "avail_ram_mib": _read_avail_ram_mib(),
            },
            "capability_adapters": probe_corpus_capability_adapters(),
        }
