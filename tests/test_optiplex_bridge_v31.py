"""Verification suite for MNEMOSYNE ELITE_002 — Operation OptiPlex Bridge (V31).

Stdlib-runnable (`python3 -W always tests/test_optiplex_bridge_v31.py`) and pytest-compatible.
Verifies:
- bash -n syntax checks on scripts/pack_usb_transfer.sh and scripts/optiplex_bootstrap.sh
- pack_usb_transfer.sh --dry-run and real tmp_path SHA-256 pack/verify + tamper detection
  (preserves .git/ and vendor/, excludes .venv*, __pycache__, .pytest_cache, *.pyc, temp logs)
- optiplex_bootstrap.sh fail-closed exit on missing or tampered SHA256SUMS.txt
- Loopback-only Ollama URL enforcement (allows ONLY 127.0.0.1:11434 and localhost:11434)
- Dual-model slot schema, LIVE_INFERENCE=HOLD default, and locked non-authority outputs
- Pure importlib.util.find_spec adapter readiness probe (zero side-effect imports, all 9 IDs)
- docs/OPTIPLEX_RUNTIME_CONFIG.example.json validation & tamper guards
- 172/172 aurex/ module lock, 3-key _DISPATER_WEB_ALLOWLIST, zero external URLs in HTML/CSS/JS
- Live loopback HTTP /api/imperium/scene-contract additive host_runtime_readiness check
  (skips cleanly when openpyxl is unavailable on Chromebook)
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.surface_visual_projection import (
    ALLOWED_OLLAMA_BASE_URLS,
    HOST_RUNTIME_READINESS_SCHEMA,
    OBSIDIAN_MIRROR_EXPORT_SCHEMA,
    OPTIPLEX_ADAPTER_IDS,
    OPTIPLEX_RUNTIME_PROFILE_SCHEMA,
    _canonical_sha256,
    build_host_runtime_readiness,
    default_optiplex_runtime_profile,
    load_optiplex_runtime_profile,
    probe_optiplex_adapters,
    validate_loopback_ollama_url,
    validate_optiplex_runtime_profile,
)

PACK_SCRIPT = ROOT / "scripts" / "pack_usb_transfer.sh"
BOOTSTRAP_SCRIPT = ROOT / "scripts" / "optiplex_bootstrap.sh"
EXAMPLE_CONFIG = ROOT / "docs" / "OPTIPLEX_RUNTIME_CONFIG.example.json"
REQ_OPTIPLEX = ROOT / "requirements-optiplex.txt"


def test_v31_bash_syntax_and_requirements_lock() -> None:
    for script in (PACK_SCRIPT, BOOTSTRAP_SCRIPT):
        assert script.is_file(), f"Missing script: {script}"
        proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"bash -n failed for {script.name}: {proc.stderr}"

    req_text = REQ_OPTIPLEX.read_text(encoding="utf-8")
    req_pkgs: dict[str, str] = {}
    for line in req_text.splitlines():
        clean = line.strip()
        if not clean or clean.startswith("#"):
            continue
        assert "==" in clean, f"Expected pinned requirement (==): {clean}"
        pkg, ver = clean.split("==", 1)
        req_pkgs[pkg.strip().lower()] = ver.strip()

    expected = {
        "duckdb",
        "openpyxl",
        "cryptography",
        "pytest",
        "ruptures",
        "stumpy",
        "outlines",
        "splink",
        "rapidfuzz",
        "pyod",
    }
    assert expected == set(req_pkgs.keys()), f"Requirements mismatch: {sorted(req_pkgs.keys())}"
    assert req_pkgs["openpyxl"] == "3.1.5"
    assert req_pkgs["pytest"] == "8.4.2"
    assert req_pkgs["cryptography"] == "46.0.5"


def test_v31_pack_usb_transfer_dry_run_and_real_sha256_verify() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)
        src = base / "fake_dispater"
        dest = base / "usb_mount"
        dest.mkdir()

        # Populate representative tree including preserved & excluded paths
        (src / "aurex").mkdir(parents=True)
        (src / "aurex" / "kernel.py").write_text("# kernel\n", encoding="utf-8")
        (src / "vendor").mkdir()
        (src / "vendor" / "bundle.js").write_text("// offline vendor\n", encoding="utf-8")
        (src / ".git").mkdir()
        (src / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (src / "docs").mkdir()
        (src / "docs" / "file with spaces.txt").write_text("space safe\n", encoding="utf-8")

        # Excluded artifacts
        (src / ".venv-optiplex" / "bin").mkdir(parents=True)
        (src / ".venv-optiplex" / "bin" / "python").write_text("venv\n", encoding="utf-8")
        (src / "aurex" / "__pycache__").mkdir()
        (src / "aurex" / "__pycache__" / "kernel.cpython-313.pyc").write_bytes(b"\x00\x01")
        (src / ".pytest_cache").mkdir()
        (src / ".pytest_cache" / "README.md").write_text("cache\n", encoding="utf-8")
        (src / "temp_run.log").write_text("log\n", encoding="utf-8")
        (src / "scratch.tmp").write_text("tmp\n", encoding="utf-8")
        (src / "loose.pyc").write_bytes(b"\x02\x03")

        # 1. Dry run creates nothing inside dest
        dry = subprocess.run(
            ["bash", str(PACK_SCRIPT), "--source", str(src), "--dest", str(dest), "--dry-run"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert dry.returncode == 0, f"dry-run failed: {dry.stderr}"
        assert "[DRY-RUN]" in dry.stdout
        assert list(dest.iterdir()) == [], "dry-run must not create any output directory"

        # 2. Real pack creates timestamped pack dir, preserves .git/ and vendor/, excludes caches/venvs/logs
        real = subprocess.run(
            ["bash", str(PACK_SCRIPT), "--source", str(src), "--dest", str(dest)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert real.returncode == 0, f"real pack failed: {real.stderr}"
        packs = [p for p in dest.iterdir() if p.is_dir() and p.name.startswith("DISPATER_OPTIPLEX_PACK_")]
        assert len(packs) == 1
        pack_dir = packs[0]

        # Preserved
        assert (pack_dir / "aurex" / "kernel.py").is_file()
        assert (pack_dir / "vendor" / "bundle.js").is_file()
        assert (pack_dir / ".git" / "HEAD").is_file()
        assert (pack_dir / "docs" / "file with spaces.txt").is_file()
        assert (pack_dir / "SHA256SUMS.txt").is_file()

        # Excluded
        assert not (pack_dir / ".venv-optiplex").exists()
        assert not (pack_dir / "aurex" / "__pycache__").exists()
        assert not (pack_dir / ".pytest_cache").exists()
        assert not (pack_dir / "temp_run.log").exists()
        assert not (pack_dir / "scratch.tmp").exists()
        assert not (pack_dir / "loose.pyc").exists()

        # Independent SHA-256 verification
        chk = subprocess.run(
            ["sha256sum", "-c", "--quiet", "SHA256SUMS.txt"],
            cwd=str(pack_dir),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert chk.returncode == 0, f"sha256sum verify failed: {chk.stderr}"

        # 3. optiplex_bootstrap.sh fails closed on missing SHA256SUMS.txt
        boot_scripts = pack_dir / "scripts"
        boot_scripts.mkdir()
        boot_copy = boot_scripts / "optiplex_bootstrap.sh"
        boot_copy.write_text(BOOTSTRAP_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
        sums_backup = (pack_dir / "SHA256SUMS.txt").read_text(encoding="utf-8")
        (pack_dir / "SHA256SUMS.txt").unlink()
        missing = subprocess.run(
            ["bash", str(boot_copy), "--skip-ollama", "--skip-pytest"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert missing.returncode == 3, f"Expected exit 3 for missing SHA256SUMS.txt, got {missing.returncode}: {missing.stderr}"

        # 4. optiplex_bootstrap.sh fails closed on tampered file
        (pack_dir / "SHA256SUMS.txt").write_text(sums_backup, encoding="utf-8")
        (pack_dir / "aurex" / "kernel.py").write_text("# TAMPERED\n", encoding="utf-8")
        tampered = subprocess.run(
            ["bash", str(boot_copy), "--skip-ollama", "--skip-pytest"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert tampered.returncode == 4, f"Expected exit 4 for tampered file, got {tampered.returncode}: {tampered.stderr}"


def test_v31_loopback_ollama_url_enforcement() -> None:
    assert ALLOWED_OLLAMA_BASE_URLS == ("http://127.0.0.1:11434", "http://localhost:11434")
    for good in ALLOWED_OLLAMA_BASE_URLS:
        ok, err = validate_loopback_ollama_url(good)
        assert ok is True and err is None, f"Should allow {good!r}, got {err}"

    rejected: list[Any] = [
        None,
        11434,
        "",
        "   ",
        " http://127.0.0.1:11434",
        "http://127.0.0.1:11434 ",
        "http://127.0.0.1:11434/",
        "http://127.0.0.1:11434/api/tags",
        "http://127.0.0.1:11434?x=1",
        "http://127.0.0.1:11434#frag",
        "https://127.0.0.1:11434",
        "https://localhost:11434",
        "http://127.0.0.1:8788",
        "http://0.0.0.0:11434",
        "http://[::1]:11434",
        "http://127.0.0.2:11434",
        "http://192.168.1.10:11434",
        "http://example.com:11434",
        "http://127.0.0.1:11434@evil.example:11434",
        "http://localhost.evil.example:11434",
        "http://127.0.0.1:11434\n",
    ]
    for bad in rejected:
        ok, err = validate_loopback_ollama_url(bad)
        assert ok is False and err is not None, f"Must reject {bad!r}"


def test_v31_profile_schema_live_inference_gate_and_example_config() -> None:
    default_prof = default_optiplex_runtime_profile()
    ok, errs = validate_optiplex_runtime_profile(default_prof)
    assert ok is True, f"Default profile invalid: {errs}"
    assert default_prof["schema"] == OPTIPLEX_RUNTIME_PROFILE_SCHEMA
    assert default_prof["live_inference"] == "HOLD"
    assert default_prof["model_slots"]["quantized_json_worker"]["outlines_json_schema"] == OBSIDIAN_MIRROR_EXPORT_SCHEMA
    assert default_prof["model_slots"]["quantized_json_worker"]["output_mode"] == "JSON_ONLY"
    assert default_prof["model_slots"]["portable_os_interpreter"]["input_mode"] == "VERIFIED_JSON_EXPORT_ONLY"

    # Example config file must match validator cleanly
    loaded, loaded_ok, loaded_errs = load_optiplex_runtime_profile(EXAMPLE_CONFIG)
    assert loaded_ok is True, f"Example config invalid: {loaded_errs}"
    assert loaded["live_inference"] == "HOLD"
    assert loaded["profile_sha256"] == default_prof["profile_sha256"]

    # Enabling OPTIPLEX_LOCAL_ADVISORY is valid ONLY when authority stays locked NONE/HOLD/ADVISORY_ONLY
    advisory_enabled = copy.deepcopy({k: v for k, v in default_prof.items() if k != "profile_sha256"})
    advisory_enabled["live_inference"] = "OPTIPLEX_LOCAL_ADVISORY"
    advisory_enabled["profile_sha256"] = _canonical_sha256(advisory_enabled)
    ok_adv, errs_adv = validate_optiplex_runtime_profile(advisory_enabled)
    assert ok_adv is True, f"Expected valid advisory mode: {errs_adv}"

    # Escalating financial authority even in advisory mode MUST fail closed
    bad_auth = copy.deepcopy({k: v for k, v in advisory_enabled.items() if k != "profile_sha256"})
    bad_auth["output_contract"]["financial_authority"] = "APPROVE"
    bad_auth["profile_sha256"] = _canonical_sha256(bad_auth)
    ok_ba, errs_ba = validate_optiplex_runtime_profile(bad_auth)
    assert ok_ba is False and "output_financial_authority_must_be_none" in errs_ba

    # Non-loopback URL inside profile MUST fail closed
    bad_url = copy.deepcopy({k: v for k, v in default_prof.items() if k != "profile_sha256"})
    bad_url["ollama_base_url"] = "http://192.168.1.50:11434"
    bad_url["profile_sha256"] = _canonical_sha256(bad_url)
    ok_bu, errs_bu = validate_optiplex_runtime_profile(bad_url)
    assert ok_bu is False and "ollama_url_not_allowed_loopback" in errs_bu

    # Tampered SHA-256 fails closed via loader back to HOLD default
    with tempfile.TemporaryDirectory() as td:
        cfg = pathlib.Path(td) / "bad_cfg.json"
        tampered = copy.deepcopy(default_prof)
        tampered["live_inference"] = "OPTIPLEX_LOCAL_ADVISORY"  # SHA now stale
        cfg.write_text(json.dumps(tampered), encoding="utf-8")
        prof_out, is_ok, load_errs = load_optiplex_runtime_profile(cfg)
        assert is_ok is False and "profile_sha256_mismatch" in load_errs
        assert prof_out["live_inference"] == "HOLD"

        readiness = build_host_runtime_readiness(config_path=cfg)
        assert readiness["profile_valid"] is False
        assert readiness["profile_source"] == "FAIL_CLOSED_DEFAULT"
        assert readiness["live_inference"] == "HOLD"
        assert readiness["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"


def test_v31_adapter_readiness_probe_zero_side_effects() -> None:
    expected_ids = (
        "duckdb",
        "openpyxl",
        "cryptography",
        "ruptures",
        "stumpy",
        "outlines",
        "splink",
        "rapidfuzz",
        "pyod",
    )
    assert OPTIPLEX_ADAPTER_IDS == expected_ids

    # Track calls and verify zero real imports happen when using mocked find_spec
    before_modules = set(sys.modules.keys())
    calls: list[str] = []

    def fake_finder(name: str) -> object | None:
        calls.append(name)
        return object() if name in ("duckdb", "openpyxl", "cryptography") else None

    probe = probe_optiplex_adapters(spec_finder=fake_finder)
    after_modules = set(sys.modules.keys())
    assert after_modules == before_modules, "Adapter probe must not import modules"
    assert tuple(calls) == expected_ids
    assert probe["probe_method"] == "importlib.util.find_spec"
    assert probe["side_effect_imports"] is False
    assert probe["execution_authority"] == "NONE"
    assert probe["adapter_count"] == 9
    assert probe["installed_count"] == 3
    assert probe["absent_count"] == 6
    assert probe["installed_ids"] == ["duckdb", "openpyxl", "cryptography"]
    by_id = {a["id"]: a for a in probe["adapters"]}
    assert by_id["duckdb"]["status"] == "INSTALLED_LOCAL"
    assert by_id["outlines"]["status"] == "ABSENT_HOOK_ONLY"

    # Real local Chromebook probe also succeeds with zero new modules imported
    real_before = set(sys.modules.keys())
    readiness = build_host_runtime_readiness()
    real_after = set(sys.modules.keys())
    assert real_after == real_before
    assert readiness["schema"] == HOST_RUNTIME_READINESS_SCHEMA
    assert readiness["loopback_only_enforced"] is True
    assert readiness["live_inference"] == "HOLD"
    assert readiness["governance_locks"]["PRODUCTION"] == "HOLD"
    assert readiness["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
    assert readiness["governance_locks"]["COMPLIANCE_AUTHORITY"] == "NONE"
    assert readiness["governance_locks"]["MNEMOSYNE_TIER2"] == "LOCKED"
    assert readiness["governance_locks"]["PERMITTED_EFFECT"] == "NONE"
    assert len(readiness["readiness_sha256"]) == 64


def test_v31_repo_locks_172_modules_allowlist_and_zero_external_urls() -> None:
    # 1. aurex/ strictly 172/172
    manifest = json.loads((ROOT / "docs" / "AUREX_APPROVED_MODULE_MANIFEST.json").read_text(encoding="utf-8"))
    approved = sorted(manifest["approved_modules"])
    actual = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "aurex").rglob("*.py"))
    assert len(approved) == 172
    assert len(actual) == 172
    assert actual == approved

    # 2. _DISPATER_WEB_ALLOWLIST strictly 3 keys
    svs_text = (ROOT / "aurex" / "surface_visual_server.py").read_text(encoding="utf-8")
    tree = ast.parse(svs_text)
    found_keys: list[str] | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "_DISPATER_WEB_ALLOWLIST":
            assert isinstance(node.value, ast.Call) and len(node.value.args) == 1
            elts = node.value.args[0]
            assert isinstance(elts, ast.Set)
            found_keys = sorted(str(e.value) for e in elts.elts if isinstance(e, ast.Constant))
    assert found_keys == ["imperium-graph-engine.mjs", "renderer-adapter.mjs", "scene-contract.mjs"]

    # 3. Zero external network URLs in HTML/CSS/JS under demo/ and dispater-web/
    url_re = re.compile(r"https?://[^\s\"'<>)]+")
    for rel in ("demo/dispater_surface_visual.html", "demo/sax_os_3d_teardown.html"):
        urls = sorted(set(url_re.findall((ROOT / rel).read_text(encoding="utf-8"))))
        allowed = ["http://www.w3.org/2000/svg"] if rel.endswith("dispater_surface_visual.html") else []
        assert urls == allowed, f"Unexpected URLs in {rel}: {urls}"
    for mpath in sorted((ROOT / "dispater-web").glob("*.mjs")):
        urls = sorted(set(url_re.findall(mpath.read_text(encoding="utf-8"))))
        assert urls == [], f"Unexpected URLs in {mpath.name}: {urls}"

    # 4. Zero non-loopback URLs in docs/OPTIPLEX_RUNTIME_CONFIG.example.json
    cfg_raw = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    cfg_urls = sorted(set(url_re.findall(cfg_raw)))
    assert cfg_urls == ["http://127.0.0.1:11434"], f"Unexpected URLs in example config: {cfg_urls}"


def test_v31_live_scene_contract_host_runtime_readiness() -> None:
    try:
        from aurex.surface_visual_server import create_visual_server
    except ModuleNotFoundError as exc:
        if "openpyxl" in str(exc):
            print("V31_LIVE_HTTP_SERVER=SKIPPED_OPENPYXL_UNAVAILABLE")
            return
        raise

    server = create_visual_server(host="127.0.0.1", port=0, root_dir=ROOT)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urllib.request.urlopen(f"{base}/api/imperium/scene-contract", timeout=10) as resp:
            assert resp.status == 200
            sc = json.loads(resp.read().decode("utf-8"))
            # Preserve existing keys
            assert sc["schema"] == "valexii.surface.canonical_scene_contract.v1"
            assert len(sc["obsidian_mirror_adapters"]["ids"]) == 5
            assert len(sc["leakage_detection_adapters"]["ids"]) == 5
            assert sc["cdn_allowed"] is False
            # Additive V31 key
            hrr = sc["host_runtime_readiness"]
            assert hrr["schema"] == HOST_RUNTIME_READINESS_SCHEMA
            assert hrr["loopback_only_enforced"] is True
            assert hrr["live_inference"] == "HOLD"
            assert hrr["adapters"]["adapter_count"] == 9
            assert hrr["governance_locks"]["FINANCIAL_AUTHORITY"] == "NONE"
            assert hrr["governance_locks"]["PRODUCTION"] == "HOLD"
        print("V31_LIVE_HTTP_SERVER=PASS")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def main() -> int:
    tests = [
        test_v31_bash_syntax_and_requirements_lock,
        test_v31_pack_usb_transfer_dry_run_and_real_sha256_verify,
        test_v31_loopback_ollama_url_enforcement,
        test_v31_profile_schema_live_inference_gate_and_example_config,
        test_v31_adapter_readiness_probe_zero_side_effects,
        test_v31_repo_locks_172_modules_allowlist_and_zero_external_urls,
        test_v31_live_scene_contract_host_runtime_readiness,
    ]
    t0 = time.perf_counter()
    for fn in tests:
        fn()
    elapsed = time.perf_counter() - t0
    print(f"V31_OPTIPLEX_BRIDGE_SUITE=PASS {len(tests)}/{len(tests)} in {elapsed:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
