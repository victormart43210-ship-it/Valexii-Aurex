"""Standalone loopback-only HTTP server for the VALEXII / DISPATER 3D surface visualizer.

Serves:
- GET  /                                                              -> offline Canvas2D orthographic viewport (zero CDN deps)
- GET  /api/scene?dataset=mesa_october|mesa_revised                   -> live 3D mechanical scene graph JSON
- GET  /api/health                                                    -> loopback readiness & governance lock receipt
- GET  /api/report/reconstruction-packet?dataset=...&format=json|markdown -> SHA-256 sealed owner audit packet
- POST /api/intake/csv                                                -> ephemeral read-only CSV snapshot intake (max 1 MiB)
- POST /api/intake/rea-sniff                                          -> read-only REA draft & shadow preview (zero state mutation)
- POST /api/intake/load-synthetic-pack                                -> load SYNTHETIC_DEMO CSV pack into ephemeral memory
- POST /api/intake/reset                                              -> clear ephemeral CSV snapshots back to .xlsx baseline

Bound strictly to 127.0.0.1. PRODUCTION=HOLD | FINANCIAL_AUTHORITY=NONE |
COMPLIANCE_AUTHORITY=NONE | PERMITTED_EFFECT=NONE.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import secrets
import socket
import threading
import time
from collections import deque
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from aurex.audit_oss_capabilities import (
    ALLOWED_CAPABILITY_IDS,
    DEFAULT_SEALED_DIR as DEFAULT_CAPABILITY_DIR,
    load_sealed_capability_detail,
    load_sealed_capability_status,
)
from aurex.audit_rea_registry import build_registry as build_rea_registry, inspect_authorized as inspect_rea_authorized
from aurex.dispater_ingest import IngestError
from aurex.emet_store import EmetStoreError
from aurex.intake_rea_draft import MAX_SAMPLE_ROWS, sniff_unknown_csv
from aurex.surface_xaeli_adapter import (
    PAID_FALLBACK as XAELI_PAID_FALLBACK,
    XaeliAdapterError,
    XaeliModelAdapter,
)
try:
    from aurex.surface_xaeli_context import (
        MAX_QUESTION_CHARS as XAELI_MAX_QUESTION_CHARS,
        build_xaeli_prompt,
        resolve_scene_context,
        validate_xaeli_response,
    )
except ModuleNotFoundError:  # pragma: no cover - stdlib-only sandbox fallback
    XAELI_MAX_QUESTION_CHARS = 2_000

    def _xaeli_context_unavailable(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("surface_xaeli_context unavailable (missing optional workbook dependency)")

    build_xaeli_prompt = _xaeli_context_unavailable  # type: ignore[assignment]
    resolve_scene_context = _xaeli_context_unavailable  # type: ignore[assignment]
    validate_xaeli_response = _xaeli_context_unavailable  # type: ignore[assignment]
from aurex.sax_os_rea_engine import (
    ALLOWED_LENSES as SAX_OS_ALLOWED_LENSES,
    ALLOWED_REA_SCENARIOS,
    build_sax_os_rea_scene,
    build_sax_os_scenario_scene,
    build_sax_os_self_rea_scene,
    resolve_rea_scenario_paths,
)
from aurex.intake_reconstruction import (
    CSV_CONTRACTS,
    DEFAULT_SYNTHETIC_AS_OF_DATE,
    MAX_CSV_PAYLOAD_BYTES,
    build_reconstruction_packet,
    canonical_digest,
    load_synthetic_csv_pack,
    neutralize_formula_text,
    parse_csv_snapshot,
    parse_explicit_as_of_date,
    sha256_bytes,
)
try:
    from aurex.surface_visual import (
        ALLOWED_DATASETS,
        ALLOWED_SCENARIOS,
        DISPATER_SCENARIOS,
        load_live_scene,
        load_scenario_scene,
        summarize_rea_pathway_graph,
    )
except ModuleNotFoundError:  # pragma: no cover - stdlib-only sandbox fallback
    ALLOWED_DATASETS = {
        "mesa_october": "mesa_october.xlsx",
        "mesa_revised": "mesa_revised.xlsx",
    }
    DISPATER_SCENARIOS = frozenset({"permian_iron_hold", "hostile_intake_quarantine"})
    ALLOWED_SCENARIOS = {
        "permian_iron_hold": {"lens": "dispater"},
        "hostile_intake_quarantine": {"lens": "dispater"},
        "oss_rea_adaptation": {"lens": "generic"},
        "medaurus_containment": {"lens": "medaurus"},
    }

    def _surface_visual_unavailable(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("surface_visual workbook engine unavailable (openpyxl/pypdf absent)")

    load_live_scene = _surface_visual_unavailable  # type: ignore[assignment]
    load_scenario_scene = _surface_visual_unavailable  # type: ignore[assignment]

    def summarize_rea_pathway_graph(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"pool_count": 0, "reaction_count": 0, "inhibitor_count": 0, "distinct_inhibitors": []}

ROOT = Path(__file__).resolve().parents[1]
HTML_PATH = ROOT / "demo" / "dispater_surface_visual.html"
TEARDOWN_HTML_PATH = ROOT / "demo" / "sax_os_3d_teardown.html"
LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 8788
MAX_POST_BODY_BYTES = MAX_CSV_PAYLOAD_BYTES  # 1 MiB strict limit

_CSP = (
    "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
    "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_CSP_LOCAL_VENDOR = (
    "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline' 'self'; "
    "script-src 'unsafe-inline' 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_API_CSP = "default-src 'none'; frame-ancestors 'none'"
_MD_CSP = "default-src 'none'; sandbox; frame-ancestors 'none'"
_OPTIONAL_JS_MANIFEST_DEFAULT = ROOT / "docs" / "surface" / "OPTIONAL_JS_MANIFEST.json"
_DISPATER_WEB_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.(?:js|mjs)$")
_VENDOR_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.(?:js|mjs|css)$")
_DISPATER_WEB_ALLOWLIST: frozenset[str] = frozenset(
    {
        "scene-contract.mjs",
        "imperium-graph-engine.mjs",
        "renderer-adapter.mjs",
    }
)
_HANDLER_SOCKET_TIMEOUT_SECONDS = 15.0
_MAX_DISPATER_WEB_BYTES = 262_144
_GET_ONLY_ROUTES: frozenset[str] = frozenset(
    {
        "/",
        "/favicon.ico",
        "/sax-os-3d-teardown",
        "/api/health",
        "/api/scene",
        "/api/sax-os/rea-scene",
        "/api/sax-os/self-rea",
        "/api/sax-os/capabilities",
        "/api/imperium/continuity-summary",
        "/api/imperium/ghidra-summary",
        "/api/imperium/otel-summary",
        "/api/imperium/sarif-summary",
        "/api/imperium/assurance-summary",
        "/api/imperium/med-convergence",
        "/api/imperium/model-intelligence",
        "/api/imperium/business-reconstruction",
        "/api/imperium/mind-map",
        "/api/imperium/historical-replay",
        "/api/imperium/predictive-amelioration",
        "/api/imperium/graph-projection",
        "/api/imperium/visual-scales",
        "/api/imperium/scene-contract",
        "/api/imperium/obsidian-mirror-export",
        "/api/imperium/leakage-discovery",
        "/api/imperium/explain-workbench",
        "/api/imperium/dot-equipment-readiness",
        "/api/imperium/process-mining",
        "/api/imperium/enterprise-shield",
        "/api/imperium/samsara-excel-forensics",
        "/api/imperium/adaptive-morphology",
        "/api/imperium/reana-telemetry",
        "/api/imperium/nordic-med-xai",
        "/api/imperium/edge-bundle-city",
        "/api/imperium/self-rea-vortex",
        "/api/imperium/latam-research-bridge",
        "/api/imperium/ai-integration-bridge",
        "/api/imperium/iron-vault-rescue",
        "/api/imperium/canada-singapore-bridge",
        "/api/imperium/visual-routing",
        "/api/imperium/unified-workspace",
        "/api/knowledge/retrieve",
        "/api/audit/amelioration-chart",
        "/api/report/reconstruction-packet",
    }
)
_POST_ONLY_ROUTES: frozenset[str] = frozenset(
    {
        "/api/intake/reset",
        "/api/intake/load-synthetic-pack",
        "/api/intake/rea-sniff",
        "/api/intake/csv",
    }
)
_XAELI_GET_ROUTES: frozenset[str] = frozenset(
    {
        "/api/xaeli/status",
        "/api/xaeli/rea-registry",
        "/api/xaeli/retrieve",
    }
)
_XAELI_POST_ROUTES: frozenset[str] = frozenset(
    {
        "/api/xaeli/model/action",
        "/api/xaeli/ask",
        "/api/xaeli/cancel",
        "/api/xaeli/rea/inspect",
    }
)
MAX_XAELI_POST_BYTES = 65_536
XAELI_RATE_LIMIT_MAX_REQUESTS = 20
XAELI_RATE_LIMIT_WINDOW_SECONDS = 60.0


def _has_traversal_token(raw: str) -> bool:
    """Reject literal and percent-encoded path traversal markers fail-closed."""
    lowered = str(raw or "").lower()
    decoded = unquote(lowered)
    for candidate in (lowered, decoded):
        if ".." in candidate or "\x00" in candidate or "\\" in candidate:
            return True
    return False


def _sanitize_upload_filename(raw_name: str, fallback: str) -> str:
    cleaned = str(raw_name or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in cleaned if ch.isprintable() and ch not in "\r\n\t\"';").strip()
    return (cleaned or fallback)[:128]


def attach_rea_pathway_graph_summary(
    packet: Mapping[str, Any],
    scene: Mapping[str, Any],
) -> dict[str, Any]:
    """Attach deterministic rea_pathway_graph_summary and re-seal packet_sha256."""
    rea_summary = summarize_rea_pathway_graph(scene.get("rea_pathway_graph"))
    packet_core: dict[str, Any] = {
        k: v for k, v in packet.items() if k not in ("packet_sha256", "markdown")
    }
    packet_core["rea_pathway_graph_summary"] = rea_summary

    has_markdown = "markdown" in packet and isinstance(packet["markdown"], str)
    updated_md_body: str | None = None
    if has_markdown:
        raw_md = str(packet["markdown"])
        footer_marker = "\n---\n- **Packet SHA-256**:"
        if footer_marker in raw_md:
            md_body = raw_md.split(footer_marker, 1)[0]
        else:
            md_body = raw_md
        if not md_body.endswith("\n"):
            md_body += "\n"
        inhibitors_text = ", ".join(rea_summary["distinct_inhibitors"]) or "NONE"
        safe_inhibitors = (
            neutralize_formula_text(inhibitors_text)
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace("|", "\\|")
        )
        updated_md_body = (
            md_body
            + f"- **REA Pathways**: Pools={int(rea_summary['pool_count'])} · "
            + f"Reactions={int(rea_summary['reaction_count'])} · "
            + f"Inhibitors={int(rea_summary['inhibitor_count'])} (`{safe_inhibitors}`)\n"
        )
        packet_core["markdown_body_sha256"] = sha256_bytes(updated_md_body.encode("utf-8"))

    packet_sha256 = canonical_digest(packet_core)
    sealed: dict[str, Any] = {
        **packet_core,
        "packet_sha256": packet_sha256,
    }
    if updated_md_body is not None:
        sealed["markdown"] = (
            updated_md_body
            + "\n---\n"
            + f"- **Packet SHA-256**: `{packet_sha256}`\n"
            + f"- **Markdown Body SHA-256**: `{packet_core['markdown_body_sha256']}`\n"
        )
    return sealed


class _EphemeralCSVSessionStore:
    """In-memory ephemeral CSV snapshot store (never writes to disk or repo)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snapshots: dict[str, dict[str, Any]] = {}

    def put(self, contract_kind: str, parsed_snapshot: dict[str, Any]) -> list[str]:
        with self._lock:
            self._snapshots[contract_kind] = parsed_snapshot
            return sorted(self._snapshots.keys())

    def replace_all(self, snapshots: list[dict[str, Any]]) -> list[str]:
        with self._lock:
            self._snapshots = {str(s["contract_kind"]): s for s in snapshots}
            return sorted(self._snapshots.keys())

    def list_snapshots(self) -> list[dict[str, Any]]:
        with self._lock:
            return [self._snapshots[k] for k in sorted(self._snapshots.keys())]

    def active_kinds(self) -> list[str]:
        with self._lock:
            return sorted(self._snapshots.keys())

    def reset(self) -> None:
        with self._lock:
            self._snapshots.clear()


def _load_verified_vendor_allowlist(
    vendor_dir: Path | None,
    manifest_path: Path,
) -> dict[str, dict[str, Any]]:
    """Build allowlist of explicitly enabled, SHA-256-verified local JS/MJS/CSS files.

    Includes /vendor/redux-toolkit.umd.min.js (@reduxjs/toolkit 1.9.7, MIT) strictly
    via manifest SHA-256 + byte-size + non-symlink validation.
    """
    if vendor_dir is None or not vendor_dir.is_dir() or not manifest_path.is_file():
        return {}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(manifest, dict) or manifest.get("cdn_allowed") is not False:
        return {}
    entries = manifest.get("entries")
    if not isinstance(entries, list):
        return {}
    resolved_root = vendor_dir.resolve()
    allowlist: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("enabled") is not True:
            continue
        fname = entry.get("filename")
        expected_sha = entry.get("sha256")
        max_bytes = entry.get("max_bytes", 1_048_576)
        if (
            not isinstance(fname, str)
            or _VENDOR_FILENAME_RE.fullmatch(fname) is None
            or not isinstance(expected_sha, str)
            or len(expected_sha) != 64
            or isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or max_bytes <= 0
        ):
            continue
        candidate = resolved_root / fname
        if candidate.is_symlink() or not candidate.is_file():
            continue
        if candidate.resolve().parent != resolved_root:
            continue
        allowlist[fname] = {
            "path": candidate,
            "sha256": expected_sha.lower(),
            "max_bytes": max_bytes,
            "spdx_license": str(entry.get("spdx_license", "UNKNOWN")),
        }
    return allowlist


_CLIENT_DISCONNECT_ERRORS = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


class LoopbackThreadingHTTPServer(ThreadingHTTPServer):
    """Loopback-only ThreadingHTTPServer with clean daemon thread shutdown."""

    allow_reuse_address = True
    daemon_threads = True


def _write_response_bytes(wfile: Any, body: bytes) -> bool:
    """Write response bytes; return False cleanly when peer disconnects mid-send."""
    try:
        wfile.write(body)
        wfile.flush()
        return True
    except _CLIENT_DISCONNECT_ERRORS:
        return False


def _send_headers_safe(handler: BaseHTTPRequestHandler) -> bool:
    try:
        handler.end_headers()
        return True
    except _CLIENT_DISCONNECT_ERRORS:
        handler.close_connection = True
        return False


def make_visual_handler(
    html_path: Path = HTML_PATH,
    session_store: _EphemeralCSVSessionStore | None = None,
    emet_db_path: Path | None = None,
    target_root: Path = ROOT,
    teardown_html_path: Path = TEARDOWN_HTML_PATH,
    rea_manifest_paths: Sequence[str | Path] | None = None,
    xaeli_adapter: XaeliModelAdapter | None = None,
    capability_dir: Path = DEFAULT_CAPABILITY_DIR,
    vendor_dir: Path | None = None,
    vendor_manifest_path: Path = _OPTIONAL_JS_MANIFEST_DEFAULT,
    continuity_summary_path: Path | None = None,
    otel_collector: Any | None = None,
    otel_projection_path: Path | None = None,
    otel_scope_id: str | None = None,
    operation_receipt: Mapping[str, Any] | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Create a loopback-locked request handler for the surface visualizer."""
    store = session_store if session_store is not None else _EphemeralCSVSessionStore()
    adapter = xaeli_adapter if xaeli_adapter is not None else XaeliModelAdapter.from_env()
    vendor_allowlist = _load_verified_vendor_allowlist(vendor_dir, vendor_manifest_path)
    active_csp = _CSP_LOCAL_VENDOR if vendor_allowlist else _CSP
    csp_profile = "LOCAL_VENDOR_SELF" if vendor_allowlist else "DEFAULT_INLINE_ONLY"
    xaeli_csrf_token = secrets.token_urlsafe(32)
    xaeli_rate_lock = threading.Lock()
    xaeli_ask_timestamps: deque[float] = deque()
    scoped_rea_lock = threading.Lock()
    scoped_rea_cache: dict[str, Any] = {"key": None, "report": None}
    full_rea_lock = threading.Lock()
    full_rea_cache: dict[str, Any] = {"key": None, "report": None}

    def _get_cached_full_self_rea() -> dict[str, Any]:
        """Cache full 172/172 Self-REA report per server instance keyed on stat signature."""
        from aurex.audit_self_rea_scanner import run_full_system_self_rea

        resolved_root = target_root.resolve()
        stat_sig: list[tuple[str, int, int]] = []
        aurex_dir = resolved_root / "aurex"
        if aurex_dir.is_dir():
            for p in sorted(aurex_dir.rglob("*.py")):
                if p.is_symlink() or not p.is_file() or "__pycache__" in p.parts:
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                stat_sig.append((p.relative_to(resolved_root).as_posix(), st.st_size, st.st_mtime_ns))
        html_file = resolved_root / "demo" / "dispater_surface_visual.html"
        if html_file.is_file() and not html_file.is_symlink():
            try:
                st = html_file.stat()
                stat_sig.append(("demo/dispater_surface_visual.html", st.st_size, st.st_mtime_ns))
            except OSError:
                pass
        key = tuple(stat_sig)
        with full_rea_lock:
            if full_rea_cache["key"] == key and full_rea_cache["report"] is not None:
                return dict(full_rea_cache["report"])
        report = run_full_system_self_rea(resolved_root)
        with full_rea_lock:
            full_rea_cache["key"] = key
            full_rea_cache["report"] = report
        return dict(report)

    def _get_cached_scoped_report() -> dict[str, Any]:
        """Cache scoped Self-REA report per server instance, keyed on exact file mtime/size stat vector."""
        from aurex.audit_self_rea_scanner import run_scoped_self_rea_audit

        resolved_root = target_root.resolve()
        stat_sig: list[tuple[str, int, int]] = []
        for sub in ("aurex", "tests", "scripts", "demo", "dispater-web"):
            d = resolved_root / sub
            if not d.is_dir():
                continue
            for p in sorted(d.rglob("*")):
                if p.is_symlink() or not p.is_file():
                    continue
                if any(part in ("__pycache__", ".pytest_cache", "node_modules") for part in p.parts):
                    continue
                if p.suffix.lower() not in (".py", ".js", ".mjs", ".ts", ".tsx", ".html", ".css"):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                stat_sig.append((p.relative_to(resolved_root).as_posix(), st.st_size, st.st_mtime_ns))
        key = tuple(stat_sig)
        with scoped_rea_lock:
            if scoped_rea_cache["key"] == key and scoped_rea_cache["report"] is not None:
                return dict(scoped_rea_cache["report"])
        report = {k: v for k, v in run_scoped_self_rea_audit(resolved_root).items() if k != "runtime_famix_mse"}
        with scoped_rea_lock:
            scoped_rea_cache["key"] = key
            scoped_rea_cache["report"] = report
        return dict(report)

    def _xaeli_rate_allow() -> bool:
        now = time.monotonic()
        with xaeli_rate_lock:
            while xaeli_ask_timestamps and now - xaeli_ask_timestamps[0] > XAELI_RATE_LIMIT_WINDOW_SECONDS:
                xaeli_ask_timestamps.popleft()
            if len(xaeli_ask_timestamps) >= XAELI_RATE_LIMIT_MAX_REQUESTS:
                return False
            xaeli_ask_timestamps.append(now)
            return True
    manifest_registry: dict[str, Path] = {}
    if rea_manifest_paths:
        for raw_mpath in sorted((Path(p) for p in rea_manifest_paths), key=lambda p: (p.name, str(p))):
            resolved = raw_mpath.resolve()
            manifest_registry[resolved.name] = resolved

    def _select_rea_manifests(
        query: Mapping[str, list[str]],
    ) -> tuple[list[Path] | None, str | None]:
        bundle_vals = query.get("rea_bundle")
        if bundle_vals is None:
            if not manifest_registry:
                return None, None
            return [manifest_registry[k] for k in sorted(manifest_registry.keys())], None
        selected: list[Path] = []
        seen: set[str] = set()
        for raw_val in bundle_vals:
            cleaned = str(raw_val or "").strip()
            if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
                return None, "Invalid rea_bundle parameter"
            if cleaned not in manifest_registry:
                return (
                    None,
                    f"Unknown rea_bundle: {cleaned}",
                )
            if cleaned not in seen:
                seen.add(cleaned)
                selected.append(manifest_registry[cleaned])
        selected.sort(key=lambda p: p.name)
        return selected, None

    class SurfaceVisualHandler(BaseHTTPRequestHandler):
        server_version = "VALEXII-DISPATER-SurfaceVisual/0.4"
        timeout = _HANDLER_SOCKET_TIMEOUT_SECONDS

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            if os.environ.get("DISPATER_VISUAL_QUIET") == "1":
                return
            super().log_message(format, *args)

        def _local_port(self) -> int:
            return cast(ThreadingHTTPServer, self.server).server_port

        def _valid_loopback_host(self) -> bool:
            port = self._local_port()
            host = (self.headers.get("Host") or "").strip().lower()
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _valid_loopback_origin(self) -> bool:
            port = self._local_port()
            allowed_origins = (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin and origin not in allowed_origins:
                return False
            referer = (self.headers.get("Referer") or "").strip().lower()
            if referer and not any(
                referer == orig or referer.startswith(orig + "/") for orig in allowed_origins
            ):
                return False
            return True

        def _read_bounded_body(self) -> tuple[bytes | None, int | None, str | None]:
            if self.headers.get("Transfer-Encoding"):
                return None, 411, "Transfer-Encoding is not supported; supply Content-Length"
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                return b"", None, None
            try:
                content_length = int(raw_len)
            except ValueError:
                return None, 400, "Invalid Content-Length header"
            if content_length < 0:
                return None, 400, "Negative Content-Length header"
            if content_length > MAX_POST_BODY_BYTES:
                return None, 413, f"Payload exceeds {MAX_POST_BODY_BYTES} byte limit (1 MiB)"
            data = self.rfile.read(content_length)
            if len(data) > MAX_POST_BODY_BYTES:
                return None, 413, f"Payload exceeds {MAX_POST_BODY_BYTES} byte limit (1 MiB)"
            return data, None, None

        def handle_one_request(self) -> None:  # pragma: no cover - defensive disconnect guard
            try:
                super().handle_one_request()
            except _CLIENT_DISCONNECT_ERRORS:
                self.close_connection = True

        def _graceful_drain_on_reject(self) -> None:
            """RFC 7230 §6.6 bounded tear-down so clients read 413 without TCP RST."""
            self.close_connection = True
            try:
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(0.2)
                drained = 0
                deadline = time.monotonic() + 0.25
                max_drain = MAX_POST_BODY_BYTES * 2
                while drained < max_drain and time.monotonic() < deadline:
                    chunk = self.connection.recv(65536)
                    if not chunk:
                        break
                    drained += len(chunk)
            except OSError:
                pass

        def _send_json(
            self,
            code: int,
            payload: object,
            *,
            close_after: bool = False,
            allow_header: str | None = None,
        ) -> None:
            body = json.dumps(payload, sort_keys=True, allow_nan=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", _API_CSP)
            self.send_header("X-Payload-SHA256", sha256_bytes(body))
            if allow_header is not None:
                self.send_header("Allow", allow_header)
            if close_after:
                self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(body)))
            if not _send_headers_safe(self):
                return
            if not _write_response_bytes(self.wfile, body):
                self.close_connection = True
                return
            if close_after:
                self._graceful_drain_on_reject()

        def _reject_unsupported_method(self, method_name: str) -> None:
            if not self._valid_loopback_host():
                self._send_json(403, {"error": "invalid loopback host"})
                return
            if not self._valid_loopback_origin():
                self._send_json(403, {"error": "invalid loopback origin"})
                return
            route = urlsplit(self.path).path
            if (
                route in _GET_ONLY_ROUTES
                or route in _XAELI_GET_ROUTES
                or route.startswith("/api/sax-os/capabilities/")
                or route.startswith("/vendor/")
                or route.startswith("/dispater-web/")
            ):
                self._send_json(
                    405,
                    {"error": f"Method {method_name} not allowed on GET-only route", "allowed_methods": ["GET"]},
                    allow_header="GET",
                )
                return
            if route in _POST_ONLY_ROUTES or route in _XAELI_POST_ROUTES:
                self._send_json(
                    405,
                    {"error": f"Method {method_name} not allowed", "allowed_methods": ["POST"]},
                    allow_header="POST",
                )
                return
            self._send_json(404, {"error": "not found"})

        def do_PUT(self) -> None:
            self._reject_unsupported_method("PUT")

        def do_DELETE(self) -> None:
            self._reject_unsupported_method("DELETE")

        def do_PATCH(self) -> None:
            self._reject_unsupported_method("PATCH")

        def do_OPTIONS(self) -> None:
            self._reject_unsupported_method("OPTIONS")

        def do_HEAD(self) -> None:
            self._reject_unsupported_method("HEAD")

        def _send_markdown(self, code: int, markdown_text: str, *, dataset: str, packet_sha256: str) -> None:
            body = markdown_text.encode("utf-8")
            safe_ds = "".join(ch for ch in dataset if ch.isalnum() or ch == "_") or "dataset"
            self.send_response(code)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", _MD_CSP)
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="dispater_{safe_ds}_audit_packet.md"',
            )
            self.send_header("X-Packet-SHA256", packet_sha256)
            self.send_header("Content-Length", str(len(body)))
            if not _send_headers_safe(self):
                return
            if not _write_response_bytes(self.wfile, body):
                self.close_connection = True

        def do_GET(self) -> None:
            if not self._valid_loopback_host():
                self._send_json(403, {"error": "invalid loopback host"})
                return

            parsed = urlsplit(self.path)
            route = parsed.path

            if route == "/favicon.ico":
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", "0")
                _send_headers_safe(self)
                return

            if route == "/":
                body = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", active_csp)
                self.send_header("Content-Length", str(len(body)))
                if _send_headers_safe(self) and not _write_response_bytes(self.wfile, body):
                    self.close_connection = True
                return

            if route == "/sax-os-3d-teardown":
                if not teardown_html_path.exists():
                    self._send_json(404, {"error": "3D teardown viewer not found"})
                    return
                body = teardown_html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", active_csp)
                self.send_header("Content-Length", str(len(body)))
                if _send_headers_safe(self) and not _write_response_bytes(self.wfile, body):
                    self.close_connection = True
                return

            if route == "/api/xaeli/status":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                payload = adapter.status()
                payload["csrf_token"] = xaeli_csrf_token
                payload["schema"] = "valexii.xaeli.status.v1"
                self._send_json(200, payload)
                return

            if route == "/api/xaeli/rea-registry":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                self._send_json(200, build_rea_registry())
                return

            if route == "/api/xaeli/retrieve":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                q_vals = query.get("q")
                if q_vals is None or len(q_vals) != 1 or not q_vals[0].strip():
                    self._send_json(400, {"error": "Provide a single non-empty q query parameter"})
                    return
                ds_vals = query.get("dataset")
                ds_arg: str | None = None
                if ds_vals is not None:
                    if len(ds_vals) != 1 or not ds_vals[0].strip():
                        self._send_json(400, {"error": "Provide a single dataset parameter"})
                        return
                    ds_arg = ds_vals[0].strip()
                    if _has_traversal_token(ds_arg) or "/" in ds_arg:
                        self._send_json(400, {"error": "Invalid dataset parameter"})
                        return
                from aurex.surface_visual_projection import answer_deterministic_xaeli_query

                try:
                    result = answer_deterministic_xaeli_query(
                        q_vals[0],
                        target_root=target_root,
                        dataset=ds_arg,
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                self._send_json(200, result)
                return

            if route == "/api/knowledge/retrieve":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                q_vals = query.get("q")
                if q_vals is None or len(q_vals) != 1 or not q_vals[0].strip():
                    self._send_json(400, {"error": "Provide a single non-empty q query parameter"})
                    return
                tenant_val = (query.get("tenant") or ["default"])[0].strip()
                scope_val = (query.get("scope") or ["default"])[0].strip()
                if _has_traversal_token(tenant_val) or _has_traversal_token(scope_val):
                    self._send_json(400, {"error": "Invalid tenant or scope parameter"})
                    return
                from aurex.database import DEFAULT_DB_PATH
                from aurex.gate_knowledge_convergence import (
                    KnowledgeConvergenceError,
                    answer_xaeli_knowledge_query,
                )

                db_file = Path(DEFAULT_DB_PATH)
                if not db_file.is_file():
                    self._send_json(
                        200,
                        {
                            "schema": "valexii.surface.xaeli_knowledge_answer.v1",
                            "query": q_vals[0].strip()[:512],
                            "status": "ABSTAIN",
                            "tier2_memory_status": "HOLD_UNAVAILABLE_CONTRACT",
                            "model_inference": "HOLD",
                            "financial_authority": "NONE",
                            "ghost_financial_delta_usd": "0.00",
                            "read_only": True,
                            "now": "No durable System Knowledge store initialized yet (read-only ABSTAIN).",
                            "changed": [],
                            "next": "Run governed Brain Trust cycle and independent qualification.",
                            "why": "GET /api/knowledge/retrieve never creates or mutates durable state.",
                            "proof": [],
                        },
                    )
                    return
                try:
                    ans = answer_xaeli_knowledge_query(
                        str(db_file),
                        query=q_vals[0],
                        tenant_id=tenant_val,
                        scope=scope_val,
                        authorized_scopes=(scope_val,),
                    )
                except KnowledgeConvergenceError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                self._send_json(200, ans)
                return

            if route in _XAELI_POST_ROUTES or route in _POST_ONLY_ROUTES:
                self._send_json(
                    405,
                    {"error": "Method GET not allowed on POST-only route", "allowed_methods": ["POST"]},
                    allow_header="POST",
                )
                return

            if route == "/api/health":
                self._send_json(
                    200,
                    {
                        "product": "DISPATER",
                        "layer": "surface",
                        "status": "ADVISORY_ONLY",
                        "production": "HOLD",
                        "independent_acceptance": "HOLD",
                        "financial_authority": "NONE",
                        "compliance_authority": "NONE",
                        "permitted_effect": "NONE",
                        "live_inference": "HOLD",
                        "mnemosyne_tier2": "LOCKED",
                        "renderer": (
                            "THREEJS_WEBGL"
                            if "three.module.min.js" in vendor_allowlist
                            else "CANVAS2D_ORTHOGRAPHIC"
                        ),
                        "threejs_webgl_implemented": "three.module.min.js" in vendor_allowlist,
                        "optional_vendor_js_active": bool(vendor_allowlist),
                        "csp_profile": csp_profile,
                        "datasets": sorted(ALLOWED_DATASETS.keys()),
                        "scenarios": sorted(ALLOWED_SCENARIOS.keys()),
                        "csv_contract_kinds": sorted(CSV_CONTRACTS.keys()),
                        "ephemeral_csv_snapshots_loaded": len(store.active_kinds()),
                        "active_csv_snapshot_kinds": store.active_kinds(),
                    },
                )
                return

            if route == "/api/scene":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                scenario_vals = query.get("scenario")
                if scenario_vals is not None:
                    if len(scenario_vals) != 1 or not scenario_vals[0]:
                        self._send_json(
                            400,
                            {
                                "error": "Provide a single scenario query parameter",
                                "allowed": sorted(DISPATER_SCENARIOS),
                            },
                        )
                        return
                    scenario_id = scenario_vals[0].strip()
                    if (
                        "/" in scenario_id
                        or "\\" in scenario_id
                        or ".." in scenario_id
                        or scenario_id not in DISPATER_SCENARIOS
                    ):
                        self._send_json(
                            400,
                            {
                                "error": f"Unknown or invalid scenario: {scenario_id}",
                                "allowed": sorted(DISPATER_SCENARIOS),
                            },
                        )
                        return

                    as_of_vals = query.get("as_of_date")
                    as_of_override: str | None = None
                    if as_of_vals is not None:
                        if len(as_of_vals) != 1:
                            self._send_json(400, {"error": "Provide a single as_of_date parameter"})
                            return
                        try:
                            as_of_override = parse_explicit_as_of_date(as_of_vals[0]).isoformat()
                        except ValueError as exc:
                            self._send_json(400, {"error": str(exc)})
                            return

                    try:
                        scene = load_scenario_scene(
                            scenario_id,
                            as_of_date=as_of_override,
                            emet_db_path=emet_db_path,
                        )
                    except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                        self._send_json(422, {"error": str(exc)[:220]})
                        return
                    self._send_json(200, scene)
                    return

                dataset_vals = query.get("dataset")
                if dataset_vals is None:
                    dataset = "mesa_october"
                elif len(dataset_vals) != 1 or not dataset_vals[0]:
                    self._send_json(
                        400,
                        {
                            "error": "Provide a single dataset query parameter",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return
                else:
                    dataset = dataset_vals[0]

                if dataset not in ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return

                as_of_vals = query.get("as_of_date")
                as_of_str = DEFAULT_SYNTHETIC_AS_OF_DATE
                if as_of_vals is not None:
                    if len(as_of_vals) != 1:
                        self._send_json(400, {"error": "Provide a single as_of_date parameter"})
                        return
                    try:
                        as_of_str = parse_explicit_as_of_date(as_of_vals[0]).isoformat()
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return

                try:
                    scene = load_live_scene(
                        dataset,
                        csv_snapshots=store.list_snapshots(),
                        as_of_date=as_of_str,
                        emet_db_path=emet_db_path,
                    )
                except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                self._send_json(200, scene)
                return

            if route == "/api/sax-os/rea-scene":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                scenario_vals = query.get("scenario")
                if scenario_vals is not None:
                    if len(scenario_vals) != 1 or not scenario_vals[0]:
                        self._send_json(
                            400,
                            {
                                "error": "Provide a single scenario query parameter",
                                "allowed": list(ALLOWED_REA_SCENARIOS),
                            },
                        )
                        return
                    scenario_id = scenario_vals[0].strip()
                    if (
                        "/" in scenario_id
                        or "\\" in scenario_id
                        or ".." in scenario_id
                        or scenario_id not in ALLOWED_REA_SCENARIOS
                    ):
                        self._send_json(
                            400,
                            {
                                "error": f"Unknown or invalid scenario: {scenario_id}",
                                "allowed": list(ALLOWED_REA_SCENARIOS),
                            },
                        )
                        return
                    lens_vals = query.get("lens")
                    if lens_vals is not None:
                        expected_lens = ALLOWED_SCENARIOS[scenario_id]["lens"]
                        if len(lens_vals) != 1 or lens_vals[0] != expected_lens:
                            self._send_json(
                                400,
                                {
                                    "error": f"Scenario {scenario_id} requires lens={expected_lens}",
                                    "allowed": [expected_lens],
                                },
                            )
                            return
                    try:
                        rea_scene = build_sax_os_scenario_scene(scenario_id)
                    except (ValueError, OSError) as exc:
                        self._send_json(422, {"error": str(exc)[:220]})
                        return
                    self._send_json(200, rea_scene)
                    return

                lens_vals = query.get("lens")
                if lens_vals is None:
                    lens = "generic"
                elif len(lens_vals) != 1 or not lens_vals[0]:
                    self._send_json(
                        400,
                        {
                            "error": "Provide a single lens query parameter",
                            "allowed": list(SAX_OS_ALLOWED_LENSES),
                        },
                    )
                    return
                else:
                    lens = lens_vals[0]

                if lens not in SAX_OS_ALLOWED_LENSES:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown lens: {lens}",
                            "allowed": list(SAX_OS_ALLOWED_LENSES),
                        },
                    )
                    return

                dispater_summary: dict[str, Any] | None = None
                if lens == "dispater":
                    dataset_vals = query.get("dataset")
                    if dataset_vals is None:
                        dataset = "mesa_october"
                    elif len(dataset_vals) != 1 or not dataset_vals[0]:
                        self._send_json(
                            400,
                            {
                                "error": "Provide a single dataset query parameter",
                                "allowed": sorted(ALLOWED_DATASETS.keys()),
                            },
                        )
                        return
                    else:
                        dataset = dataset_vals[0]

                    if dataset not in ALLOWED_DATASETS:
                        self._send_json(
                            400,
                            {
                                "error": f"Unknown dataset: {dataset}",
                                "allowed": sorted(ALLOWED_DATASETS.keys()),
                            },
                        )
                        return

                    as_of_vals = query.get("as_of_date")
                    as_of_str = DEFAULT_SYNTHETIC_AS_OF_DATE
                    if as_of_vals is not None:
                        if len(as_of_vals) != 1:
                            self._send_json(400, {"error": "Provide a single as_of_date parameter"})
                            return
                        try:
                            as_of_str = parse_explicit_as_of_date(as_of_vals[0]).isoformat()
                        except ValueError as exc:
                            self._send_json(400, {"error": str(exc)})
                            return

                    try:
                        live_scene = load_live_scene(
                            dataset,
                            csv_snapshots=store.list_snapshots(),
                            as_of_date=as_of_str,
                            emet_db_path=emet_db_path,
                        )
                    except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                        self._send_json(422, {"error": str(exc)[:220]})
                        return

                    dispater_summary = {
                        "dataset": dataset,
                        "source_filename": live_scene["source_filename"],
                        "financial_summary": dict(live_scene["financial_summary"]),
                        "resum_verification_status": live_scene["resum_verification"]["status"],
                        "stale_data_guard_status": live_scene["stale_data_guard"]["status"],
                        "dispater_scene_sha256": live_scene["scene_sha256"],
                        "rea_pathway_graph_summary": summarize_rea_pathway_graph(
                            live_scene.get("rea_pathway_graph")
                        ),
                    }

                selected_manifests, bundle_err = _select_rea_manifests(query)
                if bundle_err is not None:
                    self._send_json(
                        400,
                        {
                            "error": bundle_err,
                            "allowed": sorted(manifest_registry.keys()),
                        },
                    )
                    return

                try:
                    rea_scene = build_sax_os_rea_scene(
                        target_root,
                        lens=lens,
                        manifest_paths=selected_manifests,
                        dispater_summary=dispater_summary,
                    )
                except (ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                self._send_json(200, rea_scene)
                return

            if route == "/api/imperium/continuity-summary":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                if continuity_summary_path is not None and continuity_summary_path.is_file():
                    try:
                        loaded = json.loads(continuity_summary_path.read_text(encoding="utf-8"))
                        if not isinstance(loaded, dict):
                            raise ValueError("continuity summary must be an object")
                        loaded["authority"] = "NONE"
                        loaded["financial_authority"] = "NONE"
                        loaded["production"] = "HOLD"
                        loaded["paid_fallback"] = "OFF"
                        loaded["renderer_default"] = "CANVAS2D_ORTHOGRAPHIC"
                        loaded["optional_vendor_status"] = (
                            "LOCAL_ALLOWLIST_VERIFIED" if vendor_allowlist else "ABSENT_HOOK_ONLY"
                        )
                        self._send_json(200, loaded)
                        return
                    except (OSError, ValueError, json.JSONDecodeError) as exc:
                        self._send_json(422, {"error": str(exc)[:220], "status": "DISPUTED_CONTINUITY_SUMMARY"})
                        return
                from aurex.gate_quota_continuity import build_imperium_continuity_projection

                projection = build_imperium_continuity_projection(
                    csp_profile=csp_profile,
                    optional_vendor_status=(
                        "LOCAL_ALLOWLIST_VERIFIED" if vendor_allowlist else "ABSENT_HOOK_ONLY"
                    ),
                )
                projection["status"] = "NOT_INSTRUMENTED"
                self._send_json(200, projection)
                return

            if route == "/api/imperium/ghidra-summary":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.audit_ghidra_assimilation import build_imperium_ghidra_projection

                projection = build_imperium_ghidra_projection(root_dir=target_root)
                self._send_json(200, projection)
                return

            if route == "/api/imperium/otel-summary":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.surface_otel import OTelGovernanceError, build_imperium_otel_summary

                try:
                    summary = build_imperium_otel_summary(
                        otel_collector,
                        projection_path=otel_projection_path,
                        expected_scope_id=otel_scope_id,
                    )
                except OTelGovernanceError as exc:
                    status = 403 if exc.code in {
                        "TELEMETRY_SCOPE_MISMATCH",
                        "UNSAFE_PROJECTION_PATH",
                        "EXTERNAL_EXPORTER_FORBIDDEN",
                        "FORBIDDEN_TELEMETRY_ATTRIBUTE",
                        "FORBIDDEN_TELEMETRY_VALUE",
                    } else 409
                    self._send_json(status, {"error": exc.code, "detail": "telemetry projection rejected"})
                    return
                self._send_json(200, summary)
                return

            if route == "/api/imperium/visual-scales":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                manifest_data: dict[str, Any] = {}
                if vendor_manifest_path.is_file():
                    try:
                        loaded_manifest = json.loads(vendor_manifest_path.read_text(encoding="utf-8"))
                        if isinstance(loaded_manifest, dict):
                            manifest_data = loaded_manifest
                    except (OSError, json.JSONDecodeError):
                        manifest_data = {}
                entries = manifest_data.get("entries") if isinstance(manifest_data.get("entries"), list) else []
                asset_matrix = [
                    {
                        "id": str(e.get("id", "unknown")),
                        "spdx_license": str(e.get("spdx_license", "UNKNOWN")),
                        "integration_kind": str(e.get("integration_kind", "OPTIONAL_HOOK_TEMPLATE")),
                        "availability": str(e.get("availability", "HOLD_ABSENT_LOCAL_OFFLINE")),
                        "enabled": bool(e.get("enabled", False)),
                        "upstream_executing": bool(e.get("enabled", False) and str(e.get("filename", "")) in vendor_allowlist),
                    }
                    for e in entries
                    if isinstance(e, dict)
                ]
                self._send_json(
                    200,
                    {
                        "schema": "valexii.surface.visual_scales.v1",
                        "renderer_default": "CANVAS2D_ORTHOGRAPHIC",
                        "threejs_webgl_implemented": "three.module.min.js" in vendor_allowlist,
                        "upstream_integrated": bool(vendor_allowlist),
                        "actual_upstream_integrations": sorted(vendor_allowlist.keys()),
                        "optional_hooks_only": [a["id"] for a in asset_matrix if not a["upstream_executing"]],
                        "external_asset_pipeline": manifest_data.get("external_asset_pipeline", {}),
                        "asset_matrix": asset_matrix,
                        "csp_profile": csp_profile,
                        "cdn_allowed": False,
                        "unsafe_eval_allowed": False,
                        "scales": {
                            "MACRO": {
                                "name": "OMNIVISION",
                                "label": "Hierarchical business and architecture map",
                                "levels": ["VALEXII", "DISPATER", "intake|audit|gate|surface", "modules"],
                                "drilldown_target": "MESO",
                                "route": "/api/sax-os/self-rea",
                            },
                            "MESO": {
                                "name": "IMPERIUM",
                                "label": "Exploded industrial assemblies and interactive dependency/financial paths",
                                "assemblies": ["intake_chassis", "audit_chamber", "gate_inhibitor_bank", "surface_lens"],
                                "drilldown_target": "MICRO",
                                "route": "/api/scene",
                            },
                            "MICRO": {
                                "name": "EVIDENCE",
                                "label": "Individual records, algorithms, transactions, contracts, findings, and source anchors",
                                "attributes": ["cell_provenance", "source_anchor", "sha256", "observation_class", "hold_state"],
                                "drilldown_target": None,
                                "route": "/api/sax-os/capabilities",
                            },
                        },
                        "governance": {
                            "production": "HOLD",
                            "financial_authority": "NONE",
                            "independent_acceptance": "HOLD",
                            "paid_fallback": "OFF",
                        },
                    },
                )
                return

            if route == "/api/imperium/sarif-summary":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.surface_visual_projection import build_sarif_summary

                try:
                    summary = build_sarif_summary(target_root, validate_schema=True)
                    summary["schema_validation_status"] = "VALIDATED"
                except ModuleNotFoundError as exc:
                    summary = build_sarif_summary(target_root, validate_schema=False)
                    summary["schema_validation_status"] = f"UNAVAILABLE_DEPENDENCY_HOLD:{exc.name}"
                self._send_json(200, summary)
                return

            if route == "/api/imperium/assurance-summary":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.surface_visual_projection import build_assurance_summary

                self._send_json(200, build_assurance_summary())
                return

            if route == "/api/imperium/graph-projection":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.surface_visual_projection import (
                    PROJECTION_MODES,
                    build_imperium_graph_projection,
                    serialize_projection_to_mermaid,
                )

                query = parse_qs(parsed.query, keep_blank_values=True)
                mode_vals = query.get("mode")
                if mode_vals is None:
                    proj_mode = "immersive"
                elif len(mode_vals) != 1 or mode_vals[0] not in PROJECTION_MODES:
                    self._send_json(
                        400,
                        {"error": "Unsupported mode parameter", "allowed": list(PROJECTION_MODES)},
                    )
                    return
                else:
                    proj_mode = mode_vals[0]

                ghost_vals = query.get("include_ghosts")
                if ghost_vals is None:
                    inc_ghosts = True
                elif len(ghost_vals) != 1 or ghost_vals[0] not in ("0", "1", "true", "false"):
                    self._send_json(400, {"error": "include_ghosts must be 0, 1, true, or false"})
                    return
                else:
                    inc_ghosts = ghost_vals[0] in ("1", "true")

                fmt_vals = query.get("format")
                if fmt_vals is None:
                    out_fmt = "json"
                elif len(fmt_vals) != 1 or fmt_vals[0] not in ("json", "mermaid"):
                    self._send_json(400, {"error": "Unsupported format; allowed: json, mermaid"})
                    return
                else:
                    out_fmt = fmt_vals[0]

                try:
                    projection = build_imperium_graph_projection(
                        target_root,
                        capability_dir=capability_dir,
                        otel_collector=otel_collector,
                        otel_projection_path=otel_projection_path,
                        otel_scope_id=otel_scope_id,
                        scoped_report=_get_cached_scoped_report(),
                        operation_receipt=operation_receipt,
                        mode=proj_mode,
                        include_ghosts=inc_ghosts,
                    )
                except ModuleNotFoundError as exc:
                    self._send_json(
                        503,
                        {"error": f"Optional dependency unavailable: {exc.name}", "status": "DEPENDENCY_HOLD"},
                    )
                    return
                if out_fmt == "mermaid":
                    mmd = serialize_projection_to_mermaid(projection, include_ghosts=inc_ghosts)
                    mmd_body = mmd["mermaid_text"].encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Content-Security-Policy", _API_CSP)
                    self.send_header("X-Mermaid-SHA256", mmd["mermaid_sha256"])
                    self.send_header("X-Payload-SHA256", sha256_bytes(mmd_body))
                    self.send_header("Content-Length", str(len(mmd_body)))
                    if _send_headers_safe(self) and not _write_response_bytes(self.wfile, mmd_body):
                        self.close_connection = True
                    return
                self._send_json(200, projection)
                return

            if route == "/api/imperium/med-convergence":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.gate_med_convergence import build_med_convergence_summary

                query = parse_qs(parsed.query, keep_blank_values=True)
                live_vals = query.get("live")
                if live_vals is None:
                    inc_live = False
                elif len(live_vals) != 1 or live_vals[0] not in ("0", "1", "true", "false"):
                    self._send_json(400, {"error": "live must be 0, 1, true, or false"})
                    return
                else:
                    inc_live = live_vals[0] in ("1", "true")
                ds_vals = query.get("dataset")
                ds_name = "mesa_october"
                if ds_vals is not None:
                    if len(ds_vals) != 1 or ds_vals[0] not in ("mesa_october", "mesa_revised"):
                        self._send_json(400, {"error": "Unsupported dataset"})
                        return
                    ds_name = ds_vals[0]
                payload = build_med_convergence_summary(
                    include_live_execution=inc_live,
                    target_root=target_root,
                    dataset=ds_name,
                )
                self._send_json(200, payload)
                return

            if route == "/api/imperium/model-intelligence":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.surface_visual_projection import build_model_intelligence_projection

                payload = build_model_intelligence_projection(verify_hashes=False)
                self._send_json(200, payload)
                return

            if route == "/api/imperium/business-reconstruction":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.audit_business_reconstruction import (
                    answer_business_xaeli_question,
                    build_amelioration_register,
                    build_audit_readiness_findings,
                    build_synthetic_business_corpus,
                    evaluate_golden_and_corpus_lineage,
                )

                corpus = build_synthetic_business_corpus()
                lineage = evaluate_golden_and_corpus_lineage(corpus)
                audit = build_audit_readiness_findings(corpus, lineage)
                amelioration = build_amelioration_register(audit=audit, lineage=lineage)
                self._send_json(
                    200,
                    {
                        "schema": "valexii.imperium.business_reconstruction_summary.v1",
                        "company_name": corpus["company_name"],
                        "financial_lineage": lineage,
                        "audit_readiness": audit,
                        "amelioration_register": amelioration,
                        "xaeli_answers": [
                            answer_business_xaeli_question("Where is money potentially being lost?", lineage, audit),
                            answer_business_xaeli_question("Which invoices remain unpaid?", lineage, audit),
                        ],
                        "financial_authority": "NONE",
                        "compliance_authority": "NONE",
                        "confirmed_recovery_usd": "0.00",
                    },
                )
                return

            if route == "/api/imperium/mind-map":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.audit_business_reconstruction import (
                    build_amelioration_register,
                    build_audit_readiness_findings,
                    build_synthetic_business_corpus,
                    evaluate_golden_and_corpus_lineage,
                )
                from aurex.surface_visual_projection import build_owner_mind_map_projection

                corpus = build_synthetic_business_corpus(include_ops_events=True)
                lineage = evaluate_golden_and_corpus_lineage(corpus)
                audit = build_audit_readiness_findings(corpus, lineage)
                aml = build_amelioration_register(audit=audit, lineage=lineage)
                op_id = str((operation_receipt or {}).get("operation_id") or "op-standalone")
                diag = str((operation_receipt or {}).get("diagnostic_ref") or "diag-standalone")
                self._send_json(200, build_owner_mind_map_projection(corpus, lineage, aml, operation_id=op_id, diagnostic_ref=diag))
                return

            if route == "/api/imperium/historical-replay":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                as_of_vals = query.get("as_of")
                if as_of_vals is None:
                    as_of_raw = "2026-10-15"
                elif len(as_of_vals) != 1:
                    self._send_json(400, {"error": "Provide a single as_of query parameter"})
                    return
                else:
                    as_of_raw = as_of_vals[0].strip()
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of_raw):
                    self._send_json(400, {"error": "as_of must be YYYY-MM-DD"})
                    return
                from aurex.audit_business_reconstruction import build_synthetic_business_corpus
                try:
                    from aurex.audit_providence_intelligence import build_historical_business_timeline
                except ModuleNotFoundError as exc:
                    self._send_json(
                        503,
                        {"error": f"Optional dependency unavailable: {exc.name}", "status": "DEPENDENCY_HOLD"},
                    )
                    return
                from aurex.surface_visual_projection import build_historical_replay_projection

                corpus = build_synthetic_business_corpus(include_ops_events=True)
                op_id = str((operation_receipt or {}).get("operation_id") or "op-standalone")
                diag = str((operation_receipt or {}).get("diagnostic_ref") or "diag-standalone")
                tl = build_historical_business_timeline(corpus, operation_id=op_id, diagnostic_ref=diag)
                try:
                    payload = build_historical_replay_projection(tl, as_of_date=as_of_raw)
                except ValueError:
                    self._send_json(400, {"error": "invalid as_of calendar date"})
                    return
                self._send_json(200, payload)
                return

            if route == "/api/imperium/predictive-amelioration":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.audit_business_reconstruction import (
                    build_synthetic_business_corpus,
                    evaluate_golden_and_corpus_lineage,
                )
                try:
                    from aurex.audit_providence_intelligence import (
                        build_bayesian_advisory_report,
                        build_historical_business_timeline,
                        build_predictive_amelioration_register,
                        build_process_intelligence_report,
                    )
                except ModuleNotFoundError as exc:
                    self._send_json(
                        503,
                        {"error": f"Optional dependency unavailable: {exc.name}", "status": "DEPENDENCY_HOLD"},
                    )
                    return
                from aurex.surface_visual_projection import build_predictive_ghost_projection

                corpus = build_synthetic_business_corpus(include_ops_events=True)
                lineage = evaluate_golden_and_corpus_lineage(corpus)
                op_id = str((operation_receipt or {}).get("operation_id") or "op-standalone")
                diag = str((operation_receipt or {}).get("diagnostic_ref") or "diag-standalone")
                tl = build_historical_business_timeline(corpus, operation_id=op_id, diagnostic_ref=diag)
                proc = build_process_intelligence_report(corpus, lineage, tl, operation_id=op_id, diagnostic_ref=diag)
                bay = build_bayesian_advisory_report(corpus, lineage, operation_id=op_id, diagnostic_ref=diag)
                aml = build_predictive_amelioration_register(proc, bay, operation_id=op_id, diagnostic_ref=diag)
                self._send_json(200, build_predictive_ghost_projection(bay, aml))
                return

            if route == "/api/audit/amelioration-chart":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.audit_amelioration_chart import build_amelioration_chart

                chart = build_amelioration_chart(root_dir=target_root)
                self._send_json(200, chart)
                return

            if route == "/api/imperium/visual-routing":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.surface_visual_routing import ALLOWED_PLAYBOOK_IDS, build_visual_routing_bundle

                query = parse_qs(parsed.query, keep_blank_values=True)
                tour_vals = query.get("tour")
                requested_tour: str | None = None
                if tour_vals is not None:
                    if len(tour_vals) != 1 or not tour_vals[0].strip():
                        self._send_json(400, {"error": "Provide a single non-empty tour parameter"})
                        return
                    requested_tour = tour_vals[0].strip()
                    if requested_tour not in ALLOWED_PLAYBOOK_IDS:
                        self._send_json(
                            400,
                            {
                                "error": f"Unknown tour playbook: {requested_tour}",
                                "allowed_playbooks": list(ALLOWED_PLAYBOOK_IDS),
                            },
                        )
                        return
                as_of_vals = query.get("as_of")
                if as_of_vals is None:
                    as_of_raw = "2026-10-15"
                elif len(as_of_vals) != 1:
                    self._send_json(400, {"error": "Provide a single as_of query parameter"})
                    return
                else:
                    as_of_raw = as_of_vals[0].strip()
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of_raw):
                    self._send_json(400, {"error": "as_of must be YYYY-MM-DD"})
                    return
                try:
                    from datetime import date as _date

                    _date.fromisoformat(as_of_raw)
                except ValueError:
                    self._send_json(400, {"error": "invalid as_of calendar date"})
                    return
                op_id = str((operation_receipt or {}).get("operation_id") or "op-standalone")
                diag = str((operation_receipt or {}).get("diagnostic_ref") or "diag-standalone")
                payload = build_visual_routing_bundle(
                    operation_id=op_id,
                    diagnostic_ref=diag,
                    knowledge_date=as_of_raw,
                    requested_tour_id=requested_tour,
                )
                self._send_json(200, payload)
                return

            if route == "/api/imperium/unified-workspace":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                from aurex.database import DEFAULT_DB_PATH
                from aurex.surface_visual_routing import build_unified_workspace_snapshot

                query = parse_qs(parsed.query, keep_blank_values=True)
                single_params: dict[str, str] = {}
                for pname, pdefault in (
                    ("as_of", "2026-10-15"),
                    ("context", "business"),
                    ("q", ""),
                    ("tenant", "default"),
                    ("scope", "default"),
                ):
                    pvals = query.get(pname)
                    if pvals is None:
                        single_params[pname] = pdefault
                    elif len(pvals) != 1:
                        self._send_json(400, {"error": f"Provide a single {pname} query parameter"})
                        return
                    else:
                        single_params[pname] = pvals[0] if pname == "q" else pvals[0].strip()
                as_of_raw = single_params["as_of"]
                ctx_raw = single_params["context"]
                tour_vals = query.get("tour")
                tour_raw: str | None = None
                if tour_vals is not None:
                    if len(tour_vals) != 1 or not tour_vals[0].strip():
                        self._send_json(400, {"error": "Provide a single non-empty tour parameter"})
                        return
                    tour_raw = tour_vals[0].strip()
                q_raw = single_params["q"]
                tenant_raw = single_params["tenant"]
                scope_raw = single_params["scope"]
                if _has_traversal_token(tenant_raw) or _has_traversal_token(scope_raw):
                    self._send_json(400, {"error": "Invalid tenant or scope parameter"})
                    return
                op_id = (operation_receipt or {}).get("operation_id")
                diag = (operation_receipt or {}).get("diagnostic_ref")
                try:
                    payload = build_unified_workspace_snapshot(
                        target_root=target_root,
                        db_path=Path(DEFAULT_DB_PATH),
                        tenant_id=tenant_raw,
                        scope=scope_raw,
                        operation_id=str(op_id) if op_id else None,
                        diagnostic_ref=str(diag) if diag else None,
                        as_of=as_of_raw,
                        context_id=ctx_raw,
                        tour_id=tour_raw,
                        query=q_raw,
                        scoped_report=_get_cached_scoped_report(),
                    )
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                self._send_json(200, payload)
                return

            if route == "/api/imperium/obsidian-mirror-export":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date", "view_mode", "selected_id"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                dataset = (query.get("dataset") or ["mesa_october"])[0]
                if dataset not in ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0]
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                view_mode = (query.get("view_mode") or ["3D"])[0]
                if view_mode not in ("3D", "3.75D", "4D"):
                    self._send_json(400, {"error": "view_mode must be 3D, 3.75D, or 4D"})
                    return
                selected_id = (query.get("selected_id") or [None])[0]
                try:
                    from aurex.surface_visual_projection import build_obsidian_mirror_export

                    live_scene = load_live_scene(
                        dataset,
                        csv_snapshots=store.list_snapshots(),
                        as_of_date=as_of_str,
                        emet_db_path=emet_db_path,
                    )
                    export_payload = build_obsidian_mirror_export(
                        live_scene,
                        dataset=dataset,
                        as_of_date=as_of_str,
                        selected_id=selected_id,
                        view_mode=view_mode,
                    )
                except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                encoded = json.dumps(export_payload, indent=2, sort_keys=True, allow_nan=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Export-SHA256", str(export_payload["export_sha256"]))
                self.send_header("X-Payload-SHA256", sha256_bytes(encoded))
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="obsidian_mirror_{dataset}.json"',
                )
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/leakage-discovery":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                dataset = (query.get("dataset") or ["mesa_october"])[0]
                if dataset not in ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0]
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    from aurex.surface_visual_projection import build_leakage_value_summary

                    live_scene = load_live_scene(
                        dataset,
                        csv_snapshots=store.list_snapshots(),
                        as_of_date=as_of_str,
                        emet_db_path=emet_db_path,
                    )
                    summary_payload = build_leakage_value_summary(
                        live_scene,
                        dataset=dataset,
                        as_of_date=as_of_str,
                    )
                except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                encoded = json.dumps(summary_payload, indent=2, sort_keys=True, allow_nan=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Export-SHA256", str(summary_payload["summary_sha256"]))
                self.send_header("X-Payload-SHA256", sha256_bytes(encoded))
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/explain-workbench":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                dataset = (query.get("dataset") or ["mesa_october"])[0]
                if dataset not in ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0]
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    from aurex.surface_visual_projection import build_explain_workbench

                    live_scene = load_live_scene(
                        dataset,
                        csv_snapshots=store.list_snapshots(),
                        as_of_date=as_of_str,
                        emet_db_path=emet_db_path,
                    )
                    workbench_payload = build_explain_workbench(
                        live_scene,
                        dataset=dataset,
                        as_of_date=as_of_str,
                    )
                except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                encoded = json.dumps(workbench_payload, indent=2, sort_keys=True, allow_nan=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Export-SHA256", str(workbench_payload["workbench_sha256"]))
                self.send_header("X-Payload-SHA256", sha256_bytes(encoded))
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/dot-equipment-readiness":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date", "section"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import (
                    IRON_LEDGER_ALLOWED_DATASETS,
                    build_iron_ledger_bundle,
                )

                dataset = (query.get("dataset") or ["basin_ridge"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": list(IRON_LEDGER_ALLOWED_DATASETS),
                        },
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                section = (query.get("section") or ["all"])[0].strip().lower()
                allowed_sections = ("all", "reconstruct", "dot", "equipment", "ameliorate")
                if section not in allowed_sections:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown section: {section}",
                            "allowed": list(allowed_sections),
                        },
                    )
                    return
                try:
                    bundle = build_iron_ledger_bundle(dataset=dataset, as_of_date=as_of_str)
                except (ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                if section == "all":
                    response_payload: dict[str, Any] = bundle
                else:
                    section_key = {
                        "reconstruct": "proof_of_cash_tie_out",
                        "dot": "dot_audit_readiness",
                        "equipment": "equipment_registry",
                        "ameliorate": "amelioration_playbook",
                    }[section]
                    response_payload = {
                        "schema": bundle["schema"],
                        "dataset": bundle["dataset"],
                        "as_of_date": bundle["as_of_date"],
                        "section": section,
                        "hold_or_deficiency_present": bundle["hold_or_deficiency_present"],
                        section_key: bundle[section_key],
                        "bundle_sha256": bundle["bundle_sha256"],
                        "governance_locks": bundle["governance_locks"],
                    }
                encoded = json.dumps(response_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/process-mining":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date", "object_type"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import (
                    IRON_LEDGER_ALLOWED_DATASETS,
                    OCEL2_OBJECT_TYPES,
                )
                from aurex.surface_visual_projection import build_process_mining_projection

                dataset = (query.get("dataset") or ["basin_ridge"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": list(IRON_LEDGER_ALLOWED_DATASETS),
                        },
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                object_type = (query.get("object_type") or ["all"])[0].strip()
                allowed_ot = ("all", *OCEL2_OBJECT_TYPES)
                if object_type not in allowed_ot:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown object_type: {object_type}",
                            "allowed": list(allowed_ot),
                        },
                    )
                    return
                try:
                    pm_payload = build_process_mining_projection(
                        dataset=dataset,
                        as_of_date=as_of_str,
                        object_type=object_type,
                    )
                except (ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                encoded = json.dumps(pm_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/enterprise-shield":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date", "role", "mode"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_assurance_registry import (
                    build_resilience_adapter_hooks,
                    compute_tuf_role_signature_sha256,
                    verify_restic_backup_manifest,
                    verify_tuf_update_metadata,
                )
                from aurex.audit_business_reconstruction import (
                    IRON_LEDGER_ALLOWED_DATASETS,
                    build_monday_morning_action_packet,
                )
                from aurex.gate_operation_contract import (
                    LOCAL_RBAC_ROLES,
                    build_local_rbac_matrix,
                )
                from aurex.intake_archive_corpus import (
                    build_intake_shield_adapter_hooks,
                )

                allowed_modes = ("self-rea", "monday-packet", "rbac-check", "backup-verify", "update-verify", "all")
                mode = (query.get("mode") or ["all"])[0].strip().lower()
                if mode not in allowed_modes:
                    self._send_json(400, {"error": f"Unknown mode: {mode}", "allowed": list(allowed_modes)})
                    return
                dataset = (query.get("dataset") or ["basin_ridge"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                role = (query.get("role") or ["owner_admin"])[0].strip().lower()
                if role not in LOCAL_RBAC_ROLES:
                    self._send_json(400, {"error": f"Unknown role: {role}", "allowed": list(LOCAL_RBAC_ROLES)})
                    return

                as_of_ts = f"{as_of_str}T12:00:00Z"
                try:
                    sections: dict[str, Any] = {}
                    if mode in ("self-rea", "all"):
                        manifest_path = target_root / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json"
                        approved_n = 0
                        actual_n = 0
                        if manifest_path.is_file():
                            mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
                            approved_n = len(mdata.get("approved_modules") or [])
                            actual_n = sum(
                                1 for p in (target_root / "aurex").rglob("*.py") if "__pycache__" not in p.parts
                            )
                        sections["self_rea"] = {
                            "approved_module_count": approved_n,
                            "actual_module_count": actual_n,
                            "manifest_match": approved_n == actual_n and approved_n == 172,
                            "dispater_web_allowlist_count": len(_DISPATER_WEB_ALLOWLIST),
                            "allowlist_locked_3": len(_DISPATER_WEB_ALLOWLIST) == 3,
                            "status": "CLEAN" if (approved_n == actual_n == 172 and len(_DISPATER_WEB_ALLOWLIST) == 3) else "DRIFT_HOLD",
                        }
                    if mode in ("monday-packet", "all"):
                        pkt = build_monday_morning_action_packet(dataset=dataset, as_of_date=as_of_str)
                        sections["monday_packet"] = {k: v for k, v in pkt.items() if k != "typst_document"}
                        sections["monday_packet_typst_length"] = len(pkt["typst_document"])
                    if mode in ("rbac-check", "all"):
                        sections["rbac"] = build_local_rbac_matrix(role)
                    if mode in ("backup-verify", "all"):
                        sections["backup_verification"] = verify_restic_backup_manifest(
                            {
                                "repository_id": "optiplex-local-vault-synth",
                                "snapshot_sha256": sha256_bytes(f"snapshot:{dataset}:{as_of_str}".encode("utf-8")),
                                "encrypted": True,
                                "restore_drill_status": "UNVERIFIED",
                                "restore_drill_timestamp": "",
                            },
                            as_of_timestamp=as_of_ts,
                        )
                    if mode in ("update-verify", "all"):
                        root_payload = {"root_id": "valexii-local-root", "version": 2}
                        root_sha = canonical_digest(root_payload)
                        targets_payload = {"root_version": 2, "artifacts": ["dispater-v35"]}
                        targets_sha = canonical_digest(targets_payload)
                        snap_payload = {"targets_version": 2, "targets_sha256": targets_sha}
                        snap_sha = canonical_digest(snap_payload)
                        ts_payload = {"snapshot_version": 2, "snapshot_sha256": snap_sha}
                        ts_sha = canonical_digest(ts_payload)
                        exp_ts = "2027-01-15T12:00:00Z"
                        key_id = "local-synthetic-key-v1"
                        sections["update_verification"] = verify_tuf_update_metadata(
                            {
                                "root": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": root_payload, "payload_sha256": root_sha, "signature_sha256": compute_tuf_role_signature_sha256(key_id, root_sha)},
                                "targets": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": targets_payload, "payload_sha256": targets_sha, "signature_sha256": compute_tuf_role_signature_sha256(key_id, targets_sha)},
                                "snapshot": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": snap_payload, "payload_sha256": snap_sha, "signature_sha256": compute_tuf_role_signature_sha256(key_id, snap_sha)},
                                "timestamp": {"version": 2, "expires_at": exp_ts, "key_id": key_id, "payload": ts_payload, "payload_sha256": ts_sha, "signature_sha256": compute_tuf_role_signature_sha256(key_id, ts_sha)},
                            },
                            current_version=1,
                            as_of_timestamp=as_of_ts,
                        )
                except (ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return

                shield_payload: dict[str, Any] = {
                    "schema": "valexii.surface.enterprise_shield.v1",
                    "mode": mode,
                    "dataset": dataset,
                    "as_of_date": as_of_str,
                    "role": role,
                    "sections": sections,
                    "adapter_hooks": {
                        "intake": build_intake_shield_adapter_hooks()["hooks"],
                        "resilience": build_resilience_adapter_hooks()["hooks"],
                    },
                    "governance_locks": {
                        "PRODUCTION": "HOLD",
                        "FINANCIAL_AUTHORITY": "NONE",
                        "COMPLIANCE_AUTHORITY": "NONE",
                        "LIVE_INFERENCE": "HOLD",
                        "MNEMOSYNE_TIER2": "LOCKED",
                        "PERMITTED_EFFECT": "NONE",
                        "STATUS": "ADVISORY_ONLY",
                        "CONFIRMED_RECOVERY_USD": "0.00",
                    },
                }
                shield_payload["payload_sha256"] = canonical_digest(shield_payload)
                encoded = json.dumps(shield_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/samsara-excel-forensics":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                for single_param in ("dataset", "as_of_date"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import build_samsara_excel_forensics_projection

                dataset = (query.get("dataset") or ["basin_ridge"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    rf_payload = build_samsara_excel_forensics_projection(
                        dataset=dataset,
                        as_of_date=as_of_str,
                    )
                except (ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                encoded = json.dumps(rf_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/adaptive-morphology":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "as_of_date", "format"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import (
                    build_adaptive_morphology_profile,
                    export_morphology_dxf_blueprint,
                )

                dataset = (query.get("dataset") or ["basin_ridge"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                out_format = (query.get("format") or ["json"])[0].strip().lower()
                if out_format not in ("json", "dxf"):
                    self._send_json(400, {"error": "format must be json or dxf"})
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    profile = build_adaptive_morphology_profile(
                        dataset=dataset,
                        as_of_date=as_of_str,
                        root_dir=target_root,
                    )
                    if out_format == "dxf":
                        dxf_text = export_morphology_dxf_blueprint(profile)
                        encoded = dxf_text.encode("ascii")
                        content_type = "application/dxf; charset=us-ascii"
                        disp = f'attachment; filename="anastylosis_{dataset}.dxf"'
                    else:
                        encoded = json.dumps(profile, sort_keys=True, allow_nan=False).encode("utf-8")
                        content_type = "application/json; charset=utf-8"
                        disp = None
                except (ValueError, OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                if disp is not None:
                    self.send_header("Content-Disposition", disp)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/reana-telemetry":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "as_of_date", "format"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import (
                    build_reana_telemetry_bundle,
                    export_reana_yaml,
                )

                dataset = (query.get("dataset") or ["basin_ridge"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                out_format = (query.get("format") or ["json"])[0].strip().lower()
                if out_format not in ("json", "reana_yaml"):
                    self._send_json(400, {"error": "format must be json or reana_yaml"})
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    bundle = build_reana_telemetry_bundle(
                        dataset=dataset,
                        as_of_date=as_of_str,
                        root_dir=target_root,
                    )
                    if out_format == "reana_yaml":
                        yaml_text = export_reana_yaml(bundle)
                        encoded = yaml_text.encode("utf-8")
                        content_type = "application/yaml; charset=utf-8"
                        disp = f'attachment; filename="reana_{dataset}.yaml"'
                    else:
                        encoded = json.dumps(bundle, sort_keys=True, allow_nan=False).encode("utf-8")
                        content_type = "application/json; charset=utf-8"
                        disp = None
                except (ValueError, OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                if disp is not None:
                    self.send_header("Content-Disposition", disp)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/nordic-med-xai":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "as_of_date"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import build_nordic_med_xai_bundle

                dataset = (query.get("dataset") or ["mesa_october"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    bundle = build_nordic_med_xai_bundle(
                        dataset=dataset,
                        as_of_date=as_of_str,
                        root_dir=target_root,
                    )
                    encoded = json.dumps(bundle, sort_keys=True, allow_nan=False).encode("utf-8")
                except (ValueError, OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/edge-bundle-city":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "k"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import build_edge_bundle_city_payload

                dataset = (query.get("dataset") or ["mesa_october"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                k_raw = (query.get("k") or ["2.00"])[0].strip()
                try:
                    bundle = build_edge_bundle_city_payload(
                        dataset=dataset,
                        k_distortion=k_raw,
                        root_dir=target_root,
                    )
                    encoded = json.dumps(bundle, sort_keys=True, allow_nan=False).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                except (OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/self-rea-vortex":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("module_id", "target_layer"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                mod_vals = query.get("module_id")
                layer_vals = query.get("target_layer")
                module_id_arg: str | None = mod_vals[0].strip() if mod_vals is not None else None
                target_layer_arg: str | None = layer_vals[0].strip().lower() if layer_vals is not None else None
                if (module_id_arg is not None) != (target_layer_arg is not None):
                    self._send_json(400, {"error": "Provide both module_id and target_layer for move simulation"})
                    return
                if module_id_arg is not None and (_has_traversal_token(module_id_arg) or not module_id_arg):
                    self._send_json(400, {"error": "Invalid module_id parameter"})
                    return
                if target_layer_arg is not None and target_layer_arg not in ("intake", "audit", "gate", "surface"):
                    self._send_json(
                        400,
                        {"error": f"Invalid target_layer: {target_layer_arg}", "allowed": ["intake", "audit", "gate", "surface"]},
                    )
                    return
                from aurex.surface_visual_projection import build_self_rea_vortex_payload

                try:
                    full_report = _get_cached_full_self_rea()
                    vortex_payload = build_self_rea_vortex_payload(
                        repo_root=target_root,
                        scan_report=full_report,
                        module_id=module_id_arg,
                        target_layer=target_layer_arg,
                    )
                    encoded = json.dumps(vortex_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                except (OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/latam-research-bridge":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "as_of_date", "note"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import build_latam_research_bridge

                dataset = (query.get("dataset") or ["mesa_october"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                note_vals = query.get("note")
                note_arg: str | None = note_vals[0] if note_vals is not None else None
                if note_arg is not None and len(note_arg) > 2000:
                    self._send_json(400, {"error": "note exceeds maximum length of 2000 characters"})
                    return
                try:
                    full_report = _get_cached_full_self_rea()
                    bridge_payload = build_latam_research_bridge(
                        dataset=dataset,
                        as_of_date=as_of_str,
                        note=note_arg,
                        root_dir=target_root,
                        scan_report=full_report,
                    )
                    encoded = json.dumps(bridge_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                except (OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/ai-integration-bridge":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "role"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.gate_operation_contract import LOCAL_RBAC_ROLES
                from aurex.surface_visual_projection import build_university_ai_integration_bridge

                dataset = (query.get("dataset") or ["mesa_october"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                role = (query.get("role") or ["owner_admin"])[0].strip().lower()
                if role not in LOCAL_RBAC_ROLES:
                    self._send_json(
                        400,
                        {"error": f"Unknown role: {role}", "allowed": list(LOCAL_RBAC_ROLES)},
                    )
                    return
                try:
                    full_report = _get_cached_full_self_rea()
                    bridge_payload = build_university_ai_integration_bridge(
                        dataset=dataset,
                        role=role,
                        root_dir=target_root,
                        scan_report=full_report,
                    )
                    encoded = json.dumps(bridge_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                except (OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/iron-vault-rescue":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "as_of_date"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import build_iron_vault_rescue_bundle

                dataset = (query.get("dataset") or ["mesa_october"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                as_of_raw = (query.get("as_of_date") or [DEFAULT_SYNTHETIC_AS_OF_DATE])[0].strip()
                try:
                    as_of_str = parse_explicit_as_of_date(as_of_raw).isoformat()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                try:
                    vault_payload = build_iron_vault_rescue_bundle(
                        dataset=dataset,
                        as_of_date=as_of_str,
                    )
                    encoded = json.dumps(vault_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                except (OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/canada-singapore-bridge":
                query = parse_qs(parsed.query, keep_blank_values=True)
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                for single_param in ("dataset", "q"):
                    vals = query.get(single_param)
                    if vals is not None and len(vals) != 1:
                        self._send_json(400, {"error": f"Provide a single {single_param} query parameter"})
                        return
                from aurex.audit_business_reconstruction import IRON_LEDGER_ALLOWED_DATASETS
                from aurex.surface_visual_projection import build_canada_singapore_bridge

                dataset = (query.get("dataset") or ["mesa_october"])[0].strip()
                if dataset not in IRON_LEDGER_ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {"error": f"Unknown dataset: {dataset}", "allowed": list(IRON_LEDGER_ALLOWED_DATASETS)},
                    )
                    return
                query_text = (query.get("q") or [""])[0].strip()
                if len(query_text) > 240:
                    self._send_json(400, {"error": "Query parameter q exceeds 240 character limit"})
                    return
                try:
                    bridge_payload = build_canada_singapore_bridge(
                        dataset=dataset,
                        query_text=query_text,
                    )
                    encoded = json.dumps(bridge_payload, sort_keys=True, allow_nan=False).encode("utf-8")
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)[:220]})
                    return
                except (OSError, UnicodeEncodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                payload_sha = sha256_bytes(encoded)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Payload-SHA256", payload_sha)
                self.send_header("Content-Length", str(len(encoded)))
                if not _send_headers_safe(self):
                    return
                if not _write_response_bytes(self.wfile, encoded):
                    self.close_connection = True
                return

            if route == "/api/imperium/scene-contract":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                web_dir = (target_root / "dispater-web").resolve()
                module_digests: dict[str, dict[str, Any]] = {}
                for mname in sorted(_DISPATER_WEB_ALLOWLIST):
                    mpath = web_dir / mname
                    if not mpath.is_symlink() and mpath.is_file() and mpath.resolve().parent == web_dir:
                        raw_m = mpath.read_bytes()
                        if len(raw_m) <= _MAX_DISPATER_WEB_BYTES:
                            module_digests[mname] = {
                                "url": f"/dispater-web/{mname}",
                                "sha256": sha256_bytes(raw_m),
                                "bytes": len(raw_m),
                                "status": "LOCAL_VERIFIED_READONLY",
                            }
                from aurex.surface_visual_projection import (
                    build_host_runtime_readiness,
                    build_industrial_scene_contract,
                )

                host_runtime_readiness = build_host_runtime_readiness()
                industrial_contract = build_industrial_scene_contract()
                self._send_json(
                    200,
                    {
                        "schema": "valexii.surface.canonical_scene_contract.v1",
                        "industrial_scene_contract": industrial_contract,
                        "renderer_default": "CANVAS2D_ORTHOGRAPHIC",
                        "renderer_profiles": {
                            "CANVAS2D_ORTHOGRAPHIC": "ACTIVE_FALLBACK_DEFAULT",
                            "CYTOSCAPE_ELK_GRAPH": "OPT_IN_LOCAL_VENDOR" if vendor_allowlist else "UNAVAILABLE_DEFAULT_CSP",
                            "THREEJS_WEBGL2": "RESOURCE_HOLD_FOR_DELL",
                            "PIXIJS_WEBGL2": "DEFERRED_NOT_VENDORED",
                        },
                        "contexts": ["business", "financial", "rea", "model", "governance", "amelioration"],
                        "districts": [
                            "district:finances",
                            "district:operations",
                            "district:equipment",
                            "district:employees",
                            "district:customers",
                            "district:vendors",
                            "district:records",
                            "district:audit_readiness",
                            "district:amelioration",
                        ],
                        "semantic_zoom_tiers": ["MACRO", "MESO", "MICRO"],
                        "dormant_models": [
                            {"id": "qwen3_q8", "label": "Qwen3 Q8", "activity_state": "RESOURCE_HOLD_FOR_DELL"},
                            {"id": "reasongraph_q4", "label": "ReasonGraph Q4", "activity_state": "RESOURCE_HOLD_FOR_DELL"},
                            {"id": "router_lora", "label": "Router LoRA", "activity_state": "DETERMINISTIC_FALLBACK"},
                            {"id": "tldr_lora", "label": "TLDR LoRA", "activity_state": "DETERMINISTIC_FALLBACK"},
                        ],
                        "hard_budgets": {
                            "max_visible_nodes_incl_groups": 500,
                            "max_visible_edges": 1500,
                            "max_dpr": 2,
                            "idle_raf_allowed": False,
                        },
                        "governance_locks": {
                            "production": "HOLD",
                            "financial_authority": "NONE",
                            "compliance_authority": "NONE",
                            "independent_acceptance": "HOLD",
                            "live_inference": "HOLD",
                            "paid_fallback": "OFF",
                        },
                        "browser_status": "BROWSER_UNOBSERVED",
                        "operation_id": str((operation_receipt or {}).get("operation_id") or "op-standalone"),
                        "diagnostic_ref": str((operation_receipt or {}).get("diagnostic_ref") or "diag-standalone"),
                        "modules": module_digests,
                        "excluded_modules": {
                            "equipment-models.mjs": "EXCLUDED_ABSENT_THREE_DEP",
                        },
                        "obsidian_mirror_adapters": {
                            "schema": "valexii.obsidian_mirror.adapter_hooks.v1",
                            "status": "ALL_HOOKS_DISABLED_ABSENT_LOCAL",
                            "ids": ["graphology_sigma", "3d_force_graph", "ruptures", "stumpy", "outlines"],
                            "export_endpoint": "/api/imperium/obsidian-mirror-export",
                            "enabled": False,
                        },
                        "leakage_detection_adapters": {
                            "schema": "valexii.audit.leakage_adapter_hooks.v1",
                            "status": "ALL_HOOKS_DISABLED_ABSENT_LOCAL",
                            "ids": ["splink", "rapidfuzz", "followthemoney", "pyod", "benford_law_forensics"],
                            "discovery_endpoint": "/api/imperium/leakage-discovery",
                            "exposure_label": "CANDIDATE_EXPOSURE",
                            "confirmed_recovery_usd": "0.00",
                            "enabled": False,
                        },
                        "comprehension_adapters": {
                            "schema": "valexii.audit.comprehension_adapter_hooks.v1",
                            "status": "ALL_HOOKS_DISABLED_ABSENT_LOCAL",
                            "ids": ["souffle", "prov_dm", "bupar", "zeno", "vega_lite"],
                            "explain_endpoint": "/api/imperium/explain-workbench",
                            "exposure_label": "CANDIDATE_EXPOSURE",
                            "confirmed_recovery_usd": "0.00",
                            "enabled": False,
                        },
                        "host_runtime_readiness": host_runtime_readiness,
                        "cdn_allowed": False,
                        "unsafe_eval_allowed": False,
                    },
                )
                return

            if route.startswith("/dispater-web/"):
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                fname = route[len("/dispater-web/") :]
                if not fname or "/" in fname or _has_traversal_token(fname) or _DISPATER_WEB_FILENAME_RE.fullmatch(fname) is None:
                    self._send_json(400, {"error": "Invalid canonical module name"})
                    return
                if fname not in _DISPATER_WEB_ALLOWLIST:
                    self._send_json(404, {"error": "Module not allowlisted", "status": "UNAVAILABLE_MODULE"})
                    return
                web_dir = (target_root / "dispater-web").resolve()
                mpath = web_dir / fname
                if mpath.is_symlink() or not mpath.is_file() or mpath.resolve().parent != web_dir:
                    self._send_json(404, {"error": "Canonical module missing"})
                    return
                raw_m = mpath.read_bytes()
                if len(raw_m) > _MAX_DISPATER_WEB_BYTES:
                    self._send_json(422, {"error": "Canonical module exceeds byte limit"})
                    return
                content_type = (
                    "text/css; charset=utf-8"
                    if fname.endswith(".css")
                    else "application/javascript; charset=utf-8"
                )
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("X-Module-SHA256", sha256_bytes(raw_m))
                self.send_header("Content-Length", str(len(raw_m)))
                if _send_headers_safe(self) and not _write_response_bytes(self.wfile, raw_m):
                    self.close_connection = True
                return

            if route.startswith("/vendor/"):
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                fname = route[len("/vendor/") :]
                if not fname or "/" in fname or _has_traversal_token(fname) or _VENDOR_FILENAME_RE.fullmatch(fname) is None:
                    self._send_json(400, {"error": "Invalid vendor asset name"})
                    return
                entry = vendor_allowlist.get(fname)
                if entry is None:
                    self._send_json(
                        404,
                        {
                            "error": "Optional vendor asset unavailable or not allowlisted",
                            "status": "UNAVAILABLE_OPTIONAL_VENDOR",
                        },
                    )
                    return
                asset_path: Path = entry["path"]
                if asset_path.is_symlink() or not asset_path.is_file():
                    self._send_json(404, {"error": "Optional vendor asset missing"})
                    return
                raw = asset_path.read_bytes()
                if len(raw) > entry["max_bytes"]:
                    self._send_json(422, {"error": "Vendor asset exceeds byte limit"})
                    return
                if sha256_bytes(raw) != entry["sha256"]:
                    self._send_json(422, {"error": "DISPUTED_VENDOR_ASSET: sha256 mismatch"})
                    return
                content_type = (
                    "text/css; charset=utf-8"
                    if fname.endswith(".css")
                    else "application/javascript; charset=utf-8"
                )
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _API_CSP)
                self.send_header("Content-Length", str(len(raw)))
                if _send_headers_safe(self) and not _write_response_bytes(self.wfile, raw):
                    self.close_connection = True
                return

            if route == "/api/sax-os/capabilities":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                try:
                    status_payload = load_sealed_capability_status(capability_dir)
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220], "seal_state": "DISPUTED_CAPABILITY_BUNDLE"})
                    return
                self._send_json(200, status_payload)
                return

            if route.startswith("/api/sax-os/capabilities/"):
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                cap_id = route[len("/api/sax-os/capabilities/") :]
                if not cap_id or "/" in cap_id or _has_traversal_token(cap_id):
                    self._send_json(400, {"error": "Invalid capability id"})
                    return
                if cap_id not in ALLOWED_CAPABILITY_IDS:
                    self._send_json(
                        404,
                        {
                            "error": f"Unknown capability id: {cap_id}",
                            "allowed": list(ALLOWED_CAPABILITY_IDS),
                        },
                    )
                    return
                try:
                    detail_payload = load_sealed_capability_detail(cap_id, capability_dir)
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    self._send_json(422, {"error": str(exc)[:220], "seal_state": "DISPUTED_CAPABILITY_RESULT"})
                    return
                self._send_json(200, detail_payload)
                return

            if route == "/api/sax-os/self-rea":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                fmt_vals = query.get("format")
                if fmt_vals is None:
                    out_format = "json"
                elif len(fmt_vals) != 1 or fmt_vals[0] not in ("json", "mse"):
                    self._send_json(
                        400,
                        {"error": "Unsupported format; allowed: json, mse"},
                    )
                    return
                else:
                    out_format = fmt_vals[0]

                selected_manifests, bundle_err = _select_rea_manifests(query)
                if bundle_err is not None:
                    self._send_json(
                        400,
                        {
                            "error": bundle_err,
                            "allowed": sorted(manifest_registry.keys()),
                        },
                    )
                    return

                scenario_vals = query.get("scenario")
                self_rea_root = target_root
                self_rea_scenario: str | None = None
                if scenario_vals is not None:
                    if len(scenario_vals) != 1 or not scenario_vals[0]:
                        self._send_json(
                            400,
                            {
                                "error": "Provide a single scenario query parameter",
                                "allowed": ["oss_rea_adaptation"],
                            },
                        )
                        return
                    scen_id = scenario_vals[0].strip()
                    if "/" in scen_id or "\\" in scen_id or ".." in scen_id or scen_id != "oss_rea_adaptation":
                        self._send_json(
                            400,
                            {
                                "error": f"Unknown or invalid self-REA scenario: {scen_id}",
                                "allowed": ["oss_rea_adaptation"],
                            },
                        )
                        return
                    try:
                        _, _, scen_manifests, _ = resolve_rea_scenario_paths(scen_id)
                    except (ValueError, OSError) as exc:
                        self._send_json(422, {"error": str(exc)[:220]})
                        return
                    selected_manifests = scen_manifests
                    self_rea_scenario = scen_id

                try:
                    self_rea_scene = build_sax_os_self_rea_scene(
                        self_rea_root,
                        manifest_paths=selected_manifests,
                    )
                except (ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return
                if self_rea_scenario == "oss_rea_adaptation":
                    cmp_list = self_rea_scene.get("adapters", {}).get("rea_compare_diff_json", {}).get("manifests", [])
                    mnem = cmp_list[0].get("mnemosyne_record") if cmp_list else None
                    rec_counts = cmp_list[0].get("recommendation_counts") if cmp_list else {}
                    core_scene = {k: v for k, v in self_rea_scene.items() if k != "scene_sha256"}
                    core_scene["scenario_pack"] = {
                        "scenario_id": self_rea_scenario,
                        "recommendation_counts": rec_counts or {},
                        "license_review_verdict": "HOLD_LICENSE_REVIEW",
                        "behavior_verification_verdict": "UNVERIFIED_BEHAVIOR_HOLD",
                        "mnemosyne_record": mnem,
                        "hold_state": "HOLD",
                    }
                    if mnem is not None:
                        core_scene["mnemosyne_record"] = mnem
                    core_scene["scene_sha256"] = canonical_digest(core_scene)
                    self_rea_scene = core_scene

                if out_format == "mse":
                    mse_body = str(self_rea_scene["famix_model"]["mse_export"]).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("X-Frame-Options", "DENY")
                    self.send_header("Content-Security-Policy", _API_CSP)
                    self.send_header("X-Scene-SHA256", str(self_rea_scene["scene_sha256"]))
                    self.send_header("X-MSE-SHA256", str(self_rea_scene["famix_model"]["mse_sha256"]))
                    self.send_header("Content-Length", str(len(mse_body)))
                    if _send_headers_safe(self) and not _write_response_bytes(self.wfile, mse_body):
                        self.close_connection = True
                else:
                    self._send_json(200, self_rea_scene)
                return

            if route == "/api/report/reconstruction-packet":
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                dataset_vals = query.get("dataset")
                if dataset_vals is None:
                    dataset = "mesa_october"
                elif len(dataset_vals) != 1 or not dataset_vals[0]:
                    self._send_json(
                        400,
                        {
                            "error": "Provide a single dataset query parameter",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return
                else:
                    dataset = dataset_vals[0]

                if dataset not in ALLOWED_DATASETS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown dataset: {dataset}",
                            "allowed": sorted(ALLOWED_DATASETS.keys()),
                        },
                    )
                    return

                fmt_vals = query.get("format")
                if fmt_vals is None:
                    out_format = "json"
                elif len(fmt_vals) != 1 or fmt_vals[0] not in ("json", "markdown"):
                    self._send_json(
                        400,
                        {"error": "Unsupported format; allowed: json, markdown"},
                    )
                    return
                else:
                    out_format = fmt_vals[0]

                as_of_vals = query.get("as_of_date")
                as_of_str = DEFAULT_SYNTHETIC_AS_OF_DATE
                if as_of_vals is not None:
                    if len(as_of_vals) != 1:
                        self._send_json(400, {"error": "Provide a single as_of_date parameter"})
                        return
                    try:
                        as_of_str = parse_explicit_as_of_date(as_of_vals[0]).isoformat()
                    except ValueError as exc:
                        self._send_json(400, {"error": str(exc)})
                        return

                try:
                    scene = load_live_scene(
                        dataset,
                        csv_snapshots=store.list_snapshots(),
                        as_of_date=as_of_str,
                        emet_db_path=emet_db_path,
                    )
                    packet = attach_rea_pathway_graph_summary(
                        build_reconstruction_packet(dataset, scene, include_markdown=True),
                        scene,
                    )
                except (IngestError, EmetStoreError, ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return

                if out_format == "markdown":
                    self._send_markdown(
                        200,
                        str(packet["markdown"]),
                        dataset=dataset,
                        packet_sha256=str(packet["packet_sha256"]),
                    )
                else:
                    self._send_json(200, packet)
                return

            if route in _POST_ONLY_ROUTES or route in _XAELI_POST_ROUTES:
                if not self._valid_loopback_origin():
                    self._send_json(403, {"error": "invalid loopback origin"})
                    return
                self._send_json(
                    405,
                    {"error": "Method GET not allowed on POST-only route", "allowed_methods": ["POST"]},
                    allow_header="POST",
                )
                return

            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._valid_loopback_host():
                self._send_json(403, {"error": "invalid loopback host"})
                return
            if not self._valid_loopback_origin():
                self._send_json(403, {"error": "invalid loopback origin"})
                return

            parsed = urlsplit(self.path)
            route = parsed.path

            if (
                route in _GET_ONLY_ROUTES
                or route in _XAELI_GET_ROUTES
                or route.startswith("/api/sax-os/capabilities/")
                or route.startswith("/vendor/")
                or route.startswith("/dispater-web/")
            ):
                self._send_json(
                    405,
                    {"error": "Method POST not allowed on GET-only route", "allowed_methods": ["GET"]},
                    allow_header="GET",
                )
                return

            raw_body, err_code, err_msg = self._read_bounded_body()
            if err_code is not None or raw_body is None:
                self._send_json(
                    err_code or 400,
                    {"error": err_msg or "invalid request body"},
                    close_after=(err_code in (411, 413)),
                )
                return

            if route in _XAELI_POST_ROUTES:
                if len(raw_body) > MAX_XAELI_POST_BYTES:
                    self._send_json(
                        413,
                        {"error": f"XAELI payload exceeds {MAX_XAELI_POST_BYTES} byte limit"},
                        close_after=True,
                    )
                    return
                supplied_csrf = (self.headers.get("X-XAELI-CSRF") or "").strip()
                if not supplied_csrf or not hmac.compare_digest(supplied_csrf, xaeli_csrf_token):
                    self._send_json(403, {"error": "missing or invalid X-XAELI-CSRF token"})
                    return
                if not raw_body.strip():
                    self._send_json(400, {"error": "JSON body required"})
                    return
                try:
                    xpayload = json.loads(raw_body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(400, {"error": "Expected valid UTF-8 JSON body"})
                    return
                if not isinstance(xpayload, dict):
                    self._send_json(400, {"error": "JSON body must be an object"})
                    return

                if route == "/api/xaeli/model/action":
                    allowed_keys = {"action", "model_id"}
                    extra = sorted(set(xpayload.keys()) - allowed_keys)
                    if extra:
                        self._send_json(400, {"error": f"Unexpected fields: {extra}"})
                        return
                    action = str(xpayload.get("action") or "").strip().lower()
                    model_id_raw = xpayload.get("model_id")
                    model_id = str(model_id_raw).strip() if isinstance(model_id_raw, str) and model_id_raw.strip() else None
                    try:
                        status_payload = adapter.handle_action(action, model_id)
                    except XaeliAdapterError as exc:
                        self._send_json(
                            exc.status_code,
                            {
                                "error": exc.detail,
                                "error_code": exc.code,
                                "live_inference": "HOLD",
                                "paid_fallback": XAELI_PAID_FALLBACK,
                                "financial_authority": "NONE",
                                "production": "HOLD",
                            },
                        )
                        return
                    status_payload["csrf_token"] = xaeli_csrf_token
                    self._send_json(200, status_payload)
                    return

                if route == "/api/xaeli/cancel":
                    allowed_keys = {"request_id"}
                    extra = sorted(set(xpayload.keys()) - allowed_keys)
                    if extra:
                        self._send_json(400, {"error": f"Unexpected fields: {extra}"})
                        return
                    req_id = xpayload.get("request_id")
                    if not isinstance(req_id, str) or not req_id.strip():
                        self._send_json(400, {"error": "request_id string required"})
                        return
                    self._send_json(200, adapter.cancel(req_id.strip()))
                    return

                if route == "/api/xaeli/rea/inspect":
                    allowed_keys = {"kind", "target_key"}
                    extra = sorted(set(xpayload.keys()) - allowed_keys)
                    if extra:
                        self._send_json(400, {"error": f"Unexpected fields: {extra}"})
                        return
                    kind = xpayload.get("kind")
                    if not isinstance(kind, str) or not kind.strip():
                        self._send_json(400, {"error": "kind string required"})
                        return
                    target_key = xpayload.get("target_key")
                    if target_key is not None and not isinstance(target_key, str):
                        self._send_json(400, {"error": "target_key must be a string"})
                        return
                    try:
                        result = inspect_rea_authorized(
                            kind.strip(),
                            target_key=target_key.strip() if target_key else None,
                            target_root=target_root,
                        )
                    except (ValueError, OSError) as exc:
                        self._send_json(400, {"error": str(exc)[:220], "authority": "NONE"})
                        return
                    self._send_json(200, result)
                    return

                if route == "/api/xaeli/ask":
                    if not _xaeli_rate_allow():
                        self._send_json(429, {"error": "Rate limit exceeded on /api/xaeli/ask", "error_code": "RATE_LIMITED"})
                        return
                    allowed_keys = {
                        "question",
                        "workspace",
                        "dataset",
                        "scenario",
                        "rea_source",
                        "scene_revision",
                        "selected_entity_id",
                        "conversation_id",
                        "request_id",
                    }
                    extra = sorted(set(xpayload.keys()) - allowed_keys)
                    if extra:
                        self._send_json(400, {"error": f"Unexpected fields: {extra}"})
                        return
                    question = xpayload.get("question")
                    workspace = xpayload.get("workspace")
                    req_id = xpayload.get("request_id")
                    if not isinstance(question, str) or not question.strip() or len(question) > XAELI_MAX_QUESTION_CHARS:
                        self._send_json(400, {"error": f"question must be a non-empty string <= {XAELI_MAX_QUESTION_CHARS} chars"})
                        return
                    if not isinstance(workspace, str) or not workspace.strip():
                        self._send_json(400, {"error": "workspace string is required"})
                        return
                    if not isinstance(req_id, str) or not req_id.strip() or len(req_id) > 128:
                        self._send_json(400, {"error": "request_id string (1..128 chars) is required"})
                        return

                    def _opt_str(key: str) -> str | None:
                        val = xpayload.get(key)
                        if val is None:
                            return None
                        if not isinstance(val, str):
                            raise ValueError(f"{key} must be a string")
                        return val.strip() or None

                    try:
                        scene_ctx = resolve_scene_context(
                            workspace=workspace,
                            dataset=_opt_str("dataset"),
                            scenario=_opt_str("scenario"),
                            rea_source=_opt_str("rea_source"),
                            selected_entity_id=_opt_str("selected_entity_id"),
                            target_root=target_root,
                            csv_snapshots=store.list_snapshots(),
                        )
                        req_rev = _opt_str("scene_revision")
                        if req_rev and req_rev != scene_ctx["scene_revision"]:
                            self._send_json(
                                409,
                                {
                                    "error": "Stale scene revision; reload scene before asking XAELI",
                                    "error_code": "STALE_SCENE_REVISION",
                                    "requested_scene_revision": req_rev,
                                    "active_scene_revision": scene_ctx["scene_revision"],
                                },
                            )
                            return
                        prompt = build_xaeli_prompt(question, scene_ctx["envelope"])
                    except (ValueError, OSError, IngestError, EmetStoreError) as exc:
                        self._send_json(400, {"error": str(exc)[:220], "error_code": "INVALID_CONTEXT"})
                        return

                    try:
                        inf = adapter.infer(prompt=prompt, request_id=req_id.strip())
                    except XaeliAdapterError as exc:
                        self._send_json(
                            exc.status_code,
                            {
                                "error": exc.detail,
                                "error_code": exc.code,
                                "status": exc.code,
                                "live_inference": "HOLD",
                                "advisory_authority": "NONE",
                                "financial_authority": "NONE",
                                "paid_fallback": XAELI_PAID_FALLBACK,
                                "workspace": scene_ctx["workspace"],
                                "scene_revision": scene_ctx["scene_revision"],
                                "financial_summary": scene_ctx["financial_summary"],
                            },
                        )
                        return

                    try:
                        validated = validate_xaeli_response(
                            inf.text,
                            model_identity=f"{inf.provider}:{inf.model}",
                            scene_context=scene_ctx,
                            qualification_status="READY_ADVISORY_UNVERIFIED",
                            requested_scene_revision=req_rev,
                        )
                    except ValueError as exc:
                        self._send_json(
                            422,
                            {
                                "error": str(exc)[:260],
                                "error_code": "OUTPUT_VALIDATION_REJECTED",
                                "advisory_authority": "NONE",
                                "financial_authority": "NONE",
                                "paid_fallback": XAELI_PAID_FALLBACK,
                                "workspace": scene_ctx["workspace"],
                                "scene_revision": scene_ctx["scene_revision"],
                                "financial_summary": scene_ctx["financial_summary"],
                            },
                        )
                        return

                    validated["request_id"] = req_id.strip()
                    validated["live_inference"] = "READY"
                    validated["metrics"] = {
                        "latency_ms": inf.latency_ms,
                        "prompt_tokens": inf.prompt_tokens,
                        "completion_tokens": inf.completion_tokens,
                        "input_sha256": inf.input_sha256,
                        "output_sha256": inf.output_sha256,
                    }
                    self._send_json(200, validated)
                    return

            if route == "/api/intake/reset":
                store.reset()
                self._send_json(
                    200,
                    {
                        "status": "RESET_TO_XLSX_BASELINE",
                        "active_snapshot_kinds": store.active_kinds(),
                        "live_connector_active": False,
                        "financial_authority": "NONE",
                        "compliance_authority": "NONE",
                        "permitted_effect": "NONE",
                    },
                )
                return

            if route == "/api/intake/load-synthetic-pack":
                if raw_body.strip():
                    try:
                        payload = json.loads(raw_body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        self._send_json(400, {"error": "Expected valid UTF-8 JSON body"})
                        return
                    if not isinstance(payload, dict):
                        self._send_json(400, {"error": "JSON body must be an object"})
                        return
                else:
                    payload = {}

                if payload.get("authorize_read_only") is not True:
                    self._send_json(
                        403,
                        {"error": "authorize_read_only must be explicitly true"},
                    )
                    return

                try:
                    raw_pack = load_synthetic_csv_pack(authorize_read_only=True)
                    parsed_snaps = [
                        parse_csv_snapshot(
                            item["contract_kind"],
                            item["raw_csv"],
                            filename=item["filename"],
                            authorize_read_only=True,
                            synthetic_demo=True,
                        )
                        for item in raw_pack
                    ]
                except (PermissionError, ValueError, OSError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return

                active = store.replace_all(parsed_snaps)
                self._send_json(
                    200,
                    {
                        "status": "SYNTHETIC_CSV_PACK_LOADED_EPHEMERAL",
                        "telemetry_class": "SYNTHETIC_DEMO",
                        "integration_mode": "STATIC_EXPORT_SNAPSHOT",
                        "live_connector_active": False,
                        "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
                        "active_snapshot_kinds": active,
                        "snapshots": [
                            {k: v for k, v in s.items() if k != "accepted_rows"}
                            for s in parsed_snaps
                        ],
                        "financial_authority": "NONE",
                        "compliance_authority": "NONE",
                        "permitted_effect": "NONE",
                    },
                )
                return

            if route == "/api/intake/rea-sniff":
                content_type = (self.headers.get("Content-Type") or "").lower()
                max_rows = MAX_SAMPLE_ROWS
                if content_type.startswith("text/csv"):
                    query = parse_qs(parsed.query, keep_blank_values=True)
                    filename = (query.get("filename") or ["unknown.csv"])[0]
                    auth_flag = (query.get("authorize_read_only") or [""])[0].lower() == "true"
                    if "max_sample_rows" in query:
                        try:
                            max_rows = int((query.get("max_sample_rows") or [str(MAX_SAMPLE_ROWS)])[0])
                        except ValueError:
                            self._send_json(400, {"error": "max_sample_rows must be an integer"})
                            return
                    try:
                        csv_text = raw_body.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        self._send_json(400, {"error": "CSV payload must be valid UTF-8"})
                        return
                else:
                    try:
                        payload = json.loads(raw_body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        self._send_json(400, {"error": "Expected valid UTF-8 JSON body"})
                        return
                    if not isinstance(payload, dict):
                        self._send_json(400, {"error": "JSON body must be an object"})
                        return
                    filename = str(payload.get("filename") or "unknown.csv")
                    auth_flag = payload.get("authorize_read_only") is True
                    csv_val = payload.get("csv_text")
                    if not isinstance(csv_val, str):
                        self._send_json(400, {"error": "csv_text string is required"})
                        return
                    csv_text = csv_val
                    if "max_sample_rows" in payload:
                        raw_max = payload.get("max_sample_rows")
                        if isinstance(raw_max, bool) or not isinstance(raw_max, int):
                            self._send_json(400, {"error": "max_sample_rows must be an integer"})
                            return
                        max_rows = raw_max

                if not auth_flag:
                    self._send_json(
                        403,
                        {"error": "authorize_read_only must be explicitly true"},
                    )
                    return

                safe_filename = _sanitize_upload_filename(filename, "unknown.csv")
                try:
                    draft = sniff_unknown_csv(
                        csv_text,
                        filename=safe_filename,
                        authorize_read_only=True,
                        max_sample_rows=max_rows,
                    )
                except (PermissionError, ValueError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return

                # Strictly read-only: NEVER mutates session store or writes disk
                self._send_json(200, draft)
                return

            if route == "/api/intake/csv":
                content_type = (self.headers.get("Content-Type") or "").lower()
                if content_type.startswith("text/csv"):
                    query = parse_qs(parsed.query, keep_blank_values=True)
                    for qname in ("contract_kind", "filename", "authorize_read_only"):
                        qvals = query.get(qname)
                        if qvals is not None and len(qvals) != 1:
                            self._send_json(400, {"error": f"Provide a single {qname} query parameter"})
                            return
                    contract_kind = (query.get("contract_kind") or [""])[0]
                    filename = (query.get("filename") or [f"{contract_kind or 'upload'}.csv"])[0]
                    auth_flag = (query.get("authorize_read_only") or [""])[0].lower() == "true"
                    try:
                        csv_text = raw_body.decode("utf-8-sig")
                    except UnicodeDecodeError:
                        self._send_json(400, {"error": "CSV payload must be valid UTF-8"})
                        return
                else:
                    try:
                        payload = json.loads(raw_body.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        self._send_json(400, {"error": "Expected valid UTF-8 JSON body"})
                        return
                    if not isinstance(payload, dict):
                        self._send_json(400, {"error": "JSON body must be an object"})
                        return
                    contract_kind = str(payload.get("contract_kind") or "")
                    filename = str(payload.get("filename") or f"{contract_kind or 'upload'}.csv")
                    auth_flag = payload.get("authorize_read_only") is True
                    csv_val = payload.get("csv_text")
                    if not isinstance(csv_val, str):
                        self._send_json(400, {"error": "csv_text string is required"})
                        return
                    csv_text = csv_val

                if not auth_flag:
                    self._send_json(
                        403,
                        {"error": "authorize_read_only must be explicitly true"},
                    )
                    return

                if contract_kind not in CSV_CONTRACTS:
                    self._send_json(
                        400,
                        {
                            "error": f"Unknown contract_kind: {contract_kind}",
                            "allowed": sorted(CSV_CONTRACTS.keys()),
                        },
                    )
                    return

                # Sanitize display filename (strip any path traversal, backslashes, or control chars)
                safe_filename = _sanitize_upload_filename(filename, f"{contract_kind}.csv")
                try:
                    parsed_snap = parse_csv_snapshot(
                        contract_kind,
                        csv_text,
                        filename=safe_filename,
                        authorize_read_only=True,
                        synthetic_demo=False,
                    )
                except (PermissionError, ValueError) as exc:
                    self._send_json(422, {"error": str(exc)[:220]})
                    return

                active = store.put(contract_kind, parsed_snap)
                self._send_json(
                    200,
                    {
                        "status": parsed_snap["status"],
                        "coupling_state": parsed_snap["coupling_state"],
                        "integration_mode": parsed_snap["integration_mode"],
                        "live_connector_active": False,
                        "connector_activity_state": "LIVE_CONNECTOR_NOT_ACTIVE",
                        "active_snapshot_kinds": active,
                        "snapshot": {k: v for k, v in parsed_snap.items() if k != "accepted_rows"},
                        "financial_authority": "NONE",
                        "compliance_authority": "NONE",
                        "permitted_effect": "NONE",
                    },
                )
                return

            self._send_json(404, {"error": "not found"})

    return SurfaceVisualHandler


def create_visual_server(
    port: int = DEFAULT_PORT,
    html_path: Path = HTML_PATH,
    emet_db_path: Path | None = None,
    target_root: Path = ROOT,
    teardown_html_path: Path = TEARDOWN_HTML_PATH,
    rea_manifest_paths: Sequence[str | Path] | None = None,
    xaeli_adapter: XaeliModelAdapter | None = None,
    capability_dir: Path = DEFAULT_CAPABILITY_DIR,
    vendor_dir: Path | None = None,
    vendor_manifest_path: Path = _OPTIONAL_JS_MANIFEST_DEFAULT,
    continuity_summary_path: Path | None = None,
    otel_collector: Any | None = None,
    otel_projection_path: Path | None = None,
    otel_scope_id: str | None = None,
    operation_receipt: Mapping[str, Any] | None = None,
) -> ThreadingHTTPServer:
    """Create a loopback-only HTTP server (never binds non-loopback interfaces)."""
    if port != 0 and not (1024 <= port <= 65535):
        raise ValueError("Local port must be 0 (ephemeral) or within 1024..65535")
    store = _EphemeralCSVSessionStore()
    return LoopbackThreadingHTTPServer(
        (LOOPBACK_HOST, port),
        make_visual_handler(
            html_path=html_path,
            session_store=store,
            emet_db_path=emet_db_path,
            target_root=target_root,
            teardown_html_path=teardown_html_path,
            rea_manifest_paths=rea_manifest_paths,
            xaeli_adapter=xaeli_adapter,
            capability_dir=capability_dir,
            vendor_dir=vendor_dir,
            vendor_manifest_path=vendor_manifest_path,
            continuity_summary_path=continuity_summary_path,
            otel_collector=otel_collector,
            otel_projection_path=otel_projection_path,
            otel_scope_id=otel_scope_id,
            operation_receipt=operation_receipt,
        ),
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m aurex.surface_visual_server",
        description="Standalone loopback-only 3D mechanical visualizer for VALEXII / DISPATER.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DISPATER_VISUAL_PORT", str(DEFAULT_PORT))),
        help=f"Loopback TCP port on 127.0.0.1 (default: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--no-vendor",
        action="store_true",
        help="Disable mounting local /vendor/ assets (reverts CSP to DEFAULT_INLINE_ONLY).",
    )
    args = parser.parse_args(argv)
    local_vendor_dir = ROOT / "vendor"
    local_vendor_manifest = local_vendor_dir / "VERIFIED_VENDOR_MANIFEST.json"
    use_vendor = (not args.no_vendor) and local_vendor_dir.is_dir() and local_vendor_manifest.is_file()
    with create_visual_server(
        port=args.port,
        vendor_dir=local_vendor_dir if use_vendor else None,
        vendor_manifest_path=local_vendor_manifest if use_vendor else _OPTIONAL_JS_MANIFEST_DEFAULT,
    ) as server:
        renderer_line = (
            "Three.js WebGL (local /vendor/) with Canvas2D fallback"
            if use_vendor
            else "Offline Canvas2D/3D Projection (zero external CDN)"
        )
        print(
            f"VALEXII / DISPATER Surface Visual Server (HOLD | ADVISORY_ONLY | FINANCIAL_AUTHORITY=NONE)\n"
            f"Loopback URL:     http://{LOOPBACK_HOST}:{server.server_port}/\n"
            f"3D Teardown UI:   http://{LOOPBACK_HOST}:{server.server_port}/sax-os-3d-teardown\n"
            f"Scene API:        http://{LOOPBACK_HOST}:{server.server_port}/api/scene?dataset=mesa_october\n"
            f"Self-REA API:     http://{LOOPBACK_HOST}:{server.server_port}/api/sax-os/self-rea\n"
            f"Renderer:         {renderer_line}",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
