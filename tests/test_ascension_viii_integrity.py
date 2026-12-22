"""Regression checks for the synthetic XLSX evidence boundary."""

import hashlib
from pathlib import Path
from unittest.mock import patch

import pytest
from test_ascension_vii_convergence import _grant, _patch_zip_xml

from aurex import dispater_assessment as audit
from aurex.database import list_evidence
from aurex.dispater_ingest import IngestError
from aurex.dispater_xlsx import extract_xlsx_reconcilable, inspect_xlsx_workbook
from aurex.emet import VerifierRegistration, VerifierRegistry


def test_digest_bound_to_received_bytes() -> None:
    raw = audit._read_xlsx_fixture()
    with pytest.raises(IngestError, match="digest"):
        inspect_xlsx_workbook(raw, "0" * 64)
    _, fields, intel = extract_xlsx_reconcilable(raw)
    expected = hashlib.sha256(raw).hexdigest()
    assert intel["source_sha256"] == expected
    assert {field["source_sha256"] for field in fields} == {expected}


def test_late_declaration_rejected_before_reader() -> None:
    raw = _patch_zip_xml(
        audit._read_xlsx_fixture(), "xl/workbook.xml", lambda b: b" " * 5000 + b"<!DOCTYPE x>" + b
    )
    with patch("aurex.dispater_xlsx.openpyxl.load_workbook") as reader:
        with pytest.raises(IngestError, match="unsafe XML"):
            inspect_xlsx_workbook(raw)
        reader.assert_not_called()


def test_disputed_calculation_cannot_commit(tmp_path: Path) -> None:
    db = str(tmp_path / "audit.db")
    registry = VerifierRegistry((VerifierRegistration("review-desk", audit.TENANT),))
    intel = inspect_xlsx_workbook(audit._read_xlsx_fixture())
    invoice = next(item for item in intel["formula_cells"] if item["sheet"] == "invoices")
    invoice["verified_calculation"] = "89.00"
    with patch.object(audit, "inspect_xlsx_workbook", return_value=intel):
        with pytest.raises(ValueError, match="COUNTERCALCULATION"):
            audit.assess_synthetic_xlsx(db, _grant(), registry)
    assert not list_evidence(db)


def test_projection_rechecks_financial_evidence(tmp_path: Path) -> None:
    import sqlite3
    from contextlib import closing

    from aurex.emet_store import EmetStoreError
    from aurex.relationships.explain import project_imperium_events

    db = str(tmp_path / "projection.db")
    with closing(sqlite3.connect(db)) as conn:
        assert project_imperium_events(db, audit.TENANT)["count"] == 0
        assert not conn.execute("SELECT name FROM sqlite_master").fetchall()
    registry = VerifierRegistry((VerifierRegistration("review-desk", audit.TENANT),))
    for assess in (audit.assess_synthetic, audit.assess_synthetic_xlsx):
        assess(db, _grant(), registry)
    assert project_imperium_events(db, audit.TENANT)["count"] == 2
    assert project_imperium_events(db, "other")["count"] == 0
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "UPDATE imperium_events SET payload_json=json_set(payload_json, '$.confirmed_recovery', '10.00')"
        )
    with pytest.raises(EmetStoreError, match="INCONSISTENT_EVENT"):
        project_imperium_events(db, audit.TENANT)
