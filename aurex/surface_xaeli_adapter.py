"""Provider-neutral, stdlib-only local inference adapter for SAX.OS XAELI.

Reuses loopback, redirect, and byte-limit invariants from ``aurex.local_inference``
and failure classification concepts from ``aurex.provider_recovery`` without pulling
in pydantic or fastapi.

HARD LOCKS:
- PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE
- COMPLIANCE_AUTHORITY=NONE
- PERMITTED_EFFECT=NONE
- PRODUCTION=HOLD
- Never downloads models, executes shells, or binds public interfaces.
- Health HTTP 200 alone never qualifies a model as READY; bounded inference probe required.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import shutil
import struct
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

MAX_PROMPT_BYTES = 16_384
MAX_RESPONSE_BYTES = 131_072
DEFAULT_TIMEOUT_SECONDS = 30.0
MAX_TIMEOUT_SECONDS = 120.0
SAFETY_RAM_OVERHEAD_BYTES = 768 * 1024 * 1024  # 768 MiB headroom beyond weight size
DEFAULT_MODELS_DIR = Path.home() / "VALEXII_MODELS"
PAID_FALLBACK = "OFF"
FINANCIAL_AUTHORITY = "NONE"
COMPLIANCE_AUTHORITY = "NONE"
PERMITTED_EFFECT = "NONE"
PRODUCTION = "HOLD"

_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
_GGUF_SCALAR_FMT: dict[int, tuple[str, int]] = {
    0: ("B", 1),
    1: ("b", 1),
    2: ("H", 2),
    3: ("h", 2),
    4: ("I", 4),
    5: ("i", 4),
    6: ("f", 4),
    7: ("?", 1),
    10: ("Q", 8),
    11: ("q", 8),
    12: ("d", 8),
}
_GGUF_FILE_TYPES: dict[int, str] = {
    0: "ALL_F32",
    1: "MOSTLY_F16",
    2: "MOSTLY_Q4_0",
    7: "MOSTLY_Q8_0",
    12: "MOSTLY_Q4_K_S",
    15: "MOSTLY_Q4_K_M",
    17: "MOSTLY_Q5_K_M",
    18: "MOSTLY_Q6_K",
}
_WRAPPER_EXEC_RE = re.compile(r'^\s*exec\s+("([^"]+)"|\'([^\']+)\'|(\S+))', re.MULTILINE)


class ModelState(str, Enum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    DISCONNECTED = "DISCONNECTED"
    DISCOVERED = "DISCOVERED"
    UNQUALIFIED = "UNQUALIFIED"
    READY = "READY"
    BUSY = "BUSY"
    RESOURCE_HOLD = "RESOURCE_HOLD"
    LICENSE_HOLD = "LICENSE_HOLD"
    ERROR = "ERROR"


ALLOWED_MODEL_ACTIONS: frozenset[str] = frozenset(
    {"select", "probe", "disconnect", "load", "unload"}
)


class XaeliAdapterError(RuntimeError):
    """Structured error carrying a stable machine-readable code."""

    def __init__(self, code: str, detail: str, *, status_code: int = 503) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status_code = status_code


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(
        self,
        req: Any,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> Any:
        raise XaeliAdapterError("REDIRECT_FORBIDDEN", "Inference endpoint redirects are forbidden", status_code=403)


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return bool(
        ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or ip_obj.is_reserved
    )


def validate_endpoint_url(
    base_url: str,
    *,
    allow_private_lan: bool = False,
    private_allowlist: frozenset[str] | None = None,
) -> str:
    """Validate and normalize an inference endpoint URL against SSRF rules.

    - Default (loopback): accepts only ``http://127.0.0.1:<port>`` or ``http://[::1]:<port>``.
    - Private LAN (future Dell host): requires ``allow_private_lan=True`` AND explicit
      membership in server-side ``private_allowlist``. Never accepts public, link-local,
      metadata (169.254.169.254), userinfo, query, fragment, or arbitrary paths.
    """
    if not isinstance(base_url, str) or not base_url.strip():
        raise XaeliAdapterError("INVALID_ENDPOINT", "Endpoint URL must be a non-empty string", status_code=400)
    parsed = urlsplit(base_url.strip())
    if parsed.scheme not in ("http", "https"):
        raise XaeliAdapterError("INVALID_ENDPOINT", "Only http (loopback/allowlisted private) scheme is supported", status_code=400)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise XaeliAdapterError("INVALID_ENDPOINT", "Endpoint must not contain userinfo, query, or fragment", status_code=400)
    if parsed.path not in ("", "/", "/v1"):
        raise XaeliAdapterError("INVALID_ENDPOINT", "Endpoint path must be empty or /v1", status_code=400)
    raw_host = (parsed.hostname or "").strip()
    if not raw_host:
        raise XaeliAdapterError("INVALID_ENDPOINT", "Endpoint hostname missing", status_code=400)
    try:
        ip_obj = ipaddress.ip_address(raw_host)
    except ValueError as exc:
        raise XaeliAdapterError(
            "SSRF_HOST_REJECTED",
            "Inference endpoint must use a literal IP address (hostnames rejected to prevent DNS rebinding)",
            status_code=400,
        ) from exc
    if not ip_obj.is_loopback and _is_disallowed_ip(ip_obj):
        raise XaeliAdapterError("SSRF_IP_REJECTED", "Disallowed link-local, multicast, or unspecified IP", status_code=400)
    try:
        port = parsed.port
    except ValueError as exc:
        raise XaeliAdapterError("INVALID_ENDPOINT", "Invalid endpoint port", status_code=400) from exc
    if port is None or not (1024 <= port <= 65535):
        raise XaeliAdapterError("INVALID_ENDPOINT", "Explicit unprivileged port (1024..65535) required", status_code=400)

    normalized_host = f"[{ip_obj.compressed}]" if ip_obj.version == 6 else ip_obj.compressed
    canonical_root = f"{parsed.scheme}://{normalized_host}:{port}"
    if ip_obj.is_loopback:
        if parsed.scheme != "http":
            raise XaeliAdapterError("INVALID_ENDPOINT", "Loopback inference endpoints use plain http", status_code=400)
        return canonical_root

    if not allow_private_lan or not ip_obj.is_private:
        raise XaeliAdapterError("SSRF_NON_LOOPBACK_REJECTED", "Non-loopback inference endpoint rejected", status_code=403)
    if not private_allowlist or canonical_root not in private_allowlist:
        raise XaeliAdapterError("ENDPOINT_NOT_ALLOWLISTED", "Private LAN endpoint is not in server-side allowlist", status_code=403)
    return canonical_root


def validate_model_id(model_id: str) -> str:
    """Reject arbitrary paths, shell metacharacters, or traversal in model IDs."""
    if not isinstance(model_id, str):
        raise XaeliAdapterError("INVALID_MODEL_ID", "model_id must be a string", status_code=400)
    cleaned = model_id.strip()
    if not cleaned or ".." in cleaned or "\\" in cleaned or cleaned.startswith("/") or cleaned.startswith("~"):
        raise XaeliAdapterError("INVALID_MODEL_ID", "Model paths and traversal characters are forbidden", status_code=400)
    if not _MODEL_ID_RE.fullmatch(cleaned):
        raise XaeliAdapterError("INVALID_MODEL_ID", "model_id contains invalid characters", status_code=400)
    return cleaned


def probe_host_resources(disk_path: Path | None = None) -> dict[str, Any]:
    """Read actual host CPU, RAM, swap, and disk metrics using stdlib only."""
    mem_total = 0
    mem_avail = 0
    swap_total = 0
    swap_free = 0
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) < 2:
                    continue
                key = parts[0].rstrip(":")
                val_kb = int(parts[1])
                if key == "MemTotal":
                    mem_total = val_kb * 1024
                elif key == "MemAvailable":
                    mem_avail = val_kb * 1024
                elif key == "SwapTotal":
                    swap_total = val_kb * 1024
                elif key == "SwapFree":
                    swap_free = val_kb * 1024
        except (OSError, ValueError):
            pass
    disk_target = disk_path if disk_path and disk_path.exists() else Path.home()
    try:
        du = shutil.disk_usage(disk_target)
        disk_total, disk_used, disk_free = du.total, du.used, du.free
    except OSError:
        disk_total = disk_used = disk_free = 0
    return {
        "cpu_count": os.cpu_count() or 0,
        "ram_total_bytes": mem_total,
        "ram_available_bytes": mem_avail,
        "swap_total_bytes": swap_total,
        "swap_free_bytes": swap_free,
        "disk_total_bytes": disk_total,
        "disk_used_bytes": disk_used,
        "disk_free_bytes": disk_free,
        "safety_ram_overhead_bytes": SAFETY_RAM_OVERHEAD_BYTES,
    }


def _read_gguf_str(handle: Any) -> str:
    raw_len = handle.read(8)
    if len(raw_len) != 8:
        raise ValueError("truncated GGUF string length")
    length = struct.unpack("<Q", raw_len)[0]
    if length > 1_048_576:
        raise ValueError("GGUF string exceeds header cap")
    data = handle.read(length)
    if len(data) != length:
        raise ValueError("truncated GGUF string data")
    return data.decode("utf-8", errors="replace")


def _skip_or_read_gguf_val(handle: Any, val_type: int, *, read_scalar: bool = True) -> Any:
    if val_type == 8:
        return _read_gguf_str(handle)
    if val_type == 9:
        raw_hdr = handle.read(12)
        if len(raw_hdr) != 12:
            raise ValueError("truncated GGUF array header")
        elem_type, count = struct.unpack("<IQ", raw_hdr)
        if elem_type in _GGUF_SCALAR_FMT:
            _, sz = _GGUF_SCALAR_FMT[elem_type]
            handle.seek(count * sz, os.SEEK_CUR)
            return f"<array:{count}>"
        if elem_type == 8:
            for _ in range(min(count, 200_000)):
                raw_len = handle.read(8)
                if len(raw_len) != 8:
                    raise ValueError("truncated GGUF string array")
                str_len = struct.unpack("<Q", raw_len)[0]
                handle.seek(str_len, os.SEEK_CUR)
            return f"<str_array:{count}>"
        raise ValueError(f"unsupported GGUF array elem type {elem_type}")
    if val_type not in _GGUF_SCALAR_FMT:
        raise ValueError(f"unsupported GGUF value type {val_type}")
    fmt, sz = _GGUF_SCALAR_FMT[val_type]
    raw = handle.read(sz)
    if len(raw) != sz:
        raise ValueError("truncated GGUF scalar")
    return struct.unpack("<" + fmt, raw)[0] if read_scalar else None


def read_gguf_metadata(path: Path) -> dict[str, Any]:
    """Read GGUF header metadata ONLY (never reads tensor weights)."""
    info: dict[str, Any] = {
        "valid_gguf": False,
        "file_size_bytes": 0,
        "gguf_version": None,
        "n_tensors": None,
        "n_kv": None,
        "architecture": None,
        "name": None,
        "size_label": None,
        "quantization": None,
        "context_length": None,
        "num_loops": None,
        "license": "UNVERIFIED_NOT_IN_GGUF_HEADER",
        "error": None,
    }
    try:
        info["file_size_bytes"] = path.stat().st_size
        with path.open("rb") as fh:
            magic = fh.read(4)
            if magic != b"GGUF":
                info["error"] = "INVALID_MAGIC"
                return info
            hdr = fh.read(20)
            if len(hdr) != 20:
                info["error"] = "TRUNCATED_HEADER"
                return info
            ver, n_tensors, n_kv = struct.unpack("<IQQ", hdr)
            info["valid_gguf"] = True
            info["gguf_version"] = ver
            info["n_tensors"] = n_tensors
            info["n_kv"] = n_kv
            for _ in range(min(n_kv, 256)):
                key = _read_gguf_str(fh)
                raw_t = fh.read(4)
                if len(raw_t) != 4:
                    break
                vt = struct.unpack("<I", raw_t)[0]
                val = _skip_or_read_gguf_val(fh, vt)
                if key == "general.architecture":
                    info["architecture"] = str(val)
                elif key == "general.name":
                    info["name"] = str(val)
                elif key == "general.size_label":
                    info["size_label"] = str(val)
                elif key == "general.file_type" and isinstance(val, int):
                    info["quantization"] = _GGUF_FILE_TYPES.get(val, f"FILE_TYPE_{val}")
                elif key == "general.license":
                    info["license"] = str(val)
                elif key.endswith(".context_length") and isinstance(val, int):
                    info["context_length"] = val
                elif key.endswith(".num_loops") and isinstance(val, int):
                    info["num_loops"] = val
    except (OSError, ValueError, struct.error) as exc:
        info["error"] = f"HEADER_PARSE_ERROR:{type(exc).__name__}"
    return info


def _inspect_runtime_binary(name: str) -> dict[str, Any]:
    path_str = shutil.which(name)
    if not path_str:
        return {
            "runtime": name,
            "path": None,
            "status": "NOT_INSTALLED",
            "target_exists": False,
            "detail": f"{name} not found on PATH",
        }
    bin_path = Path(path_str)
    # Detect shell wrapper pointing to a missing binary (e.g., broken llama.cpp wrapper).
    try:
        if bin_path.is_file() and bin_path.stat().st_size <= 8192:
            head = bin_path.read_bytes()[:2048]
            if head.startswith(b"#!"):
                text = head.decode("utf-8", errors="ignore")
                match = _WRAPPER_EXEC_RE.search(text)
                if match:
                    target = match.group(2) or match.group(3) or match.group(4) or ""
                    if target.startswith("/") and not Path(target).exists():
                        return {
                            "runtime": name,
                            "path": str(bin_path),
                            "status": "BROKEN_WRAPPER",
                            "target_path": target,
                            "target_exists": False,
                            "detail": f"Wrapper targets missing binary: {target}",
                        }
    except OSError:
        pass
    return {
        "runtime": name,
        "path": str(bin_path),
        "status": "PRESENT_UNQUALIFIED",
        "target_exists": True,
        "detail": "Binary present; runtime inference qualification not yet verified",
    }


def discover_runtimes() -> list[dict[str, Any]]:
    return [_inspect_runtime_binary(name) for name in ("llama-server", "llama-cli", "ollama")]


def discover_local_models(
    models_dir: Path = DEFAULT_MODELS_DIR,
    resources: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Inventory GGUF files in the authorized models directory without loading weights."""
    res = resources if resources is not None else probe_host_resources(models_dir)
    mem_budget = int(res.get("ram_available_bytes", 0)) + int(res.get("swap_free_bytes", 0))
    found: list[dict[str, Any]] = []
    if not models_dir.is_dir():
        return found
    for entry in sorted(models_dir.rglob("*.gguf")):
        if entry.is_symlink() or not entry.is_file():
            continue
        rel_id = str(entry.relative_to(models_dir)).replace("\\", "/")
        meta = read_gguf_metadata(entry)
        size_bytes = int(meta.get("file_size_bytes", 0))
        required_bytes = size_bytes + SAFETY_RAM_OVERHEAD_BYTES
        arch = meta.get("architecture")
        # Known local license note for Nanbeige4.3-3B remains UNVERIFIED until pinned model card is checked.
        state = ModelState.DISCOVERED
        hold_reason = None
        if not meta.get("valid_gguf"):
            state = ModelState.ERROR
            hold_reason = str(meta.get("error") or "INVALID_GGUF")
        elif mem_budget < required_bytes:
            state = ModelState.RESOURCE_HOLD
            hold_reason = (
                f"Requires ~{required_bytes // (1024 * 1024)} MiB free RAM+swap "
                f"({size_bytes // (1024 * 1024)} MiB weights + 768 MiB headroom); "
                f"only {mem_budget // (1024 * 1024)} MiB available."
            )
        compatibility_note = None
        if arch == "nanbeige":
            compatibility_note = "Custom looped architecture (nanbeige); requires llama.cpp build with nanbeige support."
        found.append(
            {
                "model_id": rel_id,
                "backend": "llama.cpp",
                "source": "LOCAL_GGUF_DIR",
                "display_name": meta.get("name") or entry.stem,
                "architecture": arch or "UNKNOWN",
                "family": "llama" if (arch and "llama" in str(arch).lower()) else str(arch or "UNKNOWN"),
                "size_bytes": size_bytes,
                "required_ram_bytes": required_bytes,
                "quantization": meta.get("quantization") or "UNKNOWN",
                "context_length": meta.get("context_length"),
                "num_loops": meta.get("num_loops"),
                "license": meta.get("license"),
                "compatibility_note": compatibility_note,
                "state": state.value,
                "hold_reason": hold_reason,
                "qualified": False,
                "load_supported": False,
            }
        )
    return found


@dataclass(frozen=True)
class InferenceResult:
    provider: str
    model: str
    text: str
    input_sha256: str
    output_sha256: str
    latency_ms: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    verified: bool = False
    authority_granted: bool = False


@dataclass
class _ModelRecord:
    model_id: str
    backend: str
    display_name: str
    endpoint_url: str | None = None
    source: str = "CONFIGURED"
    state: ModelState = ModelState.NOT_CONFIGURED
    hold_reason: str | None = None
    architecture: str = "UNKNOWN"
    family: str = "UNKNOWN"
    size_bytes: int = 0
    required_ram_bytes: int = 0
    quantization: str = "UNKNOWN"
    context_length: int | None = None
    num_loops: int | None = None
    license: str = "UNVERIFIED"
    compatibility_note: str | None = None
    qualified: bool = False
    last_probe_at: float | None = None
    last_latency_ms: float | None = None
    last_error: str | None = None
    last_prompt_tokens: int | None = None
    last_completion_tokens: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "backend": self.backend,
            "display_name": self.display_name,
            "source": self.source,
            "state": self.state.value,
            "hold_reason": self.hold_reason,
            "architecture": self.architecture,
            "family": self.family,
            "size_bytes": self.size_bytes,
            "required_ram_bytes": self.required_ram_bytes,
            "quantization": self.quantization,
            "context_length": self.context_length,
            "num_loops": self.num_loops,
            "license": self.license,
            "compatibility_note": self.compatibility_note,
            "qualified": self.qualified,
            "last_probe_at": self.last_probe_at,
            "last_latency_ms": self.last_latency_ms,
            "last_error": self.last_error,
            "last_prompt_tokens": self.last_prompt_tokens,
            "last_completion_tokens": self.last_completion_tokens,
            "endpoint_configured": bool(self.endpoint_url),
            "paid_fallback": PAID_FALLBACK,
            "financial_authority": FINANCIAL_AUTHORITY,
        }


TransportFn = Callable[[str, str, str, float, threading.Event], tuple[str, int | None, int | None]]


class XaeliModelAdapter:
    """Thread-safe, single-flight provider-neutral model adapter."""

    def __init__(
        self,
        *,
        models_dir: Path = DEFAULT_MODELS_DIR,
        default_endpoint_url: str | None = None,
        default_backend: str = "llama.cpp",
        default_model_id: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        allow_private_lan: bool = False,
        private_allowlist: frozenset[str] | None = None,
        transport: TransportFn | None = None,
    ) -> None:
        if default_backend not in ("llama.cpp", "ollama"):
            raise XaeliAdapterError("UNSUPPORTED_BACKEND", "Backend must be llama.cpp or ollama", status_code=400)
        if not (0 < timeout_seconds <= MAX_TIMEOUT_SECONDS):
            raise XaeliAdapterError("INVALID_TIMEOUT", "Timeout must be between 0 and 120 seconds", status_code=400)
        self._models_dir = models_dir
        self._timeout_seconds = timeout_seconds
        self._allow_private_lan = allow_private_lan
        self._private_allowlist = private_allowlist or frozenset()
        self._transport = transport  # injectable for clearly labeled unit tests only
        self._state_lock = threading.Lock()
        self._inference_lock = threading.Lock()
        self._active_request_id: str | None = None
        self._active_cancel_event: threading.Event | None = None
        self._active_model_id: str | None = None
        self._endpoint_url: str | None = None
        self._default_backend = default_backend
        self._models: dict[str, _ModelRecord] = {}
        self._resources = probe_host_resources(models_dir)
        self._runtimes = discover_runtimes()

        if default_endpoint_url:
            self._endpoint_url = validate_endpoint_url(
                default_endpoint_url,
                allow_private_lan=allow_private_lan,
                private_allowlist=self._private_allowlist,
            )

        for item in discover_local_models(models_dir, self._resources):
            mid = str(item["model_id"])
            self._models[mid] = _ModelRecord(
                model_id=mid,
                backend=str(item["backend"]),
                display_name=str(item["display_name"]),
                endpoint_url=self._endpoint_url,
                source=str(item["source"]),
                state=ModelState(str(item["state"])),
                hold_reason=item.get("hold_reason"),
                architecture=str(item.get("architecture") or "UNKNOWN"),
                family=str(item.get("family") or "UNKNOWN"),
                size_bytes=int(item.get("size_bytes") or 0),
                required_ram_bytes=int(item.get("required_ram_bytes") or 0),
                quantization=str(item.get("quantization") or "UNKNOWN"),
                context_length=item.get("context_length"),
                num_loops=item.get("num_loops"),
                license=str(item.get("license") or "UNVERIFIED"),
                compatibility_note=item.get("compatibility_note"),
                qualified=False,
            )

        if default_model_id:
            clean_id = validate_model_id(default_model_id)
            if clean_id not in self._models:
                self._models[clean_id] = _ModelRecord(
                    model_id=clean_id,
                    backend=default_backend,
                    display_name=clean_id,
                    endpoint_url=self._endpoint_url,
                    source="CONFIGURED_ENDPOINT",
                    state=ModelState.DISCONNECTED if not self._endpoint_url else ModelState.UNQUALIFIED,
                )
            self._active_model_id = clean_id

    @classmethod
    def from_env(cls) -> XaeliModelAdapter:
        raw_allowlist = os.environ.get("SAX_OS_DELL_ALLOWLIST", "").strip()
        allowlist = frozenset(item.strip().rstrip("/") for item in raw_allowlist.split(",") if item.strip())
        endpoint = os.environ.get("SAX_OS_MODEL_ENDPOINT", "").strip() or None
        backend = os.environ.get("SAX_OS_MODEL_BACKEND", "llama.cpp").strip() or "llama.cpp"
        model_id = os.environ.get("SAX_OS_MODEL_ID", "").strip() or None
        models_dir = Path(os.environ.get("VALEXII_MODELS_DIR", str(DEFAULT_MODELS_DIR)))
        return cls(
            models_dir=models_dir,
            default_endpoint_url=endpoint,
            default_backend=backend,
            default_model_id=model_id,
            allow_private_lan=bool(allowlist),
            private_allowlist=allowlist,
        )

    def _http_health_check(self, endpoint_url: str, backend: str) -> bool:
        path = "/api/tags" if backend == "ollama" else "/health"
        req = Request(f"{endpoint_url}{path}", headers={"Accept": "application/json"}, method="GET")
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(req, timeout=3.0) as resp:
                return getattr(resp, "status", 0) == 200
        except (HTTPError, URLError, TimeoutError, OSError, XaeliAdapterError):
            return False

    def _http_infer(
        self,
        endpoint_url: str,
        backend: str,
        model_id: str,
        prompt: str,
        timeout_seconds: float,
        cancel_event: threading.Event,
    ) -> tuple[str, int | None, int | None]:
        if cancel_event.is_set():
            raise XaeliAdapterError("CANCELLED", "Inference request cancelled before dispatch", status_code=499)
        if backend == "ollama":
            path = "/api/generate"
            body = json.dumps({"model": model_id, "prompt": prompt, "stream": False}).encode("utf-8")
        else:
            path = "/v1/chat/completions"
            body = json.dumps(
                {
                    "model": model_id,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.0,
                    "stream": False,
                }
            ).encode("utf-8")
        req = Request(
            f"{endpoint_url}{path}",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        try:
            with opener.open(req, timeout=timeout_seconds) as resp:
                if cancel_event.is_set():
                    raise XaeliAdapterError("CANCELLED", "Inference request cancelled", status_code=499)
                if getattr(resp, "status", 0) != 200:
                    raise XaeliAdapterError("RUNTIME_HTTP_ERROR", "Inference runtime returned non-200 status", status_code=502)
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except XaeliAdapterError:
            raise
        except TimeoutError as exc:
            raise XaeliAdapterError("TIMEOUT", "Inference request timed out", status_code=504) from exc
        except (HTTPError, URLError, OSError) as exc:
            if isinstance(exc, URLError) and isinstance(exc.reason, TimeoutError):
                raise XaeliAdapterError("TIMEOUT", "Inference request timed out", status_code=504) from exc
            raise XaeliAdapterError("RUNTIME_UNAVAILABLE", f"Inference runtime unavailable ({type(exc).__name__})", status_code=503) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise XaeliAdapterError("RESPONSE_TOO_LARGE", "Model response exceeded 128 KiB limit", status_code=502)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise XaeliAdapterError("MALFORMED_RUNTIME_RESPONSE", "Runtime response is not valid JSON", status_code=502) from exc
        if not isinstance(data, dict):
            raise XaeliAdapterError("MALFORMED_RUNTIME_RESPONSE", "Runtime response must be a JSON object", status_code=502)
        if backend == "ollama":
            text = data.get("response")
            pt = data.get("prompt_eval_count")
            ct = data.get("eval_count")
        else:
            choices = data.get("choices")
            if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                raise XaeliAdapterError("MALFORMED_RUNTIME_RESPONSE", "Missing choices array in runtime response", status_code=502)
            msg = choices[0].get("message")
            text = msg.get("content") if isinstance(msg, dict) else None
            usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            pt = usage.get("prompt_tokens")
            ct = usage.get("completion_tokens")
        if not isinstance(text, str) or not text.strip():
            raise XaeliAdapterError("EMPTY_MODEL_RESPONSE", "Model returned empty text", status_code=502)
        return (
            text,
            pt if isinstance(pt, int) and pt >= 0 else None,
            ct if isinstance(ct, int) and ct >= 0 else None,
        )

    def _get_record_or_raise(self, model_id: str) -> _ModelRecord:
        clean_id = validate_model_id(model_id)
        rec = self._models.get(clean_id)
        if rec is None:
            raise XaeliAdapterError("UNKNOWN_MODEL", f"Model '{clean_id}' is not configured or discovered", status_code=400)
        return rec

    def list_models(self) -> list[dict[str, Any]]:
        with self._state_lock:
            return [self._models[k].to_dict() for k in sorted(self._models.keys())]

    def status(self) -> dict[str, Any]:
        with self._state_lock:
            active_rec = self._models.get(self._active_model_id) if self._active_model_id else None
            if self._inference_lock.locked():
                overall_state = ModelState.BUSY.value
            elif active_rec is not None:
                overall_state = active_rec.state.value
            elif self._models:
                states = {m.state for m in self._models.values()}
                if ModelState.RESOURCE_HOLD in states and len(states) == 1:
                    overall_state = ModelState.RESOURCE_HOLD.value
                else:
                    overall_state = ModelState.DISCONNECTED.value
            else:
                overall_state = ModelState.NOT_CONFIGURED.value
            live_ready = bool(active_rec and active_rec.qualified and active_rec.state == ModelState.READY)
            return {
                "state": overall_state,
                "live_inference": "READY" if live_ready else "HOLD",
                "active_model": active_rec.to_dict() if active_rec else None,
                "active_request_id": self._active_request_id,
                "endpoint_configured": bool(self._endpoint_url),
                "models": [self._models[k].to_dict() for k in sorted(self._models.keys())],
                "runtimes": list(self._runtimes),
                "resources": dict(self._resources),
                "paid_fallback": PAID_FALLBACK,
                "financial_authority": FINANCIAL_AUTHORITY,
                "compliance_authority": COMPLIANCE_AUTHORITY,
                "permitted_effect": PERMITTED_EFFECT,
                "production": PRODUCTION,
                "architecture_modes": {
                    "local_loopback": "ACTIVE_CONTRACT",
                    "dell_private_lan": "ALLOWLIST_ENABLED" if self._allow_private_lan else "DISABLED_BY_DEFAULT",
                    "external_endpoint": "DISABLED_BY_DEFAULT",
                },
            }

    def select_model(self, model_id: str) -> dict[str, Any]:
        with self._state_lock:
            rec = self._get_record_or_raise(model_id)
            self._active_model_id = rec.model_id
        return self.status()

    def disconnect(self) -> dict[str, Any]:
        with self._state_lock:
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
            if self._active_model_id and self._active_model_id in self._models:
                rec = self._models[self._active_model_id]
                if rec.state != ModelState.RESOURCE_HOLD:
                    rec.state = ModelState.DISCONNECTED
                rec.qualified = False
            self._active_model_id = None
        return self.status()

    def probe_model(self, model_id: str | None = None) -> dict[str, Any]:
        """Qualify a model via a bounded real inference call (health 200 alone never sets READY)."""
        with self._state_lock:
            target_id = model_id or self._active_model_id
            if not target_id:
                raise XaeliAdapterError("NO_MODEL_SELECTED", "Select a configured model before probing", status_code=400)
            rec = self._get_record_or_raise(target_id)
            if rec.state == ModelState.RESOURCE_HOLD:
                raise XaeliAdapterError(
                    "RESOURCE_HOLD",
                    rec.hold_reason or "Insufficient host RAM/swap to load model",
                    status_code=503,
                )
            endpoint = rec.endpoint_url or self._endpoint_url
            if self._transport is None and not endpoint:
                rec.state = ModelState.DISCONNECTED
                rec.qualified = False
                rec.last_error = "NO_RUNTIME_ENDPOINT"
                raise XaeliAdapterError("DISCONNECTED", "No local or allowlisted Dell inference endpoint configured", status_code=503)

            # Health HTTP 200 only advances to UNQUALIFIED; READY requires inference success below.
            if self._transport is None and endpoint:
                healthy = self._http_health_check(endpoint, rec.backend)
                if not healthy:
                    rec.state = ModelState.DISCONNECTED
                    rec.qualified = False
                    rec.last_error = "HEALTH_CHECK_FAILED"
                    raise XaeliAdapterError("DISCONNECTED", "Inference runtime health check failed", status_code=503)
                rec.state = ModelState.UNQUALIFIED
            self._active_model_id = rec.model_id

        probe_prompt = (
            'Reply with ONLY a compact JSON object matching: '
            '{"answer":"READY","observations":[],"inferences":[],"uncertainties":[],'
            '"recommendations":[],"evidence_references":[],"proposed_interface_actions":[]}'
        )
        try:
            res = self.infer(prompt=probe_prompt, request_id=f"probe-{int(time.time() * 1000)}", allow_unqualified=True)
        except XaeliAdapterError as exc:
            with self._state_lock:
                rec.state = ModelState.UNQUALIFIED if exc.code in ("EMPTY_MODEL_RESPONSE", "MALFORMED_RUNTIME_RESPONSE") else ModelState.ERROR
                if exc.code in ("DISCONNECTED", "RUNTIME_UNAVAILABLE"):
                    rec.state = ModelState.DISCONNECTED
                rec.qualified = False
                rec.last_error = exc.code
            raise

        with self._state_lock:
            rec.qualified = True
            rec.state = ModelState.READY
            rec.last_probe_at = time.time()
            rec.last_latency_ms = res.latency_ms
            rec.last_prompt_tokens = res.prompt_tokens
            rec.last_completion_tokens = res.completion_tokens
            rec.last_error = None
        return self.status()

    def handle_action(self, action: str, model_id: str | None = None) -> dict[str, Any]:
        if action not in ALLOWED_MODEL_ACTIONS:
            raise XaeliAdapterError("INVALID_ACTION", f"Unsupported model action: {action}", status_code=400)
        if action == "select":
            if not model_id:
                raise XaeliAdapterError("MISSING_MODEL_ID", "model_id required for select", status_code=400)
            return self.select_model(model_id)
        if action == "disconnect":
            return self.disconnect()
        if action == "probe":
            return self.probe_model(model_id)
        if action in ("load", "unload"):
            target_id = model_id or self._active_model_id
            if target_id:
                with self._state_lock:
                    rec = self._get_record_or_raise(target_id)
                    if rec.state == ModelState.RESOURCE_HOLD and action == "load":
                        raise XaeliAdapterError(
                            "RESOURCE_HOLD",
                            rec.hold_reason or "Host RAM/swap insufficient to load model",
                            status_code=503,
                        )
            raise XaeliAdapterError(
                "UNSUPPORTED_RUNTIME_OPERATION",
                f"Explicit {action} requires a connected runtime management API; automatic model loading is disabled",
                status_code=501,
            )
        raise XaeliAdapterError("INVALID_ACTION", "Unsupported model action", status_code=400)

    def cancel(self, request_id: str) -> dict[str, Any]:
        with self._state_lock:
            if not request_id or request_id != self._active_request_id:
                return {"cancelled": False, "request_id": request_id, "reason": "NO_MATCHING_ACTIVE_REQUEST"}
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
            return {"cancelled": True, "request_id": request_id}

    def infer(
        self,
        *,
        prompt: str,
        request_id: str,
        allow_unqualified: bool = False,
        timeout_seconds: float | None = None,
    ) -> InferenceResult:
        if not isinstance(prompt, str) or not prompt.strip():
            raise XaeliAdapterError("EMPTY_PROMPT", "Prompt must be non-empty", status_code=400)
        prompt_bytes = prompt.encode("utf-8")
        if len(prompt_bytes) > MAX_PROMPT_BYTES:
            raise XaeliAdapterError("PROMPT_TOO_LARGE", f"Prompt exceeds {MAX_PROMPT_BYTES} byte budget", status_code=413)
        eff_timeout = self._timeout_seconds if timeout_seconds is None else timeout_seconds
        if not (0 < eff_timeout <= MAX_TIMEOUT_SECONDS):
            raise XaeliAdapterError("INVALID_TIMEOUT", "Invalid inference timeout", status_code=400)

        with self._state_lock:
            if not self._active_model_id or self._active_model_id not in self._models:
                raise XaeliAdapterError("DISCONNECTED", "No active qualified model selected", status_code=503)
            rec = self._models[self._active_model_id]
            if rec.state == ModelState.RESOURCE_HOLD:
                raise XaeliAdapterError("RESOURCE_HOLD", rec.hold_reason or "Insufficient host RAM/swap", status_code=503)
            if not allow_unqualified and (not rec.qualified or rec.state != ModelState.READY):
                raise XaeliAdapterError("MODEL_UNQUALIFIED", f"Model '{rec.model_id}' is in state {rec.state.value}, not READY", status_code=503)
            endpoint = rec.endpoint_url or self._endpoint_url
            if self._transport is None and not endpoint:
                raise XaeliAdapterError("DISCONNECTED", "No inference runtime endpoint configured", status_code=503)

        if not self._inference_lock.acquire(blocking=False):
            raise XaeliAdapterError("BUSY", "Another inference request is currently active (single-flight limit = 1)", status_code=409)

        cancel_event = threading.Event()
        with self._state_lock:
            self._active_request_id = request_id
            self._active_cancel_event = cancel_event

        start = time.perf_counter()
        try:
            if self._transport is not None:
                text, pt, ct = self._transport(rec.backend, rec.model_id, prompt, eff_timeout, cancel_event)
            else:
                text, pt, ct = self._http_infer(
                    endpoint or "",
                    rec.backend,
                    rec.model_id,
                    prompt,
                    eff_timeout,
                    cancel_event,
                )
            if cancel_event.is_set():
                raise XaeliAdapterError("CANCELLED", "Inference request cancelled", status_code=499)
            if not isinstance(text, str) or not text.strip():
                raise XaeliAdapterError("EMPTY_MODEL_RESPONSE", "Model returned empty output", status_code=502)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            with self._state_lock:
                rec.last_latency_ms = latency_ms
                rec.last_prompt_tokens = pt
                rec.last_completion_tokens = ct
            return InferenceResult(
                provider=rec.backend,
                model=rec.model_id,
                text=text,
                input_sha256=hashlib.sha256(prompt_bytes).hexdigest(),
                output_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                latency_ms=latency_ms,
                prompt_tokens=pt,
                completion_tokens=ct,
                verified=False,
                authority_granted=False,
            )
        finally:
            with self._state_lock:
                if self._active_request_id == request_id:
                    self._active_request_id = None
                    self._active_cancel_event = None
            self._inference_lock.release()
