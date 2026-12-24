#!/usr/bin/env python3
"""Turnkey Dell OptiPlex Preflight & Bounded Model Qualification Runner (V22).

Standalone, zero-extra-dependency (100% Python stdlib) runner addressing every
V15 qualification trap in code:
  1. Auto-detects hardware RAM, CPU flags (AVX2/SSE4.2), disk free space,
     authorized host browser binaries, and pinned USB model assets:
     - Qwen3-0.6B-Q8_0.gguf
     - qwen3-0.6b-multitask-Q4_K_M.gguf
     - router-lora-f16.gguf
     - Qwen3-0.6B-tldr-lora-f16.gguf
     - llama-b13665-bin-ubuntu-x64.tar.gz
  2. Enforces non-interactive llama-cli execution: ``--single-turn`` +
     ``stdin=subprocess.DEVNULL`` (``</dev/null``) so execution never hangs on stdin.
  3. Enforces explicit Qwen3 non-thinking control (``/no_think`` +
     ``--no-display-prompt`` + strict rejection of unclosed/thinking-only outputs)
     for deterministic JSON routing.
  4. Verifies SHA-256 BEFORE safely extracting ``llama-b13665`` into a local
     executable directory (bypassing FAT32/exFAT ``noexec`` USB mounts); rejects
     tar traversal, absolute paths, devices, FIFOs, and escaping symlinks.
  5. Emits schema-valid ``MODEL_EXECUTION_RECEIPTS.json`` compatible with
     ``qualify_local_models.verify_signed_model_receipt`` (AUESKLIS F5) and
     XAELI financial grounding (rejecting ungrounded dollar amounts).
  6. On Chromebook (``MemAvailable < 1280 MiB``): executes strictly in
     fail-closed preflight/dry-contract mode (``models_loaded: 0``,
     ``LIVE_INFERENCE=HOLD``, zero fabricated outputs).

HARD LOCKS:
- PRODUCTION=HOLD | MERGE=NONE | GITHUB_PUSH=NONE | PAID_FALLBACK=OFF
- FINANCIAL_AUTHORITY=NONE | COMPLIANCE_AUTHORITY=NONE | LIVE_INFERENCE=HOLD
- INDEPENDENT_ACCEPTANCE=HOLD | OWNER_VISUAL_ACCEPTANCE=HOLD
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

SCHEMA = "valexii.sovereign.dell_preflight.v1"
RECEIPTS_SCHEMA = "valexii.sovereign.model_execution_receipts.v1"

MIN_MODEL_RAM_MIB = 1280
HARD_ABORT_RAM_MIB = 512
MIN_FREE_DISK_GIB = 2.5

RUNTIME_ARCHIVE_NAME = "llama-b13665-bin-ubuntu-x64.tar.gz"
RUNTIME_ARCHIVE_REL = f"runtime/{RUNTIME_ARCHIVE_NAME}"
RUNTIME_ARCHIVE_SHA256 = "d1e44bf679332f12a788d4bd10206e906450feccfdfdfe1c046895f321b47b40"
RUNTIME_IDENTITY = "ggml-org/llama.cpp:b13665:868803eb5"

PINNED_ASSETS: tuple[dict[str, Any], ...] = (
    {
        "artifact_id": "model_1_qwen3_06b_q8_0",
        "kind": "model",
        "filename": "Qwen3-0.6B-Q8_0.gguf",
        "relative_path": "models/Qwen3-0.6B-Q8_0.gguf",
        "expected_size_bytes": 639446688,
        "expected_sha256": "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031",
        "accepts_lora_adapters": True,
    },
    {
        "artifact_id": "model_2_reasongraph_06b_q4km",
        "kind": "model",
        "filename": "qwen3-0.6b-multitask-Q4_K_M.gguf",
        "relative_path": "models/qwen3-0.6b-multitask-Q4_K_M.gguf",
        "expected_size_bytes": 396704448,
        "expected_sha256": "6aa7e8d3be74ac19b1a3272a6c799999d2e79a4c9fd9739dde3172d4ce51ed60",
        "accepts_lora_adapters": False,
    },
    {
        "artifact_id": "adapter_1_jarvis_router_lora",
        "kind": "adapter",
        "filename": "router-lora-f16.gguf",
        "relative_path": "adapters/router-lora-f16.gguf",
        "expected_size_bytes": 20212448,
        "expected_sha256": "f20cf6a2499bddbe715281ef2b409e13621317fe257a020043d4a7612f485dcf",
        "accepts_lora_adapters": False,
    },
    {
        "artifact_id": "adapter_2_tldr_lora",
        "kind": "adapter",
        "filename": "Qwen3-0.6B-tldr-lora-f16.gguf",
        "relative_path": "adapters/Qwen3-0.6B-tldr-lora-f16.gguf",
        "expected_size_bytes": 4595584,
        "expected_sha256": "bf991b0f9fc59e992ad0fe5db8b8edcbdb9f55c324cb0749904d5180cc363493",
        "accepts_lora_adapters": False,
    },
)

AUTHORIZED_DISCOVERY_ROOTS: tuple[Path, ...] = (
    Path("/mnt/shared/removable/USB Drive/VALEXII_MODELS"),
    Path("/media"),
    Path("/mnt"),
)

AUTHORIZED_BROWSER_CANDIDATES: tuple[str, ...] = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
)

_DOLLAR_RE = re.compile(r"\$\s*[0-9]+(?:,[0-9]{3})*(?:\.[0-9]{1,2})?")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical_receipt_sha256(receipt: Mapping[str, Any]) -> str:
    payload = {
        k: v
        for k, v in receipt.items()
        if k not in ("receipt_sha256", "supervisor_signature")
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def detect_hardware_profile(
    *,
    disk_path: Path | None = None,
    meminfo_path: Path = Path("/proc/meminfo"),
    cpuinfo_path: Path = Path("/proc/cpuinfo"),
) -> dict[str, Any]:
    """Auto-detect RAM, CPU instruction flags (AVX2/SSE4.2), disk, and browsers."""
    mem_avail_mib = 0
    mem_total_mib = 0
    try:
        for line in meminfo_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("MemAvailable:"):
                mem_avail_mib = int(line.split()[1]) // 1024
            elif line.startswith("MemTotal:"):
                mem_total_mib = int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass

    flags: set[str] = set()
    cpu_cores = os.cpu_count() or 1
    try:
        for line in cpuinfo_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("flags"):
                parts = line.split(":", 1)
                if len(parts) == 2:
                    flags.update(parts[1].strip().lower().split())
                break
    except OSError:
        pass

    disk_target = disk_path or Path.cwd()
    free_disk_gib = 0.0
    try:
        free_disk_gib = round(shutil.disk_usage(disk_target).free / (1024 ** 3), 2)
    except OSError:
        pass

    browsers: list[dict[str, str]] = []
    for name in AUTHORIZED_BROWSER_CANDIDATES:
        found = shutil.which(name)
        if found:
            browsers.append({"name": name, "path": found})

    avx2 = "avx2" in flags
    sse42 = "sse4_2" in flags
    ram_ok = mem_avail_mib >= MIN_MODEL_RAM_MIB
    disk_ok = free_disk_gib >= MIN_FREE_DISK_GIB
    mode = "DELL_BOUNDED_ELIGIBLE" if (ram_ok and disk_ok) else "CHROMEBOOK_FAIL_CLOSED_DRY_CONTRACT"

    return {
        "mem_total_mib": mem_total_mib,
        "mem_available_mib": mem_avail_mib,
        "free_disk_gib": free_disk_gib,
        "cpu_cores": cpu_cores,
        "has_avx2": avx2,
        "has_sse4_2": sse42,
        "authorized_browsers": browsers,
        "ram_gate_passed": ram_ok,
        "disk_gate_passed": disk_ok,
        "execution_mode": mode,
        "min_model_ram_mib": MIN_MODEL_RAM_MIB,
        "min_free_disk_gib": MIN_FREE_DISK_GIB,
    }


def normalize_trident_dir(raw_root: Path | str) -> Path:
    p = Path(raw_root).expanduser()
    return p if p.name == "TRIDENT_V14" else p / "TRIDENT_V14"


def discover_trident_dir(explicit: Path | str | None = None) -> tuple[Path | None, str]:
    if explicit is not None:
        cand = normalize_trident_dir(explicit)
        return (cand if cand.is_dir() and not cand.is_symlink() else None), "EXPLICIT"
    env_root = os.environ.get("VALEXII_MODEL_ROOT", "").strip()
    if env_root:
        cand = normalize_trident_dir(env_root)
        return (cand if cand.is_dir() and not cand.is_symlink() else None), "ENV_VALEXII_MODEL_ROOT"
    direct = AUTHORIZED_DISCOVERY_ROOTS[0] / "TRIDENT_V14"
    if direct.is_dir() and not direct.is_symlink():
        return direct, "AUTHORIZED_REMOVABLE_USB"
    for base in AUTHORIZED_DISCOVERY_ROOTS:
        if not base.is_dir() or base.is_symlink():
            continue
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


def _validate_tar_member(member: tarfile.TarInfo) -> str:
    name = member.name
    if not name or "\x00" in name or name.startswith("/") or "\\" in name:
        raise ValueError(f"UNSAFE_TAR_MEMBER_PATH:{name!r}")
    if ".." in Path(name).parts:
        raise ValueError(f"TAR_PATH_TRAVERSAL:{name!r}")
    if member.isdev() or member.isfifo():
        raise ValueError(f"UNSAFE_TAR_DEVICE_MEMBER:{name!r}")
    if (member.issym() or member.islnk()) and (".." in member.linkname or member.linkname.startswith("/")):
        raise ValueError(f"UNSAFE_TAR_LINK:{name!r}->{member.linkname!r}")
    return "/".join(p for p in Path(name).parts if p != ".")


def extract_verified_llama_runtime(
    archive_path: Path,
    local_exec_dir: Path,
    *,
    expected_sha256: str = RUNTIME_ARCHIVE_SHA256,
) -> dict[str, Any]:
    """Verify SHA-256 BEFORE extracting llama-b13665 to a local executable dir.

    Bypasses FAT32/exFAT ``noexec`` USB mounts without touching USB contents.
    """
    if not archive_path.is_file() or archive_path.is_symlink():
        return {"ok": False, "error": "RUNTIME_ARCHIVE_MISSING_OR_SYMLINK"}
    obs_sha = _sha256_file(archive_path)
    if obs_sha != expected_sha256:
        return {
            "ok": False,
            "error": f"RUNTIME_ARCHIVE_SHA256_MISMATCH:{obs_sha}",
            "observed_sha256": obs_sha,
            "expected_sha256": expected_sha256,
        }

    local_exec_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = local_exec_dir.resolve()
    extracted: list[str] = []
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        if len(members) > 512:
            return {"ok": False, "error": "RUNTIME_ARCHIVE_TOO_MANY_MEMBERS"}
        for member in members:
            safe_name = _validate_tar_member(member)
            base = Path(safe_name).name
            if not (base == "llama-cli" or ".so" in base):
                continue
            target = (dest_resolved / base)
            if target.resolve().parent != dest_resolved:
                return {"ok": False, "error": f"RUNTIME_EXTRACT_ESCAPE:{safe_name}"}
            if member.isfile():
                src = tf.extractfile(member)
                if src is None:
                    continue
                target.write_bytes(src.read())
                if base == "llama-cli":
                    os.chmod(target, 0o755)
                extracted.append(base)

    cli_path = dest_resolved / "llama-cli"
    cli_sha = _sha256_file(cli_path) if cli_path.is_file() else "0" * 64
    lib_hashes = {
        p.name: _sha256_file(p)
        for p in sorted(dest_resolved.iterdir())
        if p.is_file() and not p.is_symlink() and ".so" in p.name
    }
    lib_bundle_sha = (
        hashlib.sha256("\n".join(f"{k}:{v}" for k, v in lib_hashes.items()).encode("utf-8")).hexdigest()
        if lib_hashes
        else "0" * 64
    )
    return {
        "ok": cli_path.is_file(),
        "archive_sha256": obs_sha,
        "runtime_dir": str(dest_resolved),
        "cli_path": str(cli_path),
        "cli_sha256": cli_sha,
        "library_bundle_sha256": lib_bundle_sha,
        "extracted_files": sorted(extracted),
        "noexec_bypassed_locally": True,
    }


def build_safe_llama_cli_command(
    *,
    cli_path: Path,
    model_path: Path,
    prompt: str,
    adapter_path: Path | None = None,
    threads: int = 2,
    ctx_size: int = 512,
    max_tokens: int = 64,
    disable_thinking: bool = True,
) -> tuple[list[str], str]:
    """Construct a trap-free non-interactive llama-cli command & prompt.

    Always includes ``--single-turn``, ``--no-display-prompt``, ``--temp 0``,
    and explicit Qwen3 ``/no_think`` control for deterministic JSON routing.
    """
    if threads < 1 or threads > 4:
        raise ValueError("threads must be within 1..4")
    if ctx_size < 128 or ctx_size > 2048:
        raise ValueError("ctx_size must be within 128..2048")
    if max_tokens < 16 or max_tokens > 256:
        raise ValueError("max_tokens must be within 16..256")
    guarded_prompt = str(prompt).strip()
    if disable_thinking and "/no_think" not in guarded_prompt:
        guarded_prompt = f"{guarded_prompt}\n/no_think"
    cmd = [
        str(cli_path),
        "-m", str(model_path),
        "-t", str(threads),
        "-c", str(ctx_size),
        "-n", str(max_tokens),
        "--temp", "0",
        "--single-turn",
        "--no-display-prompt",
    ]
    if adapter_path is not None:
        cmd.extend(["--lora", str(adapter_path)])
    cmd.extend(["-p", guarded_prompt])
    return cmd, guarded_prompt


def validate_routing_json_output(
    raw_text: str,
    *,
    required_keys: Sequence[str] = ("tool_id",),
    allowed_usd_values: Sequence[str] = (),
) -> tuple[bool, dict[str, Any] | None, str]:
    """Reject thinking-only, truncated, non-JSON, or ungrounded dollar outputs."""
    text = str(raw_text or "")
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if "<think>" in cleaned:
        return False, None, "INCOMPLETE_THINKING_OUTPUT"
    if not cleaned:
        return False, None, "EMPTY_MODEL_OUTPUT"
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
    for key in required_keys:
        if key not in obj or obj[key] is None or (isinstance(obj[key], str) and not obj[key].strip()):
            return False, None, f"MISSING_REQUIRED_KEY:{key}"
    # XAELI monetary grounding guard: reject any dollar amount not explicitly allowed
    allowed_norm = {str(v).replace(",", "").replace("$", "").strip() for v in allowed_usd_values}
    serialized = json.dumps(obj, sort_keys=True)
    for m in _DOLLAR_RE.findall(serialized):
        norm = m.replace(",", "").replace("$", "").strip()
        if norm not in allowed_norm:
            return False, None, f"UNGROUNDED_MONETARY_VALUE:{m}"
    return True, obj, "VALID_GROUNDED_JSON"


def build_execution_receipt(
    *,
    profile_id: str,
    model_artifact_id: str,
    model_sha256: str,
    cli_sha256: str,
    library_bundle_sha256: str,
    command: Sequence[str],
    prompt: str,
    stdout: str,
    exit_status: int,
    elapsed_s: float,
    peak_ram_mib: float,
    operation_id: str,
    capability_profile: str,
    validation_ok: bool,
    validation_reason: str,
    adapter_artifact_id: str | None = None,
    adapter_sha256: str | None = None,
    runtime_verified: bool = False,
    model_verified: bool = False,
    adapter_verified: bool = False,
    inference_observed: bool = False,
    adapter_activated_observed: bool = False,
    is_dry_contract: bool = True,
    signer: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Build schema-valid MODEL_EXECUTION_RECEIPTS entry compatible with AUESKLIS F5."""
    redacted_cmd = list(command)
    if "-p" in redacted_cmd:
        idx = redacted_cmd.index("-p")
        if idx + 1 < len(redacted_cmd):
            redacted_cmd[idx + 1] = "<REDACTED_PROMPT>"
    rec: dict[str, Any] = {
        "profile_id": profile_id,
        "model_artifact_id": model_artifact_id,
        "model_sha256": model_sha256,
        "adapter_artifact_id": adapter_artifact_id,
        "adapter_sha256": adapter_sha256,
        "runtime_identity": RUNTIME_IDENTITY,
        "runtime_executable_sha256": cli_sha256,
        "runtime_library_sha256": library_bundle_sha256,
        "runtime_version": "b13665",
        "runtime_verified": bool(runtime_verified),
        "model_verified": bool(model_verified),
        "adapter_verified": bool(adapter_verified),
        "command": redacted_cmd,
        "benchmark_id": "v22-sovereign-dell-preflight",
        "operation_id": operation_id,
        "input_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "output_sha256": hashlib.sha256(stdout.encode("utf-8")).hexdigest(),
        "exit_status": int(exit_status),
        "elapsed_s": round(float(elapsed_s), 3),
        "peak_ram_mib": round(float(peak_ram_mib), 2),
        "validation_results": {
            "json_valid": bool(validation_ok),
            "strict_output_valid": bool(validation_ok),
            "reason": validation_reason,
        },
        "qualification_scope": "DRY_CONTRACT_PREFLIGHT" if is_dry_contract else "BOUNDED_LOCAL_SYNTHETIC_QUALIFICATION",
        "qualification_state": "HOLD_NOT_EXECUTED" if is_dry_contract else ("FUNCTIONAL_TASK_VERIFIED" if validation_ok else "REJECTED_OUTPUT"),
        "governance_state": "PRODUCTION=HOLD|LIVE_INFERENCE=HOLD|FINANCIAL_AUTHORITY=NONE",
        "receipt_provenance": "PREFLIGHT_DRY_CONTRACT_NON_INFERENCE" if is_dry_contract else ("SUPERVISOR_BOUNDED_LLAMA_EXECUTION" if inference_observed else "UNVERIFIED_NON_MODEL_SUBPROCESS"),
        "capability_profile": capability_profile,
        "inference_observed": bool(inference_observed),
        "adapter_activated_observed": bool(adapter_activated_observed),
    }
    sha = _canonical_receipt_sha256(rec)
    rec["receipt_sha256"] = sha
    if signer is not None:
        rec["supervisor_signature"] = signer(sha)
    return rec


def run_dell_preflight(
    *,
    model_root: Path | None = None,
    out_dir: Path | None = None,
    verify_hashes: bool = True,
    extract_runtime: bool = False,
    execute_live: bool = False,
    hardware_override: Mapping[str, Any] | None = None,
    signer: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Run hardware/browser/USB preflight + optional bounded Dell qualification."""
    hw = dict(hardware_override) if hardware_override is not None else detect_hardware_profile()
    trident_dir, discovery_src = discover_trident_dir(model_root)

    asset_checks: list[dict[str, Any]] = []
    verified_assets = 0
    runtime_report: dict[str, Any] = {
        "ok": False,
        "status": "NOT_FOUND" if trident_dir is None else "ARCHIVE_MISSING",
        "archive_rel": RUNTIME_ARCHIVE_REL,
        "expected_sha256": RUNTIME_ARCHIVE_SHA256,
        "extracted": False,
    }

    if trident_dir is not None:
        for spec in PINNED_ASSETS:
            fpath = trident_dir / spec["relative_path"]
            exists = fpath.is_file() and not fpath.is_symlink()
            obs_size = fpath.stat().st_size if exists else 0
            size_ok = exists and obs_size == spec["expected_size_bytes"]
            obs_sha = _sha256_file(fpath) if (exists and verify_hashes) else None
            sha_ok = (obs_sha == spec["expected_sha256"]) if (exists and verify_hashes) else None
            ok = bool(size_ok and (sha_ok is True if verify_hashes else True))
            if ok:
                verified_assets += 1
            asset_checks.append(
                {
                    "artifact_id": spec["artifact_id"],
                    "filename": spec["filename"],
                    "relative_path": spec["relative_path"],
                    "kind": spec["kind"],
                    "present": exists,
                    "size_bytes": obs_size,
                    "expected_size_bytes": spec["expected_size_bytes"],
                    "observed_sha256": obs_sha,
                    "expected_sha256": spec["expected_sha256"],
                    "hash_verified": sha_ok,
                    "ok": ok,
                }
            )
        rt_archive = trident_dir / RUNTIME_ARCHIVE_REL
        if rt_archive.is_file() and not rt_archive.is_symlink():
            if verify_hashes:
                rt_sha = _sha256_file(rt_archive)
                rt_ok = rt_sha == RUNTIME_ARCHIVE_SHA256
            else:
                rt_sha = None
                rt_ok = True
            runtime_report = {
                "ok": rt_ok,
                "status": "ARCHIVE_VERIFIED" if rt_ok else "ARCHIVE_SHA256_MISMATCH",
                "archive_rel": RUNTIME_ARCHIVE_REL,
                "observed_sha256": rt_sha,
                "expected_sha256": RUNTIME_ARCHIVE_SHA256,
                "extracted": False,
            }
            if extract_runtime and rt_ok and out_dir is not None:
                ex = extract_verified_llama_runtime(rt_archive, out_dir / "llama_b13665_local")
                runtime_report = {**runtime_report, **ex, "extracted": bool(ex.get("ok"))}

    all_assets_ok = verified_assets == len(PINNED_ASSETS)
    ram_ok = bool(hw.get("ram_gate_passed"))
    disk_ok = bool(hw.get("disk_gate_passed"))
    models_loaded = 0
    receipts: list[dict[str, Any]] = []

    if not ram_ok or not disk_ok:
        # Chromebook fail-closed dry-contract mode: NEVER load models or fabricate output
        exec_status = "RESOURCE_HOLD_FOR_DELL"
    elif not execute_live:
        exec_status = "PREFLIGHT_DRY_CONTRACT_OK"
    elif not all_assets_ok:
        exec_status = "ASSETS_UNVERIFIED_HOLD"
    elif not runtime_report.get("extracted"):
        exec_status = "RUNTIME_NOT_EXTRACTED_HOLD"
    else:
        cli_path = Path(str(runtime_report["cli_path"]))
        m1 = PINNED_ASSETS[0]
        model_path = trident_dir / m1["relative_path"] if trident_dir else Path()
        prompt = 'Select ONE approved read-only tool from [get_handoff_receipt, list_missing_evidence]. Return JSON with key "tool_id".'
        cmd, guarded_prompt = build_safe_llama_cli_command(
            cli_path=cli_path,
            model_path=model_path,
            prompt=prompt,
            threads=2,
            ctx_size=512,
            max_tokens=64,
            disable_thinking=True,
        )
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LD_LIBRARY_PATH": str(cli_path.parent)}
        t0 = time.perf_counter()
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
            check=False,
        )
        elapsed_s = time.perf_counter() - t0
        models_loaded = 1
        ok_json, _obj, reason = validate_routing_json_output(proc.stdout, required_keys=("tool_id",))
        genuine = bool(proc.returncode == 0 and ok_json and runtime_report.get("ok") and all_assets_ok)
        receipts.append(
            build_execution_receipt(
                profile_id="shared_base",
                model_artifact_id=m1["artifact_id"],
                model_sha256=m1["expected_sha256"],
                cli_sha256=str(runtime_report.get("cli_sha256") or "0" * 64),
                library_bundle_sha256=str(runtime_report.get("library_bundle_sha256") or "0" * 64),
                command=cmd,
                prompt=guarded_prompt,
                stdout=proc.stdout,
                exit_status=proc.returncode,
                elapsed_s=elapsed_s,
                peak_ram_mib=0.0,
                operation_id="op-v22-dell-preflight",
                capability_profile="general_structured",
                validation_ok=ok_json,
                validation_reason=reason,
                runtime_verified=bool(runtime_report.get("ok")),
                model_verified=all_assets_ok,
                adapter_verified=False,
                inference_observed=genuine,
                is_dry_contract=False,
                signer=signer,
            )
        )
        exec_status = "QUALIFIED_BOUNDED_RUN" if genuine else f"REJECTED_OR_FAILED:{reason}"

    report = {
        "schema": SCHEMA,
        "hardware": hw,
        "trident_dir_found": trident_dir is not None,
        "discovery_source": discovery_src,
        "all_pinned_assets_verified": all_assets_ok,
        "verified_asset_count": verified_assets,
        "expected_asset_count": len(PINNED_ASSETS),
        "asset_checks": asset_checks,
        "runtime_check": runtime_report,
        "execution_status": exec_status,
        "models_loaded": models_loaded,
        "live_inference": "HOLD",
        "v15_trap_guards": {
            "single_turn_enforced": True,
            "stdin_devnull_enforced": True,
            "qwen3_non_thinking_enforced": True,
            "noexec_local_extract_before_run": True,
            "sha256_before_extract": True,
            "tar_traversal_and_symlink_blocked": True,
        },
        "governance_locks": {
            "PRODUCTION": "HOLD",
            "MERGE": "NONE",
            "GITHUB_PUSH": "NONE",
            "PAID_FALLBACK": "OFF",
            "FINANCIAL_AUTHORITY": "NONE",
            "COMPLIANCE_AUTHORITY": "NONE",
            "LIVE_INFERENCE": "HOLD",
            "INDEPENDENT_ACCEPTANCE": "HOLD",
            "OWNER_VISUAL_ACCEPTANCE": "HOLD",
        },
    }

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "DELL_PREFLIGHT_REPORT.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        receipts_doc = {
            "schema": RECEIPTS_SCHEMA,
            "execution_status": exec_status,
            "models_loaded": models_loaded,
            "live_inference": "HOLD",
            "receipts": receipts,
        }
        (out_dir / "MODEL_EXECUTION_RECEIPTS.json").write_text(
            json.dumps(receipts_doc, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    return {**report, "receipts": receipts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Turnkey Dell OptiPlex preflight & bounded model runner (V22).")
    parser.add_argument("--model-root", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--skip-sha256", action="store_true")
    parser.add_argument("--extract-runtime", action="store_true")
    parser.add_argument("--execute-live", action="store_true")
    args = parser.parse_args(argv)
    res = run_dell_preflight(
        model_root=args.model_root,
        out_dir=args.out_dir,
        verify_hashes=not args.skip_sha256,
        extract_runtime=args.extract_runtime,
        execute_live=args.execute_live,
    )
    print(
        json.dumps(
            {
                "schema": res["schema"],
                "execution_mode": res["hardware"]["execution_mode"],
                "mem_available_mib": res["hardware"]["mem_available_mib"],
                "has_avx2": res["hardware"]["has_avx2"],
                "has_sse4_2": res["hardware"]["has_sse4_2"],
                "authorized_browsers": res["hardware"]["authorized_browsers"],
                "trident_dir_found": res["trident_dir_found"],
                "all_pinned_assets_verified": res["all_pinned_assets_verified"],
                "execution_status": res["execution_status"],
                "models_loaded": res["models_loaded"],
                "live_inference": res["live_inference"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
