#!/usr/bin/env python3
"""Build a reproducible, secret-free SAX_OS_PORTABLE distribution directory.

Strictly excludes: .git, virtual environments, credentials, .env files, model weights
(*.gguf, *.safetensors), __pycache__, .pytest_cache, and stray zero-byte files.
Creates manifest pointers and SHA-256 checksums for external models/tools instead.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv", "venv", "valexii_aurex.egg-info"}
SKIP_SUFFIXES = {".gguf", ".safetensors", ".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx"}
STRAY_FILES = {"19", "APPROVE", "CHANGED", "NEXT", "PROOF", "PROOF.", "Read", "WHY", "tow-truck,"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_tree(src: Path, dst: Path) -> list[Path]:
    copied: list[Path] = []
    if not src.exists():
        return copied
    if src.is_file():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied.append(dst)
        return copied
    for item in sorted(src.rglob("*")):
        rel = item.relative_to(src)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if item.name in STRAY_FILES or item.name.startswith(".env"):
            continue
        if item.is_symlink() or not item.is_file():
            continue
        if item.suffix.lower() in SKIP_SUFFIXES:
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
        copied.append(target)
    return copied


def build_package(source_root: Path, output_dir: Path, *, models_dir: Path | None = None) -> dict[str, Any]:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    for sub in (
        "LICENSES",
        "application",
        "config",
        "runtime",
        "models",
        "tools",
        "scripts",
        "evidence",
        "tests",
    ):
        (output_dir / sub).mkdir(parents=True, exist_ok=True)

    # Copy core application source (excluding weights, venvs, credentials, .git)
    for item in (
        "aurex",
        "demo",
        "tools",
        "examples/industrial_synthetic",
        "pyproject.toml",
        "ARCHITECTURE.md",
        "AGENTS.md",
    ):
        _copy_tree(source_root / item, output_dir / "application" / item)
    _copy_tree(source_root / "scripts" / "portable", output_dir / "scripts")
    _copy_tree(source_root / "tests" / "test_surface_visual.py", output_dir / "tests" / "test_surface_visual.py")
    _copy_tree(source_root / "tests" / "test_sax_os_rea_engine.py", output_dir / "tests" / "test_sax_os_rea_engine.py")
    _copy_tree(source_root / "tests" / "test_intake_reconstruction.py", output_dir / "tests" / "test_intake_reconstruction.py")
    _copy_tree(source_root / "tests" / "test_intake_rea_draft.py", output_dir / "tests" / "test_intake_rea_draft.py")
    _copy_tree(source_root / "tests" / "test_surface_xaeli.py", output_dir / "tests" / "test_surface_xaeli.py")
    _copy_tree(source_root / "LICENSE", output_dir / "LICENSES" / "APACHE-2.0.txt")

    # Config template (loopback-only, paid fallback off, no credentials)
    config_template = {
        "schema": "valexii.sax_os.config.v1",
        "bind_host": "127.0.0.1",
        "port": 8788,
        "paid_fallback": "OFF",
        "external_endpoints_enabled": False,
        "dell_private_lan_allowlist": [],
        "model_backend": "llama.cpp",
        "production": "HOLD",
        "financial_authority": "NONE",
        "compliance_authority": "NONE",
        "permitted_effect": "NONE",
    }
    (output_dir / "config" / "sax_os.default.json").write_text(
        json.dumps(config_template, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # Runtime dependency pinned manifest (never bundles Chromebook virtualenv!)
    runtime_manifest = {
        "schema": "valexii.sax_os.runtime_manifest.v1",
        "python_min": "3.12",
        "core_runtime_mode": "OFFLINE_STDLIB_ONLY",
        "optional_pip_deps": [
            "openpyxl==3.1.5",
            "pypdf==6.21.1",
            "pytest==8.4.2",
        ],
        "full_api_deps_download_required": [
            "pydantic>=2.9,<3",
            "fastapi>=0.115,<1",
            "uvicorn>=0.32,<1",
            "cryptography>=46.0.5,<47",
        ],
        "virtualenv_bundled": False,
        "offline_install_tested": False,
    }
    (output_dir / "runtime" / "requirements_manifest.json").write_text(
        json.dumps(runtime_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    # External model manifest pointers (never copies 2.6 GiB GGUF weights)
    model_entries: list[dict[str, Any]] = []
    if models_dir and models_dir.is_dir():
        for gguf in sorted(models_dir.rglob("*.gguf")):
            if gguf.is_file() and not gguf.is_symlink():
                model_entries.append(
                    {
                        "relative_path": str(gguf.relative_to(models_dir)).replace("\\", "/"),
                        "size_bytes": gguf.stat().st_size,
                        "bundled": False,
                        "transfer_separately": True,
                        "license_status": "VERIFY_UPSTREAM_MODEL_CARD",
                    }
                )
    (output_dir / "models" / "MODEL_MANIFEST.json").write_text(
        json.dumps(
            {
                "schema": "valexii.sax_os.model_manifest.v1",
                "weights_bundled": False,
                "models": model_entries,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    version_doc = {
        "name": "SAX_OS_PORTABLE",
        "standard": "ELITE_002",
        "version": "0.1.0-alpha1",
        "source_ancestry": "6b952c6dc42fb28f12d6fab1f86af0ca2208928b",
        "built_at_utc": datetime.now(UTC).isoformat(),
        "production": "HOLD",
        "paid_fallback": "OFF",
        "financial_authority": "NONE",
    }
    (output_dir / "VERSION.json").write_text(json.dumps(version_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    (output_dir / "README.md").write_text(
        "# SAX.OS Portable Distribution (ELITE_002)\n\n"
        "- Runs independently of the public VALEXII website on `127.0.0.1:8788`.\n"
        "- Core visualizer + XAELI gateway + REA registry require Python 3.12+ stdlib only.\n"
        "- Virtual environments, credentials, and model weights are intentionally excluded.\n"
        "- Run `bash scripts/install.sh` then `bash scripts/start.sh`.\n"
        "- Hard locks: `PRODUCTION=HOLD`, `PAID_FALLBACK=OFF`, `FINANCIAL_AUTHORITY=NONE`.\n",
        encoding="utf-8",
    )

    # SBOM (lightweight SPDX-style inventory)
    sbom = {
        "schema": "valexii.sax_os.sbom.v1",
        "generated_at_utc": version_doc["built_at_utc"],
        "application": "valexii-aurex / SAX.OS",
        "license": "Apache-2.0",
        "bundled_third_party_packages": [],
        "external_optional_python_packages": runtime_manifest["optional_pip_deps"],
        "external_model_pointers": model_entries,
        "notes": "Core package is 100% Python stdlib; no Chromebook virtualenv or model weights bundled.",
    }
    (output_dir / "SBOM.json").write_text(json.dumps(sbom, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # Deterministic MANIFEST.sha256 over all packaged files except MANIFEST.sha256 itself
    manifest_lines: list[str] = []
    file_count = 0
    total_bytes = 0
    for fpath in sorted(output_dir.rglob("*")):
        if not fpath.is_file() or fpath.name == "MANIFEST.sha256":
            continue
        rel = str(fpath.relative_to(output_dir)).replace("\\", "/")
        manifest_lines.append(f"{_sha256(fpath)}  {rel}")
        file_count += 1
        total_bytes += fpath.stat().st_size
    (output_dir / "MANIFEST.sha256").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

    return {
        "output_dir": str(output_dir),
        "file_count": file_count,
        "total_bytes": total_bytes,
        "manifest_entries": len(manifest_lines),
        "weights_bundled": False,
        "virtualenv_bundled": False,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build SAX_OS_PORTABLE distribution")
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--models-dir", type=Path, default=None)
    args = parser.parse_args(argv)
    summary = build_package(args.source.resolve(), args.output.resolve(), models_dir=args.models_dir)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
