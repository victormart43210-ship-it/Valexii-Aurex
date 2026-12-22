"""Deterministic tests for the bounded read-only REA schema sniffer (aurex/intake_rea_draft.py)."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

from aurex.intake_rea_draft import (
    MAX_CSV_PAYLOAD_BYTES,
    MAX_SAMPLE_ROWS,
    PII_GUARD_MODE,
    REA_DRAFT_SCHEMA,
    sniff_unknown_csv,
)

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = (
    ROOT / "examples" / "industrial_synthetic" / "csv_pack" / "unknown_vendor_switch_sample.csv"
)


def test_intake_rea_draft_is_100_percent_stdlib() -> None:
    src = (ROOT / "aurex" / "intake_rea_draft.py").read_text("utf-8")
    tree = ast.parse(src)
    stdlib = sys.stdlib_module_names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top in stdlib, f"Non-stdlib import: {top}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            assert top in stdlib, f"Non-stdlib import: {top}"


def test_rea_sniffer_auth_size_and_sample_cap_guards() -> None:
    raw = SAMPLE_PATH.read_bytes()

    with pytest.raises(PermissionError):
        sniff_unknown_csv(raw, filename=SAMPLE_PATH.name, authorize_read_only=False)

    with pytest.raises(ValueError, match="byte limit"):
        sniff_unknown_csv(b"a,b\n" + b"x" * (MAX_CSV_PAYLOAD_BYTES + 16), authorize_read_only=True)

    with pytest.raises(ValueError, match="max_sample_rows"):
        sniff_unknown_csv(raw, authorize_read_only=True, max_sample_rows=0)

    with pytest.raises(ValueError, match="max_sample_rows"):
        sniff_unknown_csv(raw, authorize_read_only=True, max_sample_rows=MAX_SAMPLE_ROWS + 1)

    with pytest.raises(ValueError, match="max_sample_rows"):
        sniff_unknown_csv(raw, authorize_read_only=True, max_sample_rows=True)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="UTF-8"):
        sniff_unknown_csv(b"\xff\xfe\x00invalid", authorize_read_only=True)


def test_rea_sniffer_on_unknown_vendor_switch_sample_csv() -> None:
    raw_bytes = SAMPLE_PATH.read_bytes()
    first = sniff_unknown_csv(raw_bytes, filename=SAMPLE_PATH.name, authorize_read_only=True)
    second = sniff_unknown_csv(raw_bytes, filename=SAMPLE_PATH.name, authorize_read_only=True)

    # Deterministic draft contract & digest
    assert first == second
    assert first["schema"] == REA_DRAFT_SCHEMA
    assert first["layer"] == "intake"
    assert first["product"] == "DISPATER"
    assert len(first["source_sha256"]) == 64
    assert len(first["draft_contract_sha256"]) == 64
    assert first["draft_contract"]["draft_contract_sha256"] == first["draft_contract_sha256"]

    # Governance & fail-closed draft locks
    assert first["contract_status"] == "DRAFT_REQUIRES_HUMAN_APPROVAL"
    assert first["auto_activated"] is False
    assert first["live_connector_active"] is False
    assert first["authority_state"] == "HOLD"
    assert first["financial_authority"] == "NONE"
    assert first["compliance_authority"] == "NONE"
    assert first["permitted_effect"] == "NONE"
    assert first["pii_guard_mode"] == PII_GUARD_MODE == "HEURISTIC_ALLOWLIST_NOT_EXHAUSTIVE"
    assert first["contains_name_pii"] is True

    # Target contract mapping proposal
    assert first["proposed_target_contract"] == "adp_timecards"
    assert first["draft_contract"]["unmapped_required_fields"] == []

    # Column classifications: STRING_LOCKED_ID, CONTAINS_NAME_PII_RESTRICTED_TEST_DATA,
    # ISO_OR_KNOWN_DATE, DECIMAL_QUANTITY, DECIMAL_USD, SUSPECTED_PII_BLOCKED
    by_col_idx = {c["column_index"]: c for c in first["columns"]}
    assert by_col_idx[1]["classification"] == "STRING_LOCKED_ID"
    assert by_col_idx[1]["leading_zero_detected"] is True
    assert by_col_idx[1]["scientific_notation_detected"] is True
    assert by_col_idx[2]["classification"] == "CONTAINS_NAME_PII_RESTRICTED_TEST_DATA"
    assert by_col_idx[2]["pii_guard_mode"] == "HEURISTIC_ALLOWLIST_NOT_EXHAUSTIVE"
    assert by_col_idx[2]["restricted_test_data"] is True
    assert by_col_idx[3]["classification"] == "STRING_LOCKED_ID"
    assert by_col_idx[4]["classification"] == "ISO_OR_KNOWN_DATE"
    assert by_col_idx[5]["classification"] == "DECIMAL_QUANTITY"
    assert by_col_idx[6]["classification"] == "DECIMAL_QUANTITY"
    assert by_col_idx[7]["classification"] == "DECIMAL_USD"
    assert by_col_idx[8]["classification"] == "SUSPECTED_PII_BLOCKED"
    assert by_col_idx[8]["blocked_pii"] is True

    # Zero raw SSNs or PII values leaked anywhere in serialized output
    serialized = json.dumps(first)
    for forbidden_ssn in ("123-45-6789", "234-56-7890", "345-67-8901", "456-78-9012"):
        assert forbidden_ssn not in serialized

    # Shadow preview results: 4 tested -> 2 valid leading-zero rows, 2 quarantined (BAD_HOURS + 4.12E+02)
    sp = first["shadow_preview"]
    assert sp["sample_rows_tested"] == 4
    assert sp["would_parse_count"] == 2
    assert sp["would_quarantine_count"] == 2
    assert sp["blocked_pii_fields_count"] >= 5  # header + 4 rows
    assert sp["leading_zero_ids_preserved"] == ["00412", "00088"]
    assert sp["live_state_mutated"] is False
    assert sp["financial_math_mutated"] is False

    q_reasons = {(q["row_number"], q["reason"]) for q in sp["quarantine_reasons"]}
    assert (4, "MALFORMED_DECIMAL") in q_reasons
    assert (5, "SCIENTIFIC_NOTATION_ID_HOLD") in q_reasons


def test_rea_sniffer_header_anomaly_unknown_target_and_sample_row_bounding() -> None:
    # Unrecognizable headers + duplicate header + blank header + formula header -> HEADER_ANOMALY_HOLD & UNKNOWN_TARGET_HOLD
    weird_csv = (
        "\ufefffoo_alpha;foo_alpha;;=BAD_HDR\r\n"
        "1;2;3;4\r\n"
        "5;6;7\r\n"
    ).encode("utf-8")
    res = sniff_unknown_csv(weird_csv, filename="mystery.csv", authorize_read_only=True)
    assert res["dialect"]["delimiter"] == ";"
    assert res["dialect"]["had_utf8_bom"] is True
    assert res["dialect"]["line_ending"] == "CRLF"
    assert res["proposed_target_contract"] == "UNKNOWN_TARGET_HOLD"
    assert "HEADER_ANOMALY_HOLD" in res["hold_reasons"]
    assert "UNKNOWN_TARGET_HOLD" in res["hold_reasons"]
    anomaly_reasons = {a["reason"] for a in res["header_anomalies"]}
    assert {"BLANK_HEADER", "DUPLICATE_HEADER", "SUSPICIOUS_HEADER_TOKEN", "INCONSISTENT_COLUMN_COUNT"} <= anomaly_reasons
    assert res["shadow_preview"]["would_quarantine_count"] == 1

    # Bounded max_sample_rows enforcement (100 rows capped at 10)
    many_rows = ["badge_id,worker_full_name,work_ticket,shift_date,reg_hrs,ot_hrs,hourly_rate_usd"]
    for i in range(1, 80):
        many_rows.append(f"00{i:03d},Worker {i},FT-{5100+i},2026-10-01,8.00,0.00,50.00")
    capped = sniff_unknown_csv(
        "\n".join(many_rows) + "\n",
        filename="bounded.csv",
        authorize_read_only=True,
        max_sample_rows=10,
    )
    assert capped["shadow_preview"]["sample_rows_tested"] == 10
    assert capped["shadow_preview"]["total_rows_seen"] == 79
    assert capped["shadow_preview"]["truncated_by_sample_cap"] is True
    assert capped["shadow_preview"]["would_parse_count"] == 10
    assert len(capped["shadow_preview"]["leading_zero_ids_preserved"]) == 10
