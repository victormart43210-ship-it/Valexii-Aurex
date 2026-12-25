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


# ---------------------------------------------------------------------------
# Operation Enterprise Shield (V35): Messy Real-World Intake Shield
# Frictionless-style Tabular Contract Normalizer (MIT) +
# Docling-style Unstructured Document Envelope Validator (MIT).
# Strictly stdlib-only, exact Decimal/cents math, unknown != pass.
# ---------------------------------------------------------------------------

import csv as _csv
from decimal import Decimal as _Decimal, InvalidOperation as _InvalidOperation, ROUND_HALF_UP as _ROUND_HALF_UP

TABULAR_CONTRACT_SCHEMA = "valexii.intake.tabular_contract.v1"
DOCLING_ENVELOPE_SCHEMA = "valexii.intake.docling_envelope.v1"
INTAKE_SHIELD_ADAPTERS_SCHEMA = "valexii.intake.shield_adapter_hooks.v1"

_CURRENCY_STRICT_RE = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")

DEFAULT_TABULAR_HEADER_ALIASES: dict[str, str] = {
    "record_id": "record_id",
    "id": "record_id",
    "invoice_id": "record_id",
    "invoice_no": "record_id",
    "invoice_num": "record_id",
    "invoice_number": "record_id",
    "inv_no": "record_id",
    "ticket_id": "record_id",
    "ticket_no": "record_id",
    "ticket_number": "record_id",
    "field_ticket_id": "record_id",
    "doc_num": "record_id",
    "ref_no": "record_id",
    "txn_id": "record_id",
    "num": "record_id",
    "amount_usd": "amount_usd",
    "amount": "amount_usd",
    "total": "amount_usd",
    "total_usd": "amount_usd",
    "billed_amount": "amount_usd",
    "extended_amount": "amount_usd",
    "line_total": "amount_usd",
    "net_amount": "amount_usd",
    "open_balance": "amount_usd",
    "balance": "amount_usd",
    "date": "date",
    "txn_date": "date",
    "invoice_date": "date",
    "service_date": "date",
    "ticket_date": "date",
    "posting_date": "date",
    "doc_date": "date",
    "vendor": "vendor",
    "vendor_name": "vendor",
    "supplier": "vendor",
    "payee": "vendor",
    "customer": "customer",
    "customer_name": "customer",
    "client": "customer",
    "bill_to": "customer",
    "description": "description",
    "memo": "description",
    "line_description": "description",
    "service_description": "description",
    "item": "description",
    "status": "status",
    "state": "status",
    "approval_status": "status",
}


def build_intake_shield_adapter_hooks() -> dict[str, Any]:
    """Return MIT OptiPlex-only adapter hook manifest for Frictionless & Docling."""
    return {
        "schema": INTAKE_SHIELD_ADAPTERS_SCHEMA,
        "status": "ABSENT_HOOK_ONLY",
        "agpl_rejected": True,
        "hooks": [
            {
                "id": "frictionless",
                "label": "Frictionless Framework (Tabular Contract Validator)",
                "license": "MIT",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
            {
                "id": "docling",
                "label": "Docling (Offline PDF/OCR Document Extraction)",
                "license": "MIT",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
        ],
    }


def _intake_shield_governance_locks() -> dict[str, str]:
    return {
        "PRODUCTION": "HOLD",
        "FINANCIAL_AUTHORITY": "NONE",
        "COMPLIANCE_AUTHORITY": "NONE",
        "LIVE_INFERENCE": "HOLD",
        "MNEMOSYNE_TIER2": "LOCKED",
        "PERMITTED_EFFECT": "NONE",
        "STATUS": "ADVISORY_ONLY",
        "CONFIRMED_RECOVERY_USD": "0.00",
    }


def _normalize_header_token(raw_header: str) -> str:
    cleaned = raw_header.replace("\ufeff", "").strip().lower()
    cleaned = re.sub(r"[#]+", "_no", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned


def _parse_exact_decimal_currency(raw_val: Any) -> tuple[_Decimal, int]:
    """Parse messy currency strings into exact Decimal(0.01) & integer cents.

    Supports ``"$1,250.00"``, ``"(450.00)"``, ``"($1,250.50)"``, ``"-100.00"``.
    Rejects bool, float, NaN, Inf, blank, malformed grouping, or >2 decimal places.
    """
    if isinstance(raw_val, (bool, float)) or raw_val is None:
        raise ValueError(f"INVALID_CURRENCY_TYPE:{type(raw_val).__name__}")
    text = str(raw_val).replace("\ufeff", "").strip()
    if not text:
        raise ValueError("EMPTY_CURRENCY")
    lowered = text.lower()
    if any(tok in lowered for tok in ("nan", "inf", "infinity", "n/a", "null", "none", "tbd")):
        raise ValueError(f"NON_FINITE_OR_PLACEHOLDER_CURRENCY:{text}")

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    if text.upper().startswith("USD"):
        text = text[3:].strip()
    if text.upper().endswith("USD"):
        text = text[:-3].strip()
    if text.startswith("-"):
        if negative:
            raise ValueError(f"AMBIGUOUS_DOUBLE_SIGN:{raw_val}")
        negative = True
        text = text[1:].strip()
    elif text.startswith("+"):
        if negative:
            raise ValueError(f"AMBIGUOUS_DOUBLE_SIGN:{raw_val}")
        text = text[1:].strip()
    if text.startswith("$"):
        text = text[1:].strip()
    if text.startswith("-"):
        if negative:
            raise ValueError(f"AMBIGUOUS_DOUBLE_SIGN:{raw_val}")
        negative = True
        text = text[1:].strip()
    if not _CURRENCY_STRICT_RE.fullmatch(text):
        raise ValueError(f"UNPARSEABLE_CURRENCY:{raw_val}")
    numeric_str = text.replace(",", "")
    try:
        dec = _Decimal(numeric_str).quantize(_Decimal("0.01"), rounding=_ROUND_HALF_UP)
    except _InvalidOperation as exc:
        raise ValueError(f"DECIMAL_CONVERSION_ERROR:{raw_val}") from exc
    if not dec.is_finite():
        raise ValueError(f"NON_FINITE_DECIMAL:{raw_val}")
    if negative and dec != _Decimal("0.00"):
        dec = -dec
    cents = int((dec * 100).to_integral_exact())
    return dec, cents


def _sniff_csv_delimiter(sample_text: str) -> str:
    """Deterministically sniff delimiter among ',', '\\t', ';', '|'."""
    candidates = (",", "\t", ";", "|")
    lines = [ln for ln in sample_text.splitlines() if ln.strip()][:10]
    if not lines:
        return ","
    best_delim = ","
    best_score = (-1, -1)
    for delim in candidates:
        counts = [ln.count(delim) for ln in lines]
        first = counts[0]
        if first <= 0:
            continue
        consistent = sum(1 for c in counts if c == first)
        score = (consistent, first)
        if score > best_score:
            best_score = score
            best_delim = delim
    return best_delim


def normalize_tabular_contract_rows(
    raw_csv: str | bytes,
    *,
    required_fields: Sequence[str] = ("record_id", "amount_usd", "date"),
    currency_fields: Sequence[str] = ("amount_usd",),
    header_aliases: Mapping[str, str] | None = None,
    source_name: str = "inline.csv",
) -> dict[str, Any]:
    """Frictionless-style deterministic tabular contract normalizer (exact Decimal, quarantine bad rows)."""
    if isinstance(raw_csv, bytes):
        source_sha256 = hashlib.sha256(raw_csv).hexdigest()
        text = raw_csv.decode("utf-8-sig", errors="replace")
    else:
        text_raw = str(raw_csv)
        source_sha256 = hashlib.sha256(text_raw.encode("utf-8")).hexdigest()
        text = text_raw.lstrip("\ufeff")

    bom_stripped = (
        (isinstance(raw_csv, bytes) and raw_csv.startswith(b"\xef\xbb\xbf"))
        or (isinstance(raw_csv, str) and raw_csv.startswith("\ufeff"))
    )
    delimiter = _sniff_csv_delimiter(text)
    alias_map: dict[str, str] = dict(DEFAULT_TABULAR_HEADER_ALIASES)
    if header_aliases:
        for k, v in header_aliases.items():
            alias_map[_normalize_header_token(str(k))] = _normalize_header_token(str(v))

    req_set = tuple(_normalize_header_token(f) for f in required_fields)
    cur_set = frozenset(_normalize_header_token(f) for f in currency_fields)

    parsed_rows = list(_csv.reader(io.StringIO(text), delimiter=delimiter))
    schema_errors: list[str] = []
    if not parsed_rows:
        core_empty: dict[str, Any] = {
            "schema": TABULAR_CONTRACT_SCHEMA,
            "source_name": str(source_name),
            "source_sha256": source_sha256,
            "bom_stripped": bom_stripped,
            "delimiter": delimiter,
            "raw_headers": [],
            "canonical_headers": [],
            "schema_errors": ["EMPTY_TABULAR_INPUT"],
            "normalized_rows": [],
            "quarantined_rows": [],
            "normalized_count": 0,
            "quarantined_count": 0,
            "total_normalized_amount_usd": "0.00",
            "total_normalized_amount_cents": 0,
            "status": "EMPTY_HOLD",
            "unknown_equals_pass": False,
            "adapter_hooks": build_intake_shield_adapter_hooks(),
            "governance_locks": _intake_shield_governance_locks(),
        }
        core_empty["report_sha256"] = _canonical_sha256(core_empty)
        return core_empty

    raw_headers = [h.replace("\ufeff", "").strip() for h in parsed_rows[0]]
    canonical_headers: list[str] = []
    seen_canon: set[str] = set()
    duplicate_headers: list[str] = []
    for rh in raw_headers:
        tok = _normalize_header_token(rh)
        if not tok:
            schema_errors.append("EMPTY_HEADER_COLUMN")
            canonical_headers.append("")
            continue
        mapped = alias_map.get(tok, tok)
        if mapped in seen_canon:
            duplicate_headers.append(mapped)
            schema_errors.append(f"DUPLICATE_MAPPED_HEADER:{mapped}")
        seen_canon.add(mapped)
        canonical_headers.append(mapped)

    missing_headers = [req for req in req_set if req not in seen_canon]
    for mh in missing_headers:
        schema_errors.append(f"MISSING_REQUIRED_HEADER:{mh}")

    normalized_rows: list[dict[str, Any]] = []
    quarantined_rows: list[dict[str, Any]] = []
    total_cents = 0

    for row_index, raw_row in enumerate(parsed_rows[1:], start=2):
        if not any(cell.strip() for cell in raw_row):
            continue
        reasons: list[str] = []
        if len(raw_row) != len(raw_headers):
            reasons.append(f"COLUMN_COUNT_DRIFT:expected={len(raw_headers)}:actual={len(raw_row)}")
        if duplicate_headers:
            reasons.append(f"HEADER_SCHEMA_DRIFT:{','.join(sorted(set(duplicate_headers)))}")

        row_dict: dict[str, Any] = {}
        raw_map: dict[str, str] = {}
        for idx, ch in enumerate(canonical_headers):
            val = raw_row[idx].replace("\ufeff", "").strip() if idx < len(raw_row) else ""
            raw_key = ch if ch else f"col_{idx + 1}"
            raw_map[raw_key] = val
            if not ch:
                continue
            row_dict[ch] = val

        for req in req_set:
            if req not in row_dict or not str(row_dict[req]).strip():
                reasons.append(f"MISSING_REQUIRED_FIELD:{req}")

        row_cents_map: dict[str, int] = {}
        for cf in sorted(cur_set):
            if cf not in row_dict:
                if cf in req_set:
                    continue
                continue
            raw_amt = row_dict[cf]
            if not str(raw_amt).strip():
                if cf not in req_set:
                    reasons.append(f"EMPTY_CURRENCY_FIELD:{cf}")
                continue
            try:
                dec_val, cents_val = _parse_exact_decimal_currency(raw_amt)
                row_dict[cf] = str(dec_val)
                row_cents_map[f"{cf}_cents"] = cents_val
            except ValueError as exc:
                reasons.append(f"INVALID_CURRENCY:{cf}:{exc}")

        if reasons:
            quarantined_rows.append(
                {
                    "row_index": row_index,
                    "reasons": reasons,
                    "raw_row": raw_map,
                    "status": "QUARANTINED_HOLD",
                }
            )
            continue

        for ck, cv in row_cents_map.items():
            row_dict[ck] = cv
        primary_cents = row_cents_map.get("amount_usd_cents", 0)
        total_cents += primary_cents
        row_dict["source_row_index"] = row_index
        normalized_rows.append(row_dict)

    total_usd = str((_Decimal(total_cents) / _Decimal(100)).quantize(_Decimal("0.01")))
    if schema_errors or quarantined_rows:
        status = "QUARANTINED_ROWS_PRESENT"
    elif not normalized_rows:
        status = "EMPTY_HOLD"
    else:
        status = "NORMALIZED_CLEAN"

    core: dict[str, Any] = {
        "schema": TABULAR_CONTRACT_SCHEMA,
        "source_name": str(source_name),
        "source_sha256": source_sha256,
        "bom_stripped": bom_stripped,
        "delimiter": delimiter,
        "raw_headers": raw_headers,
        "canonical_headers": canonical_headers,
        "schema_errors": schema_errors,
        "normalized_rows": normalized_rows,
        "quarantined_rows": quarantined_rows,
        "normalized_count": len(normalized_rows),
        "quarantined_count": len(quarantined_rows),
        "total_normalized_amount_usd": total_usd,
        "total_normalized_amount_cents": total_cents,
        "status": status,
        "unknown_equals_pass": False,
        "adapter_hooks": build_intake_shield_adapter_hooks(),
        "governance_locks": _intake_shield_governance_locks(),
    }
    core["report_sha256"] = _canonical_sha256(core)
    return core


def validate_docling_document_envelope(
    envelope: Mapping[str, Any],
    *,
    min_confidence: _Decimal | str = "0.85",
) -> dict[str, Any]:
    """Docling-style deterministic JSON schema validator for offline OCR/PDF extractions.

    Validates source SHA-256, page provenance, line items, and exact Decimal confidence
    band; forces ``HUMAN_REVIEW_REQUIRED`` whenever any field is low/missing confidence
    or lacks valid page provenance (``unknown != pass``).
    """
    if isinstance(min_confidence, (bool, float)):
        raise ValueError("min_confidence must be Decimal or str, never float/bool")
    min_conf = _Decimal(str(min_confidence)).quantize(_Decimal("0.01"))
    if not min_conf.is_finite() or min_conf < _Decimal("0.00") or min_conf > _Decimal("1.00"):
        raise ValueError(f"min_confidence out of bounds [0.00, 1.00]: {min_conf}")

    errors: list[str] = []
    doc_id = str(envelope.get("document_id") or "").strip()
    if not doc_id:
        errors.append("MISSING_DOCUMENT_ID")
    src_sha = str(envelope.get("source_sha256") or "").strip().lower()
    if not _SHA256_HEX_RE.fullmatch(src_sha):
        errors.append("INVALID_SOURCE_SHA256")
    raw_pages = envelope.get("page_count")
    if isinstance(raw_pages, bool) or not isinstance(raw_pages, int) or raw_pages < 1:
        errors.append("INVALID_PAGE_COUNT")
        page_count = 0
    else:
        page_count = raw_pages

    raw_items = envelope.get("line_items")
    if not isinstance(raw_items, Sequence) or isinstance(raw_items, (str, bytes)):
        errors.append("MISSING_OR_INVALID_LINE_ITEMS")
        raw_items = []

    validated_items: list[dict[str, Any]] = []
    flagged_count = 0
    total_cents = 0

    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, Mapping):
            errors.append(f"LINE_ITEM_NOT_MAPPING:{idx}")
            flagged_count += 1
            validated_items.append(
                {
                    "item_index": idx,
                    "review_flag": "HUMAN_REVIEW_REQUIRED",
                    "reasons": ["LINE_ITEM_NOT_MAPPING"],
                }
            )
            continue

        item_reasons: list[str] = []
        page_num = item.get("page_number")
        if isinstance(page_num, bool) or not isinstance(page_num, int) or page_num < 1 or (page_count > 0 and page_num > page_count):
            item_reasons.append(f"INVALID_PAGE_PROVENANCE:{page_num!r}")

        field_label = str(item.get("field_name") or item.get("description") or "").strip()
        if not field_label:
            item_reasons.append("MISSING_FIELD_OR_DESCRIPTION")

        raw_conf = item.get("confidence")
        conf_str = "UNKNOWN"
        conf_band = "UNKNOWN"
        if raw_conf is None or isinstance(raw_conf, (bool, float)):
            item_reasons.append("MISSING_OR_INVALID_CONFIDENCE_TYPE")
        else:
            try:
                conf_dec = _Decimal(str(raw_conf).strip())
                if not conf_dec.is_finite() or conf_dec < _Decimal("0.00") or conf_dec > _Decimal("1.00"):
                    item_reasons.append(f"CONFIDENCE_OUT_OF_RANGE:{raw_conf!r}")
                else:
                    conf_q = conf_dec.quantize(_Decimal("0.01"), rounding=_ROUND_HALF_UP)
                    conf_str = str(conf_q)
                    if conf_q < _Decimal("0.60"):
                        conf_band = "LOW"
                    elif conf_q < min_conf:
                        conf_band = "MEDIUM"
                    else:
                        conf_band = "HIGH"
                    if conf_q < min_conf:
                        item_reasons.append(f"LOW_CONFIDENCE:{conf_str}<{min_conf}")
            except _InvalidOperation:
                item_reasons.append(f"UNPARSEABLE_CONFIDENCE:{raw_conf!r}")

        amount_usd_out: str | None = None
        amount_cents_out: int | None = None
        if "amount_usd" in item and item.get("amount_usd") not in (None, ""):
            try:
                dec_amt, cents_amt = _parse_exact_decimal_currency(item.get("amount_usd"))
                amount_usd_out = str(dec_amt)
                amount_cents_out = cents_amt
                total_cents += cents_amt
            except ValueError as exc:
                item_reasons.append(f"INVALID_LINE_CURRENCY:{exc}")

        if item_reasons:
            flagged_count += 1
            review_flag = "HUMAN_REVIEW_REQUIRED"
        else:
            review_flag = "VERIFIED_EXTRACTION_CANDIDATE"

        validated_items.append(
            {
                "item_index": idx,
                "field_name": field_label,
                "page_number": page_num if isinstance(page_num, int) and not isinstance(page_num, bool) else None,
                "bbox": item.get("bbox") if isinstance(item.get("bbox"), list) else None,
                "value": str(item.get("value") or ""),
                "amount_usd": amount_usd_out,
                "amount_cents": amount_cents_out,
                "confidence": conf_str,
                "confidence_band": conf_band,
                "review_flag": review_flag,
                "reasons": item_reasons,
            }
        )

    if not validated_items:
        errors.append("EMPTY_LINE_ITEMS_UNKNOWN")

    needs_human_review = bool(errors or flagged_count > 0)
    review_status = "HUMAN_REVIEW_REQUIRED" if needs_human_review else "VERIFIED_CANDIDATE"
    total_usd = str((_Decimal(total_cents) / _Decimal(100)).quantize(_Decimal("0.01")))

    core: dict[str, Any] = {
        "schema": DOCLING_ENVELOPE_SCHEMA,
        "document_id": doc_id,
        "source_sha256": src_sha,
        "page_count": page_count,
        "min_confidence_threshold": str(min_conf),
        "line_item_count": len(validated_items),
        "flagged_item_count": flagged_count,
        "extracted_total_usd": total_usd,
        "extracted_total_cents": total_cents,
        "schema_errors": errors,
        "line_items": validated_items,
        "review_status": review_status,
        "human_review_required": needs_human_review,
        "unknown_equals_pass": False,
        "adapter_hooks": build_intake_shield_adapter_hooks(),
        "governance_locks": _intake_shield_governance_locks(),
    }
    core["envelope_sha256"] = _canonical_sha256(core)
    return core


# ---------------------------------------------------------------------------
# Operation Aegean-Tokyo Bridge (V36): Embulk/Fluent-Bit-Inspired Auto-Guess
# Adapter Router & Samsara Offline Export Ingestion
# Strictly stdlib-only, exact Decimal math, zero zero-coercion, unknown != pass.
# ---------------------------------------------------------------------------

AEGEAN_TOKYO_ADAPTER_HOOKS_SCHEMA = "valexii.intake.aegean_tokyo_adapter_hooks.v1"
AUTO_GUESS_ROUTE_SCHEMA = "valexii.intake.auto_guess_route.v1"
MAX_AUTO_GUESS_DROP_BYTES = 8 * 1024 * 1024
_STRICT_DECIMAL_NUM_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,4})?$")
_STRICT_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_SAMSARA_HEADER_ALIASES: dict[str, str] = {
    # Driver / HOS / ELD
    "driver": "driver_id",
    "driver_id": "driver_id",
    "driver_name": "driver_id",
    "employee_id": "driver_id",
    "cycle_hours_remaining": "cycle_hours_remaining",
    "cycle_remaining_hours": "cycle_hours_remaining",
    "hos_cycle_remaining": "cycle_hours_remaining",
    "cycle_remaining": "cycle_hours_remaining",
    "drive_hours_remaining": "drive_hours_remaining",
    "drive_remaining_hours": "drive_hours_remaining",
    "hos_drive_remaining": "drive_hours_remaining",
    "drive_remaining": "drive_hours_remaining",
    "shift_hours_remaining": "shift_hours_remaining",
    "shift_remaining_hours": "shift_hours_remaining",
    "hos_shift_remaining": "shift_hours_remaining",
    "shift_remaining": "shift_hours_remaining",
    "violations": "violations",
    "violation": "violations",
    "hos_violations": "violations",
    "eld_violation": "violations",
    # Unit / DVIR / Telemetry
    "unit_id": "unit_id",
    "unit": "unit_id",
    "vehicle_id": "unit_id",
    "vehicle": "unit_id",
    "asset_id": "unit_id",
    "equipment_id": "unit_id",
    "defect_type": "defect_type",
    "defect": "defect_type",
    "defects": "defect_type",
    "mechanic_signed_off": "mechanic_signed_off",
    "mechanic_signoff": "mechanic_signed_off",
    "signed_off": "mechanic_signed_off",
    "defect_signed_off": "mechanic_signed_off",
    "inspection_date": "inspection_date",
    "dvir_date": "inspection_date",
    "make_model": "make_model",
    "make": "make",
    "model": "model",
    "odometer_miles": "odometer_miles",
    "odometer_mi": "odometer_miles",
    "odometer": "odometer_miles",
    "engine_hours": "engine_hours",
    "eng_hours": "engine_hours",
    "engine_hrs": "engine_hours",
    "hour_meter": "engine_hours",
    "recorded_date": "recorded_date",
    "snapshot_date": "recorded_date",
    "log_date": "date",
    "date": "date",
}


def build_aegean_tokyo_adapter_hooks() -> dict[str, Any]:
    """Return commercial-safe OptiPlex-only adapter hook manifest for V36 (zero AGPL/GPL)."""
    return {
        "schema": AEGEAN_TOKYO_ADAPTER_HOOKS_SCHEMA,
        "status": "ABSENT_HOOK_ONLY",
        "agpl_rejected": True,
        "hooks": [
            {
                "id": "embulk",
                "label": "Embulk (Bulk Data Auto-Guess Loader)",
                "license": "Apache-2.0",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
            {
                "id": "fluent_bit",
                "label": "Fluent Bit (High-Speed Telemetry & Log Router)",
                "license": "Apache-2.0",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
            {
                "id": "dgsh",
                "label": "dgsh (Directed Graph Shell Parallel Rescue CLI)",
                "license": "Apache-2.0",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
            {
                "id": "umlgraph",
                "label": "UMLGraph (Declarative Lineage Blueprint Spec)",
                "license": "BSD-3-Clause",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
            {
                "id": "cheetah_grid",
                "label": "Cheetah Grid (High-Density Tabular Forensics Grid)",
                "license": "MIT",
                "status": "ABSENT_HOOK_ONLY",
                "execution_host": "OPTIPLEX_ONLY",
                "live_executed": False,
                "cdn_allowed": False,
                "execution_authority": "NONE",
            },
        ],
    }


def _parse_exact_decimal_metric(
    raw_val: Any,
    *,
    quant: str = "0.01",
    allow_negative: bool = False,
) -> _Decimal:
    """Parse exact Decimal hours/odometer metric; never coerce invalid/NaN/Inf to 0."""
    if isinstance(raw_val, (bool, float)) or raw_val is None:
        raise ValueError(f"INVALID_METRIC_TYPE:{type(raw_val).__name__}")
    text = str(raw_val).replace("\ufeff", "").strip()
    if not text:
        raise ValueError("EMPTY_METRIC")
    lowered = text.lower()
    if any(tok in lowered for tok in ("nan", "inf", "infinity", "n/a", "null", "none", "tbd", "#ref!", "#value!", "#div/0!", "#n/a")):
        raise ValueError(f"NON_FINITE_OR_PLACEHOLDER_METRIC:{text}")
    if not _STRICT_DECIMAL_NUM_RE.fullmatch(text):
        raise ValueError(f"UNPARSEABLE_METRIC:{text}")
    cleaned = text.replace(",", "")
    try:
        dec = _Decimal(cleaned)
    except _InvalidOperation as exc:
        raise ValueError(f"DECIMAL_CONVERSION_ERROR:{text}") from exc
    if not dec.is_finite():
        raise ValueError(f"NON_FINITE_DECIMAL:{text}")
    if not allow_negative and dec < _Decimal("0"):
        raise ValueError(f"NEGATIVE_METRIC_FORBIDDEN:{text}")
    return dec.quantize(_Decimal(quant), rounding=_ROUND_HALF_UP)


def _parse_strict_bool_token(raw_val: Any) -> bool:
    """Strict boolean parser for mechanic sign-off; rejects unknown/blank values."""
    tok = str(raw_val if raw_val is not None else "").replace("\ufeff", "").strip().lower()
    if tok in ("true", "1", "yes", "y", "signed", "closed", "resolved", "complete", "completed"):
        return True
    if tok in ("false", "0", "no", "n", "unsigned", "open", "pending", "unresolved", "unclosed"):
        return False
    raise ValueError(f"AMBIGUOUS_SIGNOFF_TOKEN:{tok or 'EMPTY'}")


def _validate_iso_date_str(raw_val: Any) -> str:
    tok = str(raw_val if raw_val is not None else "").replace("\ufeff", "").strip()
    if not _STRICT_ISO_DATE_RE.fullmatch(tok):
        raise ValueError(f"INVALID_ISO_DATE:{tok or 'EMPTY'}")
    y, m, d = (int(p) for p in tok.split("-"))
    if not (1970 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31):
        raise ValueError(f"DATE_OUT_OF_RANGE:{tok}")
    return tok


def _sniff_xlsx_container(raw_bytes: bytes) -> tuple[bool, list[str], str | None]:
    """Safely check whether bytes are a valid OOXML .xlsx ZIP containing xl/ worksheets."""
    if len(raw_bytes) < 4 or not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return False, [], "NOT_ZIP_SIGNATURE"
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            names: list[str] = []
            for info in zf.infolist()[:512]:
                if info.is_dir():
                    continue
                if _is_zip_symlink(info):
                    return False, [], "ZIP_SYMLINK_FORBIDDEN"
                safe_n = validate_safe_inner_path(info.filename)
                names.append(safe_n)
            worksheets = sorted(n for n in names if n.startswith("xl/worksheets/") and n.endswith(".xml"))
            if "xl/workbook.xml" not in names and not worksheets:
                return False, names, "ZIP_NOT_OOXML_WORKBOOK"
            return True, worksheets, None
    except (zipfile.BadZipFile, CorpusIngestionError, OSError) as exc:
        return False, [], f"INVALID_XLSX_ZIP:{type(exc).__name__}"


def _build_route_envelope(
    *,
    filename: str,
    source_sha256: str,
    detected_format: str,
    route_target: str,
    status: str,
    delimiter: str | None,
    raw_headers: list[str],
    canonical_headers: list[str],
    normalized_records: list[dict[str, Any]],
    quarantined_records: list[dict[str, Any]],
    alerts: list[dict[str, Any]],
    schema_errors: list[str],
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    core: dict[str, Any] = {
        "schema": AUTO_GUESS_ROUTE_SCHEMA,
        "pipeline_stages": ["Input", "Sniffer", "Normalizer", "Quarantine"],
        "source_filename": filename,
        "source_sha256": source_sha256,
        "detected_format": detected_format,
        "route_target": route_target,
        "status": status,
        "delimiter": delimiter,
        "raw_headers": raw_headers,
        "canonical_headers": canonical_headers,
        "normalized_records": normalized_records,
        "quarantined_records": quarantined_records,
        "normalized_count": len(normalized_records),
        "quarantined_count": len(quarantined_records),
        "alert_count": len(alerts),
        "alerts": alerts,
        "schema_errors": schema_errors,
        "metadata": dict(metadata or {}),
        "unknown_equals_pass": False,
        "adapter_hooks": build_aegean_tokyo_adapter_hooks(),
        "governance_locks": _intake_shield_governance_locks(),
    }
    core["route_sha256"] = _canonical_sha256(core)
    return core


def auto_guess_and_route_drop(
    filename: str,
    raw_bytes: bytes,
    *,
    max_bytes: int = MAX_AUTO_GUESS_DROP_BYTES,
) -> dict[str, Any]:
    """Deterministic Embulk/Fluent-Bit-inspired auto-guess adapter router.

    Pipeline: ``Input -> Sniffer -> Normalizer -> Quarantine``.
    Classifies and normalizes:
      - ``SAMSARA_HOS_ELD_CSV`` (49 CFR Part 395 & approaching-overtime alerts)
      - ``SAMSARA_DVIR_CSV`` (49 CFR Part 396.11 unclosed safety defects)
      - ``SAMSARA_TELEMETRY_CSV`` (odometer miles & engine hours for PM checks)
      - ``LEGACY_EXCEL_XLSX`` (OOXML zip routed to formula forensics)
      - ``QUICKBOOKS_OPENINVOICE_CSV`` (delegates to ``normalize_tabular_contract_rows``)
    Unrecognized formats, malformed numeric fields, or missing keys quarantine
    cleanly without ever coercing invalid values to 0.
    """
    safe_name = str(filename or "drop.bin").replace("\\", "/").rsplit("/", 1)[-1][:128] or "drop.bin"
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise TypeError("raw_bytes must be bytes or bytearray")
    payload = bytes(raw_bytes)
    source_sha = hashlib.sha256(payload).hexdigest()

    if len(payload) > max_bytes:
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="UNKNOWN_OVERSIZED",
            route_target="quarantine",
            status="QUARANTINED_OVERSIZED_HOLD",
            delimiter=None,
            raw_headers=[],
            canonical_headers=[],
            normalized_records=[],
            quarantined_records=[
                {
                    "row_index": 0,
                    "source_filename": safe_name,
                    "reasons": [f"DROP_EXCEEDS_MAX_BYTES:{len(payload)}>{max_bytes}"],
                    "status": "QUARANTINED_HOLD",
                }
            ],
            alerts=[],
            schema_errors=["DROP_EXCEEDS_MAX_BYTES"],
        )

    if not payload:
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="UNKNOWN_UNRECOGNIZED",
            route_target="quarantine",
            status="QUARANTINED_UNKNOWN_FORMAT",
            delimiter=None,
            raw_headers=[],
            canonical_headers=[],
            normalized_records=[],
            quarantined_records=[
                {
                    "row_index": 0,
                    "source_filename": safe_name,
                    "reasons": ["EMPTY_DROP_PAYLOAD"],
                    "status": "QUARANTINED_HOLD",
                }
            ],
            alerts=[],
            schema_errors=["EMPTY_DROP_PAYLOAD"],
        )

    ext = Path(safe_name).suffix.lower()
    if payload.startswith((b"PK\x03\x04", b"PK\x05\x06")) or ext == ".xlsx":
        is_xlsx, ws_list, xlsx_err = _sniff_xlsx_container(payload)
        if is_xlsx:
            return _build_route_envelope(
                filename=safe_name,
                source_sha256=source_sha,
                detected_format="LEGACY_EXCEL_XLSX",
                route_target="audit_xlsx_formula_forensics",
                status="ROUTED_XLSX_FORENSICS",
                delimiter=None,
                raw_headers=[],
                canonical_headers=[],
                normalized_records=[
                    {
                        "source_filename": safe_name,
                        "source_sha256": source_sha,
                        "byte_size": len(payload),
                        "worksheet_xml_entries": ws_list,
                        "worksheet_count": len(ws_list),
                    }
                ],
                quarantined_records=[],
                alerts=[],
                schema_errors=[],
                metadata={"worksheet_xml_entries": ws_list, "byte_size": len(payload)},
            )
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="UNKNOWN_UNRECOGNIZED",
            route_target="quarantine",
            status="QUARANTINED_UNKNOWN_FORMAT",
            delimiter=None,
            raw_headers=[],
            canonical_headers=[],
            normalized_records=[],
            quarantined_records=[
                {
                    "row_index": 0,
                    "source_filename": safe_name,
                    "reasons": [xlsx_err or "INVALID_XLSX_CONTAINER"],
                    "status": "QUARANTINED_HOLD",
                }
            ],
            alerts=[],
            schema_errors=[xlsx_err or "INVALID_XLSX_CONTAINER"],
        )

    # Reject binary / non-UTF-8 payloads fail-closed
    if b"\x00" in payload[:4096]:
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="UNKNOWN_UNRECOGNIZED",
            route_target="quarantine",
            status="QUARANTINED_UNKNOWN_FORMAT",
            delimiter=None,
            raw_headers=[],
            canonical_headers=[],
            normalized_records=[],
            quarantined_records=[
                {
                    "row_index": 0,
                    "source_filename": safe_name,
                    "reasons": ["BINARY_PAYLOAD_REJECTED"],
                    "status": "QUARANTINED_HOLD",
                }
            ],
            alerts=[],
            schema_errors=["BINARY_PAYLOAD_REJECTED"],
        )

    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="UNKNOWN_UNRECOGNIZED",
            route_target="quarantine",
            status="QUARANTINED_UNKNOWN_FORMAT",
            delimiter=None,
            raw_headers=[],
            canonical_headers=[],
            normalized_records=[],
            quarantined_records=[
                {
                    "row_index": 0,
                    "source_filename": safe_name,
                    "reasons": ["NON_UTF8_TEXT_PAYLOAD"],
                    "status": "QUARANTINED_HOLD",
                }
            ],
            alerts=[],
            schema_errors=["NON_UTF8_TEXT_PAYLOAD"],
        )

    delimiter = _sniff_csv_delimiter(text)
    parsed_rows = list(_csv.reader(io.StringIO(text), delimiter=delimiter))
    if not parsed_rows:
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="UNKNOWN_UNRECOGNIZED",
            route_target="quarantine",
            status="QUARANTINED_UNKNOWN_FORMAT",
            delimiter=delimiter,
            raw_headers=[],
            canonical_headers=[],
            normalized_records=[],
            quarantined_records=[
                {
                    "row_index": 0,
                    "source_filename": safe_name,
                    "reasons": ["EMPTY_CSV_ROWS"],
                    "status": "QUARANTINED_HOLD",
                }
            ],
            alerts=[],
            schema_errors=["EMPTY_CSV_ROWS"],
        )

    raw_headers = [h.replace("\ufeff", "").strip() for h in parsed_rows[0]]
    sam_headers = [_SAMSARA_HEADER_ALIASES.get(_normalize_header_token(h), _normalize_header_token(h)) for h in raw_headers]
    sam_set = set(sam_headers) - {""}

    qb_headers = [
        DEFAULT_TABULAR_HEADER_ALIASES.get(_normalize_header_token(h), _normalize_header_token(h))
        for h in raw_headers
    ]
    qb_set = set(qb_headers) - {""}

    def _row_dict(raw_row: Sequence[str], canon: Sequence[str]) -> tuple[dict[str, str], list[str]]:
        errs: list[str] = []
        if len(raw_row) != len(raw_headers):
            errs.append(f"COLUMN_COUNT_DRIFT:expected={len(raw_headers)}:actual={len(raw_row)}")
        rd: dict[str, str] = {}
        for idx, ch in enumerate(canon):
            if not ch:
                continue
            val = raw_row[idx].replace("\ufeff", "").strip() if idx < len(raw_row) else ""
            rd[ch] = val
        return rd, errs

    # 1) Samsara HOS / ELD CSV
    hos_metrics = {"cycle_hours_remaining", "drive_hours_remaining", "shift_hours_remaining"}
    if "driver_id" in sam_set and bool(sam_set & hos_metrics):
        norm_rows: list[dict[str, Any]] = []
        quar_rows: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        schema_errs = [f"MISSING_REQUIRED_HEADER:{h}" for h in sorted(({"driver_id"} | hos_metrics) - sam_set)]

        for row_idx, raw_row in enumerate(parsed_rows[1:], start=2):
            if not any(cell.strip() for cell in raw_row):
                continue
            rd, reasons = _row_dict(raw_row, sam_headers)
            driver_id = rd.get("driver_id", "").strip()
            if not driver_id:
                reasons.append("MISSING_REQUIRED_FIELD:driver_id")
            parsed_hrs: dict[str, _Decimal] = {}
            for hfield in ("cycle_hours_remaining", "drive_hours_remaining", "shift_hours_remaining"):
                if hfield not in rd or not rd[hfield].strip():
                    reasons.append(f"MISSING_REQUIRED_FIELD:{hfield}")
                    continue
                try:
                    parsed_hrs[hfield] = _parse_exact_decimal_metric(rd[hfield], quant="0.01", allow_negative=True)
                except ValueError as exc:
                    reasons.append(f"INVALID_HOURS:{hfield}:{exc}")
            date_val = ""
            if rd.get("date", "").strip():
                try:
                    date_val = _validate_iso_date_str(rd["date"])
                except ValueError as exc:
                    reasons.append(str(exc))
            if reasons:
                quar_rows.append({"row_index": row_idx, "source_filename": safe_name, "reasons": reasons, "raw_row": rd, "status": "QUARANTINED_HOLD"})
                continue

            viol_raw = rd.get("violations", "").strip()
            has_viol = bool(viol_raw and viol_raw.lower() not in ("none", "0", "false", "no", "clean"))
            cyc = parsed_hrs["cycle_hours_remaining"]
            drv = parsed_hrs["drive_hours_remaining"]
            shf = parsed_hrs["shift_hours_remaining"]
            neg_viol = cyc < _Decimal("0.00") or drv < _Decimal("0.00") or shf < _Decimal("0.00")
            approaching = (not neg_viol) and (
                drv <= _Decimal("1.50") or shf <= _Decimal("2.00") or cyc <= _Decimal("8.00")
            )
            norm_rec = {
                "source_row_index": row_idx,
                "source_filename": safe_name,
                "driver_id": driver_id,
                "cycle_hours_remaining": str(cyc),
                "drive_hours_remaining": str(drv),
                "shift_hours_remaining": str(shf),
                "violations": viol_raw or "NONE",
                "log_date": date_val or "UNKNOWN",
                "part_395_violation": has_viol or neg_viol,
                "approaching_limit": approaching,
            }
            norm_rows.append(norm_rec)
            if has_viol or neg_viol:
                alerts.append(
                    {
                        "alert_id": f"HOS-395-{driver_id}-R{row_idx}",
                        "source": "SAMSARA_HOS_ELD",
                        "cfr_basis": "49 CFR Part 395",
                        "severity": "P0_BLOCKING_HOLD",
                        "subject_id": driver_id,
                        "status": "HOLD",
                        "summary": f"HOS violation/exceedance for {driver_id} (cycle={cyc}h, drive={drv}h, shift={shf}h, violations={viol_raw or 'NEGATIVE_HOURS'}).",
                    }
                )
            elif approaching:
                alerts.append(
                    {
                        "alert_id": f"HOS-OT-{driver_id}-R{row_idx}",
                        "source": "SAMSARA_HOS_ELD",
                        "cfr_basis": "49 CFR Part 395",
                        "severity": "P1_HIGH",
                        "subject_id": driver_id,
                        "status": "WARNING",
                        "summary": f"Driver {driver_id} approaching HOS/overtime limit (cycle={cyc}h, drive={drv}h, shift={shf}h).",
                    }
                )

        st = "QUARANTINED_ROWS_PRESENT" if (schema_errs or quar_rows) else ("NORMALIZED_WITH_ALERTS" if alerts else "NORMALIZED_CLEAN")
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="SAMSARA_HOS_ELD_CSV",
            route_target="dot_part_395_hos",
            status=st,
            delimiter=delimiter,
            raw_headers=raw_headers,
            canonical_headers=sam_headers,
            normalized_records=norm_rows,
            quarantined_records=quar_rows,
            alerts=alerts,
            schema_errors=schema_errs,
        )

    # 2) Samsara DVIR Defect CSV
    if "unit_id" in sam_set and "defect_type" in sam_set and "mechanic_signed_off" in sam_set:
        norm_rows = []
        quar_rows = []
        alerts = []
        req_dvir = {"unit_id", "defect_type", "mechanic_signed_off", "inspection_date"}
        schema_errs = [f"MISSING_REQUIRED_HEADER:{h}" for h in sorted(req_dvir - sam_set)]

        for row_idx, raw_row in enumerate(parsed_rows[1:], start=2):
            if not any(cell.strip() for cell in raw_row):
                continue
            rd, reasons = _row_dict(raw_row, sam_headers)
            uid = rd.get("unit_id", "").strip()
            defect = rd.get("defect_type", "").strip()
            if not uid:
                reasons.append("MISSING_REQUIRED_FIELD:unit_id")
            if not defect:
                reasons.append("MISSING_REQUIRED_FIELD:defect_type")
            signoff_bool: bool | None = None
            try:
                signoff_bool = _parse_strict_bool_token(rd.get("mechanic_signed_off", ""))
            except ValueError as exc:
                reasons.append(str(exc))
            insp_date = ""
            try:
                insp_date = _validate_iso_date_str(rd.get("inspection_date", ""))
            except ValueError as exc:
                reasons.append(str(exc))
            if reasons:
                quar_rows.append({"row_index": row_idx, "source_filename": safe_name, "reasons": reasons, "raw_row": rd, "status": "QUARANTINED_HOLD"})
                continue

            has_defect = defect.lower() not in ("none", "no_defect", "clean", "ok", "nil")
            unclosed = has_defect and (signoff_bool is False)
            norm_rows.append(
                {
                    "source_row_index": row_idx,
                    "source_filename": safe_name,
                    "unit_id": uid,
                    "defect_type": defect,
                    "mechanic_signed_off": bool(signoff_bool),
                    "inspection_date": insp_date,
                    "unclosed_defect_hold": unclosed,
                }
            )
            if unclosed:
                alerts.append(
                    {
                        "alert_id": f"DVIR-39611-{uid}-R{row_idx}",
                        "source": "SAMSARA_DVIR",
                        "cfr_basis": "49 CFR Part 396.11",
                        "severity": "P0_BLOCKING_HOLD",
                        "subject_id": uid,
                        "status": "HOLD",
                        "summary": f"Unclosed DVIR safety defect '{defect}' on {uid} ({insp_date}) lacks mechanic sign-off.",
                    }
                )

        st = "QUARANTINED_ROWS_PRESENT" if (schema_errs or quar_rows) else ("NORMALIZED_WITH_ALERTS" if alerts else "NORMALIZED_CLEAN")
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="SAMSARA_DVIR_CSV",
            route_target="dot_part_396_11_dvir",
            status=st,
            delimiter=delimiter,
            raw_headers=raw_headers,
            canonical_headers=sam_headers,
            normalized_records=norm_rows,
            quarantined_records=quar_rows,
            alerts=alerts,
            schema_errors=schema_errs,
        )

    # 3) Samsara Vehicle Odometer / Engine-Hours CSV
    if "unit_id" in sam_set and "odometer_miles" in sam_set and "engine_hours" in sam_set:
        norm_rows = []
        quar_rows = []
        alerts = []
        for row_idx, raw_row in enumerate(parsed_rows[1:], start=2):
            if not any(cell.strip() for cell in raw_row):
                continue
            rd, reasons = _row_dict(raw_row, sam_headers)
            uid = rd.get("unit_id", "").strip()
            if not uid:
                reasons.append("MISSING_REQUIRED_FIELD:unit_id")
            odo_val: _Decimal | None = None
            eng_val: _Decimal | None = None
            try:
                odo_val = _parse_exact_decimal_metric(rd.get("odometer_miles", ""), quant="0.1", allow_negative=False)
            except ValueError as exc:
                reasons.append(f"INVALID_ODOMETER:{exc}")
            try:
                eng_val = _parse_exact_decimal_metric(rd.get("engine_hours", ""), quant="0.01", allow_negative=False)
            except ValueError as exc:
                reasons.append(f"INVALID_ENGINE_HOURS:{exc}")
            rec_date = ""
            if rd.get("recorded_date", "").strip():
                try:
                    rec_date = _validate_iso_date_str(rd["recorded_date"])
                except ValueError as exc:
                    reasons.append(str(exc))
            if reasons:
                quar_rows.append({"row_index": row_idx, "source_filename": safe_name, "reasons": reasons, "raw_row": rd, "status": "QUARANTINED_HOLD"})
                continue

            mm_ref = rd.get("make_model", "").strip()
            if not mm_ref:
                mm_parts = [rd.get("make", "").strip(), rd.get("model", "").strip()]
                mm_ref = " ".join(p for p in mm_parts if p) or "UNKNOWN"
            norm_rows.append(
                {
                    "source_row_index": row_idx,
                    "source_filename": safe_name,
                    "unit_id": uid,
                    "make_model_ref": mm_ref,
                    "odometer_miles": str(odo_val),
                    "engine_hours": str(eng_val),
                    "recorded_date": rec_date or "UNKNOWN",
                }
            )

        st = "QUARANTINED_ROWS_PRESENT" if quar_rows else "NORMALIZED_CLEAN"
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="SAMSARA_TELEMETRY_CSV",
            route_target="obsidian_equipment_pm",
            status=st,
            delimiter=delimiter,
            raw_headers=raw_headers,
            canonical_headers=sam_headers,
            normalized_records=norm_rows,
            quarantined_records=quar_rows,
            alerts=alerts,
            schema_errors=[],
        )

    # 4) QuickBooks / OpenInvoice CSV
    if {"record_id", "amount_usd", "date"}.issubset(qb_set):
        tab_res = normalize_tabular_contract_rows(payload, source_name=safe_name)
        return _build_route_envelope(
            filename=safe_name,
            source_sha256=source_sha,
            detected_format="QUICKBOOKS_OPENINVOICE_CSV",
            route_target="tabular_financial_recon",
            status=tab_res["status"],
            delimiter=tab_res["delimiter"],
            raw_headers=tab_res["raw_headers"],
            canonical_headers=tab_res["canonical_headers"],
            normalized_records=tab_res["normalized_rows"],
            quarantined_records=tab_res["quarantined_rows"],
            alerts=[],
            schema_errors=tab_res["schema_errors"],
            metadata={
                "total_normalized_amount_usd": tab_res["total_normalized_amount_usd"],
                "total_normalized_amount_cents": tab_res["total_normalized_amount_cents"],
                "tabular_report_sha256": tab_res["report_sha256"],
            },
        )

    # 5) Unrecognized format -> fail-closed quarantine
    return _build_route_envelope(
        filename=safe_name,
        source_sha256=source_sha,
        detected_format="UNKNOWN_UNRECOGNIZED",
        route_target="quarantine",
        status="QUARANTINED_UNKNOWN_FORMAT",
        delimiter=delimiter,
        raw_headers=raw_headers,
        canonical_headers=sam_headers,
        normalized_records=[],
        quarantined_records=[
            {
                "row_index": 0,
                "source_filename": safe_name,
                "reasons": ["UNRECOGNIZED_HEADERS_OR_FORMAT"],
                "raw_headers": raw_headers,
                "status": "QUARANTINED_HOLD",
            }
        ],
        alerts=[],
        schema_errors=["UNRECOGNIZED_HEADERS_OR_FORMAT"],
    )
