"""Tests for locked in-memory DuckDB reconciliation against authorized synthetic fixtures."""

from __future__ import annotations

import pytest

from aurex.audit_duckdb_reconcile import (
    AUTHORIZED_FIXTURES,
    DUCKDB_SECURITY_CONFIG,
    DuckDBReconcileError,
    reconcile_fixture_with_duckdb,
    reject_arbitrary_sql,
    resolve_fixture_query_template,
    usd_to_cents,
)


def test_duckdb_reconciles_mesa_october_exact_cents() -> None:
    res = reconcile_fixture_with_duckdb(
        "mesa_october",
        query_id="fixture_by_exposure_class_v1",
        run_security_probes=True,
    )
    assert res["upstream_executed"] is True
    assert res["reconciled"] is True
    assert res["reconciliation_status"] == "RECONCILED_EXACT_CENTS"
    assert res["configuration_locked"] is True
    assert res["security_config"] == DUCKDB_SECURITY_CONFIG
    assert res["duckdb_finding_count"] == 9
    assert res["duckdb_total_usd"] == "19100.25"
    assert res["decimal_reference_usd"] == "19100.25"
    assert res["fixture_reported_usd"] == "19100.25"
    assert res["by_exposure_class_match"] is True
    assert res["confirmed_recovery_usd"] == "0.00"
    assert res["financial_authority"] == "NONE"
    assert res["fixture_sha256"] == AUTHORIZED_FIXTURES["mesa_october"]["expected_sha256"]
    assert len(res["security_probes"]) == 6
    assert all(p["rejected"] is True for p in res["security_probes"])


def test_duckdb_reconciles_mesa_revised_and_nonzero_template() -> None:
    tot = reconcile_fixture_with_duckdb("mesa_revised", query_id="fixture_totals_v1")
    assert tot["reconciled"] is True
    assert tot["duckdb_total_cents"] == tot["decimal_reference_cents"] == tot["fixture_reported_cents"]
    assert tot["confirmed_recovery_usd"] == "0.00"
    assert tot["financial_authority"] == "NONE"

    nz = reconcile_fixture_with_duckdb("mesa_october", query_id="fixture_nonzero_findings_v1")
    assert nz["reconciled"] is True
    assert all(r["exposure_cents"] > 0 for r in nz["rows"])


def test_duckdb_rejects_arbitrary_sql_unauthorized_fixture_and_floats() -> None:
    with pytest.raises(DuckDBReconcileError, match="UNKNOWN_QUERY_TEMPLATE_ID"):
        resolve_fixture_query_template("drop_table_v1")
    with pytest.raises(DuckDBReconcileError, match="ARBITRARY_SQL_REJECTED"):
        reject_arbitrary_sql("SELECT * FROM read_csv_auto('/etc/passwd')")
    with pytest.raises(DuckDBReconcileError, match="ARBITRARY_SQL_REJECTED"):
        reject_arbitrary_sql("SELECT * FROM dispater_findings")
    with pytest.raises(DuckDBReconcileError, match="UNAUTHORIZED_FIXTURE"):
        reconcile_fixture_with_duckdb("customer_live_prod")
    with pytest.raises(DuckDBReconcileError, match="INVALID_USD_TYPE"):
        usd_to_cents(12.34)
    with pytest.raises(DuckDBReconcileError, match="INVALID_USD_TYPE"):
        usd_to_cents(True)
    with pytest.raises(DuckDBReconcileError, match="INVALID_USD_FORMAT"):
        usd_to_cents("12.3")
