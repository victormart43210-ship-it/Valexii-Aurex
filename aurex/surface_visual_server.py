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
import secrets
import socket
import threading
import time
from collections import deque
from collections.abc import Mapping, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from aurex.audit_rea_registry import build_registry as build_rea_registry, inspect_authorized as inspect_rea_authorized
from aurex.dispater_ingest import IngestError
from aurex.emet_store import EmetStoreError
from aurex.intake_rea_draft import MAX_SAMPLE_ROWS, sniff_unknown_csv
from aurex.surface_xaeli_adapter import (
    PAID_FALLBACK as XAELI_PAID_FALLBACK,
    XaeliAdapterError,
    XaeliModelAdapter,
)
from aurex.surface_xaeli_context import (
    MAX_QUESTION_CHARS as XAELI_MAX_QUESTION_CHARS,
    build_xaeli_prompt,
    resolve_scene_context,
    validate_xaeli_response,
)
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
from aurex.surface_visual import (
    ALLOWED_DATASETS,
    ALLOWED_SCENARIOS,
    DISPATER_SCENARIOS,
    load_live_scene,
    load_scenario_scene,
    summarize_rea_pathway_graph,
)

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
_API_CSP = "default-src 'none'; frame-ancestors 'none'"
_MD_CSP = "default-src 'none'; sandbox; frame-ancestors 'none'"
_GET_ONLY_ROUTES: frozenset[str] = frozenset(
    {
        "/",
        "/favicon.ico",
        "/sax-os-3d-teardown",
        "/api/health",
        "/api/scene",
        "/api/sax-os/rea-scene",
        "/api/sax-os/self-rea",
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


def make_visual_handler(
    html_path: Path = HTML_PATH,
    session_store: _EphemeralCSVSessionStore | None = None,
    emet_db_path: Path | None = None,
    target_root: Path = ROOT,
    teardown_html_path: Path = TEARDOWN_HTML_PATH,
    rea_manifest_paths: Sequence[str | Path] | None = None,
    xaeli_adapter: XaeliModelAdapter | None = None,
) -> type[BaseHTTPRequestHandler]:
    """Create a loopback-locked request handler for the surface visualizer."""
    store = session_store if session_store is not None else _EphemeralCSVSessionStore()
    adapter = xaeli_adapter if xaeli_adapter is not None else XaeliModelAdapter.from_env()
    xaeli_csrf_token = secrets.token_urlsafe(32)
    xaeli_rate_lock = threading.Lock()
    xaeli_ask_timestamps: deque[float] = deque()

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
        server_version = "VALEXII-DISPATER-SurfaceVisual/0.3"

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
            if allow_header is not None:
                self.send_header("Allow", allow_header)
            if close_after:
                self.send_header("Connection", "close")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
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
            if route in _GET_ONLY_ROUTES or route in _XAELI_GET_ROUTES:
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
            self.end_headers()
            self.wfile.write(body)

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
                self.end_headers()
                return

            if route == "/":
                body = html_path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Content-Security-Policy", _CSP)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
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
                self.send_header("Content-Security-Policy", _CSP)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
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
                        "renderer": "CANVAS2D_ORTHOGRAPHIC",
                        "threejs_webgl_implemented": False,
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
                    self.end_headers()
                    self.wfile.write(mse_body)
                else:
                    self._send_json(200, self_rea_scene)
                return

            if route == "/api/report/reconstruction-packet":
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

            if route in _GET_ONLY_ROUTES or route in _XAELI_GET_ROUTES:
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
) -> ThreadingHTTPServer:
    """Create a loopback-only HTTP server (never binds non-loopback interfaces)."""
    if port != 0 and not (1024 <= port <= 65535):
        raise ValueError("Local port must be 0 (ephemeral) or within 1024..65535")
    store = _EphemeralCSVSessionStore()
    return ThreadingHTTPServer(
        (LOOPBACK_HOST, port),
        make_visual_handler(
            html_path=html_path,
            session_store=store,
            emet_db_path=emet_db_path,
            target_root=target_root,
            teardown_html_path=teardown_html_path,
            rea_manifest_paths=rea_manifest_paths,
            xaeli_adapter=xaeli_adapter,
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
    args = parser.parse_args(argv)
    with create_visual_server(port=args.port) as server:
        print(
            f"VALEXII / DISPATER Surface Visual Server (HOLD | ADVISORY_ONLY | FINANCIAL_AUTHORITY=NONE)\n"
            f"Loopback URL:     http://{LOOPBACK_HOST}:{server.server_port}/\n"
            f"3D Teardown UI:   http://{LOOPBACK_HOST}:{server.server_port}/sax-os-3d-teardown\n"
            f"Scene API:        http://{LOOPBACK_HOST}:{server.server_port}/api/scene?dataset=mesa_october\n"
            f"Self-REA API:     http://{LOOPBACK_HOST}:{server.server_port}/api/sax-os/self-rea\n"
            f"Renderer:         Offline Canvas2D/3D Projection (zero external CDN)",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
