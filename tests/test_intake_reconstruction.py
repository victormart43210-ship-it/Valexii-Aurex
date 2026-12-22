"""Deterministic tests for read-only CSV snapshot intake, financial flow, and timelines."""

from __future__ import annotations

import ast
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from aurex.dispater_assessment import assess_local_workbook
from aurex.intake_reconstruction import (
    AUDIT_PACKET_SCHEMA,
    DATA_SCOPE,
    DEFAULT_SYNTHETIC_AS_OF_DATE,
    PII_GUARD_MODE,
    PROFILE_AUTHORITY,
    build_reconstruction_packet,
    compute_crosswalk_override_sha256,
    decimal_to_cents,
    evaluate_compliance_requirement,
    load_synthetic_csv_pack,
    neutralize_formula_text,
    parse_csv_snapshot,
    parse_exact_decimal,
    parse_explicit_as_of_date,
    reconstruct_intake_snapshots,
    verify_exposure_conservation,
)
from aurex.surface_visual import REA_PATHWAY_GRAPH_SCHEMA, REA_PATHWAY_INHIBITORS, load_live_scene
from aurex.surface_visual_server import attach_rea_pathway_graph_summary

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "industrial_synthetic"


def test_intake_reconstruction_is_100_percent_stdlib() -> None:
    src = (ROOT / "aurex" / "intake_reconstruction.py").read_text("utf-8")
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


def test_binary_float_rejection_and_exact_decimal_cents() -> None:
    assert parse_exact_decimal("18375.25") == Decimal("18375.25")
    assert decimal_to_cents("725.00") == 72500

    with pytest.raises(TypeError, match="BINARY_FLOAT_REJECTED"):
        parse_exact_decimal(12.34)
    with pytest.raises(TypeError, match="BOOLEAN_REJECTED_AS_DECIMAL"):
        parse_exact_decimal(True)
    with pytest.raises(ValueError, match="MALFORMED_DECIMAL"):
        parse_exact_decimal("not_a_number")
    with pytest.raises(ValueError, match="EXPLICIT_AS_OF_DATE_REQUIRED"):
        parse_explicit_as_of_date("")


def test_leading_zero_ids_quarantined_rows_frozen_contract_and_pii_blocking() -> None:
    # Require explicit read-only authorization
    with pytest.raises(PermissionError):
        parse_csv_snapshot(
            "adp_timecards",
            "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd\n",
            filename="adp.csv",
            authorize_read_only=False,
        )

    # Missing required headers -> FROZEN_CONTRACT_HOLD
    broken = parse_csv_snapshot(
        "adp_timecards",
        "employee_id,employee_name,job_id\n00412,Caleb Vance,FT-5101\n",
        filename="broken_adp.csv",
        authorize_read_only=True,
    )
    assert broken["status"] == "FROZEN_CONTRACT_HOLD"
    assert "FROZEN_CONTRACT_HOLD" in broken["hold_reasons"]
    assert "pay_rate_usd" in broken["missing_headers"]
    assert broken["accepted_row_count"] == 0

    # Leading-zero ID preservation, quarantined malformed Decimal row (never coerced to 0.00),
    # and heuristic PII header/value blocking (never persisted or emitted in JSON)
    raw_csv = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd,"
        "ssn,date_of_birth,routing_number,bank_account_number,notes,extra_unknown_col\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,10.00,2.00,65.00,"
        "123-45-6789,1988-04-12,111000025,9988776655,clean note,ignored\n"
        "0A1B,Elena Morales,FT-5103,2026-10-02,BAD_HOURS,0.00,58.50,"
        "987-65-4321,1990-07-04,111000025,1122334455,routing:111000025,ignored\n"
        "00099,Samir Patel,FT-5104,2026-10-03,8.00,0.00,60.00,"
        "555-66-7777,1991-02-02,111000025,2233445566,inline ssn 555-66-7777 in note,ignored\n"
    )
    snap = parse_csv_snapshot(
        "adp_timecards",
        raw_csv,
        filename="adp_pii_test.csv",
        authorize_read_only=True,
        synthetic_demo=False,
    )

    assert snap["coupling_state"] == "IMPORTED_CSV_SNAPSHOT_READ_ONLY"
    assert snap["live_connector_active"] is False
    assert snap["integration_mode"] == "STATIC_EXPORT_SNAPSHOT"
    assert snap["connector_activity_state"] == "LIVE_CONNECTOR_NOT_ACTIVE"
    assert snap["data_scope"] == DATA_SCOPE
    assert snap["pii_guard_mode"] == PII_GUARD_MODE
    assert snap["pii_fields_blocked"] >= 5  # 4 blocked headers + inline PII values
    assert snap["dropped_unallowlisted_columns"] == 1

    # Raw PII values must NEVER appear anywhere in serialized output
    serialized = json.dumps(snap)
    for forbidden_pii in ("123-45-6789", "987-65-4321", "555-66-7777", "9988776655", "111000025", "1988-04-12"):
        assert forbidden_pii not in serialized

    # Leading zeros preserved on accepted rows
    accepted_ids = [r["values"]["employee_id"] for r in snap["accepted_rows"]]
    assert accepted_ids == ["00412", "00099"]
    assert snap["accepted_rows"][1]["values"]["notes"] == "[REDACTED_PII_FIELD_BLOCKED]"

    # Malformed decimal row quarantined, never silently coerced to 0.00
    assert snap["quarantined_row_count"] == 1
    q = snap["quarantined_rows"][0]
    assert q["row_number"] == 3
    assert q["reason"] == "MALFORMED_DECIMAL"
    assert q["field"] == "regular_hours"
    assert q["provenance_ref"].startswith("csv:3:")


def test_ambiguous_identity_hold_prevents_silent_fuzzy_merging() -> None:
    # Same ID with conflicting names + duplicate name across two different IDs
    csv_text = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,8.00,0.00,65.00\n"
        "00412,Caleb V. Vance,FT-5102,2026-10-02,8.00,0.00,65.00\n"
        "00501,Elena Morales,FT-5103,2026-10-03,8.00,0.00,58.50\n"
        "00502,elena   morales,FT-5104,2026-10-04,8.00,0.00,58.50\n"
    )
    recon = reconstruct_intake_snapshots(
        [{"contract_kind": "adp_timecards", "filename": "ambig.csv", "raw_csv": csv_text}],
        as_of_date="2026-10-31",
        authorize_read_only=True,
    )
    ambig = recon["ambiguous_identities"]
    reasons = {a["reason"] for a in ambig}
    assert all(a["code"] == "AMBIGUOUS_IDENTITY_HOLD" for a in ambig)
    assert "CONFLICTING_NAMES_FOR_ID" in reasons
    assert "DUPLICATE_NAME_ACROSS_IDS" in reasons

    # Separate entities kept distinct (00501 and 00502 NOT merged)
    emp_by_id = {e["employee_id"]: e for e in recon["employees"]}
    assert {"00412", "00501", "00502"} == set(emp_by_id.keys())
    for eid in ("00412", "00501", "00502"):
        assert "AMBIGUOUS_IDENTITY_HOLD" in emp_by_id[eid]["hold_flags"]


def test_fail_closed_compliance_evaluation_and_authorities() -> None:
    as_of = parse_explicit_as_of_date("2026-10-31")

    cases = [
        ("SHELL_DEMO_PROFILE", "2025-11-15", "2027-11-15", "VALID_WITHIN_DECLARED_WINDOW"),
        ("SHELL_DEMO_PROFILE", "2025-11-20", "2026-11-20", "EXPIRING_SOON_ADVISORY"),
        ("CHEVRON_DEMO_PROFILE", "2025-09-01", "2026-09-01", "EXPIRED_HOLD"),
        ("DOT_DEMO_PROFILE", "2025-10-01", "", "MISSING_EVIDENCE_HOLD"),
        ("UNKNOWN_VENDOR_PROFILE", "2025-10-01", "2027-10-01", "UNKNOWN_COMPLIANCE_HOLD"),
        ("PRESSURE_IRON_DEMO_PROFILE", "2026-01-01", "not-a-date", "UNKNOWN_COMPLIANCE_HOLD"),
    ]
    for idx, (prof, iss, exp, expected_status) in enumerate(cases, start=1):
        req = evaluate_compliance_requirement(
            requirement_id=f"req-{idx}",
            subject_id="00412",
            subject_kind="EMPLOYEE",
            profile_id=prof,
            requirement_code="TEST_CERT",
            requirement_name="Test Cert",
            issued_date=iss,
            expiration_date=exp,
            as_of_date=as_of,
            file_sha256="a" * 64,
            provenance_ref=f"csv:{idx + 1}:6",
            filename="certs.csv",
        )
        assert req.status == expected_status
        assert req.profile_authority == PROFILE_AUTHORITY
        assert req.compliance_authority == "NONE"


def test_synthetic_pack_reconstruction_timelines_discrepancies_and_independence() -> None:
    live_oct = assess_local_workbook(EXAMPLES / "mesa_october.xlsx", authorize_read_only=True)
    pack = load_synthetic_csv_pack(authorize_read_only=True)
    assert len(pack) == 4

    recon = reconstruct_intake_snapshots(
        pack,
        as_of_date=DEFAULT_SYNTHETIC_AS_OF_DATE,
        authorize_read_only=True,
        live_assessment=live_oct,
    )

    # Distinct file SHA-256 digests tracked separately from independent verification
    assert recon["distinct_source_file_digests"] == 5  # 1 .xlsx + 4 CSVs
    assert len(recon["source_file_digests"]) == 5
    assert recon["independent_source_verification"] == "UNVERIFIED"
    assert recon["governance"]["FINANCIAL_AUTHORITY"] == "NONE"
    assert recon["governance"]["COMPLIANCE_AUTHORITY"] == "NONE"
    assert recon["governance"]["PERMITTED_EFFECT"] == "NONE"
    assert recon["governance"]["PRODUCTION"] == "HOLD"

    # Snapshot coupling honesty (SYNTHETIC_DEMO, static export, live_connector_active=False)
    for snap in recon["snapshots"]:
        assert snap["coupling_state"] == "COUPLED_SYNTHETIC_CSV_SNAPSHOT"
        assert snap["live_connector_active"] is False
        assert snap["integration_mode"] == "STATIC_EXPORT_SNAPSHOT"
        assert snap["connector_activity_state"] == "LIVE_CONNECTOR_NOT_ACTIVE"
        assert snap["telemetry_class"] == "SYNTHETIC_DEMO"

    # Reconstructed employees (leading-zero IDs + Shell/Chevron/DOT timelines)
    emp_by_id = {e["employee_id"]: e for e in recon["employees"]}
    assert {"00412", "0A1B", "00789"} == set(emp_by_id.keys())
    caleb = emp_by_id["00412"]
    assert caleb["display_name"] == "Caleb Vance"
    assert caleb["compliance_status"] == "EXPIRED_HOLD"  # Chevron HES expired
    assert caleb["profile_authority"] == PROFILE_AUTHORITY
    assert caleb["compliance_authority"] == "NONE"
    assert caleb["total_paid_hours"] == "24.00"
    assert len(caleb["timeline"]) == 5  # 2 shifts + 3 certs
    assert all(ev["provenance_ref"].startswith("csv:") and len(ev["file_sha256"]) == 64 for ev in caleb["timeline"])

    elena = emp_by_id["0A1B"]
    assert elena["compliance_status"] == "MISSING_EVIDENCE_HOLD"  # Blank DOT medical card date

    # Reconstructed equipment, DOT vehicle, and high-pressure iron timelines
    eq_by_id = {eq["asset_id"]: eq for eq in recon["equipment"]}
    assert {"PUMP-18", "UNIT-104", "IRON-1502-07"} == set(eq_by_id.keys())
    assert eq_by_id["PUMP-18"]["asset_class"] == "HEAVY_EQUIPMENT"
    assert len(eq_by_id["PUMP-18"]["downtime_windows"]) == 1
    assert eq_by_id["UNIT-104"]["asset_class"] == "DOT_VEHICLE"
    assert eq_by_id["UNIT-104"]["usdot_number"] == "USDOT-3849201"
    assert eq_by_id["UNIT-104"]["compliance_status"] == "EXPIRING_SOON_ADVISORY"
    assert eq_by_id["IRON-1502-07"]["asset_class"] == "PRESSURE_IRON"
    assert eq_by_id["IRON-1502-07"]["compliance_status"] == "EXPIRED_HOLD"  # Expired hydrostatic recert
    assert len(eq_by_id["IRON-1502-07"]["timeline"]) == 2

    # Cross-CSV discrepancies against live mesa_october.xlsx
    disc_codes = {d["code"] for d in recon["cross_csv_discrepancies"]}
    assert {
        "LABOR_PAYROLL_VS_TICKET_VARIANCE",
        "EQUIPMENT_DOWNTIME_BILLING_COLLISION",
        "EXPIRED_DOT_OR_IRON_ACTIVE_DISPATCH",
        "GL_AP_DUPLICATE_VOUCHER_CROSS_CHECK",
        "GL_AR_OPEN_RECEIVABLE_CROSS_CHECK",
    } <= disc_codes

    labor_disc = next(d for d in recon["cross_csv_discrepancies"] if d["code"] == "LABOR_PAYROLL_VS_TICKET_VARIANCE")
    assert labor_disc["subject_id"] == "FT-5131"
    assert labor_disc["paid_hours"] == "12.00"
    assert labor_disc["billed_ticket_hours"] == "10.00"
    assert labor_disc["hours_variance"] == "2.00"

    downtime_disc = next(d for d in recon["cross_csv_discrepancies"] if d["code"] == "EQUIPMENT_DOWNTIME_BILLING_COLLISION")
    assert downtime_disc["subject_id"] == "PUMP-18"
    assert downtime_disc["job_id"] == "FT-5112"
    assert downtime_disc["work_order_id"] == "WO-8841"

    iron_disc = next(d for d in recon["cross_csv_discrepancies"] if d["code"] == "EXPIRED_DOT_OR_IRON_ACTIVE_DISPATCH")
    assert iron_disc["subject_id"] == "IRON-1502-07"
    assert iron_disc["job_id"] == "FT-4203"

    # Owner financial flow preserves live totals and separates receivables
    flow = recon["owner_financial_flow"]
    assert flow["identified_exposure_usd"] == "18375.25"
    assert flow["outstanding_receivables_usd"] == "725.00"
    assert flow["receivable_separation"] == "SEPARATED"
    assert flow["confirmed_recovery_usd"] == "0.00"
    assert flow["financial_authority"] == "NONE"
    assert flow["compliance_authority"] == "NONE"
    assert Decimal(flow["billed_invoiced_usd"]) > Decimal("0.00")
    assert Decimal(flow["collected_usd"]) > Decimal("0.00")


def test_hostile_csv_bom_crlf_duplicate_headers_scinotation_and_formula_defense() -> None:
    # 1. UTF-8 BOM + CRLF clean ingestion
    bom_crlf = (
        "\ufeffemployee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd,notes\r\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,10.00,2.00,65.00,=CMD|' /C calc'!A0\r\n"
    ).encode("utf-8")
    snap = parse_csv_snapshot("adp_timecards", bom_crlf, filename="bom_crlf.csv", authorize_read_only=True)
    assert snap["status"] == "SNAPSHOT_PARSED_READ_ONLY"
    assert snap["accepted_row_count"] == 1
    row = snap["accepted_rows"][0]
    assert row["values"]["employee_id"] == "00412"
    # Formula prefix neutralized in export_values while raw value retained in raw_values provenance
    assert row["raw_values"]["notes"] == "=CMD|' /C calc'!A0"
    assert row["export_values"]["notes"] == "'=CMD|' /C calc'!A0"
    assert row["formula_injection_neutralized"] == 1

    # Direct formula neutralization checks across all 6 hostile prefixes (=, +, -, @, \t, \r)
    for hostile in ("=1+1", "+CMD|calc", "-2+3", "@SUM(A1:A2)", "\t=1+1", "\r=1+1"):
        neutralized = neutralize_formula_text(hostile)
        assert neutralized.startswith("'")
        assert neutralized[1:] == hostile
    assert neutralize_formula_text("Normal field note") == "Normal field note"

    # 2. Duplicate required headers -> FROZEN_CONTRACT_HOLD (zero rows admitted)
    dup_hdr = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd,pay_rate_usd\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,10.00,0.00,65.00,99.00\n"
    )
    dup_snap = parse_csv_snapshot("adp_timecards", dup_hdr, filename="dup_hdr.csv", authorize_read_only=True)
    assert dup_snap["status"] == "FROZEN_CONTRACT_HOLD"
    assert "FROZEN_CONTRACT_HOLD" in dup_snap["hold_reasons"]
    assert "DUPLICATE_REQUIRED_HEADER" in dup_snap["hold_reasons"]
    assert "pay_rate_usd" in dup_snap["duplicate_headers"]
    assert dup_snap["accepted_row_count"] == 0

    # 3. Excel scientific-notation ID corruption (4.12E+02) -> SCIENTIFIC_NOTATION_ID_HOLD (never coerced)
    #    Plus sub-cent decimal rejection (10.005) & invalid date quarantine
    hostile_rows = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd\n"
        "4.12E+02,Caleb Vance,FT-5101,2026-10-01,10.00,0.00,65.00\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,10.005,0.00,65.00\n"
        "00412,Caleb Vance,FT-5101,not-a-date,10.00,0.00,65.00\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,10.00,0.00,65.00\n"
    )
    h_snap = parse_csv_snapshot("adp_timecards", hostile_rows, filename="hostile.csv", authorize_read_only=True)
    assert h_snap["accepted_row_count"] == 1
    assert h_snap["quarantined_row_count"] == 3
    q_by_row = {q["row_number"]: (q["reason"], q["field"]) for q in h_snap["quarantined_rows"]}
    assert q_by_row[2] == ("SCIENTIFIC_NOTATION_ID_HOLD", "employee_id")
    assert q_by_row[3] == ("MALFORMED_DECIMAL", "regular_hours")
    assert q_by_row[4] == ("INVALID_DATE", "work_date")

    # 4. Invalid gl_ap_ar ledger_type quarantined fail-closed
    bad_gl = (
        "entry_id,ledger_type,reference_id,counterparty,posting_date,amount_usd,status\n"
        "GL-1,UNKNOWN_BOOK,REF-1,Vendor A,2026-10-03,100.00,POSTED\n"
    )
    gl_snap = parse_csv_snapshot("gl_ap_ar", bad_gl, filename="bad_gl.csv", authorize_read_only=True)
    assert gl_snap["accepted_row_count"] == 0
    assert gl_snap["quarantined_rows"][0]["reason"] == "INVALID_LEDGER_TYPE"

    # Sub-cent rejection directly on parse_exact_decimal
    with pytest.raises(ValueError, match="SUB_CENT_PRECISION_REJECTED"):
        parse_exact_decimal("10.005")


def test_signed_crosswalk_overrides_resolve_targeted_alias_and_hold_unresolved() -> None:
    csv_text = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd\n"
        "00412,Caleb Vance,FT-5101,2026-10-01,8.00,0.00,65.00\n"
        "00412,Caleb V. Vance,FT-5102,2026-10-02,8.00,0.00,65.00\n"
        "00501,Elena Morales,FT-5103,2026-10-03,8.00,0.00,58.50\n"
        "00502,elena   morales,FT-5104,2026-10-04,8.00,0.00,58.50\n"
    )

    # Signed override resolves ONLY 00502 -> 00501 while leaving 00412 conflicting names HELD
    ov_elena = {
        "raw_alias": "00502",
        "canonical_id": "00501",
        "entity_kind": "EMPLOYEE",
        "approved_by": "ops-reviewer-1",
        "reason": "Confirmed duplicate Paycom/ADP badge for Elena Morales",
    }
    ov_elena["override_sha256"] = compute_crosswalk_override_sha256(ov_elena)

    recon_partial = reconstruct_intake_snapshots(
        [{"contract_kind": "adp_timecards", "filename": "ambig.csv", "raw_csv": csv_text}],
        as_of_date="2026-10-31",
        authorize_read_only=True,
        crosswalk_overrides=[ov_elena],
    )
    emp_map = {e["employee_id"]: e for e in recon_partial["employees"]}
    assert set(emp_map.keys()) == {"00412", "00501"}
    assert emp_map["00501"]["total_paid_hours"] == "16.00"
    assert "AMBIGUOUS_IDENTITY_HOLD" not in emp_map["00501"]["hold_flags"]
    assert "AMBIGUOUS_IDENTITY_HOLD" in emp_map["00412"]["hold_flags"]
    assert len(recon_partial["ambiguous_identities"]) == 1
    assert recon_partial["ambiguous_identities"][0]["employee_id"] == "00412"
    assert len(recon_partial["applied_crosswalk_overrides"]) == 1
    assert recon_partial["applied_crosswalk_overrides"][0]["override_sha256"] == ov_elena["override_sha256"]

    # Adding a second signed name-alias override resolves 00412 as well
    ov_caleb = {
        "raw_alias": "Caleb V. Vance",
        "canonical_id": "00412",
        "entity_kind": "EMPLOYEE",
        "approved_by": "ops-reviewer-1",
        "reason": "Verified middle-initial spelling variant for badge 00412",
    }
    ov_caleb["override_sha256"] = compute_crosswalk_override_sha256(ov_caleb)

    recon_full = reconstruct_intake_snapshots(
        [{"contract_kind": "adp_timecards", "filename": "ambig.csv", "raw_csv": csv_text}],
        as_of_date="2026-10-31",
        authorize_read_only=True,
        crosswalk_overrides={"elena": ov_elena, "caleb": ov_caleb},
    )
    assert recon_full["ambiguous_identities"] == []
    emp_full = {e["employee_id"]: e for e in recon_full["employees"]}
    assert emp_full["00412"]["display_name"] == "Caleb Vance"
    assert len(recon_full["applied_crosswalk_overrides"]) == 2

    # Tampered override_sha256 is rejected fail-closed
    bad_ov = {**ov_elena, "override_sha256": "0" * 64}
    with pytest.raises(ValueError, match="INVALID_CROSSWALK_OVERRIDE_SIGNATURE"):
        reconstruct_intake_snapshots(
            [{"contract_kind": "adp_timecards", "filename": "ambig.csv", "raw_csv": csv_text}],
            as_of_date="2026-10-31",
            authorize_read_only=True,
            crosswalk_overrides=[bad_ov],
        )


@pytest.mark.parametrize(
    "dataset,expected_exposure,expected_receivable",
    [
        ("mesa_october", "18375.25", "725.00"),
        ("mesa_revised", "18361.40", "274.50"),
    ],
)
def test_double_entry_exposure_conservation_across_csv_subsets_and_tamper_detection(
    dataset: str, expected_exposure: str, expected_receivable: str
) -> None:
    live = assess_local_workbook(EXAMPLES / f"{dataset}.xlsx", authorize_read_only=True)
    pack = load_synthetic_csv_pack(authorize_read_only=True)

    # Check empty, individual subsets, and full 4-file pack never mutate live exposure/receivables
    for subset in ([], [pack[0]], [pack[0], pack[3]], pack):
        recon = reconstruct_intake_snapshots(
            subset,
            as_of_date=DEFAULT_SYNTHETIC_AS_OF_DATE,
            authorize_read_only=True,
            live_assessment=live,
        )
        cons = recon["exposure_conservation"]
        assert cons["status"] == "VERIFIED_CONSERVED"
        assert cons["conserved"] is True
        assert cons["live_identified_exposure_usd"] == expected_exposure
        assert cons["flow_identified_exposure_usd"] == expected_exposure
        assert cons["live_outstanding_receivables_usd"] == expected_receivable
        assert cons["flow_outstanding_receivables_usd"] == expected_receivable
        assert cons["confirmed_recovery_usd"] == "0.00"
        assert cons["independent_source_verification"] == "UNVERIFIED"
        assert cons["cross_csv_excluded_from_exposure"] is True

    # Mutating owner_financial_flow triggers DISPUTED_REPORT fail-closed
    full_recon = reconstruct_intake_snapshots(
        pack,
        as_of_date=DEFAULT_SYNTHETIC_AS_OF_DATE,
        authorize_read_only=True,
        live_assessment=live,
    )
    tampered = json.loads(json.dumps(full_recon))
    tampered["owner_financial_flow"]["identified_exposure_usd"] = "99999.99"
    with pytest.raises(ValueError, match="DISPUTED_REPORT"):
        verify_exposure_conservation(live, tampered)


def test_reconstruction_packet_deterministic_seal_formula_and_html_neutralization() -> None:
    hostile_adp = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd,notes\n"
        "00412,=CMD|' /C calc'!A0 <script>alert(1)</script>,FT-5131,2026-10-19,10.00,2.00,65.00,=HYPERLINK(\"bad\")\n"
    )
    pack = load_synthetic_csv_pack(authorize_read_only=True)
    custom_snaps = [
        {"contract_kind": "adp_timecards", "filename": "hostile_adp.csv", "raw_csv": hostile_adp},
        *[p for p in pack if p["contract_kind"] != "adp_timecards"],
    ]
    scene = load_live_scene("mesa_october", csv_snapshots=custom_snaps)

    pkt1 = build_reconstruction_packet("mesa_october", scene, include_markdown=True)
    pkt2 = build_reconstruction_packet("mesa_october", scene, include_markdown=True)

    assert pkt1 == pkt2
    assert pkt1["schema"] == AUDIT_PACKET_SCHEMA
    assert len(pkt1["packet_sha256"]) == 64
    assert pkt1["packet_sha256"] == pkt2["packet_sha256"]
    assert pkt1["governance_and_provenance"]["independent_source_verification"] == "UNVERIFIED"
    assert pkt1["governance_and_provenance"]["locks"]["FINANCIAL_AUTHORITY"] == "NONE"
    assert pkt1["governance_and_provenance"]["locks"]["COMPLIANCE_AUTHORITY"] == "NONE"
    assert pkt1["governance_and_provenance"]["locks"]["PRODUCTION"] == "HOLD"
    assert pkt1["financial_flow_and_conservation"]["exposure_conservation"]["status"] == "VERIFIED_CONSERVED"
    assert pkt1["adapter_and_ledger_status"]["live_connector_active"] is False

    md = pkt1["markdown"]
    assert pkt1["packet_sha256"] in md
    assert "NOW" in md and "CHANGED" in md and "NEXT" in md and "WHY" in md and "PROOF" in md
    assert "DECLARED_DEMO_PROFILE_UNVERIFIED" in md
    # Formula prefix neutralized & zero raw HTML script tags in Markdown output
    assert "'=CMD" in md
    assert "<script>" not in md
    assert "&lt;script&gt;" in md
    # Raw unmodified name retained in provenance
    emp_prov_json = json.dumps(pkt1["compliance_and_asset_timelines"]["employees"])
    assert "=CMD|' /C calc'!A0" in emp_prov_json


def test_rea_pathway_graph_conservation_inhibitors_and_packet_summary() -> None:
    hostile_pii_adp = (
        "employee_id,employee_name,job_id,work_date,regular_hours,overtime_hours,pay_rate_usd,notes\n"
        "00412,=CMD|' /C calc'!A0 <script>alert(1)</script>,FT-5131,2026-10-19,10.00,2.00,65.00,inline ssn 123-45-6789\n"
        "0A1B,Elena Morales,FT-5103,2026-10-20,8.00,0.00,58.50,clean note\n"
    )
    pack = load_synthetic_csv_pack(authorize_read_only=True)
    custom_snaps = [
        {"contract_kind": "adp_timecards", "filename": "hostile_pii_adp.csv", "raw_csv": hostile_pii_adp},
        *[p for p in pack if p["contract_kind"] != "adp_timecards"],
    ]
    scene = load_live_scene("mesa_october", csv_snapshots=custom_snaps)
    graph = scene["rea_pathway_graph"]

    assert graph["schema"] == REA_PATHWAY_GRAPH_SCHEMA
    assert graph["telemetry_class"] == "DERIVED_RELATIONSHIP"
    assert graph["financial_authority"] == "NONE"
    assert graph["compliance_authority"] == "NONE"
    assert graph["permitted_effect"] == "NONE"
    assert graph["production"] == "HOLD"

    # Zero binary floats anywhere in rea_pathway_graph
    def _assert_no_floats(obj: object) -> None:
        assert not isinstance(obj, float), f"Float found in rea_pathway_graph: {obj!r}"
        if isinstance(obj, dict):
            for v in obj.values():
                _assert_no_floats(v)
        elif isinstance(obj, list):
            for item in obj:
                _assert_no_floats(item)

    _assert_no_floats(graph)

    pools_by_id = {p["pool_id"]: p for p in graph["pools"]}
    assert pools_by_id["pool:audit:exposure_core"]["amount_usd"] == "18375.25"
    assert pools_by_id["pool:audit:receivable_chamber"]["amount_usd"] == "725.00"
    assert pools_by_id["pool:audit:receivable_chamber"]["detached_from_exposure_core"] is True
    assert pools_by_id["pool:audit:receivable:RM-8527"]["amount_usd"] == "725.00"
    assert pools_by_id["pool:audit:receivable:RM-8527"]["finding_exposure_usd"] == "0.00"
    assert "TPressureIronHub" in pools_by_id["pool:intake:equipment:IRON-1502-07"]["traits"]
    assert "TEmployeeHub" in pools_by_id["pool:intake:employee:00412"]["traits"]

    # All 5 canonical inhibitors observed across reactions with 64-char source_sha256 anchors
    observed_inhibitors: set[str] = set()
    stages: set[str] = set()
    for rxn in graph["reactions"]:
        assert rxn["from_pool_id"] in pools_by_id
        assert rxn["to_pool_id"] in pools_by_id
        assert len(rxn["source_sha256"]) == 64
        assert rxn["conserved"] is True
        stages.add(rxn["pathway_stage"])
        for inh in rxn["inhibitors"]:
            assert inh in REA_PATHWAY_INHIBITORS
            observed_inhibitors.add(inh)
    assert {"intake->audit", "audit->gate", "gate->surface"} <= stages
    assert set(REA_PATHWAY_INHIBITORS) == observed_inhibitors

    # Sealed packet summary preserves determinism & formula-injection neutralization
    pkt1 = attach_rea_pathway_graph_summary(
        build_reconstruction_packet("mesa_october", scene, include_markdown=True),
        scene,
    )
    pkt2 = attach_rea_pathway_graph_summary(
        build_reconstruction_packet("mesa_october", scene, include_markdown=True),
        scene,
    )
    assert pkt1 == pkt2
    assert pkt1["packet_sha256"] == pkt2["packet_sha256"]
    assert pkt1["rea_pathway_graph_summary"] == graph["summary"]
    assert pkt1["rea_pathway_graph_summary"]["pool_count"] == len(graph["pools"])
    assert pkt1["rea_pathway_graph_summary"]["reaction_count"] == len(graph["reactions"])
    assert pkt1["rea_pathway_graph_summary"]["inhibitor_count"] == sum(
        len(r["inhibitors"]) for r in graph["reactions"]
    )
    md = pkt1["markdown"]
    assert pkt1["packet_sha256"] in md
    assert "REA Pathways" in md
    assert "'=CMD" in md
    assert "<script>" not in md
    assert "123-45-6789" not in json.dumps(pkt1)
