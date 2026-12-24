"""Governed REA capability registry and static read-only specialist wrapper.

100% Python stdlib. Recovers and delegates to existing ``aurex.sax_os_rea_engine``
and ``tools.rea_capability_router`` without installing redundant tools, running
hostile binaries, or executing arbitrary model-generated commands.
"""

from __future__ import annotations

import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from aurex.sax_os_rea_engine import (
    ALLOWED_REA_SCENARIOS,
    MEDAURUS_CONTAINMENT_HULL,
    build_sax_os_rea_scene,
    build_sax_os_scenario_scene,
    build_sax_os_self_rea_scene,
    resolve_rea_scenario_paths,
)
try:
    from tools import rea_capability_router as _rea_capability_router
except ImportError:
    _rea_capability_router = None  # type: ignore[assignment]

ALLOWED_INSPECT_KINDS: frozenset[str] = frozenset(
    {"self_rea_summary", "generic_rea_scene", "medaurus_static_lens", "scenario"}
)

# Verified official upstream metadata from ELITE_002 preflight research.
_TOOL_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "tool": "sax_os_rea_engine",
        "binary": None,
        "upstream": "internal:aurex/sax_os_rea_engine.py",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED_INTERNAL",
        "redistribution": "ALLOWED_INTERNAL",
        "platform": "cross-platform (Python >=3.12 stdlib)",
        "footprint": "0 MiB extra",
        "memory_mb": 32,
        "artifact_types": ["python_source", "famix_mse", "xref_json", "rea_compare_json"],
        "execution_risk": "LOW_STATIC_ONLY",
        "classification": "RECOVER_EXISTING",
        "existing_integration": "aurex/sax_os_rea_engine.py",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "rea_capability_router",
        "binary": None,
        "upstream": "internal:tools/rea_capability_router.py",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED_INTERNAL",
        "redistribution": "ALLOWED_INTERNAL",
        "platform": "cross-platform (Python >=3.12 stdlib)",
        "footprint": "0 MiB extra",
        "memory_mb": 16,
        "artifact_types": ["python_source", "ast_fingerprint", "call_graph"],
        "execution_risk": "LOW_STATIC_ONLY",
        "classification": "RECOVER_EXISTING",
        "existing_integration": "tools/rea_capability_router.py",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "morluto/rea",
        "binary": None,
        "upstream": "https://github.com/morluto/rea",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "cross-platform",
        "footprint": "reference",
        "memory_mb": 0,
        "artifact_types": ["architecture_patterns"],
        "execution_risk": "LOW_REFERENCE_ONLY",
        "classification": "ADAPT",
        "existing_integration": "EXTERNAL_REFERENCE_ONLY",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "tree-sitter",
        "binary": "tree-sitter",
        "upstream": "https://github.com/tree-sitter/tree-sitter",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/macOS/Windows",
        "footprint": "~15 MiB",
        "memory_mb": 64,
        "artifact_types": ["multi_language_source"],
        "execution_risk": "LOW_STATIC_ONLY",
        "classification": "ADAPT",
        "existing_integration": "tools/rea_capability_router.py",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "LibCST",
        "binary": None,
        "upstream": "https://github.com/Instagram/LibCST",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/macOS/Windows",
        "footprint": "~10 MiB",
        "memory_mb": 64,
        "artifact_types": ["python_source"],
        "execution_risk": "LOW_STATIC_ONLY",
        "classification": "ADAPT",
        "existing_integration": "tools/rea_capability_router.py",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "difftastic",
        "binary": "difft",
        "upstream": "https://github.com/Wilfred/difftastic",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/macOS/Windows",
        "footprint": "~25 MiB",
        "memory_mb": 128,
        "artifact_types": ["source_diff"],
        "execution_risk": "LOW_STATIC_ONLY",
        "classification": "ADAPT",
        "existing_integration": "tools/rea_capability_router.py",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "joern",
        "binary": "joern",
        "upstream": "https://github.com/joernio/joern",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/macOS (JVM)",
        "footprint": "~900 MiB",
        "memory_mb": 2048,
        "artifact_types": ["cpg", "binary", "source"],
        "execution_risk": "MEDIUM_HEAVYWEIGHT_STATIC",
        "classification": "OPTIONAL",
        "existing_integration": "tools/rea_capability_router.py",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "Ghidra",
        "binary": "ghidraRun",
        "upstream": "https://github.com/NationalSecurityAgency/ghidra",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS (JDK)",
        "footprint": "~700 MiB",
        "memory_mb": 2048,
        "artifact_types": ["elf", "pe", "macho", "firmware"],
        "execution_risk": "MEDIUM_STATIC_DECOMPILE",
        "classification": "ADAPT",
        "existing_integration": "xref_manifest_ingest:aurex/sax_os_rea_engine.py",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "Rizin",
        "binary": "rizin",
        "upstream": "https://github.com/rizinorg/rizin",
        "license": "LGPL-3.0",
        "commercial_use": "ALLOWED_DYNAMIC_LINK_OR_SUBPROCESS",
        "redistribution": "LGPL_COMPLIANCE_REQUIRED",
        "platform": "Linux/WSL/Windows/macOS",
        "footprint": "~60 MiB",
        "memory_mb": 256,
        "artifact_types": ["elf", "pe", "macho", "raw_binary"],
        "execution_risk": "MEDIUM_STATIC_DISASM",
        "classification": "ADAPT",
        "existing_integration": "xref_manifest_ingest:aurex/sax_os_rea_engine.py",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "Cutter",
        "binary": "cutter",
        "upstream": "https://github.com/rizinorg/cutter",
        "license": "GPL-3.0",
        "commercial_use": "SEPARATE_PROCESS_ONLY",
        "redistribution": "GPL_OBLIGATIONS",
        "platform": "Linux/Windows/macOS (GUI)",
        "footprint": "~180 MiB",
        "memory_mb": 512,
        "artifact_types": ["gui_binary_analysis"],
        "execution_risk": "MEDIUM_GUI",
        "classification": "OPTIONAL",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "radare2",
        "binary": "radare2",
        "upstream": "https://github.com/radareorg/radare2",
        "license": "LGPL-3.0",
        "commercial_use": "ALLOWED_SUBPROCESS",
        "redistribution": "LGPL_COMPLIANCE_REQUIRED",
        "platform": "Linux/WSL/Windows/macOS",
        "footprint": "~50 MiB",
        "memory_mb": 256,
        "artifact_types": ["elf", "pe", "macho"],
        "execution_risk": "MEDIUM_STATIC_DISASM",
        "classification": "OPTIONAL",
        "existing_integration": "NONE",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "Capstone",
        "binary": None,
        "upstream": "https://github.com/capstone-engine/capstone",
        "license": "BSD-3-Clause",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "cross-platform",
        "footprint": "~10 MiB",
        "memory_mb": 64,
        "artifact_types": ["machine_code_bytes"],
        "execution_risk": "LOW_STATIC_LIBRARY",
        "classification": "ADOPT",
        "existing_integration": "NONE",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "Detect It Easy",
        "binary": "diec",
        "upstream": "https://github.com/horsicq/Detect-It-Easy",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS",
        "footprint": "~45 MiB",
        "memory_mb": 128,
        "artifact_types": ["pe", "elf", "macho", "apk", "archive"],
        "execution_risk": "LOW_STATIC_TRIAGE",
        "classification": "ADOPT",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "JADX",
        "binary": "jadx",
        "upstream": "https://github.com/skylot/jadx",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS (JDK)",
        "footprint": "~80 MiB",
        "memory_mb": 1024,
        "artifact_types": ["apk", "dex", "jar"],
        "execution_risk": "LOW_STATIC_DECOMPILE",
        "classification": "ADOPT",
        "existing_integration": "MEDAURUS_PLANNED",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "Apktool",
        "binary": "apktool",
        "upstream": "https://github.com/iBotPeaches/Apktool",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS (JDK)",
        "footprint": "~35 MiB",
        "memory_mb": 512,
        "artifact_types": ["apk", "android_manifest", "smali"],
        "execution_risk": "LOW_STATIC_DECODE",
        "classification": "ADOPT",
        "existing_integration": "MEDAURUS_PLANNED",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "FLOSS",
        "binary": "floss",
        "upstream": "https://github.com/mandiant/flare-floss",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS",
        "footprint": "~60 MiB",
        "memory_mb": 512,
        "artifact_types": ["pe", "elf", "shellcode"],
        "execution_risk": "LOW_STATIC_EMULATION",
        "classification": "ADOPT",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "capa",
        "binary": "capa",
        "upstream": "https://github.com/mandiant/capa",
        "license": "Apache-2.0",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS",
        "footprint": "~70 MiB",
        "memory_mb": 512,
        "artifact_types": ["pe", "elf", "dotnet"],
        "execution_risk": "LOW_STATIC_RULES",
        "classification": "ADOPT",
        "existing_integration": "NONE",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "Binwalk",
        "binary": "binwalk",
        "upstream": "https://github.com/ReFirmLabs/binwalk",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/macOS",
        "footprint": "~25 MiB",
        "memory_mb": 256,
        "artifact_types": ["firmware", "container"],
        "execution_risk": "MEDIUM_EXTRACTION_BOMB_RISK",
        "classification": "OPTIONAL",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "YARA-X",
        "binary": "yr",
        "upstream": "https://github.com/VirusTotal/yara-x",
        "license": "BSD-3-Clause",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS",
        "footprint": "~30 MiB",
        "memory_mb": 128,
        "artifact_types": ["any_static_file"],
        "execution_risk": "LOW_STATIC_RULES",
        "classification": "ADOPT",
        "existing_integration": "NONE",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "ILSpy",
        "binary": "ilspycmd",
        "upstream": "https://github.com/icsharpcode/ILSpy",
        "license": "MIT",
        "commercial_use": "ALLOWED",
        "redistribution": "ALLOWED",
        "platform": "Linux/WSL/Windows/macOS (.NET)",
        "footprint": "~90 MiB",
        "memory_mb": 512,
        "artifact_types": ["dotnet_assembly"],
        "execution_risk": "LOW_STATIC_DECOMPILE",
        "classification": "OPTIONAL",
        "existing_integration": "NONE",
        "video_ref": "NOT_IN_VIDEO",
    },
    {
        "tool": "GDB",
        "binary": "gdb",
        "upstream": "https://sourceware.org/gdb/",
        "license": "GPL-3.0",
        "commercial_use": "SEPARATE_PROCESS_ONLY",
        "redistribution": "GPL_OBLIGATIONS",
        "platform": "Linux/WSL",
        "footprint": "~40 MiB",
        "memory_mb": 256,
        "artifact_types": ["elf_dynamic_debug"],
        "execution_risk": "HIGH_DYNAMIC_ISOLATED_VM_ONLY",
        "classification": "DEFER",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "x64dbg",
        "binary": "x64dbg",
        "upstream": "https://github.com/x64dbg/x64dbg",
        "license": "GPL-3.0",
        "commercial_use": "SEPARATE_PROCESS_ONLY",
        "redistribution": "GPL_OBLIGATIONS",
        "platform": "Windows only",
        "footprint": "~80 MiB",
        "memory_mb": 256,
        "artifact_types": ["pe_dynamic_debug"],
        "execution_risk": "HIGH_DYNAMIC_ISOLATED_VM_ONLY",
        "classification": "DEFER",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "Frida",
        "binary": "frida",
        "upstream": "https://github.com/frida/frida",
        "license": "wxWindows-3.1",
        "commercial_use": "ALLOWED_LGPL_LIKE",
        "redistribution": "NOTICE_REQUIRED",
        "platform": "Linux/Windows/macOS/Android/iOS",
        "footprint": "~60 MiB",
        "memory_mb": 256,
        "artifact_types": ["dynamic_instrumentation"],
        "execution_risk": "HIGH_DYNAMIC_ISOLATED_VM_ONLY",
        "classification": "DEFER",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "ImHex / PE-bear",
        "binary": "imhex",
        "upstream": "https://github.com/WerWolv/ImHex",
        "license": "GPL-2.0",
        "commercial_use": "SEPARATE_PROCESS_ONLY",
        "redistribution": "GPL_OBLIGATIONS",
        "platform": "Linux/Windows/macOS (GUI)",
        "footprint": "~120 MiB",
        "memory_mb": 512,
        "artifact_types": ["hex_pe_gui"],
        "execution_risk": "LOW_GUI",
        "classification": "DEFER",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "dnSpyEx",
        "binary": "dnSpy",
        "upstream": "https://github.com/dnSpyEx/dnSpy",
        "license": "GPL-3.0",
        "commercial_use": "SEPARATE_PROCESS_ONLY",
        "redistribution": "GPL_OBLIGATIONS",
        "platform": "Windows (GUI)",
        "footprint": "~120 MiB",
        "memory_mb": 512,
        "artifact_types": ["dotnet_gui_debug"],
        "execution_risk": "HIGH_DYNAMIC_ISOLATED_VM_ONLY",
        "classification": "DEFER",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
    {
        "tool": "IDA Free / Binary Ninja Free",
        "binary": None,
        "upstream": "proprietary",
        "license": "Proprietary non-commercial/free tier",
        "commercial_use": "RESTRICTED",
        "redistribution": "FORBIDDEN",
        "platform": "Linux/Windows/macOS",
        "footprint": "proprietary",
        "memory_mb": 1024,
        "artifact_types": ["elf", "pe", "macho"],
        "execution_risk": "LICENSE_RISK",
        "classification": "REJECT",
        "existing_integration": "NONE",
        "video_ref": "SEARCH_SUMMARY_UNVERIFIED_TRANSCRIPT",
    },
)


def _probe_binary_version(binary: str | None) -> tuple[bool, str | None, str | None]:
    if not binary:
        return False, None, None
    found = shutil.which(binary)
    if not found:
        return False, None, None
    try:
        proc = subprocess.run(
            [found, "--version"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        first_line = (proc.stdout or proc.stderr or "").strip().splitlines()
        ver = first_line[0][:120] if first_line else "UNKNOWN"
        return True, found, ver
    except (OSError, subprocess.SubprocessError):
        return True, found, "UNKNOWN"


def build_registry() -> dict[str, Any]:
    """Return live discovered REA capability registry with qualification status."""
    tools: list[dict[str, Any]] = []
    for entry in _TOOL_CATALOG:
        binary = entry.get("binary")
        if entry["classification"] == "RECOVER_EXISTING":
            if entry["tool"] == "rea_capability_router" and _rea_capability_router is None:
                available, resolved_path, version = False, None, "UNAVAILABLE"
                qual = "UNAVAILABLE_DEPENDENCY_MISSING"
            else:
                available, resolved_path, version = True, str(entry["upstream"]), "stdlib-integrated"
                qual = "QUALIFIED_INTERNAL_STATIC"
        else:
            available, resolved_path, version = _probe_binary_version(binary if isinstance(binary, str) else None)
            qual = "DISCOVERED_UNQUALIFIED" if available else "NOT_INSTALLED"
        item = dict(entry)
        item.pop("binary", None)
        item.update(
            {
                "available_locally": available,
                "resolved_path": resolved_path,
                "version": version or "ABSENT",
                "qualification_status": qual,
            }
        )
        tools.append(item)

    return {
        "schema": "valexii.rea.capability_registry.v1",
        "video_source_status": "VIDEO_SOURCE=UNVERIFIED",
        "video_search_reference": {
            "creator": "Ministry Of Hacking",
            "title": "14 FREE Reverse Engineering Tools No One Is Telling You",
            "direct_url_verified": False,
            "transcript_verified": False,
        },
        "routed_operations": (
            {
                op: _rea_capability_router.plan(op)
                for op in sorted(_rea_capability_router.OPERATIONS.keys())
            }
            if _rea_capability_router is not None
            else {}
        ),
        "router_status": (
            "AVAILABLE"
            if _rea_capability_router is not None
            else "UNAVAILABLE_EXCLUDED_FROM_SNAPSHOT"
        ),
        "tools": tools,
        "authority": "NONE",
        "financial_authority": "NONE",
        "production": "HOLD",
        "hostile_dynamic_analysis_policy": "ISOLATED_VM_AND_SEPARATE_OWNER_APPROVAL_REQUIRED",
    }


def inspect_authorized(
    kind: str,
    *,
    target_key: str | None = None,
    target_root: Path | None = None,
) -> dict[str, Any]:
    """Run bounded, strictly read-only static REA inspection on allowlisted targets."""
    if kind not in ALLOWED_INSPECT_KINDS:
        raise ValueError(f"Unsupported inspection kind: {kind}")
    root = target_root if target_root is not None else Path(__file__).resolve().parents[1]
    started = time.perf_counter()

    if kind == "self_rea_summary":
        scene = build_sax_os_self_rea_scene(root)
        artifact_id = "sax_os:self_rea"
    elif kind == "generic_rea_scene":
        scene = build_sax_os_rea_scene(root, lens="generic")
        artifact_id = "sax_os:generic_rea"
    elif kind == "medaurus_static_lens":
        scene = build_sax_os_rea_scene(root, lens="medaurus")
        artifact_id = "medaurus:static_lens"
    else:
        sc = (target_key or "").strip()
        if sc not in ALLOWED_REA_SCENARIOS:
            raise ValueError(f"Unauthorized or unknown REA scenario: {sc}")
        paths = resolve_rea_scenario_paths(sc)
        scene = build_sax_os_scenario_scene(sc, paths)
        artifact_id = f"scenario:{sc}"

    entities = [e for e in (scene.get("entities") or []) if isinstance(e, dict)]
    filaments = [f for f in (scene.get("filaments") or []) if isinstance(f, dict)]
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)

    return {
        "schema": "valexii.rea.inspection_result.v1",
        "artifact_identity": artifact_id,
        "scene_sha256": str(scene.get("scene_sha256") or ""),
        "architecture": {
            "entity_count": len(entities),
            "relationship_count": len(filaments),
            "containment_hull": MEDAURUS_CONTAINMENT_HULL if kind == "medaurus_static_lens" else scene.get("hull_signature"),
            "layers": sorted({str(e.get("layer") or "") for e in entities if e.get("layer")}),
        },
        "dependencies": sorted(
            {
                f"{f.get('source') or f.get('from_id')}->{f.get('target') or f.get('to_id')}"
                for f in filaments[:24]
                if (f.get("source") or f.get("from_id")) and (f.get("target") or f.get("to_id"))
            }
        ),
        "recovered_components": [
            {
                "id": str(e.get("id")),
                "label": str(e.get("label") or e.get("title") or e.get("id"))[:120],
                "layer": str(e.get("layer") or ""),
                "evidence_class": str(e.get("evidence_class") or ""),
            }
            for e in entities[:20]
        ],
        "source_ancestry": "6b952c6dc42fb28f12d6fab1f86af0ca2208928b",
        "observed_algorithms": ["python_ast_static", "famix_mse_projection", "sha256_canonical_digest"],
        "missing_evidence": list(scene.get("missing_evidence") or [])[:12],
        "conflicting_findings": [],
        "tool_recommendations": ["tree-sitter", "difftastic", "Detect It Easy", "JADX", "YARA-X"],
        "resource_requirements": {"mode": "STATIC_READ_ONLY", "estimated_ram_mb": 64},
        "qualification_status": "QUALIFIED_INTERNAL_STATIC",
        "execution_metrics": {"elapsed_ms": elapsed_ms},
        "authority": "NONE",
        "financial_authority": "NONE",
        "production": "HOLD",
    }
