"""Bounded local OpenTelemetry SDK tracing connected to AUESKLIS, DISPATER, and IMPERIUM (surface layer).

NON-DELEGABLE INVARIANTS:
- Uses real upstream ``opentelemetry-api`` and ``opentelemetry-sdk`` with a
  strictly bounded in-memory exporter (``MAX_OTEL_SPANS = 64``).
- Zero external/network telemetry exporters (OTLP HTTP/gRPC permanently rejected).
- Strict typed attribute allowlist + PII/secret/free-text regex rejection.
- Emits advisory observability snapshots only; ``FINANCIAL_AUTHORITY=NONE``,
  ``PRODUCTION=HOLD``, ``INDEPENDENT_ACCEPTANCE=HOLD``.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import json
import os
import re
import stat
import tempfile
import threading
import time
from collections import deque
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

MAX_OTEL_SPANS = 64
MAX_OTEL_PROJECTION_BYTES = 262_144
OTEL_IMPERIUM_SCHEMA = "valexii.imperium.otel_summary.v1"
OTEL_PROJECTION_SCHEMA = "valexii.imperium.otel_projection.v1"
_SCOPE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

ALLOWED_EXPORTERS: frozenset[str] = frozenset({"in_memory_bounded"})

_OP_CORR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

_ATTR_SPECS: dict[str, dict[str, Any]] = {
    "component": {
        "type": str,
        "allowed": frozenset({"auesklis", "dispater", "capability_lab", "surface_server", "imperium", "intake", "audit", "gate", "surface"}),
    },
    "layer": {
        "type": str,
        "allowed": frozenset({"intake", "audit", "gate", "surface"}),
    },
    "product": {
        "type": str,
        "allowed": frozenset({"DISPATER", "MEDAURUS", "VALEXII"}),
    },
    "operation": {
        "type": str,
        "allowed": frozenset(
            {
                "auesklis.orchestrate",
                "auesklis.checkpoint",
                "auesklis.handoff",
                "dispater.reconcile",
                "dispater.fixture_check",
                "imperium.summary",
                "operation.execute",
                "intake.archive",
                "audit.treesitter",
                "audit.sarif",
                "gate.qualify",
                "surface.project",
                "synthetic.ok",
                "synthetic.fail",
            }
        ),
    },
    "operation_id": {"type": "id_regex"},
    "diagnostic_ref": {"type": "id_regex"},
    "stage": {
        "type": str,
        "allowed": frozenset({"intake", "capability_routing", "evidence_qualification", "canonical_state", "adaptive_visual"}),
    },
    "capability_id": {"type": "id_regex"},
    "status": {
        "type": str,
        "allowed": frozenset({"OK", "HOLD", "ERROR", "DENIED", "NOT_RUN", "RECONCILED_EXACT_CENTS", "DISPUTED_FINDING", "EXECUTED_VERIFIED", "CACHE_HIT", "NOT_APPLICABLE"}),
    },
    "synthetic": {"type": bool},
    "finding_count": {"type": int, "min": 0, "max": 1_000_000},
    "checkpoint_count": {"type": int, "min": 0, "max": 1_000_000},
    "duration_ms": {"type": float, "min": 0.0, "max": 3_600_000.0},
    "reconciled": {"type": bool},
    "advisory_only": {"type": bool},
}

_FORBIDDEN_KEY_RE = re.compile(
    r"(secret|token|password|passwd|api_key|prompt|source_text|ssn|dob|bank|routing|customer|email|phone|auth|cookie|credential|session|user|payload|raw)",
    re.IGNORECASE,
)
_FORBIDDEN_VAL_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{10,}|AKIA[0-9A-Z]{16}|Bearer\s+\S+|-----BEGIN|[^\s@]+@[^\s@]+\.[^\s@]+|\b\d{3}-\d{2}-\d{4}\b)",
    re.IGNORECASE,
)

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
}


class OTelGovernanceError(ValueError):
    """Fail-closed validation error for local OpenTelemetry governance rules."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


def assert_exporter_allowed(exporter_kind: str) -> str:
    if not isinstance(exporter_kind, str) or exporter_kind not in ALLOWED_EXPORTERS:
        raise OTelGovernanceError(
            "EXTERNAL_EXPORTER_FORBIDDEN",
            f"exporter {exporter_kind!r} rejected; only {sorted(ALLOWED_EXPORTERS)} permitted",
        )
    return exporter_kind


def validate_typed_otel_attributes(attrs: Mapping[str, Any]) -> dict[str, str | bool | int | float]:
    """Enforce strict typed attribute schema and reject PII/secrets/free text."""
    clean: dict[str, str | bool | int | float] = {}
    for raw_k, val in attrs.items():
        key = str(raw_k)
        spec = _ATTR_SPECS.get(key)
        if _FORBIDDEN_KEY_RE.search(key) or spec is None:
            raise OTelGovernanceError("FORBIDDEN_TELEMETRY_ATTRIBUTE", key)
        expected = spec["type"]
        if expected is bool:
            if not isinstance(val, bool):
                raise OTelGovernanceError("INVALID_TELEMETRY_TYPE", f"{key} expects bool")
            clean[key] = val
        elif expected is int:
            if isinstance(val, bool) or not isinstance(val, int):
                raise OTelGovernanceError("INVALID_TELEMETRY_TYPE", f"{key} expects int")
            if not (spec["min"] <= val <= spec["max"]):
                raise OTelGovernanceError("TELEMETRY_VALUE_OUT_OF_RANGE", f"{key}={val}")
            clean[key] = val
        elif expected is float:
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise OTelGovernanceError("INVALID_TELEMETRY_TYPE", f"{key} expects float")
            fval = float(val)
            if fval != fval or not (spec["min"] <= fval <= spec["max"]):
                raise OTelGovernanceError("TELEMETRY_VALUE_OUT_OF_RANGE", f"{key}={val}")
            clean[key] = round(fval, 3)
        elif expected == "id_regex":
            if not isinstance(val, str):
                raise OTelGovernanceError("INVALID_TELEMETRY_TYPE", f"{key} expects str identifier")
            if _FORBIDDEN_VAL_RE.search(val):
                raise OTelGovernanceError("FORBIDDEN_TELEMETRY_VALUE", key)
            if _OP_CORR_RE.fullmatch(val) is None:
                raise OTelGovernanceError("DISALLOWED_TELEMETRY_VALUE", f"{key} invalid identifier format")
            clean[key] = val
        elif expected is str:
            if not isinstance(val, str):
                raise OTelGovernanceError("INVALID_TELEMETRY_TYPE", f"{key} expects str")
            if _FORBIDDEN_VAL_RE.search(val):
                raise OTelGovernanceError("FORBIDDEN_TELEMETRY_VALUE", key)
            if val not in spec["allowed"]:
                raise OTelGovernanceError("DISALLOWED_TELEMETRY_VALUE", f"{key}={val!r}")
            clean[key] = val
        else:
            raise OTelGovernanceError("UNSUPPORTED_TELEMETRY_SPEC", key)
    return clean


class LocalOTelCollector:
    """Thread-safe bounded in-memory OpenTelemetry SDK span collector."""

    def __init__(
        self,
        *,
        max_spans: int = MAX_OTEL_SPANS,
        exporter_kind: str = "in_memory_bounded",
        instrumentation_name: str = "valexii.imperium.telemetry",
    ) -> None:
        assert_exporter_allowed(exporter_kind)
        if isinstance(max_spans, bool) or not isinstance(max_spans, int) or not (1 <= max_spans <= MAX_OTEL_SPANS):
            raise OTelGovernanceError("INVALID_SPAN_CAP", f"max_spans must be 1..{MAX_OTEL_SPANS}")

        self.max_spans = max_spans
        self.exporter_kind = exporter_kind
        self.instrumentation_name = instrumentation_name
        self._lock = threading.Lock()
        self._finished: deque[dict[str, Any]] = deque()
        self._dropped_spans = 0

        otel_trace = importlib.import_module("opentelemetry.trace")
        sdk_trace = importlib.import_module("opentelemetry.sdk.trace")
        sdk_export = importlib.import_module("opentelemetry.sdk.trace.export")

        self._otel_trace = otel_trace
        collector_ref = self

        class _BoundedExporter(sdk_export.SpanExporter):
            def export(self, spans: Sequence[Any]) -> Any:
                for sp in spans:
                    record = collector_ref._serialize_span(sp)
                    with collector_ref._lock:
                        while len(collector_ref._finished) >= collector_ref.max_spans:
                            collector_ref._finished.popleft()
                            collector_ref._dropped_spans += 1
                        collector_ref._finished.append(record)
                return sdk_export.SpanExportResult.SUCCESS

            def shutdown(self) -> None:
                return None

            def force_flush(self, timeout_millis: int = 1000) -> bool:
                return True

        self._exporter = _BoundedExporter()
        self._provider = sdk_trace.TracerProvider()
        self._provider.add_span_processor(sdk_export.SimpleSpanProcessor(self._exporter))
        self._tracer = self._provider.get_tracer(self.instrumentation_name)
        self.sdk_version = str(importlib.metadata.version("opentelemetry-sdk"))

    def _serialize_span(self, sp: Any) -> dict[str, Any]:
        ctx = sp.get_span_context()
        attrs = dict(sp.attributes or {})
        dur_ms = 0.0
        if sp.start_time is not None and sp.end_time is not None and sp.end_time >= sp.start_time:
            dur_ms = round((sp.end_time - sp.start_time) / 1_000_000.0, 3)
        return {
            "name": str(sp.name),
            "trace_id": f"{ctx.trace_id:032x}",
            "span_id": f"{ctx.span_id:016x}",
            "status_code": str(sp.status.status_code.name),
            "duration_ms": dur_ms,
            "attributes": attrs,
        }

    @contextmanager
    def span(
        self,
        span_name: str,
        *,
        attributes: Mapping[str, Any],
        error_on_exception: bool = True,
    ) -> Iterator[Any]:
        clean_attrs = validate_typed_otel_attributes(attributes)
        Status = self._otel_trace.Status
        StatusCode = self._otel_trace.StatusCode
        t0 = time.perf_counter()
        with self._tracer.start_as_current_span(span_name) as sp:
            for k, v in clean_attrs.items():
                sp.set_attribute(k, v)
            try:
                yield sp
            except Exception as exc:
                sp.set_attribute("duration_ms", round((time.perf_counter() - t0) * 1000.0, 3))
                if error_on_exception:
                    sp.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                raise
            else:
                sp.set_attribute("duration_ms", round((time.perf_counter() - t0) * 1000.0, 3))
                sp.set_status(Status(StatusCode.OK))

    def record_auesklis_handoff(self, handoff_receipt: Mapping[str, Any]) -> dict[str, Any]:
        """Observe an AUESKLIS handoff receipt without recording secrets or payloads."""
        if handoff_receipt.get("authority") != "NONE":
            raise OTelGovernanceError("AUTHORITY_VIOLATION", "AUESKLIS receipt must have authority==NONE")
        state = str(handoff_receipt.get("job_state", "UNKNOWN")).upper()
        mapped_status = "OK" if state == "SUCCEEDED" else "HOLD"
        attrs = {
            "component": "auesklis",
            "layer": "gate",
            "product": "VALEXII",
            "operation": "auesklis.handoff",
            "status": mapped_status,
            "checkpoint_count": int(handoff_receipt.get("checkpoint_count", 0)),
            "advisory_only": True,
            "synthetic": True,
        }
        with self.span("auesklis.handoff", attributes=attrs):
            pass
        return attrs

    def record_dispater_reconciliation(self, recon_result: Mapping[str, Any]) -> dict[str, Any]:
        """Observe a DISPATER reconciliation receipt without recording raw financial rows."""
        if recon_result.get("financial_authority") != "NONE":
            raise OTelGovernanceError("AUTHORITY_VIOLATION", "DISPATER result must have financial_authority==NONE")
        status_raw = str(recon_result.get("reconciliation_status", "HOLD"))
        mapped_status = status_raw if status_raw in _ATTR_SPECS["status"]["allowed"] else "HOLD"
        attrs = {
            "component": "dispater",
            "layer": "audit",
            "product": "DISPATER",
            "operation": "dispater.reconcile",
            "status": mapped_status,
            "finding_count": int(recon_result.get("duckdb_finding_count", 0)),
            "reconciled": bool(recon_result.get("reconciled", False)),
            "advisory_only": True,
            "synthetic": True,
        }
        with self.span("dispater.reconcile", attributes=attrs):
            pass
        return attrs

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            spans = list(self._finished)
            dropped = self._dropped_spans
        by_component: dict[str, int] = {}
        error_count = 0
        operation_ids: set[str] = set()
        diagnostic_refs: set[str] = set()
        for sp in spans:
            attrs = sp.get("attributes", {})
            comp = str(attrs.get("component", "unknown"))
            by_component[comp] = by_component.get(comp, 0) + 1
            if isinstance(attrs.get("operation_id"), str):
                operation_ids.add(attrs["operation_id"])
            if isinstance(attrs.get("diagnostic_ref"), str):
                diagnostic_refs.add(attrs["diagnostic_ref"])
            if sp.get("status_code") == "ERROR":
                error_count += 1
        return {
            "schema": OTEL_IMPERIUM_SCHEMA,
            "upstream_executed": True,
            "opentelemetry_sdk_version": self.sdk_version,
            "exporter_kind": self.exporter_kind,
            "network_exporter": False,
            "max_spans": self.max_spans,
            "span_count": len(spans),
            "dropped_spans": dropped,
            "error_span_count": error_count,
            "spans_by_component": dict(sorted(by_component.items())),
            "operation_ids": sorted(operation_ids),
            "diagnostic_refs": sorted(diagnostic_refs),
            "spans": spans,
            "privacy_policy": "STRICT_TYPED_ALLOWLIST_NO_SECRETS_NO_PII_NO_PROMPTS",
            "governance_locks": dict(GOVERNANCE_LOCKS),
        }

    def shutdown(self) -> None:
        self._provider.shutdown()


def _validate_scope_id(scope_id: str) -> str:
    if not isinstance(scope_id, str) or _SCOPE_ID_RE.fullmatch(scope_id) is None:
        raise OTelGovernanceError("INVALID_TELEMETRY_SCOPE", f"invalid scope_id: {scope_id!r}")
    return scope_id


def _canonical_projection_sha256(payload: Mapping[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def write_otel_projection(
    collector: LocalOTelCollector,
    projection_path: str | Path,
    *,
    scope_id: str = "default",
) -> dict[str, Any]:
    """Atomically write a bounded, privacy-filtered local telemetry projection.

    Used when producer and IMPERIUM HTTP server run in separate processes.
    Re-validates every span attribute against the strict allowlist before writing
    and refuses symlink targets or oversized payloads.
    """
    clean_scope = _validate_scope_id(scope_id)
    target = Path(projection_path)
    if ".." in target.parts:
        raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "parent traversal rejected")
    abs_target = Path(os.path.abspath(str(target)))
    if target.is_symlink() or abs_target.is_symlink():
        raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "symlink target rejected")
    for parent in abs_target.parents:
        if parent == Path("/"):
            continue
        if parent.is_symlink():
            raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "symlink parent rejected")

    snap = collector.snapshot()
    clean_spans: list[dict[str, Any]] = []
    for sp in snap["spans"][-MAX_OTEL_SPANS:]:
        attrs = validate_typed_otel_attributes(sp.get("attributes", {}))
        clean_spans.append(
            {
                "name": str(sp["name"])[:128],
                "trace_id": str(sp["trace_id"]),
                "span_id": str(sp["span_id"]),
                "status_code": str(sp["status_code"]),
                "duration_ms": float(sp["duration_ms"]),
                "attributes": attrs,
            }
        )

    core: dict[str, Any] = {
        "schema": OTEL_PROJECTION_SCHEMA,
        "scope_id": clean_scope,
        "upstream_executed": bool(snap["upstream_executed"]),
        "opentelemetry_sdk_version": str(snap["opentelemetry_sdk_version"]),
        "exporter_kind": assert_exporter_allowed(str(snap["exporter_kind"])),
        "network_exporter": False,
        "max_spans": int(snap["max_spans"]),
        "span_count": len(clean_spans),
        "dropped_spans": int(snap["dropped_spans"]),
        "error_span_count": sum(1 for sp in clean_spans if sp["status_code"] == "ERROR"),
        "spans_by_component": dict(snap["spans_by_component"]),
        "spans": clean_spans,
        "privacy_policy": "STRICT_TYPED_ALLOWLIST_NO_SECRETS_NO_PII_NO_PROMPTS",
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }
    sealed = {**core, "projection_sha256": _canonical_projection_sha256(core)}
    encoded = (json.dumps(sealed, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_OTEL_PROJECTION_BYTES:
        raise OTelGovernanceError("PROJECTION_TOO_LARGE", f"{len(encoded)} > {MAX_OTEL_PROJECTION_BYTES}")

    abs_target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".otel_proj_", suffix=".tmp", dir=str(abs_target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(encoded)
        os.replace(tmp_name, abs_target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return sealed


def load_otel_projection(
    projection_path: str | Path,
    *,
    expected_scope_id: str | None = None,
) -> dict[str, Any]:
    """Read and fail-closed verify a bounded local OpenTelemetry projection file."""
    target = Path(projection_path)
    if ".." in target.parts:
        raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "parent traversal rejected")
    abs_target = Path(os.path.abspath(str(target)))
    if target.is_symlink() or abs_target.is_symlink():
        raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "symlink target rejected")
    for parent in abs_target.parents:
        if parent == Path("/"):
            continue
        if parent.is_symlink():
            raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "symlink parent rejected")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(abs_target), flags)
    except OSError as exc:
        if exc.errno == 40:
            raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "ELOOP symlink rejected") from exc
        if exc.errno == 2:
            raise OTelGovernanceError("PROJECTION_NOT_FOUND", "telemetry projection missing") from exc
        raise OTelGovernanceError("PROJECTION_READ_FAILED", str(exc.strerror)) from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OTelGovernanceError("UNSAFE_PROJECTION_PATH", "projection must be a regular file")
        if st.st_size <= 0 or st.st_size > MAX_OTEL_PROJECTION_BYTES:
            raise OTelGovernanceError("PROJECTION_TOO_LARGE", f"size={st.st_size}")
        raw = os.read(fd, MAX_OTEL_PROJECTION_BYTES + 1)
        if len(raw) > MAX_OTEL_PROJECTION_BYTES:
            raise OTelGovernanceError("PROJECTION_TOO_LARGE", "read exceeded cap")
    finally:
        os.close(fd)

    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OTelGovernanceError("PROJECTION_MALFORMED", "invalid JSON projection") from exc
    if not isinstance(data, dict) or data.get("schema") != OTEL_PROJECTION_SCHEMA:
        raise OTelGovernanceError("PROJECTION_SCHEMA_INVALID", "unexpected projection schema")

    claimed = data.get("projection_sha256")
    core = {k: v for k, v in data.items() if k != "projection_sha256"}
    if not isinstance(claimed, str) or _canonical_projection_sha256(core) != claimed:
        raise OTelGovernanceError("PROJECTION_TAMPER_DETECTED", "projection_sha256 mismatch")

    if data.get("network_exporter") is not False:
        raise OTelGovernanceError("EXTERNAL_EXPORTER_FORBIDDEN", "projection network_exporter must be False")
    assert_exporter_allowed(str(data.get("exporter_kind", "")))

    scope_id = _validate_scope_id(str(data.get("scope_id", "")))
    if expected_scope_id is not None:
        clean_expected = _validate_scope_id(expected_scope_id)
        if scope_id != clean_expected:
            raise OTelGovernanceError("TELEMETRY_SCOPE_MISMATCH", f"expected {clean_expected!r}, got {scope_id!r}")

    spans = data.get("spans")
    if not isinstance(spans, list) or len(spans) > MAX_OTEL_SPANS:
        raise OTelGovernanceError("INVALID_SPAN_CAP", "projection spans exceed bound")

    clean_spans: list[dict[str, Any]] = []
    by_component: dict[str, int] = {}
    error_count = 0
    for sp in spans:
        if not isinstance(sp, Mapping):
            raise OTelGovernanceError("PROJECTION_MALFORMED", "span entry must be a mapping")
        attrs = validate_typed_otel_attributes(sp.get("attributes", {}))
        comp = str(attrs.get("component", "unknown"))
        by_component[comp] = by_component.get(comp, 0) + 1
        sc = str(sp.get("status_code", "UNSET"))
        if sc == "ERROR":
            error_count += 1
        clean_spans.append(
            {
                "name": str(sp.get("name", ""))[:128],
                "trace_id": str(sp.get("trace_id", "")),
                "span_id": str(sp.get("span_id", "")),
                "status_code": sc,
                "duration_ms": float(sp.get("duration_ms", 0.0)),
                "attributes": attrs,
            }
        )

    return {
        "schema": OTEL_IMPERIUM_SCHEMA,
        "source_mode": "BOUNDED_LOCAL_PROJECTION",
        "scope_id": scope_id,
        "projection_sha256": claimed,
        "integrity_scope": "LOCAL_CORRUPTION_DETECTION_ONLY",
        "upstream_executed": bool(data.get("upstream_executed", False)),
        "opentelemetry_sdk_version": str(data.get("opentelemetry_sdk_version", "UNKNOWN")),
        "exporter_kind": str(data["exporter_kind"]),
        "network_exporter": False,
        "max_spans": MAX_OTEL_SPANS,
        "span_count": len(clean_spans),
        "dropped_spans": int(data.get("dropped_spans", 0)),
        "error_span_count": error_count,
        "spans_by_component": dict(sorted(by_component.items())),
        "spans": clean_spans,
        "privacy_policy": "STRICT_TYPED_ALLOWLIST_NO_SECRETS_NO_PII_NO_PROMPTS",
        "governance_locks": dict(GOVERNANCE_LOCKS),
    }


def build_imperium_otel_summary(
    collector: LocalOTelCollector | None = None,
    *,
    projection_path: str | Path | None = None,
    expected_scope_id: str | None = None,
) -> dict[str, Any]:
    """Read-only IMPERIUM telemetry projection (never invokes external exporters)."""
    if collector is not None:
        snap = collector.snapshot()
        snap["source_mode"] = "SHARED_IN_PROCESS_COLLECTOR"
        if expected_scope_id is not None:
            snap["scope_id"] = _validate_scope_id(expected_scope_id)
        return snap
    if projection_path is not None:
        return load_otel_projection(projection_path, expected_scope_id=expected_scope_id)
    try:
        importlib.import_module("opentelemetry.sdk.trace")
        ver = str(importlib.metadata.version("opentelemetry-sdk"))
        return {
            "schema": OTEL_IMPERIUM_SCHEMA,
            "source_mode": "UNATTACHED_DEFAULT",
            "upstream_executed": False,
            "status": "READY_NO_ACTIVE_SPANS",
            "opentelemetry_sdk_version": ver,
            "exporter_kind": "in_memory_bounded",
            "network_exporter": False,
            "max_spans": MAX_OTEL_SPANS,
            "span_count": 0,
            "dropped_spans": 0,
            "error_span_count": 0,
            "spans_by_component": {},
            "spans": [],
            "privacy_policy": "STRICT_TYPED_ALLOWLIST_NO_SECRETS_NO_PII_NO_PROMPTS",
            "governance_locks": dict(GOVERNANCE_LOCKS),
        }
    except ImportError:
        return {
            "schema": OTEL_IMPERIUM_SCHEMA,
            "source_mode": "UNATTACHED_DEFAULT",
            "upstream_executed": False,
            "status": "UNAVAILABLE_HOLD",
            "opentelemetry_sdk_version": "ABSENT",
            "exporter_kind": "in_memory_bounded",
            "network_exporter": False,
            "max_spans": MAX_OTEL_SPANS,
            "span_count": 0,
            "dropped_spans": 0,
            "error_span_count": 0,
            "spans_by_component": {},
            "spans": [],
            "privacy_policy": "STRICT_TYPED_ALLOWLIST_NO_SECRETS_NO_PII_NO_PROMPTS",
            "governance_locks": dict(GOVERNANCE_LOCKS),
        }
