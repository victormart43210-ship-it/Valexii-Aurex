"""Deterministic tests for the product-neutral SAX.OS Core REA visual engine."""

from __future__ import annotations

import ast
import http.client
import json
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from aurex.sax_os_rea_engine import (
    AI_TO_AI_HANDOFF_SCHEMA,
    ALLOWED_LENSES,
    ALLOWED_REA_SCENARIOS,
    AMELIORATION_BUCKETS,
    ASSEMBLY_STAGES,
    COMPARISON_RECOMMENDATION_ACTIONS,
    CUTAWAY_AXES,
    FAMIX_ENTITY_TYPES,
    FAMIX_RELATION_TYPES,
    GOVERNANCE_LOCKS,
    LAYERS,
    LOD_TIERS,
    MAX_MANIFEST_BYTES,
    MEDAURUS_CONTAINMENT_HULL,
    MNEMOSYNE_RECORD_SCHEMA,
    OBSERVATION_CLASSES,
    PROJECTION_PLANES,
    REA_COMPARE_ADAPTER_KIND,
    REA_EVIDENCE_ADAPTER_KIND,
    SAX_OS_REA_SCENE_SCHEMA,
    SCENARIO_PACK_SCHEMA,
    SELF_REA_FAMIX_SCHEMA,
    build_sax_os_rea_scene,
    build_sax_os_scenario_scene,
    build_sax_os_self_rea_scene,
    canonical_digest,
    export_famix_mse,
    parse_famix_mse,
    sha256_bytes,
)
from aurex.surface_visual import load_live_scene
from aurex.surface_visual_server import create_visual_server

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def local_visual_server(
    target_root: Path | None = None,
    rea_manifest_paths: list[Path] | None = None,
) -> Iterator[int]:
    kwargs: dict[str, Any] = {"port": 0}
    if target_root is not None:
        kwargs["target_root"] = target_root
    if rea_manifest_paths is not None:
        kwargs["rea_manifest_paths"] = rea_manifest_paths
    server = create_visual_server(**kwargs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def http_get(
    port: int,
    path: str,
    *,
    host_header: str | None = None,
    origin_header: str | None = None,
) -> tuple[int, dict[str, str], Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    headers: dict[str, str] = {}
    if host_header is not None:
        headers["Host"] = host_header
    if origin_header is not None:
        headers["Origin"] = origin_header
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
        if resp_headers.get("content-type", "").startswith("application/json"):
            return response.status, resp_headers, json.loads(raw.decode("utf-8"))
        return response.status, resp_headers, raw.decode("utf-8")
    finally:
        conn.close()


def _collect_keys(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            keys.add(str(k).lower())
            keys.update(_collect_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_keys(item))
    return keys


def test_sax_os_rea_engine_is_100_percent_stdlib_and_zero_dispater_core() -> None:
    src = (ROOT / "aurex" / "sax_os_rea_engine.py").read_text("utf-8")
    tree = ast.parse(src)
    stdlib = sys.stdlib_module_names
    imported_tops: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                imported_tops.add(top)
                assert top in stdlib, f"Non-stdlib import: {top}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            imported_tops.add(top)
            assert top in stdlib, f"Non-stdlib import: {top}"

    for forbidden in ("subprocess", "ctypes", "aurex", "openpyxl", "pydantic", "fastapi"):
        assert forbidden not in imported_tops


def test_generic_lens_standalone_ast_determinism_and_governance_locks(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "alpha.py").write_text(
        "import json\n\nclass EngineCore:\n    def run(self) -> int:\n        return 1\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg" / "beta.py").write_text(
        "from pkg import alpha\n\ndef helper() -> str:\n    return 'ok'\n",
        encoding="utf-8",
    )

    scene_1 = build_sax_os_rea_scene(tmp_path, lens="generic")
    scene_2 = build_sax_os_rea_scene(tmp_path, lens="generic")
    assert scene_1 == scene_2
    assert scene_1["schema"] == SAX_OS_REA_SCENE_SCHEMA
    assert scene_1["umbrella"] == "VALEXII"
    assert scene_1["product"] == "VALEXII"
    assert scene_1["layer"] == "surface"
    assert scene_1["lens"] == "generic"
    assert scene_1["binary_execution_performed"] is False
    assert scene_1["lens_metadata"]["standalone"] is True
    assert scene_1["lens_metadata"]["dispater_math_in_core"] is False

    # Governance locks and HOLD inhibitors
    assert scene_1["governance"] == GOVERNANCE_LOCKS
    assert {"HOLD", "INDEPENDENT_ACCEPTANCE_HOLD", "PRODUCTION_HOLD", "BINARY_EXECUTION_FORBIDDEN"} <= set(
        scene_1["inhibitors"]
    )

    # Deterministic scene_sha256 & tamper sensitivity
    core = {k: v for k, v in scene_1.items() if k != "scene_sha256"}
    assert len(scene_1["scene_sha256"]) == 64
    assert scene_1["scene_sha256"] == canonical_digest(core)
    tampered = json.loads(json.dumps(core))
    tampered["target_name"] = "TAMPERED"
    assert canonical_digest(tampered) != scene_1["scene_sha256"]

    # Strict OBSERVED_ARTIFACT vs CANDIDATE_HYPOTHESIS separation
    sep = scene_1["observation_separation"]
    assert sep["strict_separation"] is True
    assert sep["hypotheses_promoted_to_pass"] == 0
    obs_ids = set(sep["observed_artifact_ids"])
    cand_ids = set(sep["candidate_hypothesis_ids"])
    assert obs_ids and cand_ids
    assert obs_ids.isdisjoint(cand_ids)
    for ent in scene_1["entities"]:
        assert ent["layer"] in LAYERS
        assert ent["observation_class"] in OBSERVATION_CLASSES
        if ent["observation_class"] == "CANDIDATE_HYPOTHESIS":
            assert ent["hold_state"] == "HOLD"
            assert ent["inspector"]["qualification"] == "UNQUALIFIED_HYPOTHESIS"
            assert ent["inspector"]["requires_human_review"] is True

    # Zero fabricated timestamps or heartbeats
    all_keys = _collect_keys(scene_1)
    for forbidden in ("timestamp", "generated_at", "occurred_at", "heartbeat", "agent_heartbeat", "last_heartbeat"):
        assert forbidden not in all_keys


def test_medaurus_lens_standalone_without_dispater(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    manifest_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="ai.valexii.medaurus">\n'
        '  <uses-permission android:name="android.permission.INTERNET" />\n'
        '  <application>\n'
        '    <activity android:name=".MainActivity" android:exported="true" />\n'
        '    <service android:name=".InternalGuard" android:exported="false" />\n'
        '    <receiver android:name=".BootReceiver" android:exported="true" />\n'
        '  </application>\n'
        '</manifest>\n'
    )
    (tmp_path / "app" / "AndroidManifest.xml").write_text(manifest_xml, encoding="utf-8")
    (tmp_path / "app" / "CoreGuardMonitor.kt").write_text(
        "package ai.valexii.medaurus\nclass CoreGuardMonitor {}\n",
        encoding="utf-8",
    )

    scene = build_sax_os_rea_scene(tmp_path, lens="medaurus")
    assert scene["schema"] == SAX_OS_REA_SCENE_SCHEMA
    assert scene["product"] == "MEDAURUS"
    assert scene["lens"] == "medaurus"
    assert scene["lens_metadata"]["standalone"] is True
    assert scene["lens_metadata"]["dispater_math_in_core"] is False
    assert scene["lens_metadata"]["medaurus_static_summary"]["standalone_without_dispater"] is True
    assert scene["lens_metadata"]["medaurus_static_summary"]["files_inspected"] == 2
    assert scene["lens_metadata"]["medaurus_static_summary"]["exported_component_hypotheses"] == 2
    assert "UNQUALIFIED_HYPOTHESIS_HOLD" in scene["inhibitors"]

    # Observed XML/Kotlin artifacts vs candidate exported-surface hypotheses
    med_observed = [e for e in scene["entities"] if e["id"].startswith("intake:medaurus:")]
    med_hypotheses = [e for e in scene["entities"] if e["id"].startswith("audit:hypothesis:medaurus_exported:")]
    assert len(med_observed) == 2
    assert len(med_hypotheses) == 2
    assert all(e["observation_class"] == "OBSERVED_ARTIFACT" for e in med_observed)
    assert all(e["observation_class"] == "CANDIDATE_HYPOTHESIS" for e in med_hypotheses)
    assert all(e["hold_state"] == "HOLD" for e in med_hypotheses)


def test_famix_and_rizin_ghidra_xref_manifest_ingest_and_fail_closed_guards(tmp_path: Path) -> None:
    src_dir = tmp_path / "target"
    src_dir.mkdir()
    (src_dir / "mod.py").write_text("def entry() -> int:\n    return 42\n", encoding="utf-8")

    famix_payload = {
        "format": "moose.famix.json",
        "entities": [
            {"id": "cls_1", "FM3": "FAMIX.Class", "name": "OrderController", "sourceAnchor": "OrderController.java:10"},
            {"id": "mth_1", "FM3": "FAMIX.Method", "name": "reconcile", "sourceAnchor": "OrderController.java:24"},
        ],
        "invocations": [
            {"id": "inv_1", "FM3": "FAMIX.Invocation", "sender": "mth_1", "receiver": "cls_1"},
        ],
    }
    famix_path = tmp_path / "famix_export.json"
    famix_bytes = json.dumps(famix_payload).encode("utf-8")
    famix_path.write_bytes(famix_bytes)

    xref_payload = {
        "tool": "ghidra",
        "functions": [
            {"name": "sym_init", "address": "0x00401000", "size": 128},
            {"name": "sym_parse", "address": "0x00401200", "size": 256},
        ],
        "xrefs": [
            {
                "id": "xr_1",
                "from_name": "sym_init",
                "to_name": "sym_parse",
                "type": "CALL",
                "hypothesis": "CANDIDATE_PARSER_ENTRY",
            }
        ],
    }
    xref_path = tmp_path / "ghidra_xrefs.json"
    xref_bytes = json.dumps(xref_payload).encode("utf-8")
    xref_path.write_bytes(xref_bytes)

    scene = build_sax_os_rea_scene(src_dir, lens="generic", manifest_paths=[xref_path, famix_path])
    assert scene["binary_execution_performed"] is False
    assert "BINARY_EXECUTION_FORBIDDEN" in scene["inhibitors"]
    assert "EXTERNAL_TOOL_NOT_EXECUTED" in scene["inhibitors"]
    assert "UNQUALIFIED_HYPOTHESIS_HOLD" in scene["inhibitors"]

    famix_adapter = scene["adapters"]["moose_famix_json"]
    assert famix_adapter["manifest_count"] == 1
    assert famix_adapter["binary_execution_performed"] is False
    assert famix_adapter["manifests"][0]["file_sha256"] == sha256_bytes(famix_bytes)
    assert len(famix_adapter["manifests"][0]["observed_entities"]) == 2
    assert len(famix_adapter["manifests"][0]["candidate_relations"]) == 1

    xref_adapter = scene["adapters"]["rizin_ghidra_xref_json"]
    assert xref_adapter["manifest_count"] == 1
    assert xref_adapter["binary_execution_performed"] is False
    assert xref_adapter["manifests"][0]["file_sha256"] == sha256_bytes(xref_bytes)
    assert xref_adapter["manifests"][0]["tool"] == "GHIDRA"
    assert len(xref_adapter["manifests"][0]["observed_symbols"]) == 2
    assert len(xref_adapter["manifests"][0]["candidate_xrefs"]) == 1

    # Manifest order independence (deterministic scene_sha256)
    scene_reordered = build_sax_os_rea_scene(src_dir, lens="generic", manifest_paths=[famix_path, xref_path])
    assert scene["scene_sha256"] == scene_reordered["scene_sha256"]

    # Strict separation: FAMIX entities & xref symbols are OBSERVED_ARTIFACT; invocations & xrefs are CANDIDATE_HYPOTHESIS
    famix_obs = [e for e in scene["entities"] if e["id"].startswith("intake:famix:")]
    famix_hyp = [e for e in scene["entities"] if e["id"].startswith("audit:hypothesis:famix:")]
    xref_obs = [e for e in scene["entities"] if e["id"].startswith("intake:xref_sym:")]
    xref_hyp = [e for e in scene["entities"] if e["id"].startswith("audit:hypothesis:xref:")]
    assert len(famix_obs) == 2 and all(e["observation_class"] == "OBSERVED_ARTIFACT" for e in famix_obs)
    assert len(famix_hyp) == 1 and all(e["observation_class"] == "CANDIDATE_HYPOTHESIS" for e in famix_hyp)
    assert len(xref_obs) == 2 and all(e["observation_class"] == "OBSERVED_ARTIFACT" for e in xref_obs)
    assert len(xref_hyp) == 1 and all(e["observation_class"] == "CANDIDATE_HYPOTHESIS" for e in xref_hyp)

    # Fail-closed validation checks
    with pytest.raises(ValueError, match="Unsupported lens"):
        build_sax_os_rea_scene(src_dir, lens="unknown_lens")

    with pytest.raises(ValueError, match="existing directory"):
        build_sax_os_rea_scene(tmp_path / "missing_dir", lens="generic")

    with pytest.raises(ValueError, match="dispater_summary"):
        build_sax_os_rea_scene(src_dir, lens="generic", dispater_summary={"dataset": "mesa_october"})

    bad_manifest = tmp_path / "unrecognized.json"
    bad_manifest.write_text(json.dumps({"hello": "world"}), encoding="utf-8")
    with pytest.raises(ValueError, match="Unrecognized static manifest"):
        build_sax_os_rea_scene(src_dir, lens="generic", manifest_paths=[bad_manifest])

    oversized_manifest = tmp_path / "oversized.json"
    oversized_manifest.write_bytes(b" " * (MAX_MANIFEST_BYTES + 16))
    with pytest.raises(ValueError, match="byte static ingest cap"):
        build_sax_os_rea_scene(src_dir, lens="generic", manifest_paths=[oversized_manifest])


@pytest.mark.parametrize(
    "dataset,expected_exposure,expected_receivable",
    [
        ("mesa_october", "18375.25", "725.00"),
        ("mesa_revised", "18361.40", "274.50"),
    ],
)
def test_dispater_lens_attaches_readonly_metadata_without_mutating_totals(
    tmp_path: Path, dataset: str, expected_exposure: str, expected_receivable: str
) -> None:
    (tmp_path / "sample.py").write_text("x = 1\n", encoding="utf-8")

    live_before = load_live_scene(dataset)
    assert live_before["financial_summary"]["identified_exposure_usd"] == expected_exposure
    assert live_before["financial_summary"]["outstanding_receivables_usd"] == expected_receivable

    summary_input = {
        "dataset": dataset,
        "financial_summary": dict(live_before["financial_summary"]),
        "dispater_scene_sha256": live_before["scene_sha256"],
    }
    rea_scene = build_sax_os_rea_scene(
        tmp_path, lens="dispater", dispater_summary=summary_input
    )
    assert rea_scene["schema"] == SAX_OS_REA_SCENE_SCHEMA
    assert rea_scene["product"] == "DISPATER"
    assert rea_scene["lens"] == "dispater"
    assert rea_scene["lens_metadata"]["dispater_math_in_core"] is False

    attached = rea_scene["lens_metadata"]["dispater_summary"]
    assert attached["attached_read_only"] is True
    assert attached["mutates_dispater_totals"] is False
    assert attached["core_math_executed"] is False
    assert attached["summary"]["financial_summary"]["identified_exposure_usd"] == expected_exposure
    assert attached["summary"]["financial_summary"]["outstanding_receivables_usd"] == expected_receivable
    assert attached["summary"]["financial_summary"]["confirmed_recovery_usd"] == "0.00"

    live_after = load_live_scene(dataset)
    assert live_after["financial_summary"] == live_before["financial_summary"]
    assert live_after["scene_sha256"] == live_before["scene_sha256"]


def test_loopback_sax_os_rea_scene_endpoint_guards_and_html_lens_selector(tmp_path: Path) -> None:
    (tmp_path / "demo_mod.py").write_text("import math\ndef area(r):\n    return r * r\n", encoding="utf-8")
    (tmp_path / "AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application><activity android:name=".AuditView" android:exported="true"/></application>'
        '</manifest>',
        encoding="utf-8",
    )

    with local_visual_server(target_root=tmp_path) as port:
        # HTML exposes compact lens selector safely (zero innerHTML / zero perf hazards / zero CDN)
        status, _, html = http_get(port, "/")
        assert status == 200
        assert 'id="lens-sel"' in html
        assert ">DISPATER<" in html
        assert ">SAX.OS REA<" in html
        assert ">MEDAURUS<" in html
        assert "/api/sax-os/rea-scene" in html
        from tests.test_gate_url_boundary import assert_no_external_urls
        assert_no_external_urls(html)
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in html

        # /favicon.ico 204 guard preserved
        status, fav_hdrs, fav_body = http_get(port, "/favicon.ico")
        assert status == 204
        assert fav_body == ""
        assert fav_hdrs["x-content-type-options"] == "nosniff"

        # Valid generic & medaurus lenses return deterministic SHA-256 and strict API security headers
        for lens in ("generic", "medaurus"):
            st1, hdrs1, p1 = http_get(port, f"/api/sax-os/rea-scene?lens={lens}")
            st2, _, p2 = http_get(port, f"/api/sax-os/rea-scene?lens={lens}")
            assert st1 == 200 and st2 == 200
            assert hdrs1["cache-control"] == "no-store"
            assert hdrs1["x-content-type-options"] == "nosniff"
            assert hdrs1["x-frame-options"] == "DENY"
            assert "default-src 'none'" in hdrs1["content-security-policy"]
            assert p1["schema"] == SAX_OS_REA_SCENE_SCHEMA
            assert p1["lens"] == lens
            assert p1["scene_sha256"] == p2["scene_sha256"]
            assert p1["binary_execution_performed"] is False

        # Valid dispater lens attaches read-only totals without mutating mesa_october / mesa_revised
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st, _, payload = http_get(port, f"/api/sax-os/rea-scene?lens=dispater&dataset={ds}")
            assert st == 200
            assert payload["schema"] == SAX_OS_REA_SCENE_SCHEMA
            assert payload["lens"] == "dispater"
            ds_sum = payload["lens_metadata"]["dispater_summary"]["summary"]["financial_summary"]
            assert ds_sum["identified_exposure_usd"] == exp_usd
            assert ds_sum["outstanding_receivables_usd"] == recv_usd
            assert ds_sum["confirmed_recovery_usd"] == "0.00"

            # Existing /api/scene remains untouched
            st_live, _, live = http_get(port, f"/api/scene?dataset={ds}")
            assert st_live == 200
            assert live["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert live["financial_summary"]["outstanding_receivables_usd"] == recv_usd

        # Reject invalid lens -> 400
        status, _, err = http_get(port, "/api/sax-os/rea-scene?lens=invalid")
        assert status == 400
        assert set(err["allowed"]) == set(ALLOWED_LENSES)

        # Reject invalid Host -> 403
        status, _, _ = http_get(port, "/api/sax-os/rea-scene?lens=generic", host_header="evil.example:8788")
        assert status == 403

        # Reject cross-origin Origin -> 403
        status, _, _ = http_get(
            port,
            "/api/sax-os/rea-scene?lens=generic",
            origin_header="http://evil.example:8788",
        )
        assert status == 403


def test_projection_hints_assembly_stages_and_scene_sha256_stability(tmp_path: Path) -> None:
    (tmp_path / "engine_mod.py").write_text(
        "import json\ndef parse(x):\n    return json.dumps(x)\n",
        encoding="utf-8",
    )
    (tmp_path / "AndroidManifest.xml").write_text(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<application><activity android:name=".MainView" android:exported="true"/></application>'
        "</manifest>",
        encoding="utf-8",
    )

    expected_stages = ("ASSEMBLED", "AXIAL_SPLIT", "ISOLATED_CHAIN", "HOLD_QUARANTINE")
    assert ASSEMBLY_STAGES == expected_stages

    for lens in ("generic", "medaurus"):
        scene_a = build_sax_os_rea_scene(tmp_path, lens=lens)
        scene_b = build_sax_os_rea_scene(tmp_path, lens=lens)
        assert scene_a["scene_sha256"] == scene_b["scene_sha256"]

        top_hints = scene_a["projection_hints"]
        assert top_hints["plane"] in PROJECTION_PLANES
        assert top_hints["cutaway_axis"] in CUTAWAY_AXES
        assert top_hints["lod_tier"] in LOD_TIERS
        assert tuple(top_hints["assembly_stages"]) == expected_stages
        assert top_hints["telemetry_class"] == "PRESENTATION_INTERPOLATION"

        stages = scene_a["transitions"]["assembly_stages"]
        assert tuple(stages.keys()) == expected_stages
        for stage_id, cfg in stages.items():
            assert cfg["id"] == stage_id
            assert cfg["plane"] in PROJECTION_PLANES
            assert cfg["cutaway_axis"] in CUTAWAY_AXES
            assert cfg["lod_tier"] in LOD_TIERS
            assert cfg["telemetry_class"] == "PRESENTATION_INTERPOLATION"

        for ent in scene_a["entities"]:
            hint = ent["projection_hint"]
            assert hint["plane"] in PROJECTION_PLANES
            assert hint["cutaway_axis"] in CUTAWAY_AXES
            assert hint["lod_tier"] in LOD_TIERS
            assert hint["telemetry_class"] == "PRESENTATION_INTERPOLATION"
            if ent["observation_class"] == "CANDIDATE_HYPOTHESIS":
                assert hint["cutaway_axis"] == "Z"
            if ent["primitive"] == "chamber":
                assert hint["lod_tier"] == "LOD0_CHASSIS"

        # Tampering with projection_hint mutates canonical digest (folded into scene_sha256)
        core = {k: v for k, v in scene_a.items() if k != "scene_sha256"}
        assert scene_a["scene_sha256"] == canonical_digest(core)
        tampered = json.loads(json.dumps(core))
        tampered["entities"][0]["projection_hint"]["lod_tier"] = "LOD2_DETAIL"
        assert canonical_digest(tampered) != scene_a["scene_sha256"]

    # Live DISPATER totals remain strictly untouched for mesa_october and mesa_revised
    for ds, exp_usd, recv_usd in (
        ("mesa_october", "18375.25", "725.00"),
        ("mesa_revised", "18361.40", "274.50"),
    ):
        live = load_live_scene(ds)
        assert live["financial_summary"]["identified_exposure_usd"] == exp_usd
        assert live["financial_summary"]["outstanding_receivables_usd"] == recv_usd
        assert live["financial_summary"]["confirmed_recovery_usd"] == "0.00"


def test_self_rea_famix_metamodel_mse_roundtrip_and_tandem_frames(tmp_path: Path) -> None:
    pkg = tmp_path / "aurex"
    pkg.mkdir()
    (pkg / "intake_core.py").write_text(
        '"""Deterministic intake module."""\n'
        'INTAKE_SCHEMA = "valexii.intake.v1"\n'
        'class IntakeLoader:\n'
        '    def load(self) -> int:\n'
        '        return 1\n'
        'def parse_record(raw: str) -> str:\n'
        '    return raw.strip()\n',
        encoding="utf-8",
    )
    (pkg / "intake_rea_draft.py").write_text(
        '"""Heuristic REA draft sniffer."""\n'
        'from aurex import intake_core\n'
        'DRAFT_CONTRACT = "DRAFT_REQUIRES_HUMAN_APPROVAL"\n'
        'def sniff_draft(text: str) -> str:\n'
        '    return intake_core.parse_record(text)\n',
        encoding="utf-8",
    )
    (pkg / "dispater_monitor.py").write_text(
        '"""Monitor module."""\n'
        'MONITOR_CONTRACT = "ADVISORY_ONLY"\n'
        'def check_state() -> str:\n'
        '    return "HOLD"\n',
        encoding="utf-8",
    )
    (pkg / "dispater_monitoring.py").write_text(
        '"""Overlapping monitoring candidate."""\n'
        'MONITORING_CONTRACT = "ADVISORY_ONLY"\n'
        'def check_state() -> str:\n'
        '    return "HOLD"\n',
        encoding="utf-8",
    )
    (pkg / "broken_unverified.py").write_text(
        "def broken(:\n    pass\n",
        encoding="utf-8",
    )

    scene_1 = build_sax_os_self_rea_scene(tmp_path)
    scene_2 = build_sax_os_self_rea_scene(tmp_path)
    assert scene_1 == scene_2
    assert scene_1["schema"] == SAX_OS_REA_SCENE_SCHEMA
    assert scene_1["self_rea_schema"] == SELF_REA_FAMIX_SCHEMA
    assert scene_1["binary_execution_performed"] is False
    assert scene_1["governance"] == GOVERNANCE_LOCKS
    assert {"HOLD", "BINARY_EXECUTION_FORBIDDEN", "UNQUALIFIED_HYPOTHESIS_HOLD", "MISSING_EVIDENCE_HOLD"} <= set(
        scene_1["inhibitors"]
    )

    # Zero fabricated timestamps or heartbeats
    all_keys = _collect_keys(scene_1)
    for forbidden in ("timestamp", "generated_at", "occurred_at", "heartbeat", "agent_heartbeat", "last_heartbeat"):
        assert forbidden not in all_keys

    # Strict OBSERVED_ARTIFACT vs CANDIDATE_HYPOTHESIS separation
    sep = scene_1["observation_separation"]
    assert sep["strict_separation"] is True
    assert sep["hypotheses_promoted_to_pass"] == 0
    assert set(sep["observed_artifact_ids"]).isdisjoint(set(sep["candidate_hypothesis_ids"]))

    # All 4 amelioration buckets represented and locked under CANDIDATE_HYPOTHESIS + HOLD
    amel = scene_1["amelioration_summary"]
    assert amel["observation_class"] == "CANDIDATE_HYPOTHESIS"
    assert amel["authority_state"] == "HOLD"
    assert tuple(amel["buckets"]) == AMELIORATION_BUCKETS
    for bucket in AMELIORATION_BUCKETS:
        assert amel["counts"][bucket] >= 1, f"Expected >= 1 module in bucket {bucket}"

    # Moose/FAMIX model entity & relation types + deterministic MSE round-trip
    famix = scene_1["famix_model"]
    assert famix["schema"] == SELF_REA_FAMIX_SCHEMA
    assert famix["binary_execution_performed"] is False
    ent_types_seen = {e["famix_type"] for e in famix["entities"]}
    assert set(FAMIX_ENTITY_TYPES) <= ent_types_seen
    rel_types_seen = {r["famix_type"] for r in famix["relations"]}
    assert {"FAMIX.ImportCoupling", "FAMIX.AmeliorationProposal"} <= rel_types_seen
    assert rel_types_seen <= set(FAMIX_RELATION_TYPES)
    assert all(e["observation_class"] == "OBSERVED_ARTIFACT" for e in famix["entities"])
    assert all(
        r["observation_class"] == "CANDIDATE_HYPOTHESIS" and r["hold_state"] == "HOLD"
        for r in famix["relations"]
    )

    mse_text = famix["mse_export"]
    assert mse_text == export_famix_mse(famix)
    assert famix["mse_sha256"] == sha256_bytes(mse_text.encode("utf-8"))
    roundtrip = parse_famix_mse(mse_text)
    assert roundtrip["entity_count"] == famix["entity_count"]
    assert roundtrip["relation_count"] == famix["relation_count"]
    assert roundtrip["entities"] == famix["entities"]
    assert roundtrip["relations"] == famix["relations"]

    with pytest.raises(ValueError, match="Malformed MSE"):
        parse_famix_mse("NOT_VALID_MSE")

    # Ordered tandem disassembly frames & frame_sha256 stability folded into scene_sha256
    frames = scene_1["tandem_teardown_frames"]
    assert len(frames) == 5
    assert [f["frame_index"] for f in frames] == [0, 1, 2, 3, 4]
    prev_detached = -1
    for fr in frames:
        assert fr["amelioration_bucket"] in AMELIORATION_BUCKETS
        assert fr["hold_state"] == "HOLD"
        assert len(fr["frame_sha256"]) == 64
        fr_core = {k: v for k, v in fr.items() if k != "frame_sha256"}
        assert fr["frame_sha256"] == canonical_digest(fr_core)
        assert len(fr["removed_or_detached_entities"]) >= prev_detached
        prev_detached = len(fr["removed_or_detached_entities"])
        assert set(fr["active_entities"]).isdisjoint(set(fr["removed_or_detached_entities"]))
    assert len(frames[-1]["removed_or_detached_entities"]) > 0

    scene_core = {k: v for k, v in scene_1.items() if k != "scene_sha256"}
    assert scene_1["scene_sha256"] == canonical_digest(scene_core)
    tampered = json.loads(json.dumps(scene_core))
    tampered["tandem_teardown_frames"][0]["stage_label"] = "TAMPERED_FRAME"
    assert canonical_digest(tampered) != scene_1["scene_sha256"]


def test_self_rea_loopback_endpoint_and_3d_teardown_html_safety(tmp_path: Path) -> None:
    pkg = tmp_path / "aurex"
    pkg.mkdir()
    (pkg / "sample_engine.py").write_text(
        '"""Sample engine."""\nSCHEMA = "sample.v1"\ndef run() -> int:\n    return 7\n',
        encoding="utf-8",
    )

    with local_visual_server(target_root=tmp_path) as port:
        # 1. GET /api/sax-os/self-rea (JSON) returns deterministic scene + strict headers + zero mutation
        st1, hdrs1, p1 = http_get(port, "/api/sax-os/self-rea")
        st2, _, p2 = http_get(port, "/api/sax-os/self-rea")
        assert st1 == 200 and st2 == 200
        assert hdrs1["cache-control"] == "no-store"
        assert hdrs1["x-content-type-options"] == "nosniff"
        assert hdrs1["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs1["content-security-policy"]
        assert p1["schema"] == SAX_OS_REA_SCENE_SCHEMA
        assert p1["scene_sha256"] == p2["scene_sha256"]
        assert p1["binary_execution_performed"] is False
        assert len(p1["tandem_teardown_frames"]) == 5

        # 2. GET /api/sax-os/self-rea?format=mse returns deterministic MSE text
        st_mse, mse_hdrs, mse_body = http_get(port, "/api/sax-os/self-rea?format=mse")
        assert st_mse == 200
        assert mse_hdrs["content-type"].startswith("text/plain")
        assert mse_hdrs["cache-control"] == "no-store"
        assert mse_hdrs["x-content-type-options"] == "nosniff"
        assert mse_hdrs["x-frame-options"] == "DENY"
        assert mse_hdrs["x-scene-sha256"] == p1["scene_sha256"]
        assert mse_hdrs["x-mse-sha256"] == p1["famix_model"]["mse_sha256"]
        parsed_mse = parse_famix_mse(mse_body)
        assert parsed_mse["entity_count"] == p1["famix_model"]["entity_count"]

        # 3. Fail-closed guards (invalid format 400, bad Host 403, cross-origin Origin 403, favicon 204)
        st_bad_fmt, _, _ = http_get(port, "/api/sax-os/self-rea?format=xml")
        assert st_bad_fmt == 400
        st_bad_host, _, _ = http_get(port, "/api/sax-os/self-rea", host_header="evil.example:8788")
        assert st_bad_host == 403
        st_bad_orig, _, _ = http_get(
            port,
            "/api/sax-os/self-rea",
            origin_header="http://evil.example:8788",
        )
        assert st_bad_orig == 403
        st_fav, _, fav_body = http_get(port, "/favicon.ico")
        assert st_fav == 204 and fav_body == ""

        # Zero session mutation check
        st_health, _, health = http_get(port, "/api/health")
        assert st_health == 200
        assert health["ephemeral_csv_snapshots_loaded"] == 0

        # 4. GET /sax-os-3d-teardown HTML safety invariants & controls
        st_html, html_hdrs, td_html = http_get(port, "/sax-os-3d-teardown")
        assert st_html == 200
        assert html_hdrs["content-type"].startswith("text/html")
        assert html_hdrs["x-frame-options"] == "DENY"
        assert html_hdrs["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in html_hdrs["content-security-policy"]
        assert "http://" not in td_html and "https://" not in td_html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in td_html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in td_html
        for token in (
            "/api/sax-os/self-rea",
            "tandem_teardown_frames",
            "frame_sha256",
            "OBSERVED_ARTIFACT",
            "CANDIDATE_HYPOTHESIS",
            "KEEP_DETERMINISTIC",
            "AI_TRIAGE_DRAFT",
            "ELIMINATE_DUPLICATE",
            "HOLD_MISSING_PROOF",
            "prefers-reduced-motion",
            "visibilitychange",
            "tabular-nums",
            'id="btn-play"',
            'id="frame-range"',
            'id="explode-range"',
            'id="clip-axis"',
            'id="proj-mode"',
        ):
            assert token in td_html, f"Missing expected 3D teardown token: {token}"

        # 5. Root / includes minimal link/badge to /sax-os-3d-teardown without breaking safety invariants
        st_root, _, root_html = http_get(port, "/")
        assert st_root == 200
        assert 'id="link-sax-teardown"' in root_html
        assert 'href="/sax-os-3d-teardown"' in root_html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in root_html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in root_html

        # 6. Preserved mesa_october ($18,375.25 / $725.00) and mesa_revised ($18,361.40 / $274.50) totals
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st_ds, _, ds_scene = http_get(port, f"/api/scene?dataset={ds}")
            assert st_ds == 200
            assert ds_scene["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert ds_scene["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert ds_scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"


def test_rea_evidence_export_and_compare_diff_ingest_handoff_and_tamper_sensitivity(
    tmp_path: Path,
) -> None:
    src_dir = tmp_path / "target"
    src_dir.mkdir()
    (src_dir / "engine.py").write_text(
        '"""Target engine."""\nSCHEMA = "target.v1"\ndef run() -> int:\n    return 1\n',
        encoding="utf-8",
    )

    evidence_payload = {
        "schema": "rea.evidence_export.v1",
        "bundle_id": "bundle-alpha-01",
        "tool": "rea-evidence-export",
        "evidence_items": [
            {
                "evidence_id": "ev-001",
                "label": "ELF Section Header",
                "kind": "STATIC_SECTION",
                "source_ref": "firmware.bin:.text",
                "sha256": "a" * 64,
            },
            {
                "evidence_id": "ev-002",
                "label": "Symbol Table Slice",
                "kind": "SYMBOL_TABLE",
                "source_ref": "firmware.bin:.symtab",
                "sha256": "b" * 64,
            },
        ],
        "inferred_links": [
            {
                "link_id": "lnk-001",
                "kind": "CALL_HYPOTHESIS",
                "from_ref": "ev-001",
                "to_ref": "ev-002",
                "rationale": "Candidate control-flow link requiring human review",
            }
        ],
    }
    evidence_path = tmp_path / "rea_evidence_export.json"
    evidence_bytes = json.dumps(evidence_payload, sort_keys=True).encode("utf-8")
    evidence_path.write_bytes(evidence_bytes)

    compare_payload = {
        "schema": "rea.compare_diff.v1",
        "compare_id": "cmp-alpha-beta",
        "baseline_bundle": "bundle-alpha-01",
        "candidate_bundle": "bundle-beta-02",
        "baseline_sha256": "1" * 64,
        "candidate_sha256": "2" * 64,
        "compare_diffs": [
            {
                "diff_id": "diff-001",
                "delta_kind": "CHANGED",
                "subject_ref": "ev-001",
                "summary": "Section entropy shifted in candidate export",
            }
        ],
        "added": [{"diff_id": "diff-002", "subject_ref": "firmware.bin:.rodata"}],
        "removed": ["firmware.bin:.legacy"],
    }
    compare_path = tmp_path / "rea_compare_diff.json"
    compare_bytes = json.dumps(compare_payload, sort_keys=True).encode("utf-8")
    compare_path.write_bytes(compare_bytes)

    scene_1 = build_sax_os_rea_scene(
        src_dir, lens="generic", manifest_paths=[compare_path, evidence_path]
    )
    scene_2 = build_sax_os_rea_scene(
        src_dir, lens="generic", manifest_paths=[evidence_path, compare_path]
    )
    assert scene_1 == scene_2
    assert scene_1["scene_sha256"] == scene_2["scene_sha256"]
    assert scene_1["binary_execution_performed"] is False
    assert {"HOLD", "BINARY_EXECUTION_FORBIDDEN", "EXTERNAL_TOOL_NOT_EXECUTED", "UNQUALIFIED_HYPOTHESIS_HOLD"} <= set(
        scene_1["inhibitors"]
    )

    # Adapters record exact static hashes and zero binary execution
    ev_adapter = scene_1["adapters"]["rea_evidence_export_json"]
    cmp_adapter = scene_1["adapters"]["rea_compare_diff_json"]
    assert ev_adapter["adapter_kind"] == REA_EVIDENCE_ADAPTER_KIND
    assert ev_adapter["manifest_count"] == 1
    assert ev_adapter["binary_execution_performed"] is False
    assert ev_adapter["manifests"][0]["file_sha256"] == sha256_bytes(evidence_bytes)
    assert len(ev_adapter["manifests"][0]["observed_evidence"]) == 2
    assert len(ev_adapter["manifests"][0]["inferred_links"]) == 1

    assert cmp_adapter["adapter_kind"] == REA_COMPARE_ADAPTER_KIND
    assert cmp_adapter["manifest_count"] == 1
    assert cmp_adapter["binary_execution_performed"] is False
    assert cmp_adapter["manifests"][0]["file_sha256"] == sha256_bytes(compare_bytes)
    assert cmp_adapter["manifests"][0]["delta_counts"] == {
        "total": 3,
        "added": 1,
        "removed": 1,
        "changed": 1,
    }

    # Strict OBSERVED_ARTIFACT vs CANDIDATE_HYPOTHESIS separation
    sep = scene_1["observation_separation"]
    assert sep["strict_separation"] is True
    assert sep["hypotheses_promoted_to_pass"] == 0
    assert set(sep["observed_artifact_ids"]).isdisjoint(set(sep["candidate_hypothesis_ids"]))

    rea_chamber = [e for e in scene_1["entities"] if e["id"] == "intake:rea_evidence_chamber"]
    rea_obs = [e for e in scene_1["entities"] if e["id"].startswith("intake:rea_evidence:")]
    rea_anchors = [e for e in scene_1["entities"] if e["id"].startswith("intake:rea_compare_anchor:")]
    rea_links = [e for e in scene_1["entities"] if e["id"].startswith("audit:hypothesis:rea_link:")]
    rea_diffs = [e for e in scene_1["entities"] if e["id"].startswith("audit:hypothesis:rea_diff:")]

    assert len(rea_chamber) == 1 and rea_chamber[0]["observation_class"] == "OBSERVED_ARTIFACT"
    assert len(rea_obs) == 2 and all(e["observation_class"] == "OBSERVED_ARTIFACT" for e in rea_obs)
    assert len(rea_anchors) == 2 and all(e["observation_class"] == "OBSERVED_ARTIFACT" for e in rea_anchors)
    assert len(rea_links) == 1 and all(
        e["observation_class"] == "CANDIDATE_HYPOTHESIS"
        and e["hold_state"] == "HOLD"
        and e["inspector"]["qualification"] == "UNQUALIFIED_HYPOTHESIS"
        and e["inspector"]["requires_human_review"] is True
        for e in rea_links
    )
    assert len(rea_diffs) == 3 and all(
        e["observation_class"] == "CANDIDATE_HYPOTHESIS"
        and e["hold_state"] == "HOLD"
        and e["inspector"]["qualification"] == "UNQUALIFIED_HYPOTHESIS"
        and e["inspector"]["requires_human_review"] is True
        for e in rea_diffs
    )

    # Compact AI-to-AI handoff metadata block folded into scene_sha256
    handoff = scene_1["ai_handoff"]
    assert handoff["schema"] == AI_TO_AI_HANDOFF_SCHEMA
    assert handoff["handoff_mode"] == "READ_ONLY_STATIC_DIGEST"
    assert handoff["binary_execution_performed"] is False
    assert handoff["mutates_dispater_totals"] is False
    assert handoff["lock_state"] == GOVERNANCE_LOCKS
    assert handoff["compare_delta_summary"] == {
        "manifest_count": 1,
        "delta_count": 3,
        "added_count": 1,
        "removed_count": 1,
        "changed_count": 1,
        "observation_class": "CANDIDATE_HYPOTHESIS",
        "hold_state": "HOLD",
    }
    assert handoff["bundle_sha256s"] == {
        "rea_compare_diff.json": sha256_bytes(compare_bytes),
        "rea_evidence_export.json": sha256_bytes(evidence_bytes),
    }
    assert len(handoff["source_bundles"]) == 2
    handoff_core = {k: v for k, v in handoff.items() if k != "handoff_sha256"}
    assert handoff["handoff_sha256"] == canonical_digest(handoff_core)

    # Zero fabricated timestamps or heartbeats
    all_keys = _collect_keys(scene_1)
    for forbidden in ("timestamp", "generated_at", "occurred_at", "heartbeat", "agent_heartbeat", "last_heartbeat"):
        assert forbidden not in all_keys

    # scene_sha256 tamper sensitivity for REA evidence, compare diffs, and ai_handoff
    scene_core = {k: v for k, v in scene_1.items() if k != "scene_sha256"}
    assert scene_1["scene_sha256"] == canonical_digest(scene_core)

    tampered_ev = json.loads(json.dumps(scene_core))
    tampered_ev["adapters"]["rea_evidence_export_json"]["manifests"][0]["observed_evidence"][0]["label"] = "TAMPERED"
    assert canonical_digest(tampered_ev) != scene_1["scene_sha256"]

    tampered_diff = json.loads(json.dumps(scene_core))
    tampered_diff["adapters"]["rea_compare_diff_json"]["manifests"][0]["candidate_diffs"][0]["delta_kind"] = "TAMPERED_DELTA"
    assert canonical_digest(tampered_diff) != scene_1["scene_sha256"]

    tampered_handoff = json.loads(json.dumps(scene_core))
    tampered_handoff["ai_handoff"]["lock_state"]["PRODUCTION"] = "RELEASED"
    assert canonical_digest(tampered_handoff) != scene_1["scene_sha256"]

    # Self-REA tandem 3D scene also ingests REA manifests & seals ai_handoff
    self_scene = build_sax_os_self_rea_scene(tmp_path, manifest_paths=[evidence_path, compare_path])
    assert self_scene["ai_handoff"]["schema"] == AI_TO_AI_HANDOFF_SCHEMA
    assert self_scene["ai_handoff"]["compare_delta_summary"]["delta_count"] == 3
    assert any(e["id"] == "intake:rea_evidence_chamber" for e in self_scene["entities"])
    assert any(e["id"].startswith("audit:hypothesis:rea_diff:") for e in self_scene["entities"])
    self_core = {k: v for k, v in self_scene.items() if k != "scene_sha256"}
    assert self_scene["scene_sha256"] == canonical_digest(self_core)


def test_loopback_rea_bundle_query_guards_and_preserved_dispater_totals(tmp_path: Path) -> None:
    src_dir = tmp_path / "repo"
    src_dir.mkdir()
    (src_dir / "mod.py").write_text('"""Demo."""\nVER = "1"\ndef f() -> int:\n    return 1\n', encoding="utf-8")

    ev_path = tmp_path / "rea_evidence_export.json"
    ev_path.write_text(
        json.dumps(
            {
                "schema": "rea.evidence_export.v1",
                "bundle_id": "b-ev",
                "evidence_items": [{"evidence_id": "ev-1", "label": "Bin", "source_ref": "a.bin", "sha256": "c" * 64}],
                "inferred_links": [{"link_id": "l-1", "from_ref": "ev-1", "to_ref": "mod.py"}],
            }
        ),
        encoding="utf-8",
    )
    cmp_path = tmp_path / "rea_compare_diff.json"
    cmp_path.write_text(
        json.dumps(
            {
                "schema": "rea.compare_diff.v1",
                "compare_id": "cmp-1",
                "baseline_bundle": "b-ev",
                "candidate_bundle": "b-ev-2",
                "diffs": [{"diff_id": "d-1", "delta_kind": "CHANGED", "subject_ref": "ev-1"}],
            }
        ),
        encoding="utf-8",
    )

    with local_visual_server(target_root=src_dir, rea_manifest_paths=[ev_path, cmp_path]) as port:
        # Default mounts both read-only bundles deterministically
        st, hdrs, scene = http_get(port, "/api/sax-os/rea-scene?lens=generic")
        assert st == 200
        assert hdrs["cache-control"] == "no-store"
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        assert len(scene["ai_handoff"]["source_bundles"]) == 2
        assert scene["ai_handoff"]["compare_delta_summary"]["delta_count"] == 1
        assert scene["binary_execution_performed"] is False

        # Allowlisted single-bundle query filters cleanly
        st_one, _, one = http_get(port, "/api/sax-os/rea-scene?lens=generic&rea_bundle=rea_compare_diff.json")
        assert st_one == 200
        assert list(one["ai_handoff"]["bundle_sha256s"].keys()) == ["rea_compare_diff.json"]
        assert one["ai_handoff"]["compare_delta_summary"]["delta_count"] == 1

        # Fail-closed rejection of path traversal & unknown bundle names (400)
        for bad_q in (
            "/api/sax-os/rea-scene?lens=generic&rea_bundle=../etc/passwd",
            "/api/sax-os/rea-scene?lens=generic&rea_bundle=sub/file.json",
            "/api/sax-os/rea-scene?lens=generic&rea_bundle=unknown.json",
            "/api/sax-os/self-rea?rea_bundle=../secret.json",
        ):
            st_bad, _, _ = http_get(port, bad_q)
            assert st_bad == 400

        # Self-REA endpoint exposes ai_handoff with mounted bundles
        st_self, _, self_payload = http_get(port, "/api/sax-os/self-rea")
        assert st_self == 200
        assert self_payload["ai_handoff"]["schema"] == AI_TO_AI_HANDOFF_SCHEMA
        assert self_payload["ai_handoff"]["compare_delta_summary"]["delta_count"] == 1

        # Preserved DISPATER mesa_october / mesa_revised totals (zero mutation)
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st_d, _, d_rea = http_get(port, f"/api/sax-os/rea-scene?lens=dispater&dataset={ds}")
            assert st_d == 200
            assert d_rea["ai_handoff"]["mutates_dispater_totals"] is False
            fin = d_rea["lens_metadata"]["dispater_summary"]["summary"]["financial_summary"]
            assert fin["identified_exposure_usd"] == exp_usd
            assert fin["outstanding_receivables_usd"] == recv_usd
            assert fin["confirmed_recovery_usd"] == "0.00"

            st_live, _, live = http_get(port, f"/api/scene?dataset={ds}")
            assert st_live == 200
            assert live["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert live["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert live["financial_summary"]["confirmed_recovery_usd"] == "0.00"


def test_scenario_pack_oss_rea_adaptation_and_medaurus_containment(tmp_path: Path) -> None:
    # 1. oss_rea_adaptation: 6-action comparison_recommendation, HOLD_LICENSE_REVIEW rejecting
    #    self-certified licenses, UNVERIFIED_BEHAVIOR_HOLD, and sealed mnemosyne_record
    oss_1 = build_sax_os_scenario_scene("oss_rea_adaptation")
    oss_2 = build_sax_os_scenario_scene("oss_rea_adaptation")
    assert oss_1 == oss_2
    assert oss_1["scene_sha256"] == oss_2["scene_sha256"]
    assert oss_1["binary_execution_performed"] is False
    assert oss_1["lens"] == "generic"
    assert oss_1["governance"] == GOVERNANCE_LOCKS
    assert {"HOLD_LICENSE_REVIEW", "UNVERIFIED_BEHAVIOR_HOLD", "BINARY_EXECUTION_FORBIDDEN"} <= set(
        oss_1["inhibitors"]
    )

    oss_core = {k: v for k, v in oss_1.items() if k != "scene_sha256"}
    assert oss_1["scene_sha256"] == canonical_digest(oss_core)
    tampered_oss = json.loads(json.dumps(oss_core))
    tampered_oss["mnemosyne_record"]["hold_state"] = "PASS"
    assert canonical_digest(tampered_oss) != oss_1["scene_sha256"]

    pack_oss = oss_1["scenario_pack"]
    assert pack_oss["schema"] == SCENARIO_PACK_SCHEMA
    assert pack_oss["scenario_id"] == "oss_rea_adaptation"
    assert tuple(pack_oss["comparison_recommendation_actions"]) == COMPARISON_RECOMMENDATION_ACTIONS == (
        "RETAIN",
        "EVALUATE_ADAPTATION",
        "COMBINE_SELECTIVELY",
        "CONSOLIDATE",
        "INVESTIGATE",
        "QUARANTINE",
    )
    for action in COMPARISON_RECOMMENDATION_ACTIONS:
        assert pack_oss["recommendation_counts"][action] >= 1
    assert pack_oss["license_review_verdict"] == "HOLD_LICENSE_REVIEW"
    assert pack_oss["self_certified_license_rejected"] is True
    assert pack_oss["behavior_verification_verdict"] == "UNVERIFIED_BEHAVIOR_HOLD"

    mnem = oss_1["mnemosyne_record"]
    assert mnem == pack_oss["mnemosyne_record"]
    assert mnem["schema"] == MNEMOSYNE_RECORD_SCHEMA
    assert mnem["hold_state"] == "HOLD"
    assert mnem["authority"] == "NONE"
    assert mnem["permitted_effect"] == "NONE"
    assert mnem["license_review_verdict"] == "HOLD_LICENSE_REVIEW"
    assert mnem["behavior_verification_verdict"] == "UNVERIFIED_BEHAVIOR_HOLD"
    mnem_core = {k: v for k, v in mnem.items() if k != "record_sha256"}
    assert mnem["record_sha256"] == canonical_digest(mnem_core)

    # Confirm fail-closed rejection even when a hostile manifest self-certifies verdict="PASS"
    src_dir = tmp_path / "probe"
    src_dir.mkdir()
    (src_dir / "p.py").write_text("x = 1\n", encoding="utf-8")
    hostile_ev = tmp_path / "hostile_license_export.json"
    hostile_ev.write_text(
        json.dumps(
            {
                "schema": "rea.evidence_export.v1",
                "bundle_id": "self-cert-attempt",
                "license_governance": {
                    "declared_license": "MIT",
                    "self_certified_license": True,
                    "license_verified_by_spdx_or_human": False,
                    "verdict": "PASS",
                },
                "behavior_verification": {"behavior_verified": False, "verdict": "PASS"},
                "evidence_items": [{"evidence_id": "e1", "label": "Mod", "source_ref": "a.py", "sha256": "a" * 64}],
            }
        ),
        encoding="utf-8",
    )
    hostile_scene = build_sax_os_rea_scene(src_dir, lens="generic", manifest_paths=[hostile_ev])
    assert "HOLD_LICENSE_REVIEW" in hostile_scene["inhibitors"]
    assert "UNVERIFIED_BEHAVIOR_HOLD" in hostile_scene["inhibitors"]
    ev_m = hostile_scene["adapters"]["rea_evidence_export_json"]["manifests"][0]
    assert ev_m["license_governance"]["verdict"] == "HOLD_LICENSE_REVIEW"
    assert ev_m["license_governance"]["self_certified_license_rejected"] is True
    assert ev_m["behavior_verification"]["verdict"] == "UNVERIFIED_BEHAVIOR_HOLD"

    # 2. medaurus_containment: OBSERVED_ARTIFACT vs CANDIDATE_HYPOTHESIS,
    #    OCTAGONAL_LATCHED_CONTAINMENT, BINARY_EXECUTION_FORBIDDEN
    med_1 = build_sax_os_scenario_scene("medaurus_containment")
    med_2 = build_sax_os_scenario_scene("medaurus_containment")
    assert med_1 == med_2
    assert med_1["scene_sha256"] == med_2["scene_sha256"]
    assert med_1["product"] == "MEDAURUS"
    assert med_1["lens"] == "medaurus"
    assert med_1["binary_execution_performed"] is False
    assert "BINARY_EXECUTION_FORBIDDEN" in med_1["inhibitors"]
    assert "UNQUALIFIED_HYPOTHESIS_HOLD" in med_1["inhibitors"]

    med_core = {k: v for k, v in med_1.items() if k != "scene_sha256"}
    assert med_1["scene_sha256"] == canonical_digest(med_core)

    sep = med_1["observation_separation"]
    assert sep["strict_separation"] is True
    assert sep["hypotheses_promoted_to_pass"] == 0
    assert sep["observed_artifact_count"] > 0
    assert sep["candidate_hypothesis_count"] > 0
    assert set(sep["observed_artifact_ids"]).isdisjoint(set(sep["candidate_hypothesis_ids"]))

    pack_med = med_1["scenario_pack"]
    assert pack_med["scenario_id"] == "medaurus_containment"
    assert pack_med["hull_signature"] == MEDAURUS_CONTAINMENT_HULL == "OCTAGONAL_LATCHED_CONTAINMENT"
    assert pack_med["containment_hull"] == "OCTAGONAL_LATCHED_CONTAINMENT"
    assert pack_med["binary_execution_forbidden"] is True
    assert {
        "OBSERVED_ARTIFACT",
        "CANDIDATE_HYPOTHESIS",
        "OCTAGONAL_LATCHED_CONTAINMENT",
        "BINARY_EXECUTION_FORBIDDEN",
    } <= set(pack_med["observed_cues"])

    # Zero fabricated timestamps or heartbeats in both REA scenarios
    for scen_obj in (oss_1, med_1):
        keys = _collect_keys(scen_obj)
        for forbidden in ("timestamp", "generated_at", "occurred_at", "heartbeat", "agent_heartbeat", "last_heartbeat"):
            assert forbidden not in keys

    # Fail-closed rejection on unknown or traversal scenario IDs
    for bad in ("unknown", "../etc", "oss_rea_adaptation/..", "permian_iron_hold", ""):
        with pytest.raises(ValueError, match="Unsupported REA scenario"):
            build_sax_os_scenario_scene(bad)


def test_loopback_rea_scenario_endpoints_and_self_rea_oss_adaptation() -> None:
    with local_visual_server() as port:
        for scen_id in ALLOWED_REA_SCENARIOS:
            st1, hdrs1, s1 = http_get(port, f"/api/sax-os/rea-scene?scenario={scen_id}")
            st2, _, s2 = http_get(port, f"/api/sax-os/rea-scene?scenario={scen_id}")
            assert st1 == 200 and st2 == 200
            assert s1["scene_sha256"] == s2["scene_sha256"]
            assert s1["scenario_pack"]["scenario_id"] == scen_id
            assert s1["binary_execution_performed"] is False
            assert hdrs1["cache-control"] == "no-store"
            assert hdrs1["x-content-type-options"] == "nosniff"
            assert hdrs1["x-frame-options"] == "DENY"
            assert "default-src 'none'" in hdrs1["content-security-policy"]

        # Mismatched lens for a scenario returns 400
        st_mis, _, _ = http_get(port, "/api/sax-os/rea-scene?scenario=medaurus_containment&lens=generic")
        assert st_mis == 400

        # Self-REA endpoint mounts oss_rea_adaptation cleanly
        st_self, _, self_oss = http_get(port, "/api/sax-os/self-rea?scenario=oss_rea_adaptation")
        assert st_self == 200
        assert self_oss["scenario_pack"]["scenario_id"] == "oss_rea_adaptation"
        assert self_oss["mnemosyne_record"]["hold_state"] == "HOLD"
        assert "HOLD_LICENSE_REVIEW" in self_oss["inhibitors"]
        assert "UNVERIFIED_BEHAVIOR_HOLD" in self_oss["inhibitors"]
        self_core = {k: v for k, v in self_oss.items() if k != "scene_sha256"}
        assert self_oss["scene_sha256"] == canonical_digest(self_core)


def test_rea_teardown_shell_routing_encoding_and_stale_fetch_hygiene() -> None:
    with local_visual_server() as port:
        st_td, td_hdrs, td_html = http_get(port, "/sax-os-3d-teardown")
        assert st_td == 200
        assert td_hdrs["x-frame-options"] == "DENY"
        assert td_hdrs["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in td_hdrs["content-security-policy"]

        # All 4 REA routing options present in #scenario-sel
        for token in (
            'value="">Self-REA Default</option>',
            'value="generic">Default REA (generic)</option>',
            'value="oss_rea_adaptation">oss_rea_adaptation</option>',
            'value="medaurus_containment">medaurus_containment</option>',
            "/api/sax-os/self-rea",
            "/api/sax-os/rea-scene?lens=generic",
            "/api/sax-os/self-rea?scenario=oss_rea_adaptation",
            "/api/sax-os/rea-scene?scenario=medaurus_containment",
            "STEPPED_NAMESPACE_HULL",
            "OCTAGONAL_LATCHED_CONTAINMENT",
            "classifyEvidenceClass",
            "evidenceEncodingFor",
            "AbortController",
            "fetchSeq",
            "btn-nav-toggle",
            "Architecture",
            "Reconstruction",
            "Comparative Analysis",
            "Evidence",
        ):
            assert token in td_html, f"Missing REA lab token: {token}"

        # Live endpoints behind all 4 REA options respond cleanly with binary_execution_performed=False
        for route in (
            "/api/sax-os/self-rea",
            "/api/sax-os/rea-scene?lens=generic",
            "/api/sax-os/self-rea?scenario=oss_rea_adaptation",
            "/api/sax-os/rea-scene?scenario=medaurus_containment",
        ):
            st, _, payload = http_get(port, route)
            assert st == 200, f"Expected 200 for {route}, got {st}"
            assert payload["binary_execution_performed"] is False
            assert payload["governance"]["PRODUCTION"] == "HOLD"

        # Untouched DISPATER totals
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st_d, _, ds_scene = http_get(port, f"/api/scene?dataset={ds}")
            assert st_d == 200
            assert ds_scene["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert ds_scene["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert ds_scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"
