"""127.0.0.1-only synthetic DISPATER audit demo. NOT a deployable service."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import stat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

from aurex.dispater_assessment import (
    TENANT as DEFAULT_TENANT,
)
from aurex.dispater_assessment import (
    assess_local_workbook,
    assess_workbook_batch,
)
from aurex.dispater_demo import MAX_INPUT_BYTES, build_demo_report
from aurex.dispater_ingest import IngestError, ingest_xlsx_workbook
from aurex.dispater_intelligence import InvalidSnapshot as IntelInvalidSnapshot
from aurex.dispater_pilot import InvalidSnapshot
from aurex.dispater_xlsx import MAX_UNCOMPRESSED_BYTES

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "demo" / "dispater_demo.html"
WORKBOOKS_DIR = ROOT / "examples" / "industrial_synthetic"
MAX_WORKBOOK_BODY_BYTES = 4 * 1024 * 1024


def _list_authorized_workbooks() -> list[dict[str, Any]]:
    """Return regular .xlsx fixtures inside the allowlisted synthetic directory."""
    if not WORKBOOKS_DIR.is_dir():
        return []
    entries: list[dict[str, Any]] = []
    dir_fd = os.open(WORKBOOKS_DIR, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in sorted(os.listdir(dir_fd)):
            if not name.casefold().endswith(".xlsx"):
                continue
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
            except OSError:
                continue
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
                raw = stream.read(MAX_UNCOMPRESSED_BYTES + 1)
            if len(raw) > MAX_UNCOMPRESSED_BYTES:
                continue
            entries.append({
                "name": name,
                "size_bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            })
    finally:
        os.close(dir_fd)
    return entries


def _assess_workbook_request(data: Any) -> dict[str, Any]:
    """Run the real DISPATER workbook assessment pipeline with explicit read-only grant."""
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object")
    if data.get("authorize_read_only") is not True:
        raise PermissionError(
            "Explicit read-only authorization (authorize_read_only=true) is required"
        )
    tenant_id = str(data.get("tenant_id") or DEFAULT_TENANT).strip()
    if "workbook_name" in data and data["workbook_name"] is not None:
        name = str(data["workbook_name"])
        allowed = {item["name"] for item in _list_authorized_workbooks()}
        if "/" in name or "\\" in name or name not in allowed:
            raise ValueError("Selected workbook is not in the authorized synthetic directory")
        return assess_local_workbook(
            WORKBOOKS_DIR / name, tenant_id=tenant_id, authorize_read_only=True
        )
    if "content_base64" in data and "filename" in data:
        filename = str(data["filename"])
        if not filename or "/" in filename or "\\" in filename or not filename.casefold().endswith(".xlsx"):
            raise IngestError("Expected a local .xlsx filename")
        raw = base64.b64decode(str(data["content_base64"]), validate=True)
        if not raw or len(raw) > MAX_UNCOMPRESSED_BYTES:
            raise IngestError("Workbook exceeds maximum supported byte size")
        batch = ingest_xlsx_workbook(tenant_id, filename, raw)
        _, assessment = assess_workbook_batch(tenant_id, raw, batch)
        return assessment
    raise ValueError("Provide workbook_name or a local .xlsx filename with content_base64")


def make_handler() -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "DISPATER-Synthetic/0.1"

        def _json(self, code: int, value: object) -> None:
            body = json.dumps(value, sort_keys=True).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _local_port(self) -> int:
            return cast(ThreadingHTTPServer, self.server).server_port

        def _valid_host(self) -> bool:
            port = self._local_port()
            return self.headers.get("Host") == f"127.0.0.1:{port}"

        def do_GET(self) -> None:
            if not self._valid_host():
                self._json(403, {"error": "invalid loopback host"})
                return
            if self.path == "/":
                body = HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
                    "script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                )
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/workbooks":
                self._json(200, {
                    "authority_state": "HOLD",
                    "financial_authority": "NONE",
                    "permitted_effect": "NONE",
                    "workbooks": _list_authorized_workbooks(),
                })
                return
            sector = {
                "/api/example/towing": "towing",
                "/api/example/oilfield": "oilfield",
            }.get(self.path)
            if sector:
                data = (ROOT / "examples" / f"dispater_{sector}_synthetic.json").read_text("utf-8")
                self._json(200, json.loads(data))
                return
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._valid_host():
                self._json(403, {"error": "invalid loopback host"})
                return
            origin = self.headers.get("Origin")
            if origin is not None and origin != f"http://127.0.0.1:{self._local_port()}":
                self._json(403, {"error": "invalid origin"})
                return
            if self.path not in ("/api/report", "/api/assess-workbook"):
                self._json(404, {"error": "not found"})
                return
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                self._json(415, {"error": "application/json required"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._json(400, {"error": "invalid body length"})
                return
            limit = MAX_WORKBOOK_BODY_BYTES if self.path == "/api/assess-workbook" else MAX_INPUT_BYTES
            if length < 1 or length > limit:
                self._json(413, {"error": "synthetic input size invalid or too large"})
                return
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path == "/api/assess-workbook":
                    result = _assess_workbook_request(data)
                else:
                    result = build_demo_report(data)
            except PermissionError as exc:
                self._json(403, {"error": str(exc)[:220]})
                return
            except (IngestError, IntelInvalidSnapshot, InvalidSnapshot, ValueError, OSError, UnicodeDecodeError) as exc:
                self._json(422, {"error": str(exc)[:220]})
                return
            self._json(200, result)

    return Handler


def main() -> None:
    if os.environ.get("DISPATER_ALLOW_LOCAL_SYNTHETIC_DEMO") != "1":
        raise SystemExit(
            "Set DISPATER_ALLOW_LOCAL_SYNTHETIC_DEMO=1 for fictional-data local preview"
        )
    port = int(os.environ.get("DISPATER_LOCAL_PORT", "8777"))
    if not 1024 <= port <= 65535:
        raise SystemExit("Invalid local port")
    with ThreadingHTTPServer(("127.0.0.1", port), make_handler()) as server:
        print(
            f"SYNTHETIC / HOLD — open http://127.0.0.1:{server.server_port}/; "
            "never upload real records"
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
