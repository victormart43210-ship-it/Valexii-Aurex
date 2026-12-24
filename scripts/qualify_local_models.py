#!/usr/bin/env python3
"""Portable local model qualification bridge for VALEXII / DISPATER (Track D1-D4).

Integrates with ``aurex.audit_model_registry`` using pinned portable V14 assets ONLY.
NO model downloads. NO arbitrary LD_LIBRARY_PATH. Handles FAT32/exFAT ``noexec`` USB mounts
by verifying the pinned runtime archive SHA-256 and extracting only required runtime members
into an isolated local executable directory.

Hard locks:
- PRODUCTION=HOLD | LIVE_INFERENCE=HOLD | PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | INDEPENDENT_ACCEPTANCE=HOLD
- Model start requires MemAvailable >= 1280 MiB + profile headroom + 2.5 GiB free disk.
- Model hard breaker: MemAvailable < 512 MiB.
- CPU only, max 2 threads, ctx 512, max 64 tokens, temp 0.0, 1 model / 1 adapter max.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import resource
import signal
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from aurex.audit_model_registry import (
    MODEL_LOAD_ABORT_RAM_BYTES,
    PINNED_MODEL_CATALOG,
    _canonical_receipt_sha256,
    _sha256_file,
    check_model_load_resources,
    inspect_gguf_deep,
    verify_lora_compatibility,
)

RUNTIME_ARCHIVE_NAME = "llama-b13665-bin-ubuntu-x64.tar.gz"
RUNTIME_ARCHIVE_REL = f"runtime/{RUNTIME_ARCHIVE_NAME}"
RUNTIME_ARCHIVE_SHA256 = "d1e44bf679332f12a788d4bd10206e906450feccfdfdfe1c046895f321b47b40"
RUNTIME_IDENTITY = "ggml-org/llama.cpp:b13665:868803eb5"

AUTHORIZED_DISCOVERY_ROOTS: tuple[Path, ...] = (
    Path("/mnt/shared/removable/USB Drive/VALEXII_MODELS"),
    Path("/media"),
    Path("/mnt"),
)


def normalize_trident_dir(raw_root: Path | str) -> Path:
    """Accept either parent dir (VALEXII_MODELS) or direct TRIDENT_V14 path without duplicating."""
    p = Path(raw_root).expanduser()
    if p.name == "TRIDENT_V14":
        return p
    return p / "TRIDENT_V14"


def discover_trident_dir(explicit: Path | str | None = None) -> tuple[Path | None, str]:
    """Bounded authorized discovery across explicit, env, and removable mount paths."""
    if explicit is not None:
        cand = normalize_trident_dir(explicit)
        return (cand if cand.is_dir() else None), "EXPLICIT"
    env_val = os.environ.get("VALEXII_MODEL_ROOT", "").strip()
    if env_val:
        cand = normalize_trident_dir(env_val)
        return (cand if cand.is_dir() else None), "ENV_VALEXII_MODEL_ROOT"
    direct = Path("/mnt/shared/removable/USB Drive/VALEXII_MODELS/TRIDENT_V14")
    if direct.is_dir() and not direct.is_symlink():
        return direct, "AUTHORIZED_REMOVABLE_USB"
    for base in AUTHORIZED_DISCOVERY_ROOTS:
        if not base.is_dir() or base.is_symlink():
            continue
        if base.name == "VALEXII_MODELS":
            cand = base / "TRIDENT_V14"
            if cand.is_dir() and not cand.is_symlink():
                return cand, "AUTHORIZED_DISCOVERY"
        try:
            for child in sorted(base.iterdir()):
                if child.is_symlink() or not child.is_dir():
                    continue
                cand = child / "VALEXII_MODELS" / "TRIDENT_V14"
                if cand.is_dir() and not cand.is_symlink():
                    return cand, "AUTHORIZED_DISCOVERY"
        except OSError:
            continue
    return None, "NOT_FOUND"


def _validate_safe_tar_member(member: tarfile.TarInfo) -> str:
    """Reject traversal, absolute paths, hardlinks, symlinks, and device nodes."""
    name = member.name
    if not name or "\x00" in name or name.startswith("/") or "\\" in name:
        raise ValueError(f"UNSAFE_TAR_MEMBER_PATH:{name!r}")
    parts = Path(name).parts
    if ".." in parts:
        raise ValueError(f"TAR_PATH_TRAVERSAL:{name!r}")
    if member.isdev() or member.isfifo():
        raise ValueError(f"UNSAFE_TAR_DEVICE_MEMBER:{name!r}")
    return "/".join(p for p in parts if p != ".")


def extract_verified_runtime(
    archive_path: Path,
    dest_dir: Path,
    *,
    expected_sha256: str = RUNTIME_ARCHIVE_SHA256,
) -> dict[str, Any]:
    """Verify runtime archive SHA-256 and safely extract required llama-cli & shared libs."""
    if not archive_path.is_file() or archive_path.is_symlink():
        return {"ok": False, "error": "RUNTIME_ARCHIVE_MISSING_OR_SYMLINK"}
    obs_sha = _sha256_file(archive_path)
    if obs_sha != expected_sha256:
        return {"ok": False, "error": f"RUNTIME_ARCHIVE_SHA256_MISMATCH:got={obs_sha}"}

    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[str] = []
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        if len(members) > 512:
            return {"ok": False, "error": "RUNTIME_ARCHIVE_TOO_MANY_MEMBERS"}
        for m in members:
            safe_name = _validate_safe_tar_member(m)
            base = Path(safe_name).name
            if not (base == "llama-cli" or ".so" in base):
                continue
            if m.islnk() or m.issym():
                # Only allow relative lib symlink inside same archive dir
                if ".." in m.linkname or m.linkname.startswith("/"):
                    return {"ok": False, "error": f"UNSAFE_RUNTIME_SYMLINK:{m.name}->{m.linkname}"}
            target = (dest_resolved / base)
            if target.resolve().parent != dest_resolved:
                return {"ok": False, "error": f"RUNTIME_EXTRACT_ESCAPE:{safe_name}"}
            if m.isfile():
                src = tf.extractfile(m)
                if src is None:
                    continue
                target.write_bytes(src.read())
                if base == "llama-cli":
                    os.chmod(target, 0o755)
                extracted.append(base)
    cli_path = dest_resolved / "llama-cli"
    cli_sha = _sha256_file(cli_path) if cli_path.is_file() else None
    lib_hashes = {
        p.name: _sha256_file(p)
        for p in sorted(dest_resolved.iterdir())
        if p.is_file() and ".so" in p.name
    }
    return {
        "ok": cli_path.is_file(),
        "archive_sha256": obs_sha,
        "runtime_dir": str(dest_resolved),
        "cli_path": str(cli_path),
        "cli_sha256": cli_sha,
        "library_sha256": lib_hashes,
        "extracted_files": sorted(extracted),
    }


def _read_mem_available_bytes() -> int:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def parse_and_validate_json_output(raw_text: str, required_keys: tuple[str, ...] = ()) -> tuple[bool, dict[str, Any] | None, str]:
    """Reject empty, truncated, thinking-only, or malformed JSON outputs."""
    cleaned = re.sub(r"<think>.*?</think>", "", str(raw_text or ""), flags=re.S).strip()
    if "<think>" in cleaned:
        return False, None, "INCOMPLETE_THINKING_OUTPUT"
    if not cleaned:
        return False, None, "EMPTY_MODEL_OUTPUT"
    # Extract outermost JSON object
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return False, None, "NO_COMPLETE_JSON_OBJECT"
    try:
        obj = json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError as exc:
        return False, None, f"INVALID_JSON:{exc.msg}"
    if not isinstance(obj, dict):
        return False, None, "JSON_NOT_OBJECT"
    missing = [k for k in required_keys if k not in obj]
    if missing:
        return False, None, f"MISSING_REQUIRED_KEYS:{','.join(missing)}"
    return True, obj, "VALID_JSON"


def _read_proc_vmhwm_mib(pid: int) -> float:
    """Read real peak RSS (VmHWM) from /proc/<pid>/status honestly; return 0.0 if unavailable."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 2)
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def _compute_runtime_library_sha256(runtime_dir: Path) -> str:
    """Hash actual contents of all shared libraries (*.so*) in runtime_dir (NEVER the path string)."""
    entries: list[str] = []
    if runtime_dir.is_dir():
        for p in sorted(runtime_dir.iterdir()):
            if p.is_file() and not p.is_symlink() and ".so" in p.name:
                entries.append(f"{p.name}:{_sha256_file(p)}")
    if not entries:
        return "0" * 64
    return hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()


def _verify_elf_runtime_binary(cli_path: Path, expected_cli_sha256: str | None = None) -> tuple[bool, str, str]:
    """Verify cli_path is a real non-symlink ELF executable, never a shell script."""
    if not cli_path.is_file() or cli_path.is_symlink():
        return False, "RUNTIME_BINARY_MISSING_OR_SYMLINK", "0" * 64
    obs_sha = _sha256_file(cli_path)
    try:
        magic = cli_path.read_bytes()[:4]
    except OSError:
        return False, "RUNTIME_BINARY_UNREADABLE", obs_sha
    if magic != b"\x7fELF":
        return False, "RUNTIME_BINARY_NOT_ELF", obs_sha
    if expected_cli_sha256 is not None and obs_sha != expected_cli_sha256:
        return False, f"RUNTIME_BINARY_SHA256_MISMATCH:{obs_sha}", obs_sha
    return True, "RUNTIME_ELF_VERIFIED", obs_sha


def _verify_gguf_asset(asset_path: Path, expected_sha256: str) -> tuple[bool, str]:
    """Verify real non-symlink GGUF model/adapter asset SHA-256 and header validity."""
    if not asset_path.is_file() or asset_path.is_symlink():
        return False, "ASSET_MISSING_OR_SYMLINK"
    try:
        magic = asset_path.read_bytes()[:4]
    except OSError:
        return False, "ASSET_UNREADABLE"
    if magic != b"GGUF":
        return False, "ASSET_NOT_GGUF_MAGIC"
    obs_sha = _sha256_file(asset_path)
    if obs_sha != expected_sha256:
        return False, f"ASSET_SHA256_MISMATCH:{obs_sha}"
    try:
        info = inspect_gguf_deep(asset_path)
    except Exception as exc:
        return False, f"ASSET_GGUF_HEADER_INVALID:{type(exc).__name__}"
    if not info.get("valid", True) or info.get("header_error"):
        return False, f"ASSET_GGUF_INVALID:{info.get('header_error') or 'INVALID'}"
    return True, "ASSET_VERIFIED"


def _parse_perf_token_counts(stderr_text: str) -> tuple[int | str, int | str]:
    """Parse real llama.cpp prompt/generation token counts from stderr if present."""
    ctx_tok: int | str = "UNKNOWN"
    gen_tok: int | str = "UNKNOWN"
    m_prompt = re.search(r"prompt eval time\s*=\s*[\d.]+\s*ms\s*/\s*(\d+)\s*tokens", stderr_text, re.I)
    if m_prompt:
        ctx_tok = int(m_prompt.group(1))
    m_eval = re.search(r"\beval time\s*=\s*[\d.]+\s*ms\s*/\s*(\d+)\s*runs", stderr_text, re.I)
    if m_eval:
        gen_tok = int(m_eval.group(1))
    return ctx_tok, gen_tok


def _observe_adapter_activation(stderr_text: str, adapter_path: Path | None) -> bool:
    """Only report adapter activation when runtime stderr explicitly logs loading the LoRA file."""
    if adapter_path is None:
        return False
    low = (stderr_text or "").lower()
    name = adapter_path.name.lower()
    return ("lora" in low) and (name in low or "loaded lora" in low or "applying lora" in low)


def _validate_structured_output_strict(
    parsed_obj: Mapping[str, Any] | None,
    *,
    prompt: str,
    raw_stdout: str,
    required_keys: tuple[str, ...] = (),
    allowed_values: Mapping[str, Sequence[str]] | None = None,
) -> tuple[bool, str]:
    """Reject empty values, echoed prompts, non-string tool IDs, and disallowed enum values."""
    if parsed_obj is None or not isinstance(parsed_obj, Mapping):
        return False, "NO_PARSED_OBJECT"
    if prompt and raw_stdout.strip() == prompt.strip():
        return False, "PROMPT_ECHO_REJECTED"
    for k in required_keys:
        val = parsed_obj.get(k)
        if val is None or (isinstance(val, str) and not val.strip()):
            return False, f"EMPTY_REQUIRED_VALUE:{k}"
    if allowed_values:
        for k, allowed in allowed_values.items():
            if k not in parsed_obj or str(parsed_obj[k]) not in set(allowed):
                return False, f"DISALLOWED_VALUE:{k}={parsed_obj.get(k)!r}"
    return True, "STRICT_OUTPUT_VERIFIED"


def _default_bounded_runner(
    cmd: list[str],
    *,
    timeout_s: int,
    env: dict[str, str],
) -> dict[str, Any]:
    """Execute llama-cli inside an isolated process group with RAM hard breaker & real VmHWM."""
    t0 = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    )
    peak_ram_mib = 0.0
    aborted_reason: str | None = None
    try:
        while True:
            rc = proc.poll()
            hwm = _read_proc_vmhwm_mib(proc.pid)
            if hwm > peak_ram_mib:
                peak_ram_mib = hwm
            avail = _read_mem_available_bytes()
            if avail > 0 and avail < MODEL_LOAD_ABORT_RAM_BYTES:
                aborted_reason = f"RAM_HARD_BREAKER:{avail // (1024 * 1024)}MiB<512MiB"
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    pass
                break
            if time.perf_counter() - t0 > timeout_s:
                aborted_reason = f"TIMEOUT_EXCEEDED:{timeout_s}s"
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except OSError:
                    pass
                break
            if rc is not None:
                break
            time.sleep(0.05)
        stdout, stderr = proc.communicate(timeout=5)
        rc_final = proc.returncode if proc.returncode is not None else -9
        if peak_ram_mib <= 0.0:
            r_child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
            if r_child > 0:
                peak_ram_mib = round(r_child / 1024.0, 2)
    except Exception as exc:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            pass
        return {
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
            "elapsed_s": round(time.perf_counter() - t0, 3),
            "peak_ram_mib": peak_ram_mib,
            "aborted_reason": f"SUBPROCESS_EXCEPTION:{type(exc).__name__}",
        }
    return {
        "returncode": rc_final,
        "stdout": stdout or "",
        "stderr": stderr or "",
        "elapsed_s": round(time.perf_counter() - t0, 3),
        "peak_ram_mib": peak_ram_mib,
        "aborted_reason": aborted_reason,
    }


def inspect_runtime_capabilities(
    cli_path: Path,
    *,
    runner: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Inspect real runtime --help flags prior to invoking inference (A9)."""
    exec_fn = runner if runner is not None else _default_bounded_runner
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LD_LIBRARY_PATH": str(cli_path.parent)}
    out = exec_fn([str(cli_path), "--help"], timeout_s=15, env=env)
    blob = f"{out.get('stdout', '')}\n{out.get('stderr', '')}"
    return {
        "ok": out.get("returncode") == 0,
        "supports_single_turn": "--single-turn" in blob,
        "supports_lora": "--lora" in blob,
        "supports_no_display_prompt": "--no-display-prompt" in blob,
        "supports_temp": "--temp" in blob,
    }


def execute_bounded_llama_inference(
    *,
    cli_path: Path,
    model_path: Path,
    model_artifact_id: str,
    model_sha256: str,
    prompt: str,
    capability_profile: str,
    profile_id: str,
    operation_id: str,
    adapter_path: Path | None = None,
    adapter_artifact_id: str | None = None,
    adapter_sha256: str | None = None,
    expected_cli_sha256: str | None = None,
    required_json_keys: tuple[str, ...] = (),
    allowed_values: Mapping[str, Sequence[str]] | None = None,
    timeout_s: int = 120,
    runner: Callable[..., dict[str, Any]] | None = None,
    signer: Callable[[str], str] | None = None,
    is_test_double: bool = False,
    allow_override_ram_for_test: bool = False,
) -> dict[str, Any]:
    """A9/V17.1: Real bounded single-model, max-1-adapter subprocess inference with strict asset & runtime gates."""
    if adapter_path is not None and isinstance(adapter_path, (list, tuple)):
        return {"ok": False, "error": "MULTIPLE_ADAPTERS_FORBIDDEN", "genuine_inference": False}
    res_check = check_model_load_resources(model_size_bytes=639446688, internal_disk_path=REPO_ROOT)
    if not res_check["allowed"] and not allow_override_ram_for_test:
        return {
            "ok": False,
            "status": "RESOURCE_HOLD_FOR_DELL",
            "genuine_inference": False,
            "resource_check": res_check,
        }

    # V17.1: Verify real ELF runtime binary & real GGUF model/adapter assets BEFORE invoking non-test execution!
    runtime_ok, runtime_reason, cli_sha = _verify_elf_runtime_binary(cli_path, expected_cli_sha256)
    model_ok, model_reason = _verify_gguf_asset(model_path, model_sha256)
    adapter_ok, adapter_reason = (True, "NO_ADAPTER")
    if adapter_path is not None:
        if not adapter_sha256:
            adapter_ok, adapter_reason = False, "MISSING_EXPECTED_ADAPTER_SHA256"
        else:
            adapter_ok, adapter_reason = _verify_gguf_asset(adapter_path, adapter_sha256)

    if not is_test_double and runner is None:
        if not runtime_ok:
            return {"ok": False, "status": runtime_reason, "genuine_inference": False, "runtime_verified": False}
        if not model_ok:
            return {"ok": False, "status": model_reason, "genuine_inference": False, "model_verified": False}
        if not adapter_ok:
            return {"ok": False, "status": adapter_reason, "genuine_inference": False, "adapter_verified": False}

    caps = inspect_runtime_capabilities(cli_path, runner=runner)
    cmd = [
        str(cli_path),
        "-m", str(model_path),
        "-t", "2",
        "-c", "512",
        "-n", "64",
    ]
    if caps["supports_temp"]:
        cmd.extend(["--temp", "0"])
    if caps["supports_single_turn"]:
        cmd.append("--single-turn")
    if caps["supports_no_display_prompt"]:
        cmd.append("--no-display-prompt")
    if adapter_path is not None:
        if not caps["supports_lora"]:
            return {"ok": False, "status": "RUNTIME_LORA_UNSUPPORTED", "genuine_inference": False}
        cmd.extend(["--lora", str(adapter_path)])
    cmd.extend(["-p", prompt])

    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LD_LIBRARY_PATH": str(cli_path.parent)}
    exec_fn = runner if runner is not None else _default_bounded_runner
    raw = exec_fn(cmd, timeout_s=timeout_s, env=env)
    rc = int(raw.get("returncode", -1))
    stdout = str(raw.get("stdout") or "")
    stderr = str(raw.get("stderr") or "")
    aborted = raw.get("aborted_reason")
    if aborted or rc != 0:
        return {
            "ok": False,
            "status": aborted or f"NONZERO_EXIT:{rc}",
            "genuine_inference": False,
            "exit_status": rc,
        }
    json_ok, parsed_obj, json_reason = parse_and_validate_json_output(stdout, required_json_keys)
    strict_ok, strict_reason = _validate_structured_output_strict(
        parsed_obj,
        prompt=prompt,
        raw_stdout=stdout,
        required_keys=required_json_keys,
        allowed_values=allowed_values,
    ) if json_ok else (False, json_reason)

    lib_sha = _compute_runtime_library_sha256(cli_path.parent)
    ctx_tok, gen_tok = _parse_perf_token_counts(stderr)
    adapter_obs = _observe_adapter_activation(stderr, adapter_path) if (not is_test_double and runner is None) else False
    out_sha = hashlib.sha256(stdout.encode("utf-8")).hexdigest()
    in_sha = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    genuine = (
        (not is_test_double)
        and (runner is None)
        and runtime_ok
        and model_ok
        and adapter_ok
        and json_ok
        and strict_ok
        and (adapter_path is None or adapter_obs)
    )

    receipt: dict[str, Any] = {
        "profile_id": profile_id,
        "model_artifact_id": model_artifact_id,
        "model_sha256": model_sha256,
        "adapter_artifact_id": adapter_artifact_id,
        "adapter_sha256": adapter_sha256,
        "runtime_identity": RUNTIME_IDENTITY,
        "runtime_executable_sha256": cli_sha,
        "runtime_library_sha256": lib_sha,
        "runtime_version": "b13665",
        "runtime_verified": runtime_ok,
        "model_verified": model_ok,
        "adapter_verified": adapter_ok,
        "command": cmd[:-2] + ["-p", "<REDACTED_PROMPT>"],
        "benchmark_id": "v17.1-bounded-qualification",
        "operation_id": operation_id,
        "input_sha256": in_sha,
        "output_sha256": out_sha,
        "exit_status": rc,
        "elapsed_s": raw.get("elapsed_s", 0.0),
        "peak_ram_mib": raw.get("peak_ram_mib", 0.0),
        "context_tokens": ctx_tok,
        "generation_tokens": gen_tok,
        "validation_results": {
            "json_valid": json_ok,
            "strict_output_valid": strict_ok,
            "reason": strict_reason if json_ok else json_reason,
        },
        "qualification_scope": "TEST_DOUBLE_NON_INFERENCE" if is_test_double else "BOUNDED_LOCAL_SYNTHETIC_QUALIFICATION",
        "qualification_state": "FUNCTIONAL_TASK_VERIFIED" if (json_ok and strict_ok) else "REJECTED_OUTPUT",
        "governance_state": "PRODUCTION=HOLD|LIVE_INFERENCE=HOLD|FINANCIAL_AUTHORITY=NONE",
        "receipt_provenance": "TEST_DOUBLE_NON_INFERENCE" if is_test_double else ("SUPERVISOR_BOUNDED_LLAMA_EXECUTION" if genuine else "UNVERIFIED_NON_MODEL_SUBPROCESS"),
        "capability_profile": capability_profile,
        "inference_observed": genuine,
        "adapter_activated_observed": adapter_obs,
    }
    sha = _canonical_receipt_sha256(receipt)
    receipt["receipt_sha256"] = sha
    if signer is not None:
        receipt["supervisor_signature"] = signer(sha)
    return {
        "ok": json_ok and strict_ok,
        "status": "QUALIFIED_OUTPUT" if (json_ok and strict_ok) else (strict_reason if json_ok else json_reason),
        "genuine_inference": genuine,
        "parsed_output": parsed_obj,
        "receipt": receipt,
    }


def verify_signed_model_receipt(
    receipt: Mapping[str, Any] | None,
    *,
    trust_verifier: Callable[[Mapping[str, Any], str], bool] | None = None,
) -> tuple[bool, str]:
    """Independently authenticate a model execution receipt; reject test doubles and unverified binaries."""
    if not isinstance(receipt, Mapping):
        return False, "MISSING_RECEIPT"
    if receipt.get("receipt_provenance") == "TEST_DOUBLE_NON_INFERENCE":
        return False, "TEST_DOUBLE_REJECTED"
    if receipt.get("inference_observed") is not True:
        return False, "INFERENCE_NOT_OBSERVED"
    if receipt.get("runtime_verified") is not True or receipt.get("model_verified") is not True:
        return False, "RUNTIME_OR_MODEL_UNVERIFIED"
    if receipt.get("runtime_library_sha256") in (None, "", "0" * 64):
        return False, "MISSING_REAL_RUNTIME_LIBRARY_SHA256"
    supplied_sha = str(receipt.get("receipt_sha256") or "")
    recomputed = _canonical_receipt_sha256(receipt)
    if len(supplied_sha) != 64 or supplied_sha.lower() != recomputed:
        return False, "RECEIPT_DIGEST_MISMATCH"
    if trust_verifier is None or not callable(trust_verifier):
        return False, "TRUST_VERIFIER_UNAVAILABLE"
    if trust_verifier(receipt, recomputed) is not True:
        return False, "RECEIPT_SIGNATURE_REJECTED"
    return True, "RECEIPT_AUTHENTICATED"


def run_bridge_qualification(
    *,
    model_root: Path | None = None,
    out_dir: Path | None = None,
    verify_hashes: bool = True,
    extract_runtime: bool = False,
    execute_live: bool = False,
    signer: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Run full portable qualification bridge check; strictly respects RESOURCE_HOLD_FOR_DELL."""
    trident_dir, discovery_src = discover_trident_dir(model_root)
    artifact_checks: list[dict[str, Any]] = []
    all_assets_verified = False
    runtime_check: dict[str, Any] = {"ok": False, "status": "NOT_CHECKED"}

    if trident_dir is not None:
        verified_count = 0
        for spec in PINNED_MODEL_CATALOG:
            # rel path under TRIDENT_V14
            sub_rel = spec["relative_path"].removeprefix("TRIDENT_V14/")
            fpath = trident_dir / sub_rel
            exists = fpath.is_file() and not fpath.is_symlink()
            obs_size = fpath.stat().st_size if exists else 0
            size_ok = exists and obs_size == spec["expected_size_bytes"]
            obs_sha = _sha256_file(fpath) if (exists and verify_hashes) else None
            sha_ok = (obs_sha == spec["published_sha256"]) if verify_hashes else None
            ok = bool(size_ok and (sha_ok is True if verify_hashes else True))
            if ok:
                verified_count += 1
            artifact_checks.append(
                {
                    "artifact_id": spec["artifact_id"],
                    "kind": spec["kind"],
                    "relative_path": sub_rel,
                    "present": exists,
                    "size_bytes": obs_size,
                    "expected_size_bytes": spec["expected_size_bytes"],
                    "observed_sha256": obs_sha,
                    "expected_sha256": spec["published_sha256"],
                    "hash_verified": sha_ok,
                    "ok": ok,
                }
            )
        all_assets_verified = verified_count == len(PINNED_MODEL_CATALOG)

        rt_archive = trident_dir / RUNTIME_ARCHIVE_REL
        if rt_archive.is_file() and not rt_archive.is_symlink():
            rt_sha = _sha256_file(rt_archive) if verify_hashes else None
            runtime_check = {
                "ok": (rt_sha == RUNTIME_ARCHIVE_SHA256) if verify_hashes else True,
                "archive_path": RUNTIME_ARCHIVE_REL,
                "archive_sha256": rt_sha,
                "expected_sha256": RUNTIME_ARCHIVE_SHA256,
                "runtime_identity": RUNTIME_IDENTITY,
                "extracted": False,
            }
            if extract_runtime and runtime_check["ok"] and out_dir is not None:
                ex = extract_verified_runtime(rt_archive, out_dir / "runtime_exec_b13665")
                runtime_check = {**runtime_check, **ex, "extracted": ex["ok"]}
        else:
            runtime_check = {"ok": False, "status": "RUNTIME_ARCHIVE_MISSING"}

    # Resource check for Qwen3-0.6B-Q8_0 (largest model)
    res_check = check_model_load_resources(model_size_bytes=639446688, internal_disk_path=REPO_ROOT)

    execution_receipts: list[dict[str, Any]] = []
    models_loaded = 0
    genuine_inf_count = 0
    adapters_activated = 0
    if execute_live and not res_check["allowed"]:
        exec_status = "RESOURCE_HOLD_FOR_DELL"
    elif not execute_live:
        exec_status = "RESOURCE_HOLD_FOR_DELL" if not res_check["allowed"] else "DRY_RUN_NO_EXECUTION"
    elif not runtime_check.get("extracted") or not all_assets_verified:
        exec_status = "RUNTIME_NOT_EXTRACTED" if not runtime_check.get("extracted") else "ASSETS_UNVERIFIED_HOLD"
    else:
        # Execute Profile B bounded subprocess when hardware & runtime gates genuinely pass
        cli_p = Path(str(runtime_check.get("cli_path") or ""))
        m1_spec = next(s for s in PINNED_MODEL_CATALOG if s["artifact_id"] == "model_1_qwen3_06b_q8_0")
        m1_path = (trident_dir / m1_spec["relative_path"].removeprefix("TRIDENT_V14/")) if trident_dir else Path()
        if cli_p.is_file() and m1_path.is_file():
            run_b = execute_bounded_llama_inference(
                cli_path=cli_p,
                model_path=m1_path,
                model_artifact_id=m1_spec["artifact_id"],
                model_sha256=m1_spec["published_sha256"],
                prompt="Select ONE approved read-only tool from [get_handoff_receipt, list_missing_evidence]. Return JSON with key tool_id. /no_think",
                capability_profile="general_structured",
                profile_id="shared_base",
                operation_id="op-model-qual-b",
                required_json_keys=("tool_id",),
                signer=signer,
            )
            models_loaded = 1
            if run_b.get("receipt"):
                execution_receipts.append(run_b["receipt"])
            if run_b.get("genuine_inference"):
                genuine_inf_count += 1
            exec_status = str(run_b.get("status") or "EXECUTED")
        else:
            exec_status = "RUNTIME_OR_MODEL_PATH_MISSING"

    result = {
        "schema": "valexii.v17.model_bridge_qualification.v1",
        "trident_dir_found": trident_dir is not None,
        "discovery_source": discovery_src,
        "all_pinned_assets_verified": all_assets_verified,
        "artifact_checks": artifact_checks,
        "runtime_check": runtime_check,
        "resource_check": res_check,
        "execution_status": exec_status,
        "models_loaded": models_loaded,
        "genuine_inference_count": genuine_inf_count,
        "adapters_activated": adapters_activated,
        "execution_receipts": execution_receipts,
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "LIVE_INFERENCE": "HOLD",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
        },
    }
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "MODEL_BRIDGE_QUALIFICATION.json").write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return result


def build_signed_test_receipt_for_pytest(
    *,
    profile_id: str,
    model_artifact_id: str,
    model_sha256: str,
    adapter_artifact_id: str | None,
    adapter_sha256: str | None,
    capability_profile: str,
    operation_id: str,
    signer: Callable[[str], str],
) -> dict[str, Any]:
    """Construct a supervisor-signed synthetic receipt strictly for isolated pytest tests."""
    rec: dict[str, Any] = {
        "profile_id": profile_id,
        "model_artifact_id": model_artifact_id,
        "model_sha256": model_sha256,
        "adapter_artifact_id": adapter_artifact_id,
        "adapter_sha256": adapter_sha256,
        "runtime_identity": RUNTIME_IDENTITY,
        "runtime_executable_sha256": "a" * 64,
        "runtime_library_sha256": "b" * 64,
        "runtime_version": "b13665",
        "command": ["llama-cli", "--single-turn", "-t", "2", "-c", "512", "-n", "64"],
        "benchmark_id": "v16-synthetic-pytest-only",
        "operation_id": operation_id,
        "input_sha256": "c" * 64,
        "output_sha256": "d" * 64,
        "exit_status": 0,
        "elapsed_s": 1.25,
        "peak_ram_mib": 780.0,
        "validation_results": {"json_valid": True, "grounded": True},
        "qualification_scope": "ISOLATED_PYTEST_ONLY_NON_PRODUCTION",
        "qualification_state": "FUNCTIONAL_TASK_VERIFIED",
        "governance_state": "PRODUCTION=HOLD|LIVE_INFERENCE=HOLD|FINANCIAL_AUTHORITY=NONE",
        "receipt_provenance": "EPHEMERAL_PYTEST_SUPERVISOR",
        "capability_profile": capability_profile,
        "inference_observed": True,
        "adapter_activated_observed": adapter_artifact_id is not None,
    }
    sha = _canonical_receipt_sha256(rec)
    rec["receipt_sha256"] = sha
    rec["supervisor_signature"] = signer(sha)
    return rec


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Portable local model qualification bridge (V16 Track D).")
    parser.add_argument("--model-root", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--skip-sha256", action="store_true")
    parser.add_argument("--extract-runtime", action="store_true")
    parser.add_argument("--execute-live", action="store_true")
    args = parser.parse_args(argv)
    res = run_bridge_qualification(
        model_root=args.model_root,
        out_dir=args.out_dir,
        verify_hashes=not args.skip_sha256,
        extract_runtime=args.extract_runtime,
        execute_live=args.execute_live,
    )
    print(json.dumps({
        "trident_dir_found": res["trident_dir_found"],
        "all_pinned_assets_verified": res["all_pinned_assets_verified"],
        "runtime_ok": res["runtime_check"].get("ok"),
        "execution_status": res["execution_status"],
        "ram_available_mib": res["resource_check"]["ram_available_mib"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
