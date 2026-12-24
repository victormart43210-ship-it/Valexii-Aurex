#!/usr/bin/env python3
"""One-command CLI entry point for unified mixed-archive operation (gate + surface).

Executes the full 5-layer pipeline with ONE ``operation_id`` and ONE
``diagnostic_ref``, then serves the result through a temporary loopback-only
IMPERIUM HTTP server and retrieves ``/api/imperium/graph-projection`` over HTTP.

Zero network egress, zero mutations to protected fixtures, FINANCIAL_AUTHORITY=NONE.
"""

from __future__ import annotations

import argparse
import http.client
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.gate_operation_contract import execute_unified_archive_operation
from aurex.surface_otel import LocalOTelCollector
from aurex.surface_visual_server import create_visual_server


def run_with_loopback_projection(
    zip_path: Path,
    work_dir: Path,
    *,
    task_id: str = "unified-mixed-archive-v1",
) -> dict[str, object]:
    collector = LocalOTelCollector()
    try:
        receipt = execute_unified_archive_operation(
            zip_path,
            work_dir=work_dir,
            task_id=task_id,
            otel_collector=collector,
        )
        server = create_visual_server(
            port=0,
            target_root=ROOT,
            otel_collector=collector,
            operation_receipt=receipt,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_port
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            try:
                conn.request("GET", "/api/imperium/graph-projection")
                resp = conn.getresponse()
                raw = resp.read()
                http_status = resp.status
                http_headers = {k.lower(): v for k, v in resp.getheaders()}
            finally:
                conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    finally:
        collector.shutdown()

    projection = json.loads(raw.decode("utf-8"))
    http_receipt = {
        "http_status": http_status,
        "route": "/api/imperium/graph-projection",
        "cache_control": http_headers.get("cache-control"),
        "x_content_type_options": http_headers.get("x-content-type-options"),
        "x_frame_options": http_headers.get("x-frame-options"),
        "operation_id_match": projection.get("operation_id") == receipt["operation_id"],
        "diagnostic_ref_match": projection.get("diagnostic_ref") == receipt["diagnostic_ref"],
        "telemetry_span_count": projection.get("telemetry_summary", {}).get("span_count"),
        "projection_sha256": projection.get("projection_sha256"),
        "node_count": len(projection.get("nodes", [])),
        "edge_count": len(projection.get("edges", [])),
    }
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "http_graph_projection.json").write_text(
        json.dumps(projection, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return {
        "operation_receipt": receipt,
        "http_projection_check": http_receipt,
        "projection": projection,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run unified mixed-archive operation end-to-end.")
    parser.add_argument("zip_path", type=Path, help="Path to authorized synthetic mixed ZIP archive.")
    parser.add_argument("--work-dir", type=Path, required=True, help="Output directory for SQLite/SARIF/receipts.")
    parser.add_argument("--task-id", default="unified-mixed-archive-v1", help="Bounded task identifier.")
    args = parser.parse_args(argv)
    result = run_with_loopback_projection(args.zip_path, args.work_dir, task_id=args.task_id)
    summary = {
        "operation_id": result["operation_receipt"]["operation_id"],
        "diagnostic_ref": result["operation_receipt"]["diagnostic_ref"],
        "identity_converged": result["operation_receipt"]["identity_converged"],
        "http_projection_check": result["http_projection_check"],
    }
    print(json.dumps(summary, indent=2))
    return 0 if result["operation_receipt"]["identity_converged"] and result["http_projection_check"]["http_status"] == 200 else 1


if __name__ == "__main__":
    raise SystemExit(main())
