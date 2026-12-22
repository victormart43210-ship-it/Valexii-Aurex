"""Deterministic tests for the VALEXII / DISPATER 3D surface visualizer slice."""

from __future__ import annotations

import http.client
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from aurex import dispater_assessment as audit
from aurex.dispater_assessment import assess_local_workbook
from aurex.dispater_intelligence import digest
from aurex.emet import VerifierRegistration, VerifierRegistry
from aurex.emet_store import EmetStoreError
from aurex.intake_reconstruction import load_synthetic_csv_pack
from aurex.surface_visual import (
    ALLOWED_SCENARIOS,
    DISPATER_SCENARIOS,
    EQUIPMENT_MODELS_MJS_KEYS,
    LAYERS,
    LEDGER_CONSUMER_CONTRACT,
    MAX_SEARCH_RESULTS,
    MAX_SEARCH_TOKENS,
    PRIMITIVES,
    REA_PATHWAY_GRAPH_SCHEMA,
    REA_PATHWAY_INHIBITORS,
    SCENARIO_PACK_SCHEMA,
    SCENE_SCHEMA,
    SEARCH_EMPTY_STATE,
    SEARCH_INDEX_SCHEMA,
    SEARCH_RANKING_TIERS,
    TELEMETRY_CLASSES,
    StaleArtifactError,
    build_scene_graph,
    inspect_stored_result_guard,
    load_live_scene,
    load_scenario_scene,
    search_scene_index,
    validate_stored_artifact,
)
from aurex.surface_visual_server import create_visual_server

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "industrial_synthetic"
RESULTS = EXAMPLES / "results"


@contextmanager
def local_visual_server() -> Iterator[int]:
    server = create_visual_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def http_get(
    port: int, path: str, *, host_header: str | None = None
) -> tuple[int, dict[str, str], Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    headers: dict[str, str] = {}
    if host_header is not None:
        headers["Host"] = host_header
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


def http_post(
    port: int,
    path: str,
    body: bytes | str,
    *,
    content_type: str = "application/json",
    host_header: str | None = None,
    origin_header: str | None = None,
) -> tuple[int, dict[str, str], Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    headers: dict[str, str] = {"Content-Type": content_type}
    if host_header is not None:
        headers["Host"] = host_header
    if origin_header is not None:
        headers["Origin"] = origin_header
    payload = body.encode("utf-8") if isinstance(body, str) else body
    try:
        conn.request("POST", path, body=payload, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
        if resp_headers.get("content-type", "").startswith("application/json"):
            return response.status, resp_headers, json.loads(raw.decode("utf-8"))
        return response.status, resp_headers, raw.decode("utf-8")
    finally:
        conn.close()


@pytest.mark.parametrize(
    "dataset,expected_exposure,expected_receivable",
    [
        ("mesa_october", "18375.25", "725.00"),
        ("mesa_revised", "18361.40", "274.50"),
    ],
)
def test_live_scene_matches_live_assessment_and_detaches_rm8527(
    dataset: str, expected_exposure: str, expected_receivable: str
) -> None:
    live_assessment = assess_local_workbook(
        EXAMPLES / f"{dataset}.xlsx", authorize_read_only=True
    )
    scene = load_live_scene(dataset)

    # Deterministic scene digest integrity
    scene_copy = {k: v for k, v in scene.items() if k != "scene_sha256"}
    assert scene["scene_sha256"] == digest(scene_copy)
    assert scene["schema"] == SCENE_SCHEMA
    assert scene["product"] == "DISPATER"
    assert scene["umbrella"] == "VALEXII"
    assert scene["layer"] == "surface"

    # Totals come live from assess_local_workbook (never hardcoded or stale)
    summary = scene["financial_summary"]
    assert summary == live_assessment["financial_summary"]
    assert summary["identified_exposure_usd"] == expected_exposure
    assert summary["outstanding_receivables_usd"] == expected_receivable
    assert summary["receivable_separation"] == "SEPARATED"
    assert summary["confirmed_recovery_usd"] == "0.00"
    assert scene["resum_verification"]["status"] == "VERIFIED_MATCH"
    assert scene["resum_verification"]["exposure_sum_match"] is True
    assert scene["resum_verification"]["receivables_sum_match"] is True

    # RM-8527 physically detached in its own Receivable Chamber
    entities_by_id = {e["id"]: e for e in scene["entities"]}
    core = entities_by_id["audit:core_frame"]
    chamber = entities_by_id["audit:receivable_chamber"]
    rm8527 = entities_by_id["audit:receivable:RM-8527"]

    assert chamber["parent_id"] is None
    assert chamber["position"][2] > core["position"][2] + 3.0
    assert rm8527["parent_id"] == "audit:receivable_chamber"
    assert rm8527["inspector"]["detached_from_discrepancy_core"] is True
    assert rm8527["inspector"]["invoice_id"] == "RM-8527"
    assert rm8527["inspector"]["outstanding_usd"] == expected_receivable
    assert rm8527["inspector"]["aging_state"] == "HOLD"
    assert rm8527["inspector"]["finding_exposure_usd"] == "0.00"
    assert "audit:finding:FND-PARTIAL_PAYMENT-RM-8527" not in entities_by_id

    # Contract flags surfaced honestly without hiding divergences
    flags = scene["contract_flags"]
    assert flags["event_separation"] == "NOT_APPLICABLE"
    assert flags["receivable_separation"] == "SEPARATED"
    pp = flags["partial_payment_qualification_contract"]
    assert pp["base_qualification_map_value"] == "STATUS_INCONSISTENCY"
    assert pp["receivable_separated_map_value"] == "INSUFFICIENT_EVIDENCE"
    assert pp["observed_live_qualifications"] == ["INSUFFICIENT_EVIDENCE"]
    assert pp["diverges_from_base_qualification_map"] is True

    # Hard governance locks
    gov = scene["governance"]
    assert gov["INDEPENDENT_ACCEPTANCE"] == "HOLD"
    assert gov["PRODUCTION"] == "HOLD"
    assert gov["FINANCIAL_AUTHORITY"] == "NONE"
    assert gov["PERMITTED_EFFECT"] == "NONE"
    assert gov["STATUS"] == "ADVISORY_ONLY"
    assert gov["CONFIRMED_RECOVERY_USD"] == "0.00"


@pytest.mark.parametrize(
    "dataset,expected_stale_usd,expected_live_usd",
    [
        ("mesa_october", "19100.25", "18375.25"),
        ("mesa_revised", "18635.90", "18361.40"),
    ],
)
def test_stale_stored_artifacts_rejected_despite_workbook_sha256_parity(
    dataset: str, expected_stale_usd: str, expected_live_usd: str
) -> None:
    live = assess_local_workbook(EXAMPLES / f"{dataset}.xlsx", authorize_read_only=True)
    stored_path = RESULTS / f"{dataset}.json"
    stored = json.loads(stored_path.read_text("utf-8"))

    # Confirm the repository artifact is indeed the older pre-separation snapshot
    # with the exact same workbook SHA-256.
    assert stored["source_sha256"] == live["source_sha256"]
    assert stored["financial_summary"]["identified_exposure_usd"] == expected_stale_usd
    assert live["financial_summary"]["identified_exposure_usd"] == expected_live_usd

    # Non-throwing guard marks STALE_UNQUALIFIED and refuses to admit stored JSON
    verdict = validate_stored_artifact(live, stored, source_label=f"{dataset}.json")
    assert verdict["status"] == "STALE_UNQUALIFIED"
    assert verdict["admitted"] is False
    assert verdict["workbook_sha256_match"] is True
    assert verdict["algorithm_freshness_verified"] is False
    assert verdict["live_output_used"] is True
    conflict_fields = {c["field"] for c in verdict["conflicts"]}
    assert "financial_summary.identified_exposure_usd" in conflict_fields
    assert "financial_summary.receivable_separation" in conflict_fields
    assert "financial_summary.outstanding_receivables_usd" in conflict_fields
    assert "assessment_sha256" in conflict_fields

    # Strict mode rejects with StaleArtifactError
    with pytest.raises(StaleArtifactError, match="STALE_UNQUALIFIED"):
        validate_stored_artifact(
            live, stored, source_label=f"{dataset}.json", reject_on_conflict=True
        )

    # Embedded scene guard surfaces STALE_UNQUALIFIED while using live output
    scene = load_live_scene(dataset)
    assert scene["stale_data_guard"]["status"] == "STALE_UNQUALIFIED"
    assert scene["stale_data_guard"]["workbook_sha256_match"] is True
    assert scene["stale_data_guard"]["stored_identified_exposure_usd"] == expected_stale_usd
    assert scene["stale_data_guard"]["live_identified_exposure_usd"] == expected_live_usd
    assert scene["financial_summary"]["identified_exposure_usd"] == expected_live_usd

    # Matching live output validates as FRESH_MATCH
    fresh = validate_stored_artifact(live, live, source_label="live_exact")
    assert fresh["status"] == "FRESH_MATCH"
    assert fresh["admitted"] is True
    assert fresh["conflict_count"] == 0


def test_scene_graph_schema_telemetry_classes_and_derived_replay_invariants() -> None:
    scene = load_live_scene("mesa_october")

    # Camera contract
    camera = scene["camera"]
    assert camera["projection"] == "orthographic"
    assert len(camera["position"]) == 3
    assert len(camera["target"]) == 3
    assert {"yaw_deg", "pitch_deg", "roll_deg", "up"} <= set(camera["orientation"].keys())
    preset_labels = {p["label"] for p in camera["presets"].values()}
    assert preset_labels == {"Overview", "Adapters", "Intake Lock", "Audit Core", "Gate Interlock"}
    for preset in camera["presets"].values():
        assert preset["projection"] == "orthographic"
        assert preset["telemetry_class"] in TELEMETRY_CLASSES

    # Entities contract & 4-layer mapping
    entities = scene["entities"]
    entity_ids = {e["id"] for e in entities}
    assert len(entity_ids) == len(entities)
    layers_seen = {e["layer"] for e in entities}
    assert layers_seen == set(LAYERS)

    for ent in entities:
        assert ent["primitive"] in PRIMITIVES
        assert ent["layer"] in LAYERS
        assert ent["telemetry_class"] in TELEMETRY_CLASSES
        assert len(ent["position"]) == 3
        assert len(ent["size"]) == 3
        assert len(ent["assembled_offset"]) == 3
        assert len(ent["exploded_offset"]) == 3
        assert isinstance(ent["depth_key"], float)
        assert ent["selection_id"] == ent["id"]
        if ent["parent_id"] is not None:
            assert ent["parent_id"] in entity_ids

    # Required physical stop-blocks & non-autonomous Seer lens
    for stop_id in (
        "gate:stop:advisory_only",
        "gate:stop:financial_authority_none",
        "gate:stop:permitted_effect_none",
        "gate:stop:production_hold",
    ):
        assert stop_id in entity_ids
    seer = next(e for e in entities if e["id"] == "surface:seer_lens")
    assert seer["inspector"]["autonomous"] is False
    assert seer["inspector"]["human_review_required"] is True

    # Filaments contract: provenance (intake -> audit) and gate latches (audit -> gate)
    filaments = scene["filaments"]
    assert len(filaments) > 0
    kinds_seen = set()
    for fil in filaments:
        assert fil["primitive"] == "filament"
        assert fil["from_id"] in entity_ids
        assert fil["to_id"] in entity_ids
        assert fil["telemetry_class"] in TELEMETRY_CLASSES
        assert fil["telemetry_class"] == "DERIVED_RELATIONSHIP"
        kinds_seen.add(fil["kind"])
    assert "PROVENANCE_FILAMENT" in kinds_seen
    assert "GATE_LATCH_FILAMENT" in kinds_seen
    assert "RECEIVABLE_RECONCILIATION_FILAMENT" in kinds_seen

    # Transitions contract: assembled <-> exploded & DERIVED_REPLAY scrubber
    transitions = scene["transitions"]
    assert set(transitions["assembly_modes"].keys()) == {"assembled", "exploded"}
    for mode in transitions["assembly_modes"].values():
        assert mode["telemetry_class"] in TELEMETRY_CLASSES
    scrubber = transitions["replay_scrubber"]
    assert scrubber["tag"] == "DERIVED_REPLAY"
    assert scrubber["telemetry_class"] in TELEMETRY_CLASSES
    steps = scrubber["steps"]
    assert [s["layer"] for s in steps] == ["intake", "audit", "gate", "surface"]
    for step in steps:
        assert step["replay_tag"] == "DERIVED_REPLAY"
        assert step["telemetry_class"] in TELEMETRY_CLASSES

    # Never fabricate timestamps or agent heartbeats as scene/telemetry fields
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

    all_keys = _collect_keys(scene)
    for forbidden in ("timestamp", "generated_at", "occurred_at", "heartbeat", "agent_heartbeat", "last_heartbeat"):
        assert forbidden not in all_keys


def test_standalone_loopback_http_server_routes_and_guards() -> None:
    with local_visual_server() as port:
        # Root HTML viewport: 200, offline (zero external CDN), honest about Canvas2D
        status, headers, html = http_get(port, "/")
        assert status == 200
        assert headers["content-type"].startswith("text/html")
        assert headers["x-frame-options"] == "DENY"
        assert "default-src 'none'" in headers["content-security-policy"]
        assert "http://" not in html and "https://" not in html
        assert "CANVAS2D" in html
        assert "DERIVED_REPLAY" in html

        # Health endpoint
        status, _, health = http_get(port, "/api/health")
        assert status == 200
        assert health["production"] == "HOLD"
        assert health["financial_authority"] == "NONE"
        assert health["permitted_effect"] == "NONE"
        assert health["threejs_webgl_implemented"] is False

        # Live scene endpoint for both datasets
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            status, _, payload = http_get(port, f"/api/scene?dataset={ds}")
            assert status == 200
            assert payload["dataset"] == ds
            assert payload["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert payload["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert payload["stale_data_guard"]["status"] == "STALE_UNQUALIFIED"
            assert Decimal(payload["financial_summary"]["confirmed_recovery_usd"]) == Decimal("0.00")

        # Reject invalid dataset
        status, _, err = http_get(port, "/api/scene?dataset=nonexistent")
        assert status == 400
        assert "error" in err

        # Reject unknown route
        status, _, _ = http_get(port, "/api/unknown")
        assert status == 404

        # Reject non-loopback Host header
        status, _, _ = http_get(port, "/api/health", host_header="evil.example:8788")
        assert status == 403

        # Favicon returns 204 No Content with security headers
        status, fav_headers, fav_body = http_get(port, "/favicon.ico")
        assert status == 204
        assert fav_body == ""
        assert fav_headers["cache-control"] == "no-store"
        assert fav_headers["x-content-type-options"] == "nosniff"

        # Visual semantics, safe DOM text rendering, and performance guardrails in HTML
        assert "FOCUS · PRESENTATION_INTERPOLATION" in html
        assert "NO_MATCH_IN_OBSERVED_SCENE" in html
        assert "CONDITIONAL_CROSS_VERIFY_ONLY" in html
        assert "LIVE_CONNECTOR_NOT_ACTIVE" in html
        assert "prefers-reduced-motion" in html
        assert "visibilitychange" in html
        assert "tabular-nums" in html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in html


@pytest.mark.parametrize("dataset", ["mesa_october", "mesa_revised"])
def test_dynamic_search_index_completeness_ranking_and_relationship_isolation(dataset: str) -> None:
    scene = load_live_scene(dataset)
    search_index = scene["search_index"]

    assert search_index["schema"] == SEARCH_INDEX_SCHEMA
    assert search_index["revision_scope"] == "BUILT_ONCE_PER_SCENE_REVISION"
    assert search_index["empty_state"] == SEARCH_EMPTY_STATE
    assert tuple(search_index["ranking_tiers"]) == SEARCH_RANKING_TIERS

    all_scene_ids = {e["id"] for e in scene["entities"]} | {f["id"] for f in scene["filaments"]}
    entries = search_index["entries"]
    entry_ids = [e["selection_id"] for e in entries]
    assert len(entries) == len(all_scene_ids)
    assert set(entry_ids) == all_scene_ids
    assert entry_ids == sorted(entry_ids)  # stable tie-break ordering

    required_fields = {
        "selection_id",
        "assembly_layer",
        "entity_kind",
        "label",
        "subject_id",
        "provenance_refs",
        "tokens",
        "related_selection_ids",
        "focus_target",
        "telemetry_class",
    }
    for entry in entries:
        assert required_fields <= set(entry.keys())
        assert entry["assembly_layer"] in LAYERS
        assert entry["telemetry_class"] in TELEMETRY_CLASSES
        assert len(entry["focus_target"]) == 3
        assert len(entry["tokens"]) <= MAX_SEARCH_TOKENS
        # Every related link must exist in the actual scene (never fabricated)
        for rel_id in entry["related_selection_ids"]:
            assert rel_id in all_scene_ids
            assert rel_id != entry["selection_id"]

    # Dynamically select real entities from THIS dataset (never hardcoded across datasets)
    finding_entities = [e for e in scene["entities"] if e["id"].startswith("audit:finding:")]
    assert finding_entities
    sample_finding = finding_entities[0]
    sample_subject = sample_finding["inspector"]["subject"]
    sample_code = sample_finding["inspector"]["code"]
    sample_src = sample_finding["inspector"]["source_rows"][0]
    sample_sheet = sample_src["sheet"]
    sample_first_cell = next(iter(sorted(sample_src["cells"].values())))
    sample_cell_ref = f"{sample_sheet}!{sample_first_cell}"

    # Tier 1: exact identifier match (selection_id & subject_id)
    exact_id_res = search_scene_index(search_index, sample_finding["id"])
    assert exact_id_res["status"] == "MATCHED"
    assert exact_id_res["results"][0]["selection_id"] == sample_finding["id"]
    assert exact_id_res["results"][0]["match_tier"] == 1

    exact_subj_res = search_scene_index(search_index, sample_subject)
    assert exact_subj_res["status"] == "MATCHED"
    assert exact_subj_res["results"][0]["match_tier"] == 1
    assert any(r["selection_id"] == sample_finding["id"] for r in exact_subj_res["results"])

    # Tier 2: exact provenance reference match (sheet!cell)
    prov_res = search_scene_index(search_index, sample_cell_ref)
    assert prov_res["status"] == "MATCHED"
    assert prov_res["results"][0]["match_tier"] == 2
    assert sample_finding["id"] in {r["selection_id"] for r in prov_res["results"]}

    # Tier 3: identifier prefix match
    prefix_query = sample_finding["id"][:18]
    prefix_res = search_scene_index(search_index, prefix_query)
    assert prefix_res["status"] == "MATCHED"
    assert prefix_res["results"][0]["match_tier"] == 3
    assert sample_finding["id"] in {r["selection_id"] for r in prefix_res["results"]}

    # Tier 4: finding classification match
    cls_res = search_scene_index(search_index, sample_code)
    assert cls_res["status"] == "MATCHED"
    assert cls_res["results"][0]["match_tier"] == 4
    assert sample_finding["id"] in {r["selection_id"] for r in cls_res["results"]}

    # Tier 5: adapter or governance-state match
    gov_res = search_scene_index(search_index, "NOT_CONNECTED")
    assert gov_res["status"] == "MATCHED"
    assert gov_res["results"][0]["match_tier"] == 5
    not_conn_ids = {r["selection_id"] for r in gov_res["results"]}
    assert {"adapter:adp", "adapter:paycom", "adapter:financial_records", "adapter:maintenance"} <= not_conn_ids

    # Tier 6: general token match (with stable selection_id tie-break)
    token_res = search_scene_index(search_index, "chassis")
    assert token_res["status"] == "MATCHED"
    assert token_res["results"][0]["match_tier"] == 6
    assert "intake:chassis" in {r["selection_id"] for r in token_res["results"]}
    assert [r["selection_id"] for r in token_res["results"]] == sorted(
        r["selection_id"] for r in token_res["results"]
    )

    # Bounded results
    bounded_res = search_scene_index(search_index, "hold", limit=50)
    assert len(bounded_res["results"]) <= MAX_SEARCH_RESULTS

    # Deterministic 6-tier precedence & stable selection_id tie-break verification
    synthetic_index = {
        "entries": [
            {
                "selection_id": "z_tier6",
                "assembly_layer": "intake",
                "entity_kind": "X",
                "label": "contains alpha token",
                "subject_id": "other6",
                "identifier_aliases": [],
                "provenance_refs": [],
                "classification_terms": [],
                "governance_terms": [],
                "tokens": ["alpha"],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
            {
                "selection_id": "b_tier5",
                "assembly_layer": "gate",
                "entity_kind": "X",
                "label": "gov",
                "subject_id": "other5",
                "identifier_aliases": [],
                "provenance_refs": [],
                "classification_terms": [],
                "governance_terms": ["alpha_state"],
                "tokens": [],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
            {
                "selection_id": "c_tier4",
                "assembly_layer": "audit",
                "entity_kind": "X",
                "label": "cls",
                "subject_id": "other4",
                "identifier_aliases": [],
                "provenance_refs": [],
                "classification_terms": ["alpha_class"],
                "governance_terms": [],
                "tokens": [],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
            {
                "selection_id": "d_tier3",
                "assembly_layer": "audit",
                "entity_kind": "X",
                "label": "pref",
                "subject_id": "alpha-999",
                "identifier_aliases": [],
                "provenance_refs": [],
                "classification_terms": [],
                "governance_terms": [],
                "tokens": [],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
            {
                "selection_id": "e_tier2",
                "assembly_layer": "intake",
                "entity_kind": "X",
                "label": "prov",
                "subject_id": "other2",
                "identifier_aliases": [],
                "provenance_refs": ["alpha"],
                "classification_terms": [],
                "governance_terms": [],
                "tokens": [],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
            {
                "selection_id": "m_tier1_b",
                "assembly_layer": "audit",
                "entity_kind": "X",
                "label": "exact b",
                "subject_id": "alpha",
                "identifier_aliases": [],
                "provenance_refs": [],
                "classification_terms": [],
                "governance_terms": [],
                "tokens": [],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
            {
                "selection_id": "a_tier1_a",
                "assembly_layer": "audit",
                "entity_kind": "X",
                "label": "exact a",
                "subject_id": "alpha",
                "identifier_aliases": [],
                "provenance_refs": [],
                "classification_terms": [],
                "governance_terms": [],
                "tokens": [],
                "related_selection_ids": [],
                "focus_target": [0.0, 0.0, 0.0],
                "telemetry_class": "OBSERVED_EVENT",
            },
        ]
    }
    ranked = search_scene_index(synthetic_index, "alpha")
    assert [r["selection_id"] for r in ranked["results"]] == [
        "a_tier1_a",
        "m_tier1_b",
        "e_tier2",
        "d_tier3",
        "c_tier4",
        "b_tier5",
        "z_tier6",
    ]
    assert [r["match_tier"] for r in ranked["results"]] == [1, 1, 2, 3, 4, 5, 6]

    # Honest empty state on zero match
    empty_res = search_scene_index(search_index, "NONEXISTENT_ENTITY_99999")
    assert empty_res["status"] == "NO_MATCH_IN_OBSERVED_SCENE"
    assert empty_res["total_matches"] == 0
    assert empty_res["results"] == []

    # Supported relationship isolation: finding chain links provenance <-> finding <-> gate only
    entry_by_id = {e["selection_id"]: e for e in entries}
    f_entry = entry_by_id[sample_finding["id"]]
    f_rel = set(f_entry["related_selection_ids"])
    assert any(r.startswith("intake:anchor:") for r in f_rel)
    assert any(r.startswith("filament:intake_to_audit:") for r in f_rel)
    assert any(r.startswith("filament:audit_to_gate:") for r in f_rel)
    assert ("gate:resum_latch" in f_rel) or ("gate:emet_claim_lattice" in f_rel)
    # Never fabricate links to unrelated findings or NOT_CONNECTED adapters
    other_finding_ids = {e["id"] for e in finding_entities if e["id"] != sample_finding["id"]}
    assert f_rel.isdisjoint(other_finding_ids)
    assert f_rel.isdisjoint({"adapter:adp", "adapter:paycom", "adapter:financial_records", "adapter:maintenance"})

    # Coupled .xlsx adapter links cleanly to collar + chassis; NOT_CONNECTED adapters have 0 links
    assert {"intake:adapter_dock_collar", "intake:chassis", "filament:adapter_to_intake:spreadsheets_xlsx"} <= set(
        entry_by_id["adapter:spreadsheets_xlsx"]["related_selection_ids"]
    )
    for unconn_id in ("adapter:adp", "adapter:paycom", "adapter:financial_records", "adapter:maintenance"):
        assert entry_by_id[unconn_id]["related_selection_ids"] == []


@pytest.mark.parametrize("dataset", ["mesa_october", "mesa_revised"])
def test_reconciliation_adapter_manifold_fail_closed_integrity_and_visual_semantics(dataset: str) -> None:
    scene = load_live_scene(dataset)
    adapters = scene["adapters"]
    entities_by_id = {e["id"]: e for e in scene["entities"]}

    assert adapters["assembly_layer"] == "intake"
    assert adapters["docking_collar_id"] == "intake:adapter_dock_collar"
    assert adapters["coupled_count"] == 1
    assert adapters["not_connected_count"] == 4

    contracts = {c["id"]: c for c in adapters["contracts"]}
    expected_ids = {
        "adapter:spreadsheets_xlsx",
        "adapter:adp",
        "adapter:paycom",
        "adapter:financial_records",
        "adapter:maintenance",
    }
    assert set(contracts.keys()) == expected_ids

    # 5 distinct mechanical silhouettes docked/staged against one consistent collar
    silhouettes = {c["silhouette"] for c in contracts.values()}
    assert len(silhouettes) == 5
    collar = entities_by_id["intake:adapter_dock_collar"]
    chassis = entities_by_id["intake:chassis"]
    assert collar["parent_id"] == "intake:chassis"
    assert collar["layer"] == "intake"

    # Coupled local synthetic .xlsx adapter
    xlsx = contracts["adapter:spreadsheets_xlsx"]
    xlsx_ent = entities_by_id["adapter:spreadsheets_xlsx"]
    assert xlsx["coupling_state"] == "COUPLED_SYNTHETIC_LOCAL"
    assert xlsx["telemetry_class"] == "SYNTHETIC_DEMO"
    assert xlsx["authority_state"] == "HOLD"
    assert xlsx["physically_connected"] is True
    assert xlsx["standoff_gap_units"] == 0.0
    assert xlsx["backed_by"] == "assess_local_workbook"
    assert xlsx["workbook_sha256"] == scene["source_hashes"]["workbook_sha256"]
    assert xlsx["live_records_count"] > 0
    assert xlsx_ent["parent_id"] == "intake:adapter_dock_collar"
    assert any(
        f["from_id"] == "adapter:spreadsheets_xlsx" and f["to_id"] == "intake:chassis"
        for f in scene["filaments"]
    )

    # 4 physically detached NOT_CONNECTED integration contracts
    filament_endpoints = {f["from_id"] for f in scene["filaments"]} | {f["to_id"] for f in scene["filaments"]}
    forbidden_cred_keys = {"api_key", "token", "password", "secret", "oauth", "credentials", "bearer"}

    for unconn_id in ("adapter:adp", "adapter:paycom", "adapter:financial_records", "adapter:maintenance"):
        c = contracts[unconn_id]
        ent = entities_by_id[unconn_id]
        assert c["assembly_layer"] == "intake"
        assert c["coupling_state"] == "NOT_CONNECTED"
        assert c["declaration_kind"] == "DECLARED_INTEGRATION_CONTRACT"
        assert c["authority_state"] == "HOLD"
        assert c["live_records_count"] == 0
        assert c["monetary_value"] == "NOT_APPLICABLE"
        assert c["monetary_value"] != "0.00"
        assert c["verification_status"] == "UNCONNECTED_CONTRACT_ONLY"
        assert c["telemetry_class"] == "DERIVED_RELATIONSHIP"
        assert c["physically_connected"] is False
        assert c["cross_reconciliation_executed"] is False
        assert c["polling_active"] is False
        assert c["cross_verify_mode"] == "CONDITIONAL_CROSS_VERIFY_ONLY"
        assert c["connector_activity_state"] == "LIVE_CONNECTOR_NOT_ACTIVE"
        assert c["standoff_gap_units"] > 2.0

        # Spatially detached stand-off bay (not just recolored)
        assert ent["parent_id"] is None
        assert ent["position"][0] < collar["position"][0] - 2.5
        assert ent["position"][0] < chassis["position"][0] - 4.0
        assert unconn_id not in filament_endpoints

        # Conditional candidate findings only; never claim reconciliation ran or fabricate dollars
        candidates = c["conditional_candidate_findings"]
        assert len(candidates) >= 1
        for cand in candidates:
            assert cand["mode"] == "CONDITIONAL_CROSS_VERIFY_ONLY"
            assert cand["connector_status"] == "LIVE_CONNECTOR_NOT_ACTIVE"
            assert cand["executed"] is False
            assert "$" not in json.dumps(cand)
        assert "$" not in c["connector_notice"]
        assert forbidden_cred_keys.isdisjoint({k.lower() for k in c.keys()})

    # Visual semantics separation: focus reticle vs EMET qualification seal
    vsem = scene["visual_semantics"]
    assert vsem["focus_reticle"]["telemetry_class"] == "PRESENTATION_INTERPOLATION"
    assert vsem["focus_reticle"]["implies_qualification"] is False
    assert vsem["focus_reticle"]["distinct_from_emet_seal"] is True
    assert vsem["focus_reticle"]["shape"] != vsem["emet_qualification_seal"]["shape"]
    assert vsem["emet_qualification_seal"]["never_triggered_by_selection"] is True
    assert {"UNVERIFIED", "NOT_VERIFIED", "STALE_UNQUALIFIED", "HOLD", "NOT_CONNECTED"} <= set(
        vsem["non_qualifiable_states"]
    )


@pytest.mark.parametrize(
    "dataset,expected_exposure,expected_receivable,expected_stale",
    [
        ("mesa_october", "18375.25", "725.00", "19100.25"),
        ("mesa_revised", "18361.40", "274.50", "18635.90"),
    ],
)
def test_surface_scene_with_synthetic_csv_pack_preserves_live_totals_and_extends_search(
    dataset: str,
    expected_exposure: str,
    expected_receivable: str,
    expected_stale: str,
) -> None:
    pack = load_synthetic_csv_pack(authorize_read_only=True)
    scene = load_live_scene(dataset, csv_snapshots=pack)

    # Live workbook totals & stale artifact rejection remain completely untouched
    assert scene["financial_summary"]["identified_exposure_usd"] == expected_exposure
    assert scene["financial_summary"]["outstanding_receivables_usd"] == expected_receivable
    assert scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"
    assert scene["stale_data_guard"]["status"] == "STALE_UNQUALIFIED"
    assert scene["stale_data_guard"]["stored_identified_exposure_usd"] == expected_stale
    assert scene["resum_verification"]["status"] == "VERIFIED_MATCH"

    # Imported CSV bays show COUPLED_SYNTHETIC_CSV_SNAPSHOT with live_connector_active=False;
    # unuploaded adapter:paycom stays physically detached NOT_CONNECTED
    contracts = {c["id"]: c for c in scene["adapters"]["contracts"]}
    for csv_bay in ("adapter:adp", "adapter:financial_records", "adapter:maintenance"):
        c = contracts[csv_bay]
        assert c["coupling_state"] == "COUPLED_SYNTHETIC_CSV_SNAPSHOT"
        assert c["live_connector_active"] is False
        assert c["integration_mode"] == "STATIC_EXPORT_SNAPSHOT"
        assert c["connector_activity_state"] == "LIVE_CONNECTOR_NOT_ACTIVE"
        assert c["live_records_count"] > 0

    paycom = contracts["adapter:paycom"]
    assert paycom["coupling_state"] == "NOT_CONNECTED"
    assert paycom["live_connector_active"] is False
    assert paycom["live_records_count"] == 0
    assert paycom["monetary_value"] == "NOT_APPLICABLE"
    assert paycom["physically_connected"] is False

    # Search index resolves leading-zero ID, employee name, equipment/iron/USDOT, and declared profiles
    idx = scene["search_index"]
    for query, expected_id in (
        ("00412", "intake:employee:00412"),
        ("Caleb Vance", "intake:employee:00412"),
        ("PUMP-18", "intake:equipment:PUMP-18"),
        ("UNIT-104", "intake:equipment:UNIT-104"),
        ("IRON-1502-07", "intake:equipment:IRON-1502-07"),
        ("USDOT-3849201", "intake:equipment:UNIT-104"),
    ):
        res = search_scene_index(idx, query)
        assert res["status"] == "MATCHED"
        assert expected_id in {r["selection_id"] for r in res["results"]}

    for profile_query in ("Shell", "Chevron", "DOT", "Iron"):
        res = search_scene_index(idx, profile_query)
        assert res["status"] == "MATCHED"
        assert len(res["results"]) >= 1

    # Supported relationship isolation for employee 00412 includes its cross-CSV discrepancy & gate
    entry_by_id = {e["selection_id"]: e for e in idx["entries"]}
    emp_rel = set(entry_by_id["intake:employee:00412"]["related_selection_ids"])
    assert "adapter:adp" in emp_rel
    assert "audit:xcsv:XCSV-LABOR-FT-5131" in emp_rel
    assert "gate:emet_claim_lattice" in emp_rel

    # Never fabricate timestamps or heartbeats even with CSV snapshots loaded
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

    all_keys = _collect_keys(scene)
    for forbidden in ("timestamp", "generated_at", "occurred_at", "heartbeat", "agent_heartbeat", "last_heartbeat"):
        assert forbidden not in all_keys


def test_loopback_csv_intake_endpoints_auth_size_origin_and_reset_guards() -> None:
    sample_csv = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd\n"
        "00412,Caleb Vance,FT-5131,2026-10-19,10.00,2.00,65.00\n"
    )
    with local_visual_server() as port:
        # Reject missing authorize_read_only
        status, _, err = http_post(
            port,
            "/api/intake/csv",
            json.dumps(
                {
                    "contract_kind": "adp_timecards",
                    "filename": "adp.csv",
                    "csv_text": sample_csv,
                    "authorize_read_only": False,
                }
            ),
        )
        assert status == 403
        assert "authorize_read_only" in err["error"]

        # Reject cross-origin POST
        status, _, _ = http_post(
            port,
            "/api/intake/csv",
            json.dumps(
                {
                    "contract_kind": "adp_timecards",
                    "filename": "adp.csv",
                    "csv_text": sample_csv,
                    "authorize_read_only": True,
                }
            ),
            origin_header="http://evil.example:8788",
        )
        assert status == 403

        # Reject > 1 MiB payload
        oversized = "x" * (1_048_576 + 128)
        status, _, _ = http_post(port, "/api/intake/csv", oversized)
        assert status == 413

        # Valid read-only CSV snapshot import -> IMPORTED_CSV_SNAPSHOT_READ_ONLY (live_connector_active=False)
        status, _, res = http_post(
            port,
            "/api/intake/csv",
            json.dumps(
                {
                    "contract_kind": "adp_timecards",
                    "filename": "adp.csv",
                    "csv_text": sample_csv,
                    "authorize_read_only": True,
                }
            ),
            origin_header=f"http://127.0.0.1:{port}",
        )
        assert status == 200
        assert res["coupling_state"] == "IMPORTED_CSV_SNAPSHOT_READ_ONLY"
        assert res["live_connector_active"] is False
        assert res["integration_mode"] == "STATIC_EXPORT_SNAPSHOT"
        assert res["active_snapshot_kinds"] == ["adp_timecards"]

        # Scene reflects imported ADP snapshot while Paycom remains NOT_CONNECTED
        status, _, scene = http_get(port, "/api/scene?dataset=mesa_october")
        assert status == 200
        contracts = {c["id"]: c for c in scene["adapters"]["contracts"]}
        assert contracts["adapter:adp"]["coupling_state"] == "IMPORTED_CSV_SNAPSHOT_READ_ONLY"
        assert contracts["adapter:adp"]["live_connector_active"] is False
        assert contracts["adapter:paycom"]["coupling_state"] == "NOT_CONNECTED"
        assert scene["financial_summary"]["identified_exposure_usd"] == "18375.25"

        # Load synthetic pack requires authorize_read_only: true
        status, _, _ = http_post(port, "/api/intake/load-synthetic-pack", json.dumps({}))
        assert status == 403

        status, _, pack_res = http_post(
            port,
            "/api/intake/load-synthetic-pack",
            json.dumps({"authorize_read_only": True}),
        )
        assert status == 200
        assert pack_res["telemetry_class"] == "SYNTHETIC_DEMO"
        assert pack_res["live_connector_active"] is False
        assert len(pack_res["active_snapshot_kinds"]) == 4

        # Reset clears ephemeral CSV snapshots back to .xlsx-only baseline
        status, _, reset_res = http_post(port, "/api/intake/reset", json.dumps({}))
        assert status == 200
        assert reset_res["active_snapshot_kinds"] == []

        status, _, scene_reset = http_get(port, "/api/scene?dataset=mesa_october")
        assert status == 200
        assert scene_reset["adapters"]["coupled_count"] == 1
        assert scene_reset["adapters"]["not_connected_count"] == 4
        assert scene_reset["intake_reconstruction"]["snapshots"] == []


def _synthetic_emet_grant() -> dict[str, Any]:
    return {
        "grantor_kind": "HUMAN",
        "purpose": "SYNTHETIC_VALIDATION",
        "action": "SYNTHETIC_AUDIT_READ",
        "scope": "synthetic-yard:industrial-v1",
        "privacy_control": "SYNTHETIC_ONLY",
        "authorization_id": "auth-surface-99",
        "reviewer_id": "review-desk",
        "revoked": False,
        "tenant_id": audit.TENANT,
        "expires_at": datetime.now(UTC) + timedelta(minutes=5),
    }


def test_emet_store_readonly_ledger_projection_roundtrip_and_no_ledger_fallback(tmp_path: Path) -> None:
    live = assess_local_workbook(EXAMPLES / "mesa_october.xlsx", authorize_read_only=True)
    stale_guard = inspect_stored_result_guard("mesa_october", live)

    # 1. Default no-ledger fallback (NO_LEDGER_MOUNTED, DERIVED_REPLAY_ONLY, zero fabricated timestamps)
    scene_none = build_scene_graph("mesa_october", live, stale_guard=stale_guard)
    lp_none = scene_none["ledger_projection"]
    assert lp_none == {
        "status": "NO_LEDGER_MOUNTED",
        "event_count": 0,
        "consumer_contract": LEDGER_CONSUMER_CONTRACT,
        "projection_mode": "DERIVED_REPLAY_ONLY",
    }
    assert scene_none["transitions"]["replay_scrubber"]["tag"] == "DERIVED_REPLAY"
    assert scene_none["transitions"]["replay_scrubber"]["ledger_event_steps_count"] == 0

    # Finding inspector bound cleanly to NOW -> CHANGED -> NEXT -> WHY -> PROOF spine
    finding_ent = next(e for e in scene_none["entities"] if e["id"].startswith("audit:finding:"))
    assert set(finding_ent["inspector"]["explanation"].keys()) == {"now", "changed", "next", "why", "proof"}
    assert finding_ent["inspector"]["explanation_contract"]["authority"] == "NONE"
    assert finding_ent["inspector"]["explanation_contract"]["effect"] == "NONE"
    assert finding_ent["inspector"]["explanation_contract"]["confirmed_recovery_usd"] == "0.00"

    # 2. Absent DB path never creates SQLite file
    absent_db = tmp_path / "never_created_emet.db"
    scene_absent = build_scene_graph(
        "mesa_october", live, stale_guard=stale_guard, emet_db_path=absent_db
    )
    assert not absent_db.exists()
    assert scene_absent["ledger_projection"]["status"] == "NO_LEDGER_MOUNTED"
    assert scene_absent["ledger_projection"]["database_state"] == "ABSENT"
    assert scene_absent["ledger_projection"]["event_count"] == 0

    # 3. Corrupt DB fails closed with EmetStoreError("DATABASE_UNAVAILABLE")
    corrupt_db = tmp_path / "corrupt_emet.db"
    corrupt_db.write_bytes(b"not-a-sqlite-file")
    with pytest.raises(EmetStoreError, match="DATABASE_UNAVAILABLE"):
        build_scene_graph("mesa_october", live, stale_guard=stale_guard, emet_db_path=corrupt_db)

    # 4. Real persisted EmetStore SQLite round-trip -> project_imperium_events -> HISTORICAL_REPLAY
    real_db = tmp_path / "persisted_emet.db"
    registry = VerifierRegistry((VerifierRegistration("review-desk", audit.TENANT),))
    audit.assess_synthetic(str(real_db), _synthetic_emet_grant(), registry)
    mtime_before = real_db.stat().st_mtime_ns
    size_before = real_db.stat().st_size

    scene_mounted = build_scene_graph(
        "mesa_october", live, stale_guard=stale_guard, emet_db_path=real_db
    )
    # Strictly read-only: DB file untouched
    assert real_db.stat().st_mtime_ns == mtime_before
    assert real_db.stat().st_size == size_before

    lp = scene_mounted["ledger_projection"]
    assert lp["status"] == "EMET_LEDGER_REPLAY"
    assert lp["database_state"] == "PRESENT"
    assert lp["consumer_contract"] == "aurex.imperium.consumer_projection.v1"
    assert lp["projection_mode"] == "PERSISTED_EMET_LEDGER_READ_ONLY"
    assert lp["telemetry_class"] == "HISTORICAL_REPLAY"
    assert lp["event_telemetry_class"] == "OBSERVED_EVENT"
    assert lp["event_count"] == 1
    assert lp["authority"] == "NONE"
    assert lp["financial_authority"] == "NONE"
    assert lp["production"] == "HOLD"

    ev = lp["events"][0]
    assert ev["replay_class"] == "HISTORICAL_REPLAY"
    assert ev["telemetry_class"] == "OBSERVED_EVENT"
    assert ev["authority"] == "NONE"
    assert ev["effect"] == "NONE"
    assert set(ev["workflow"].keys()) == {"now", "changed", "next", "why", "proof"}

    scrubber = scene_mounted["transitions"]["replay_scrubber"]
    assert scrubber["tag"] == "HISTORICAL_REPLAY"
    assert scrubber["ledger_event_steps_count"] == 1
    assert len(scrubber["steps"]) == 5
    ledger_step = scrubber["steps"][4]
    assert ledger_step["replay_tag"] == "HISTORICAL_REPLAY"
    assert ledger_step["telemetry_class"] == "OBSERVED_EVENT"
    assert ledger_step["event_id"] == ev["event_id"]


def test_threejs_model_hint_alignment_with_equipment_models_mjs() -> None:
    mjs_text = (ROOT / "dispater-web" / "equipment-models.mjs").read_text("utf-8")
    # Extract verified MODEL_INFO keys directly from dispater-web/equipment-models.mjs
    model_info_block = mjs_text.split("export const MODEL_INFO=Object.freeze(", 1)[1]
    mjs_keys = set(re.findall(r'"([a-z0-9-]+)":\s*\{', model_info_block))
    assert mjs_keys == set(EQUIPMENT_MODELS_MJS_KEYS) == {"frac-tree", "tow-truck"}

    pack = load_synthetic_csv_pack(authorize_read_only=True)
    scene = load_live_scene("mesa_october", csv_snapshots=pack)
    entities_by_id = {e["id"]: e for e in scene["entities"]}

    expected_map = {
        "intake:equipment:IRON-1502-07": ("PRESSURE_IRON", "frac-tree", True),
        "intake:equipment:UNIT-104": ("DOT_VEHICLE", "tow-truck", True),
        "intake:equipment:PUMP-18": ("HEAVY_EQUIPMENT", "UNMAPPED_PRISM_FALLBACK", False),
    }
    for eid, (aclass, expected_key, expected_matched) in expected_map.items():
        ent = entities_by_id[eid]
        hint = ent["inspector"]["threejs_model_hint"]
        assert ent["threejs_model_hint"] == hint
        assert ent["inspector"]["asset_class"] == aclass
        assert hint["model_key"] == expected_key
        assert hint["matched_in_equipment_models_mjs"] is expected_matched
        assert hint["telemetry_class"] == "PRESENTATION_INTERPOLATION"
        assert hint["rendered_in_active_viewport"] is False
        assert hint["active_renderer"] == "CANVAS2D_ORTHOGRAPHIC"
        assert hint["live_telemetry"] is False
        if expected_matched:
            assert hint["model_key"] in mjs_keys


def test_http_rea_sniff_zero_mutation_and_reconstruction_packet_endpoints() -> None:
    sample_path = EXAMPLES / "csv_pack" / "unknown_vendor_switch_sample.csv"
    sample_csv = sample_path.read_text("utf-8")

    with local_visual_server() as port:
        # HTML includes new compact hooks and preserves zero unsafe DOM / zero CDN / zero perf hazards
        status, _, html = http_get(port, "/")
        assert status == 200
        assert "NO_LEDGER_MOUNTED · DERIVED_REPLAY" in html
        assert "EMET_LEDGER_REPLAY" in html
        assert "REA Sniff Unknown CSV (Draft Only)" in html
        assert "DRAFT_REQUIRES_HUMAN_APPROVAL · NOT_ACTIVATED" in html
        assert "Export Audit Packet (JSON)" in html
        assert "Export Audit Packet (MD)" in html
        assert "http://" not in html and "https://" not in html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in html

        # 1. POST /api/intake/rea-sniff enforces authorize_read_only, Origin, and 1 MiB limits
        status, _, _ = http_post(
            port,
            "/api/intake/rea-sniff",
            json.dumps({"filename": sample_path.name, "csv_text": sample_csv, "authorize_read_only": False}),
        )
        assert status == 403

        status, _, _ = http_post(
            port,
            "/api/intake/rea-sniff",
            json.dumps({"filename": sample_path.name, "csv_text": sample_csv, "authorize_read_only": True}),
            origin_header="http://evil.example:8788",
        )
        assert status == 403

        status, _, _ = http_post(
            port,
            "/api/intake/rea-sniff",
            "x" * (1_048_576 + 64),
        )
        assert status == 413

        # Valid REA sniff returns DRAFT_REQUIRES_HUMAN_APPROVAL and NEVER mutates session state
        status, _, draft = http_post(
            port,
            "/api/intake/rea-sniff",
            json.dumps({"filename": sample_path.name, "csv_text": sample_csv, "authorize_read_only": True}),
            origin_header=f"http://127.0.0.1:{port}",
        )
        assert status == 200
        assert draft["contract_status"] == "DRAFT_REQUIRES_HUMAN_APPROVAL"
        assert draft["auto_activated"] is False
        assert draft["live_connector_active"] is False
        assert draft["authority_state"] == "HOLD"
        assert draft["proposed_target_contract"] == "adp_timecards"
        assert draft["shadow_preview"]["leading_zero_ids_preserved"] == ["00412", "00088"]
        assert draft["shadow_preview"]["would_quarantine_count"] == 2
        assert "123-45-6789" not in json.dumps(draft)

        # Confirm zero session mutation (still 0 ephemeral CSV snapshots loaded)
        status, _, health = http_get(port, "/api/health")
        assert status == 200
        assert health["ephemeral_csv_snapshots_loaded"] == 0
        assert health["active_csv_snapshot_kinds"] == []

        # 2. Load hostile CSV + synthetic pack, then verify GET /api/report/reconstruction-packet (JSON + MD)
        status, _, _ = http_post(
            port,
            "/api/intake/load-synthetic-pack",
            json.dumps({"authorize_read_only": True}),
        )
        assert status == 200

        status, json_hdrs, pkt_json_1 = http_get(
            port, "/api/report/reconstruction-packet?dataset=mesa_october&format=json"
        )
        status2, _, pkt_json_2 = http_get(
            port, "/api/report/reconstruction-packet?dataset=mesa_october&format=json"
        )
        assert status == 200 and status2 == 200
        assert json_hdrs["x-content-type-options"] == "nosniff"
        assert json_hdrs["x-frame-options"] == "DENY"
        assert pkt_json_1["packet_sha256"] == pkt_json_2["packet_sha256"]
        assert len(pkt_json_1["packet_sha256"]) == 64
        assert pkt_json_1["financial_flow_and_conservation"]["owner_financial_flow"]["identified_exposure_usd"] == "18375.25"
        assert pkt_json_1["financial_flow_and_conservation"]["owner_financial_flow"]["outstanding_receivables_usd"] == "725.00"
        assert pkt_json_1["adapter_and_ledger_status"]["live_connector_active"] is False

        status, md_hdrs, pkt_md = http_get(
            port, "/api/report/reconstruction-packet?dataset=mesa_october&format=markdown"
        )
        assert status == 200
        assert md_hdrs["content-type"].startswith("text/markdown")
        assert md_hdrs["x-content-type-options"] == "nosniff"
        assert "sandbox" in md_hdrs["content-security-policy"]
        assert md_hdrs["x-packet-sha256"] == pkt_json_1["packet_sha256"]
        assert pkt_json_1["packet_sha256"] in pkt_md
        assert "<script>" not in pkt_md
        assert "18375.25" in pkt_md
        assert "725.00" in pkt_md

        # mesa_revised packet returns 200 with exact $18,361.40 + $274.50
        status, _, rev_pkt = http_get(
            port, "/api/report/reconstruction-packet?dataset=mesa_revised&format=json"
        )
        assert status == 200
        assert rev_pkt["financial_flow_and_conservation"]["owner_financial_flow"]["identified_exposure_usd"] == "18361.40"
        assert rev_pkt["financial_flow_and_conservation"]["owner_financial_flow"]["outstanding_receivables_usd"] == "274.50"

        # Invalid dataset or format returns 400
        status, _, _ = http_get(port, "/api/report/reconstruction-packet?dataset=mesa_october&format=html")
        assert status == 400
        status, _, _ = http_get(port, "/api/report/reconstruction-packet?dataset=bad&format=json")
        assert status == 400


@pytest.mark.parametrize(
    "dataset,expected_exposure,expected_receivable",
    [
        ("mesa_october", "18375.25", "725.00"),
        ("mesa_revised", "18361.40", "274.50"),
    ],
)
def test_rea_pathway_graph_scene_sha256_coverage_rm8527_separation_and_totals(
    dataset: str, expected_exposure: str, expected_receivable: str
) -> None:
    pack = load_synthetic_csv_pack(authorize_read_only=True)
    scene = load_live_scene(dataset, csv_snapshots=pack)

    # Live financial totals remain strictly preserved
    assert scene["financial_summary"]["identified_exposure_usd"] == expected_exposure
    assert scene["financial_summary"]["outstanding_receivables_usd"] == expected_receivable
    assert scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"

    graph = scene["rea_pathway_graph"]
    assert graph["schema"] == REA_PATHWAY_GRAPH_SCHEMA
    assert graph["telemetry_class"] == "DERIVED_RELATIONSHIP"
    assert graph["production"] == "HOLD"
    assert graph["independent_acceptance"] == "HOLD"
    assert graph["financial_authority"] == "NONE"
    assert graph["compliance_authority"] == "NONE"
    assert graph["permitted_effect"] == "NONE"

    # Zero binary floats in rea_pathway_graph
    def _assert_no_floats(obj: Any) -> None:
        assert not isinstance(obj, float), f"Unexpected float in rea_pathway_graph: {obj!r}"
        if isinstance(obj, dict):
            for v in obj.values():
                _assert_no_floats(v)
        elif isinstance(obj, list):
            for item in obj:
                _assert_no_floats(item)

    _assert_no_floats(graph)

    # Pools cover workbook, CSV snapshots, RM-8527 detached receivable chamber, employee/equipment/iron hubs
    pools_by_id = {p["pool_id"]: p for p in graph["pools"]}
    assert f"pool:intake:workbook:{dataset}" in pools_by_id
    assert "pool:intake:csv:adp_timecards" in pools_by_id
    assert "pool:intake:employee:00412" in pools_by_id
    assert "pool:intake:equipment:PUMP-18" in pools_by_id
    assert "pool:intake:equipment:IRON-1502-07" in pools_by_id
    assert "pool:audit:exposure_core" in pools_by_id
    assert "pool:audit:receivable_chamber" in pools_by_id
    assert "pool:audit:receivable:RM-8527" in pools_by_id
    assert "pool:gate:interlock" in pools_by_id
    assert "pool:surface:seer_lens" in pools_by_id

    for pool in graph["pools"]:
        assert pool["layer"] in LAYERS
        assert pool["telemetry_class"] == "DERIVED_RELATIONSHIP"
        assert len(pool["traits"]) >= 2
        assert all(t.startswith("T") for t in pool["traits"])
        assert len(pool["source_sha256"]) == 64

    # RM-8527 separated from exposure core
    assert pools_by_id["pool:audit:exposure_core"]["amount_usd"] == expected_exposure
    assert pools_by_id["pool:audit:receivable_chamber"]["amount_usd"] == expected_receivable
    assert pools_by_id["pool:audit:receivable_chamber"]["detached_from_exposure_core"] is True
    assert pools_by_id["pool:audit:receivable_chamber"]["finding_exposure_usd"] == "0.00"
    assert pools_by_id["pool:audit:receivable:RM-8527"]["amount_usd"] == expected_receivable
    assert pools_by_id["pool:audit:receivable:RM-8527"]["detached_from_exposure_core"] is True
    assert pools_by_id["pool:audit:receivable:RM-8527"]["finding_exposure_usd"] == "0.00"

    # Reactions form intake -> audit -> gate -> surface conservation edges with inhibitors & source_sha256
    stages = {r["pathway_stage"] for r in graph["reactions"]}
    assert {"intake->audit", "audit->gate", "gate->surface"} <= stages
    for rxn in graph["reactions"]:
        assert rxn["from_pool_id"] in pools_by_id
        assert rxn["to_pool_id"] in pools_by_id
        assert rxn["telemetry_class"] == "DERIVED_RELATIONSHIP"
        assert rxn["conserved"] is True
        assert len(rxn["source_sha256"]) == 64
        assert len(rxn["inhibitors"]) >= 1
        assert set(rxn["inhibitors"]) <= set(REA_PATHWAY_INHIBITORS)

    # scene_sha256 deterministically covers rea_pathway_graph
    body = {k: v for k, v in scene.items() if k != "scene_sha256"}
    assert scene["scene_sha256"] == digest(body)
    tampered_body = json.loads(json.dumps(body))
    tampered_body["rea_pathway_graph"]["pools"][0]["label"] = "TAMPERED"
    assert digest(tampered_body) != scene["scene_sha256"]


def test_http_packet_rea_pathway_graph_summary_and_html_drawer_safety() -> None:
    with local_visual_server() as port:
        # HTML Flow/Compliance drawer displays REA Pathways safely (zero innerHTML / zero perf hazards)
        status, _, html = http_get(port, "/")
        assert status == 200
        assert "REA Pathways" in html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in html

        # Load synthetic pack and verify packet summary matches live scene across both datasets
        status, _, _ = http_post(
            port,
            "/api/intake/load-synthetic-pack",
            json.dumps({"authorize_read_only": True}),
        )
        assert status == 200

        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            status, _, scene = http_get(port, f"/api/scene?dataset={ds}")
            assert status == 200
            status, _, pkt1 = http_get(port, f"/api/report/reconstruction-packet?dataset={ds}&format=json")
            status2, _, pkt2 = http_get(port, f"/api/report/reconstruction-packet?dataset={ds}&format=json")
            assert status == 200 and status2 == 200
            assert pkt1["packet_sha256"] == pkt2["packet_sha256"]
            assert pkt1["rea_pathway_graph_summary"] == scene["rea_pathway_graph"]["summary"]
            summary = pkt1["rea_pathway_graph_summary"]
            assert summary["schema"] == REA_PATHWAY_GRAPH_SCHEMA
            assert summary["pool_count"] > 0
            assert summary["reaction_count"] > 0
            assert summary["inhibitor_count"] > 0
            assert pkt1["financial_flow_and_conservation"]["owner_financial_flow"]["identified_exposure_usd"] == exp_usd
            assert pkt1["financial_flow_and_conservation"]["owner_financial_flow"]["outstanding_receivables_usd"] == recv_usd

            status, md_hdrs, md_body = http_get(
                port, f"/api/report/reconstruction-packet?dataset={ds}&format=markdown"
            )
            assert status == 200
            assert md_hdrs["x-packet-sha256"] == pkt1["packet_sha256"]
            assert pkt1["packet_sha256"] in md_body
            assert "REA Pathways" in md_body
            assert f"Pools={summary['pool_count']}" in md_body
            assert f"Reactions={summary['reaction_count']}" in md_body
            assert f"Inhibitors={summary['inhibitor_count']}" in md_body


def test_275d_teardown_stages_slice_inset_dom_safety_and_preserved_totals() -> None:
    with local_visual_server() as port:
        status, _, html = http_get(port, "/")
        assert status == 200

        # 4 exploded 2.75D assembly stage presets + scrubber + 2D orthographic provenance slice inset
        for token in (
            'id="teardown-stage"',
            'id="teardown-range"',
            "ASSEMBLED",
            "AXIAL_SPLIT",
            "ISOLATED_CHAIN",
            "HOLD_QUARANTINE",
            'id="btn-slice"',
            'id="slice-inset"',
            'id="slice-canvas"',
            'id="slice-plane-btn"',
            "2D ORTHO SLICE",
            "OBSERVED_ARTIFACT",
            "CANDIDATE_HYPOTHESIS",
            "isCandidateHypothesis",
            "drawObservationCues",
            "isDetachedReceivable",
            "isHoldQuarantineEntity",
            "renderSliceInset",
        ):
            assert token in html, f"Missing expected 2.75D teardown token: {token}"

        # Drawers & corner slice inset stay collapsed/collapsible at launch
        assert '<aside id="intake-drawer" class="hud bar"' in html
        assert '<aside id="inspector" class="hud bar"' in html
        assert '<section id="slice-inset" class="hud bar"' in html

        # DOM safety, reduced-motion, visibilitychange, tabular-nums, and zero perf/external hazards
        assert "tabular-nums" in html
        assert "prefers-reduced-motion" in html
        assert "visibilitychange" in html
        assert "http://" not in html and "https://" not in html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in html

        # Live DISPATER totals & detached RM-8527 separation remain untouched
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st, _, scene = http_get(port, f"/api/scene?dataset={ds}")
            assert st == 200
            assert scene["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert scene["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"
            ents = {e["id"]: e for e in scene["entities"]}
            assert ents["audit:receivable_chamber"]["position"][2] > ents["audit:core_frame"]["position"][2] + 3.0
            assert ents["audit:receivable:RM-8527"]["inspector"]["detached_from_discrepancy_core"] is True


def test_lens_grammar_forensic_focus_safety_and_preserved_totals() -> None:
    with local_visual_server() as port:
        status, _, html = http_get(port, "/")
        assert status == 200

        # Distinct lens grammar tokens, CSS custom properties, hull signatures, and stage/plane pairing
        for token in (
            "LENS_GRAMMAR",
            "--lens-accent",
            "--lens-rim",
            "--lens-grid-tint",
            "--lens-hull-stroke",
            "CHAMFERED_BAY_DETACHED_STANDOFF",
            "STEPPED_NAMESPACE_HULL",
            "OCTAGONAL_LATCHED_CONTAINMENT",
            "default_stage: 'ASSEMBLED'",
            "default_stage: 'AXIAL_SPLIT'",
            "default_stage: 'HOLD_QUARANTINE'",
            "default_plane: 'XZ'",
            "default_plane: 'XY'",
            "userScrubOverride",
            "applyLensGrammar",
            "drawChamberGrammar",
            "computeFocusNeighborhood",
            "collectIncidentIds",
            "isCrossBoundaryBridge",
            'id="lens-sig-row"',
            "insp-lens-sig",
            "formatLensSignatureText",
            "updateLensSignatureHud",
        ):
            assert token in html, f"Missing expected lens grammar/focus token: {token}"

        # Strict DOM / CSS safety & accessibility / lifecycle preservation
        assert "tabular-nums" in html
        assert "prefers-reduced-motion" in html
        assert "visibilitychange" in html
        assert "http://" not in html and "https://" not in html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in html

        # Live DISPATER totals & detached RM-8527 separation strictly preserved
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st, _, scene = http_get(port, f"/api/scene?dataset={ds}")
            assert st == 200
            assert scene["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert scene["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"
            ents = {e["id"]: e for e in scene["entities"]}
            assert ents["audit:receivable_chamber"]["position"][2] > ents["audit:core_frame"]["position"][2] + 3.0
            assert ents["audit:receivable:RM-8527"]["inspector"]["detached_from_discrepancy_core"] is True


def test_sax_os_self_rea_live_repo_endpoint_and_preserved_dispater_totals() -> None:
    with local_visual_server() as port:
        # Live repo self-REA endpoint returns Moose/FAMIX model + ordered tandem teardown frames
        st, hdrs, payload = http_get(port, "/api/sax-os/self-rea")
        assert st == 200
        assert hdrs["cache-control"] == "no-store"
        assert hdrs["x-content-type-options"] == "nosniff"
        assert hdrs["x-frame-options"] == "DENY"
        assert "default-src 'none'" in hdrs["content-security-policy"]
        assert payload["schema"] == "sax.os.rea_visual_scene.v1"
        assert payload["scan_scope"] == "aurex"
        assert payload["binary_execution_performed"] is False
        assert payload["famix_model"]["entity_count"] > 0
        assert payload["famix_model"]["relation_count"] > 0
        assert len(payload["tandem_teardown_frames"]) == 5
        assert payload["observation_separation"]["hypotheses_promoted_to_pass"] == 0

        # 3D teardown HTML route & root badge link remain offline-safe
        st_td, _, td_html = http_get(port, "/sax-os-3d-teardown")
        assert st_td == 200
        assert "http://" not in td_html and "https://" not in td_html
        for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
            assert unsafe_dom not in td_html
        for perf_hazard in ("backdrop-filter", "shadowBlur"):
            assert perf_hazard not in td_html

        st_root, _, root_html = http_get(port, "/")
        assert st_root == 200
        assert 'href="/sax-os-3d-teardown"' in root_html

        # Live DISPATER totals & detached RM-8527 strictly preserved
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st_live, _, scene = http_get(port, f"/api/scene?dataset={ds}")
            assert st_live == 200
            assert scene["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert scene["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"
            ents = {e["id"]: e for e in scene["entities"]}
            assert ents["audit:receivable_chamber"]["position"][2] > ents["audit:core_frame"]["position"][2] + 3.0
            assert ents["audit:receivable:RM-8527"]["inspector"]["detached_from_discrepancy_core"] is True


def test_rea_evidence_compare_showcase_dom_csp_safety_and_preserved_totals() -> None:
    with local_visual_server() as port:
        st_root, root_hdrs, root_html = http_get(port, "/")
        assert st_root == 200
        assert root_hdrs["x-frame-options"] == "DENY"
        assert root_hdrs["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in root_hdrs["content-security-policy"]

        for token in (
            "rea_evidence_chamber",
            "sax_rea_evidence",
            "sax_rea_compare_delta",
            "isReaCompareDelta",
            "isReaEvidenceEntity",
            "renderAiHandoffSection",
            "REA_COMPARE_DELTA_EDGE",
            "AI-to-AI Handoff & REA Bundle Provenance",
            "REA_BUNDLES:",
            "handoff_sha256",
            "tabular-nums",
            "prefers-reduced-motion",
            "visibilitychange",
        ):
            assert token in root_html, f"Missing expected REA showcase token in root HTML: {token}"

        st_td, td_hdrs, td_html = http_get(port, "/sax-os-3d-teardown")
        assert st_td == 200
        assert td_hdrs["x-frame-options"] == "DENY"
        assert td_hdrs["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in td_hdrs["content-security-policy"]

        for token in (
            "rea_evidence_chamber",
            "sax_rea_evidence",
            "sax_rea_compare_delta",
            "handoff-bundles",
            "handoff_sha256",
            "REA_COMPARE_DELTA_EDGE",
            "tabular-nums",
            "prefers-reduced-motion",
            "visibilitychange",
        ):
            assert token in td_html, f"Missing expected REA showcase token in 3D teardown HTML: {token}"

        for html_doc in (root_html, td_html):
            assert "http://" not in html_doc and "https://" not in html_doc
            for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
                assert unsafe_dom not in html_doc
            for perf_hazard in ("backdrop-filter", "shadowBlur"):
                assert perf_hazard not in html_doc

        # Preserved mesa_october ($18,375.25 / $725.00) and mesa_revised ($18,361.40 / $274.50) totals
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st_live, _, scene = http_get(port, f"/api/scene?dataset={ds}")
            assert st_live == 200
            assert scene["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert scene["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert scene["financial_summary"]["confirmed_recovery_usd"] == "0.00"


def _http_method(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    host_header: str | None = None,
    origin_header: str | None = None,
) -> tuple[int, dict[str, str], str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    headers: dict[str, str] = {}
    if host_header is not None:
        headers["Host"] = host_header
    if origin_header is not None:
        headers["Origin"] = origin_header
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        resp_headers = {k.lower(): v for k, v in response.getheaders()}
        return response.status, resp_headers, raw.decode("utf-8", errors="replace")
    finally:
        conn.close()


def test_scenario_pack_permian_iron_hold_and_hostile_intake_quarantine() -> None:
    # 1. permian_iron_hold: EXPIRED_HOLD, MISSING_EVIDENCE_HOLD, EXPIRING_SOON_ADVISORY, CMMS downtime overlaps
    p1 = load_scenario_scene("permian_iron_hold")
    p2 = load_scenario_scene("permian_iron_hold")
    assert p1 == p2
    assert p1["scene_sha256"] == p2["scene_sha256"]
    p_core = {k: v for k, v in p1.items() if k != "scene_sha256"}
    assert p1["scene_sha256"] == digest(p_core)

    pack_p = p1["scenario_pack"]
    assert pack_p["schema"] == SCENARIO_PACK_SCHEMA
    assert pack_p["scenario_id"] == "permian_iron_hold"
    assert pack_p["synthetic_only"] is True
    assert pack_p["hold_state"] == "HOLD"
    assert pack_p["financial_authority"] == "NONE"
    assert pack_p["compliance_authority"] == "NONE"
    assert pack_p["permitted_effect"] == "NONE"
    assert {
        "EXPIRED_HOLD",
        "MISSING_EVIDENCE_HOLD",
        "EXPIRING_SOON_ADVISORY",
        "CMMS_DOWNTIME_OVERLAP",
    } <= set(pack_p["observed_cues"])
    assert {"EXPIRED_HOLD", "MISSING_EVIDENCE_HOLD", "EXPIRING_SOON_ADVISORY"} <= set(
        pack_p["compliance_statuses"]
    )
    overlap_assets = {item["asset_id"] for item in pack_p["cmms_downtime_overlaps"]}
    assert "PUMP-18" in overlap_assets
    assert {"PUMP-18", "IRON-1502-07"} <= set(pack_p["cmms_downtime_recorded_assets"])
    # Preserves live mesa_october totals unchanged
    assert p1["financial_summary"]["identified_exposure_usd"] == "18375.25"
    assert p1["financial_summary"]["outstanding_receivables_usd"] == "725.00"
    assert p1["financial_summary"]["confirmed_recovery_usd"] == "0.00"

    # 2. hostile_intake_quarantine: FROZEN_CONTRACT_HOLD, SCIENTIFIC_NOTATION_ID_HOLD,
    #    SUB_CENT_PRECISION_REJECTED, PII_FIELD_BLOCKED, and formula neutralization
    h1 = load_scenario_scene("hostile_intake_quarantine")
    h2 = load_scenario_scene("hostile_intake_quarantine")
    assert h1 == h2
    assert h1["scene_sha256"] == h2["scene_sha256"]
    h_core = {k: v for k, v in h1.items() if k != "scene_sha256"}
    assert h1["scene_sha256"] == digest(h_core)
    tampered = json.loads(json.dumps(h_core))
    tampered["scenario_pack"]["title"] = "TAMPERED"
    assert digest(tampered) != h1["scene_sha256"]

    pack_h = h1["scenario_pack"]
    assert pack_h["scenario_id"] == "hostile_intake_quarantine"
    assert {
        "FROZEN_CONTRACT_HOLD",
        "SCIENTIFIC_NOTATION_ID_HOLD",
        "SUB_CENT_PRECISION_REJECTED",
        "PII_FIELD_BLOCKED",
        "FORMULA_INJECTION_NEUTRALIZED",
    } <= set(pack_h["observed_cues"])
    assert len(pack_h["frozen_contract_holds"]) == 1
    assert pack_h["frozen_contract_holds"][0]["contract_kind"] == "gl_ap_ar"
    assert "amount_usd" in pack_h["frozen_contract_holds"][0]["missing_headers"]
    assert "SCIENTIFIC_NOTATION_ID_HOLD" in pack_h["quarantine_reasons"]
    assert len(pack_h["sub_cent_rejections"]) >= 1
    assert pack_h["pii_fields_blocked"] >= 2
    assert pack_h["formula_neutralized_count"] >= 1
    assert any(
        fn["neutralized_value"].startswith("'=")
        for fn in pack_h["formula_neutralizations"]
    )
    # Zero raw synthetic SSN leakage in serialized scene
    serialized_h = json.dumps(h1)
    for raw_ssn in ("123-45-6789", "234-56-7890", "345-67-8901", "456-78-9012"):
        assert raw_ssn not in serialized_h
    # Live mesa_october totals unchanged
    assert h1["financial_summary"]["identified_exposure_usd"] == "18375.25"
    assert h1["financial_summary"]["outstanding_receivables_usd"] == "725.00"

    # Fail-closed rejection on unknown scenario or path traversal
    for bad in ("unknown_scenario", "../mesa_october", "permian_iron_hold/..", "a\\b", ""):
        with pytest.raises(ValueError, match="Unsupported scenario"):
            load_scenario_scene(bad)


def test_scenario_pack_http_routes_method_guards_html_syntax_and_default_hash_parity() -> None:
    import shutil
    import subprocess
    import tempfile

    # Capture default mesa_october and mesa_revised hashes and confirm no scenario_pack leakage
    default_oct = load_live_scene("mesa_october")
    default_rev = load_live_scene("mesa_revised")
    assert "scenario_pack" not in default_oct
    assert "scenario_pack" not in default_rev

    # Zero external URLs across all scenario fixture files
    scenarios_root = EXAMPLES / "scenarios"
    fixture_files = sorted(p for p in scenarios_root.rglob("*") if p.is_file())
    assert len(fixture_files) >= 12
    for fpath in fixture_files:
        text = fpath.read_text("utf-8")
        assert "http://" not in text and "https://" not in text, f"External URL in {fpath}"

    with local_visual_server() as port:
        # Health advertises all 4 allowlisted scenarios + 2 default datasets
        st_h, _, health = http_get(port, "/api/health")
        assert st_h == 200
        assert set(health["datasets"]) == {"mesa_october", "mesa_revised"}
        assert set(health["scenarios"]) == set(ALLOWED_SCENARIOS.keys()) == {
            "permian_iron_hold",
            "hostile_intake_quarantine",
            "oss_rea_adaptation",
            "medaurus_containment",
        }

        # GET /api/scene?scenario=... for both DISPATER scenarios
        for scen in sorted(DISPATER_SCENARIOS):
            st1, hdrs1, sc1 = http_get(port, f"/api/scene?scenario={scen}")
            st2, _, sc2 = http_get(port, f"/api/scene?scenario={scen}")
            assert st1 == 200 and st2 == 200
            assert sc1["scene_sha256"] == sc2["scene_sha256"]
            assert sc1["scenario_pack"]["scenario_id"] == scen
            assert hdrs1["cache-control"] == "no-store"
            assert hdrs1["x-content-type-options"] == "nosniff"
            assert hdrs1["x-frame-options"] == "DENY"
            assert "default-src 'none'" in hdrs1["content-security-policy"]

        # Fail-closed 400 on unknown scenario or path traversal
        for bad_q in (
            "/api/scene?scenario=unknown",
            "/api/scene?scenario=../etc/passwd",
            "/api/scene?scenario=permian_iron_hold/..",
            "/api/scene?scenario=oss_rea_adaptation",
            "/api/scene?scenario=",
            "/api/sax-os/rea-scene?scenario=unknown",
            "/api/sax-os/rea-scene?scenario=../secret",
            "/api/sax-os/rea-scene?scenario=permian_iron_hold",
            "/api/sax-os/self-rea?scenario=../secret",
            "/api/sax-os/self-rea?scenario=medaurus_containment",
        ):
            st_bad, _, _ = http_get(port, bad_q)
            assert st_bad == 400, f"Expected 400 for {bad_q}, got {st_bad}"

        # Fail-closed 405 on non-GET methods on GET-only routes; NEVER advertise POST
        get_only_paths = (
            "/",
            "/api/health",
            "/api/scene?scenario=permian_iron_hold",
            "/api/sax-os/rea-scene?scenario=oss_rea_adaptation",
            "/api/sax-os/self-rea?scenario=oss_rea_adaptation",
        )
        for gpath in get_only_paths:
            for method in ("POST", "PUT", "DELETE", "PATCH"):
                st_m, hdrs_m, body_m = _http_method(
                    port,
                    method,
                    gpath,
                    body=b"{}" if method == "POST" else None,
                    origin_header=f"http://127.0.0.1:{port}",
                )
                assert st_m == 405, f"Expected 405 for {method} {gpath}, got {st_m}"
                assert hdrs_m.get("allow") == "GET"
                assert "POST" not in hdrs_m.get("allow", "")
                assert hdrs_m["x-content-type-options"] == "nosniff"
                assert hdrs_m["x-frame-options"] == "DENY"
                assert "default-src 'none'" in hdrs_m["content-security-policy"]
                parsed_err = json.loads(body_m)
                assert parsed_err["allowed_methods"] == ["GET"]

        # Host & Origin guards enforced on scenario routes
        st_host, _, _ = http_get(
            port, "/api/scene?scenario=permian_iron_hold", host_header="evil.example:8788"
        )
        assert st_host == 403
        st_orig, _, _ = _http_method(
            port,
            "GET",
            "/api/scene?scenario=permian_iron_hold",
            origin_header="http://evil.example:8788",
        )
        assert st_orig == 403

        # Default mesa_october / mesa_revised totals and hashes completely unchanged after scenario requests
        st_o, _, live_oct = http_get(port, "/api/scene?dataset=mesa_october")
        st_r, _, live_rev = http_get(port, "/api/scene?dataset=mesa_revised")
        assert st_o == 200 and st_r == 200
        assert live_oct["scene_sha256"] == default_oct["scene_sha256"]
        assert live_rev["scene_sha256"] == default_rev["scene_sha256"]
        assert live_oct["financial_summary"]["identified_exposure_usd"] == "18375.25"
        assert live_oct["financial_summary"]["outstanding_receivables_usd"] == "725.00"
        assert live_rev["financial_summary"]["identified_exposure_usd"] == "18361.40"
        assert live_rev["financial_summary"]["outstanding_receivables_usd"] == "274.50"

        # HTML dropdown includes all 4 scenarios & passes strict DOM/perf/URL safety + node --check
        st_html, _, root_html = http_get(port, "/")
        st_td, _, td_html = http_get(port, "/sax-os-3d-teardown")
        assert st_html == 200 and st_td == 200
        for scen_id in (
            "scenario:permian_iron_hold",
            "scenario:hostile_intake_quarantine",
            "scenario:oss_rea_adaptation",
            "scenario:medaurus_containment",
            "SCENARIO_PRESETS",
            "loadScenario",
            "renderScenarioPackSection",
        ):
            assert scen_id in root_html, f"Missing scenario token in root HTML: {scen_id}"
        assert 'id="scenario-sel"' in td_html
        assert "oss_rea_adaptation" in td_html

        for html_doc in (root_html, td_html):
            assert "http://" not in html_doc and "https://" not in html_doc
            assert "tabular-nums" in html_doc
            assert "prefers-reduced-motion" in html_doc
            assert "visibilitychange" in html_doc
            for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
                assert unsafe_dom not in html_doc
            for perf_hazard in ("backdrop-filter", "shadowBlur"):
                assert perf_hazard not in html_doc

        node_bin = shutil.which("node")
        assert node_bin is not None, "node binary required for inline script syntax check"
        for label, html_doc in (("dispater_surface_visual.html", root_html), ("sax_os_3d_teardown.html", td_html)):
            scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_doc)
            assert len(scripts) >= 1, f"Expected inline script in {label}"
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tmp_js:
                tmp_js.write("\n".join(scripts))
                tmp_js.flush()
                proc = subprocess.run(
                    [node_bin, "--check", tmp_js.name],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert proc.returncode == 0, f"node --check failed for {label}: {proc.stderr}"


def test_workspace_differentiation_state_hygiene_and_security_guards() -> None:
    import shutil
    import subprocess
    import tempfile

    with local_visual_server() as port:
        st_root, root_hdrs, root_html = http_get(port, "/")
        st_td, td_hdrs, td_html = http_get(port, "/sax-os-3d-teardown")
        assert st_root == 200 and st_td == 200

        # CSP / nosniff / DENY guards preserved
        for hdrs in (root_hdrs, td_hdrs):
            assert hdrs["x-frame-options"] == "DENY"
            assert hdrs["x-content-type-options"] == "nosniff"
            assert "default-src 'none'" in hdrs["content-security-policy"]

        # Shared SAX.OS shell: switcher, breadcrumbs, EMET governance bar, loading/empty/error banner, Escape & focus
        for token in (
            'id="workspace-switch"',
            'id="ws-btn-dispater"',
            'id="ws-btn-rea"',
            'id="breadcrumb-bar"',
            "MACRO: OMNIVISION",
            "MESO: IMPERIAL",
            'id="scene-state-banner"',
            'id="emet-gov-bar"',
            ":focus-visible",
            "AbortController",
            "fetchSeq",
            "OBSERVED_ARTIFACT",
            "DERIVED",
            "CANDIDATE_HYPOTHESIS",
            "MISSING_EVIDENCE",
            "QUARANTINE",
            "[OBS]",
            "[DRV]",
            "[HYP]",
            "[MISS]",
            "[QUAR]",
            "NOW / CHANGED / NEXT / WHY / PROOF",
        ):
            assert token in root_html, f"Missing shell token in dispater_surface_visual.html: {token}"
            assert token in td_html, f"Missing shell token in sax_os_3d_teardown.html: {token}"

        # Distinct workspace tokens, spatial grammar, contextual nav & state memory in root HTML
        for token in (
            'data-workspace="dispater"',
            'data-workspace="rea"',
            "workspaceMemory",
            "switchWorkspace",
            "isStaleFetch",
            "CONTEXT_NAV_TABS",
            "Operations",
            "Reconciliation",
            "Assets & Maintenance",
            "Architecture",
            "Reconstruction",
            "Comparative Analysis",
            "Evidence",
            "mesa_october",
            "mesa_revised",
            "scenario:permian_iron_hold",
            "scenario:hostile_intake_quarantine",
            "rea:generic",
            "rea:self_rea",
            "scenario:oss_rea_adaptation",
            "scenario:medaurus_containment",
            "RING I · INTAKE ARTIFACTS",
            "DETACHED RECEIVABLE CHAMBER (SEPARATED · RECOVERY=$0.00)",
            "STEPPED_NAMESPACE_HULL",
            "OCTAGONAL_LATCHED_CONTAINMENT",
            "AXIAL_SPLIT",
            "HOLD_QUARANTINE",
            "classifyEvidenceClass",
        ):
            assert token in root_html, f"Missing workspace differentiation token in root HTML: {token}"

        # Referer guard enforced (cross-origin Referer rejected with 403)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request(
                "GET",
                "/api/scene?dataset=mesa_october",
                headers={"Referer": "http://evil.example:9999/"},
            )
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 403
        finally:
            conn.close()

        # Zero unsafe DOM, perf hazards, or external URLs across both HTML docs
        for label, html_doc in (("dispater_surface_visual.html", root_html), ("sax_os_3d_teardown.html", td_html)):
            assert "http://" not in html_doc and "https://" not in html_doc, f"External URL in {label}"
            assert "tabular-nums" in html_doc
            assert "prefers-reduced-motion" in html_doc
            assert "visibilitychange" in html_doc
            for unsafe_dom in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
                assert unsafe_dom not in html_doc, f"Unsafe DOM {unsafe_dom} in {label}"
            for perf_hazard in ("backdrop-filter", "shadowBlur"):
                assert perf_hazard not in html_doc, f"Perf hazard {perf_hazard} in {label}"

        # Inline JS syntax validation via node --check
        node_bin = shutil.which("node")
        assert node_bin is not None
        for label, html_doc in (("dispater_surface_visual.html", root_html), ("sax_os_3d_teardown.html", td_html)):
            scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html_doc)
            assert scripts
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tmp_js:
                tmp_js.write("\n".join(scripts))
                tmp_js.flush()
                proc = subprocess.run([node_bin, "--check", tmp_js.name], capture_output=True, text=True, check=False)
                assert proc.returncode == 0, f"node --check failed for {label}: {proc.stderr}"

        # Untouched mesa_october ($18,375.25 / $725.00) and mesa_revised ($18,361.40 / $274.50) totals
        for ds, exp_usd, recv_usd in (
            ("mesa_october", "18375.25", "725.00"),
            ("mesa_revised", "18361.40", "274.50"),
        ):
            st, _, sc = http_get(port, f"/api/scene?dataset={ds}")
            assert st == 200
            assert sc["financial_summary"]["identified_exposure_usd"] == exp_usd
            assert sc["financial_summary"]["outstanding_receivables_usd"] == recv_usd
            assert sc["financial_summary"]["confirmed_recovery_usd"] == "0.00"
