"""OPERATION SEAL & DELIVERABLE (V25) — CFO Audit Packet & Offline Ed25519 Trust CLI tests.

Runnable directly with stdlib Python:
    python3 -W always tests/test_seal_v25.py
And discoverable by pytest on host .venv-med:
    pytest -q tests/test_seal_v25.py

NON-DELEGABLE INVARIANTS:
- Layers: intake, audit, gate, surface. Product: DISPATER.
- Zero external URLs / fonts / scripts / network calls in standalone HTML.
- CSV formula injection (=, +, -, @, \\t, \\r, incl. after leading whitespace) blocked/neutralized.
- Applicable SARIF ONLY for static-analysis-matching findings.
- Ed25519 signature verification MUST NOT unlock MNEMOSYNE Tier-2 memory or financial authority.
- aurex/ remains strictly at 172/172 modules (docs/AUREX_APPROVED_MODULE_MANIFEST.json unchanged).
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aurex.audit_duckdb_reconcile import run_business_forensic_rea  # noqa: E402
from aurex.audit_oss_capabilities import (  # noqa: E402
    build_canonical_receipt_manifest,
    verify_signed_receipt_manifest,
)
from aurex.audit_sarif import validate_sarif_document  # noqa: E402
from aurex.audit_self_rea_scanner import verify_approved_module_manifest  # noqa: E402
from aurex.intake_reconstruction import canonical_digest, sha256_bytes  # noqa: E402
from aurex.surface_visual_projection import verify_mnemosyne_tier2_record  # noqa: E402
from scripts.ed25519_trust_cli import (  # noqa: E402
    EXIT_AUTHENTICITY_HOLD,
    EXIT_CRYPTO_UNAVAILABLE,
    EXIT_DISPUTED,
    EXIT_OK,
    REVOCATION_LIST_SCHEMA,
    TRUST_POLICY_SCHEMA,
    load_and_validate_trust_policy,
    load_revocation_list,
    main as trust_cli_main,
)
from scripts.export_cfo_audit_packet import (  # noqa: E402
    CFO_PACKET_SCHEMA,
    DEFAULT_PACKET_SCOPE,
    export_cfo_audit_packet,
)

_DUMMY_PUB_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MCowBQYDK2VwAyEA11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=\n"
    "-----END PUBLIC KEY-----\n"
)


def _assert_raises(exc_type: type[BaseException], fn: Any, *args: Any, match: str = "", **kwargs: Any) -> BaseException:
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        if match and match not in str(exc):
            raise AssertionError(f"Expected {match!r} in {str(exc)!r}") from exc
        return exc
    raise AssertionError(f"Expected {exc_type.__name__} to be raised")


def _sample_dirty_records(tenant_id: str = "TENANT-SEAL-V25") -> dict[str, Any]:
    return {
        "cost_centers": ["CC-100"],
        "dispatches": [
            {
                "dispatch_id": "DSP-ORPHAN-1",
                "tenant_id": tenant_id,
                "well_id": "WELL-01",
                "crew_id": "CREW-01",
                "equipment_id": "EQ-01",
                "vendor_name": "=CMD|' /C calc'!A0",
                "service_code": "PUMP-2500",
                "cost_center": "CC-SHADOW-9",
                "dispatch_date": "2026-10-01",
                "mobilization_amount_usd": "350.00",
            },
        ],
        "tickets": [
            {
                "ticket_id": "TK-1001",
                "tenant_id": tenant_id,
                "well_id": "WELL-01",
                "crew_id": "CREW-01",
                "equipment_id": "EQ-10",
                "vendor_name": "Iron Bend Rentals LLC",
                "service_code": "PUMP-2500",
                "cost_center": "CC-100",
                "service_date": "2026-10-02",
                "billable_hours": "10.00",
                "standby_hours": "0.00",
                "rate_usd": "200.00",
                "total_amount_usd": "2000.00",
                "status": "ACTIVE",
            },
            {
                "ticket_id": "TK-1002",
                "tenant_id": tenant_id,
                "well_id": "WELL-01",
                "crew_id": "CREW-01",
                "equipment_id": "EQ-11",
                "vendor_name": "  iron bend rental, inc. ",
                "service_code": "PUMP-2500",
                "cost_center": "CC-SHADOW-9",
                "service_date": "2026-10-03",
                "billable_hours": "5.00",
                "standby_hours": "0.00",
                "rate_usd": "200.00",
                "total_amount_usd": "1000.00",
                "status": "ACTIVE",
            },
            {
                "ticket_id": "<script>alert(1)</script>",
                "tenant_id": tenant_id,
                "well_id": "WELL-XSS",
                "crew_id": "CREW-01",
                "equipment_id": "EQ-12",
                "vendor_name": "@SUM(A1:A2)",
                "service_code": "VAC-130",
                "cost_center": "CC-100",
                "service_date": "2026-10-04",
                "total_amount_usd": "UNKNOWN",
            },
        ],
        "approvals": [],
        "invoices": [
            {
                "invoice_id": "+1+1",
                "tenant_id": tenant_id,
                "ticket_id": "TK-1001",
                "vendor_name": "Iron Bend Rentals LLC",
                "invoice_date": "2026-10-05",
                "amount_usd": "2000.00",
                "cost_center": "CC-100",
                "currency": "USD",
            },
            {
                "invoice_id": "-2+3",
                "tenant_id": tenant_id,
                "ticket_id": "TK-MISSING",
                "vendor_name": "\t=1+1",
                "invoice_date": "2026-10-06",
                "amount_usd": "125.00",
                "cost_center": "CC-100",
                "currency": "USD",
            },
            {
                "invoice_id": "\r=HYPERLINK('x')",
                "tenant_id": tenant_id,
                "ticket_id": "TK-MISSING-2",
                "vendor_name": "   =1+2",
                "invoice_date": "2026-10-07",
                "amount_usd": "250.00",
                "cost_center": "CC-100",
                "currency": "USD",
            },
        ],
        "payments": [
            {
                "payment_id": "PAY-CREDIT-1",
                "tenant_id": tenant_id,
                "invoice_id": "INV-NOPE",
                "vendor_name": "Clean Vendor",
                "payment_date": "2026-10-08",
                "amount_usd": "-450.00",
            },
        ],
        "rate_cards": [],
    }


def _run_trust_cli(args: list[str]) -> tuple[int, dict[str, Any]]:
    buf = io.StringIO()
    old_stdout = sys.stdout
    try:
        sys.stdout = buf
        code = trust_cli_main(args)
    finally:
        sys.stdout = old_stdout
    payload = json.loads(buf.getvalue().strip())
    return code, payload


def test_v25_cfo_audit_packet_offline_html_csv_formula_sarif_and_manifest() -> None:
    report = run_business_forensic_rea(_sample_dirty_records(), tenant_id="TENANT-SEAL-V25")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        out_block = tmp / "packet_block"
        manifest = export_cfo_audit_packet(
            report,
            out_dir=out_block,
            formula_mode="block",
            issued_at_utc="2026-12-24T00:00:00Z",
            expires_at_utc="2027-03-24T00:00:00Z",
            version=1,
        )
        assert manifest["schema"] == CFO_PACKET_SCHEMA
        assert manifest["financial_authority"] == "NONE"
        assert manifest["compliance_authority"] == "NONE"
        assert manifest["permitted_effect"] == "NONE"
        assert manifest["confirmed_recovery_usd"] == "0.00"
        assert manifest["mnemosyne_tier2_unlocked"] is False
        assert manifest["governance_locks"]["PRODUCTION"] == "HOLD"
        assert manifest["authenticity_status"] == "AUTHENTICITY_HOLD"
        assert manifest["offline_html_external_urls"] == 0

        # Self-hash integrity of source_manifest.json
        sm_raw = json.loads((out_block / "source_manifest.json").read_text(encoding="utf-8"))
        sm_core = {k: v for k, v in sm_raw.items() if k != "source_manifest_sha256"}
        assert canonical_digest(sm_core) == sm_raw["source_manifest_sha256"]

        # Verify every artifact SHA-256 matches actual file bytes
        for art in sm_raw["artifacts"]:
            fpath = out_block / art["path"]
            assert fpath.is_file()
            assert sha256_bytes(fpath.read_bytes()) == art["sha256"]

        # 1. Offline HTML checks: ZERO external URLs, fonts, scripts, or network tags; XSS escaped
        html_text = (out_block / "executive_summary.html").read_text(encoding="utf-8")
        assert re.search(r"(?i)(?:https?://|ftp://|ws://|wss://|//(?=[A-Za-z0-9\-]+\.))", html_text) is None
        assert "<script" not in html_text.lower()
        assert "<link" not in html_text.lower()
        assert "<img" not in html_text.lower()
        assert "@import" not in html_text.lower()
        assert "url(" not in html_text.lower()
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text
        assert "FINANCIAL_AUTHORITY=NONE" in html_text
        assert "PRODUCTION=HOLD" in html_text
        assert "MNEMOSYNE_TIER2=LOCKED" in html_text

        # 2. CSV formula injection checks (block mode)
        csv_text = (out_block / "findings.csv").read_text(encoding="utf-8")
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        assert len(rows) > 0
        assert sm_raw["csv_safety"]["blocked_formula_cell_count"] >= 5
        for r in rows:
            for col, val in r.items():
                if not val:
                    continue
                if col == "amount_usd" and re.fullmatch(r"-?[0-9]+\.[0-9]{2}", val):
                    continue
                assert val[0] not in ("=", "+", "-", "@", "\t", "\r"), f"Unsafe CSV cell {col}={val!r}"
                stripped = val.lstrip(" \t\r\n")
                if stripped:
                    assert stripped[0] not in ("=", "+", "-", "@"), f"Unsafe leading-ws CSV cell {col}={val!r}"
        # Legitimate negative credit preserved in declared numeric column
        assert any(r["subject_id"] == "PAY-CREDIT-1" and r["amount_usd"] == "-450.00" for r in rows)

        # 3. CSV neutralize mode preserves values prefixed with single quote
        out_neut = tmp / "packet_neutralize"
        man_neut = export_cfo_audit_packet(
            report,
            out_dir=out_neut,
            formula_mode="neutralize",
            issued_at_utc="2026-12-24T00:00:00Z",
            expires_at_utc="2027-03-24T00:00:00Z",
        )
        assert man_neut["csv_safety"]["neutralized_formula_cell_count"] >= 5
        assert man_neut["csv_safety"]["blocked_formula_cell_count"] == 0
        neut_rows = list(csv.DictReader(io.StringIO((out_neut / "findings.csv").read_text(encoding="utf-8"))))
        assert any(r["formula_safety_status"] == "FORMULA_INJECTION_NEUTRALIZED" for r in neut_rows)
        assert any(r["subject_id"].startswith("'+1+1") for r in neut_rows)

        # 4. Applicable SARIF 2.1.0 checks: static-analysis semantics ONLY
        sarif_path = out_block / "audit_findings.sarif"
        assert sarif_path.is_file()
        sarif_doc = json.loads(sarif_path.read_text(encoding="utf-8"))
        has_jsonschema = importlib.util.find_spec("jsonschema") is not None
        val_res = validate_sarif_document(sarif_doc, verify_pinned_schema=has_jsonschema)
        assert val_res["valid"] is True
        expected_val_status = (
            "VALIDATED_OASIS_SCHEMA" if has_jsonschema else "SEMANTIC_ONLY_JSONSCHEMA_UNAVAILABLE"
        )
        assert sm_raw["sarif"]["schema_validation_status"] == expected_val_status
        assert sm_raw["sarif"]["excluded_financial_finding_count"] > 0

        allowed_sarif_rules = {"REA-SCOPE-002", "GATE-COLL-007", "GATE-AUTH-004", "REA-INF-003"}
        results = sarif_doc["runs"][0]["results"]
        assert len(results) >= 3
        for res in results:
            assert res["ruleId"] in allowed_sarif_rules
            assert res["properties"]["confirmedVulnerability"] is False
            assert res["properties"]["financialAuthority"] == "NONE"
            assert res["properties"]["independentAcceptance"] == "HOLD"
            if res["properties"]["observationClass"] in {"INFERRED_RELATION", "CANDIDATE_HYPOTHESIS", "MISSING_EVIDENCE", "HOLD"}:
                assert res["level"] != "error"

        # 5. Embedded receipt manifest passes canonical hash check & stays AUTHENTICITY_HOLD without external key
        rm = sm_raw["receipt_manifest"]
        hold_res = verify_signed_receipt_manifest(
            rm,
            actual_payload_bytes=(out_block / "forensic_report.json").read_bytes(),
        )
        assert hold_res["verified"] is False
        assert hold_res["authenticity_status"] == "AUTHENTICITY_HOLD"
        assert hold_res["independent_acceptance"] == "HOLD"

        # 6. Symlink output directory refused fail-closed
        real_dir = tmp / "real_out"
        real_dir.mkdir()
        sym_dir = tmp / "sym_out"
        sym_dir.symlink_to(real_dir)
        _assert_raises(ValueError, export_cfo_audit_packet, report, out_dir=sym_dir, match="UNSAFE_OUTPUT_PATH")

        # 7. CLI invocation works directly
        out_cli = tmp / "packet_cli"
        rep_path = tmp / "report.json"
        rep_path.write_text(json.dumps(report), encoding="utf-8")
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "export_cfo_audit_packet.py"),
                "--report-json",
                str(rep_path),
                "--out-dir",
                str(out_cli),
                "--issued-at-utc",
                "2026-12-24T00:00:00Z",
                "--expires-at-utc",
                "2027-03-24T00:00:00Z",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        cli_out = json.loads(proc.stdout.strip())
        assert cli_out["ok"] is True
        assert cli_out["financial_authority"] == "NONE"
        assert cli_out["mnemosyne_tier2_unlocked"] is False
        assert cli_out["production"] == "HOLD"


def test_v25_trust_cli_policy_revocation_and_negative_controls() -> None:
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        payload = tmp / "forensic_report.json"
        payload.write_bytes(b'{"schema":"test","amount":"100.00"}\n')
        payload_bytes = payload.read_bytes()

        manifest = build_canonical_receipt_manifest(
            subject_id="cfo-audit-packet:TENANT-TEST",
            version=2,
            payload_sha256=sha256_bytes(payload_bytes),
            scope=DEFAULT_PACKET_SCOPE,
            issued_at_utc="2026-12-24T00:00:00Z",
            expires_at_utc="2027-03-24T00:00:00Z",
        )
        manifest_path = tmp / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        policy = {
            "schema": TRUST_POLICY_SCHEMA,
            "trusted_identities": {
                "key-active": {
                    "public_key_pem": _DUMMY_PUB_PEM,
                    "revoked": False,
                    "scopes": [DEFAULT_PACKET_SCOPE],
                    "not_before_utc": "2026-01-01T00:00:00Z",
                    "expires_at_utc": "2028-01-01T00:00:00Z",
                },
                "key-revoked-inline": {
                    "public_key_pem": _DUMMY_PUB_PEM,
                    "revoked": True,
                    "scopes": [DEFAULT_PACKET_SCOPE],
                },
            },
        }
        policy_path = tmp / "trust_policy.json"
        policy_path.write_text(json.dumps(policy), encoding="utf-8")

        rev_list = {
            "schema": REVOCATION_LIST_SCHEMA,
            "revoked_key_ids": ["key-active"],
        }
        rev_path = tmp / "revocation_list.json"
        rev_path.write_text(json.dumps(rev_list), encoding="utf-8")

        # 1. Policy validation positive & negative
        code, res = _run_trust_cli(["check-policy", "--trust-policy", str(policy_path), "--now-utc", "2026-12-24T00:00:00Z"])
        assert code == EXIT_OK and res["active_count"] == 1 and res["revoked_count"] == 1
        assert res["mnemosyne_tier2_unlocked"] is False and res["financial_authority"] == "NONE"

        _assert_raises(ValueError, load_and_validate_trust_policy, {"schema": "bad"}, match="INVALID_TRUST_POLICY_SCHEMA")
        _assert_raises(ValueError, load_revocation_list, {"schema": "bad"}, match="INVALID_REVOCATION_LIST_SCHEMA")

        # 2. Revocation checks: active, inline-revoked, detached-revoked, unknown
        code, res = _run_trust_cli(["check-revocation", "--trust-policy", str(policy_path), "--key-id", "key-active"])
        assert code == EXIT_OK and res["status"] == "SIGNER_NOT_REVOKED"

        code, res = _run_trust_cli(["check-revocation", "--trust-policy", str(policy_path), "--key-id", "key-revoked-inline"])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_SIGNER_REVOKED"

        code, res = _run_trust_cli([
            "check-revocation",
            "--trust-policy", str(policy_path),
            "--revocation-list", str(rev_path),
            "--key-id", "key-active",
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_SIGNER_REVOKED"

        code, res = _run_trust_cli(["check-revocation", "--trust-policy", str(policy_path), "--key-id", "key-unknown"])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_SIGNER_IDENTITY"

        # 3. Verify without trust material -> AUTHENTICITY_HOLD (exit 3), never verified
        code, res = _run_trust_cli(["verify", "--manifest", str(manifest_path), "--payload", str(payload)])
        assert code == EXIT_AUTHENTICITY_HOLD and res["verified"] is False
        assert res["status"] == "AUTHENTICITY_HOLD"
        assert res["mnemosyne_tier2_unlocked"] is False and res["financial_authority"] == "NONE"

        # 4. Tampered payload / manifest / rollback / scope / revoked / untrusted all fail closed
        bad_payload = tmp / "bad_payload.json"
        bad_payload.write_bytes(b'{"schema":"test","amount":"999.99"}\n')
        sig_dummy = tmp / "dummy.sig"
        sig_dummy.write_bytes(b"\x00" * 64)

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(bad_payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-active",
            "--trust-policy", str(policy_path),
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_RECEIPT_PAYLOAD"

        tampered_manifest = dict(manifest, subject_id="cfo-audit-packet:TAMPERED")
        tampered_path = tmp / "tampered_manifest.json"
        tampered_path.write_text(json.dumps(tampered_manifest), encoding="utf-8")
        code, res = _run_trust_cli([
            "verify", "--manifest", str(tampered_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-active",
            "--trust-policy", str(policy_path),
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_RECEIPT_MANIFEST"

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-active",
            "--trust-policy", str(policy_path), "--min-trusted-version", "3",
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_RECEIPT_ROLLBACK"

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-active",
            "--trust-policy", str(policy_path), "--required-scope", "wrong.scope.v1",
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_RECEIPT_SCOPE"

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-unknown",
            "--trust-policy", str(policy_path),
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_SIGNER_IDENTITY"

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-revoked-inline",
            "--trust-policy", str(policy_path),
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_SIGNER_REVOKED"

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-active",
            "--trust-policy", str(policy_path), "--revocation-list", str(rev_path),
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_SIGNER_REVOKED"

        code, res = _run_trust_cli([
            "verify", "--manifest", str(manifest_path), "--payload", str(payload),
            "--signature", str(sig_dummy), "--signer-key-id", "key-active",
            "--trust-policy", str(policy_path), "--now-utc", "2027-06-01T00:00:00Z",
        ])
        assert code == EXIT_DISPUTED and res["status"] == "DISPUTED_RECEIPT_EXPIRED"

        # 5. Private key write inside aurex/ or vendor/ is strictly refused
        has_crypto = importlib.util.find_spec("cryptography") is not None
        if has_crypto:
            code, res = _run_trust_cli([
                "keygen",
                "--key-id", "bad-loc",
                "--private-key-out", str(ROOT / "aurex" / "_forbidden_tmp.pem"),
                "--public-key-out", str(tmp / "bad_pub.pem"),
            ])
            assert code == EXIT_DISPUTED and res["status"] == "UNSAFE_PRIVATE_KEY_LOCATION"
        else:
            # Verify honest fail-closed CRYPTOGRAPHY_UNAVAILABLE status in stdlib-only sandbox
            code, res = _run_trust_cli([
                "keygen",
                "--key-id", "sandbox-key",
                "--private-key-out", str(tmp / "k.pem"),
                "--public-key-out", str(tmp / "k.pub.pem"),
            ])
            assert code == EXIT_CRYPTO_UNAVAILABLE and res["status"] == "CRYPTOGRAPHY_UNAVAILABLE"
            code, res = _run_trust_cli([
                "verify", "--manifest", str(manifest_path), "--payload", str(payload),
                "--signature", str(sig_dummy), "--signer-key-id", "key-active",
                "--trust-policy", str(policy_path), "--now-utc", "2026-12-24T00:00:00Z",
            ])
            assert code == EXIT_CRYPTO_UNAVAILABLE and res["status"] == "CRYPTOGRAPHY_UNAVAILABLE"
            assert res["verified"] is False and res["mnemosyne_tier2_unlocked"] is False
            print("SEAL_V25_ED25519_RUNTIME=UNAVAILABLE_ON_SANDBOX")


def test_v25_ed25519_live_roundtrip_and_non_escalation() -> None:
    if importlib.util.find_spec("cryptography") is None:
        # Never claim cryptographic pass when runtime is absent.
        # Still confirm MNEMOSYNE Tier-2 stays locked without a trust verifier.
        ok, reason = verify_mnemosyne_tier2_record({"schema": "valexii.gate.signed_receipt_manifest.v1"})
        assert ok is False and reason == "INVALID_SCHEMA"
        print("SEAL_V25_LIVE_ED25519_ROUNDTRIP=SKIPPED_CRYPTOGRAPHY_UNAVAILABLE")
        return

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        priv_path = tmp / "signer.pem"
        pub_path = tmp / "signer.pub.pem"
        code, kg = _run_trust_cli([
            "keygen",
            "--key-id", "ext-cfo-key-1",
            "--private-key-out", str(priv_path),
            "--public-key-out", str(pub_path),
        ])
        assert code == EXIT_OK and kg["status"] == "KEYPAIR_GENERATED"
        assert (priv_path.stat().st_mode & 0o777) == 0o600
        assert kg["mnemosyne_tier2_unlocked"] is False
        assert kg["financial_authority"] == "NONE"

        # Export a real CFO packet and sign its embedded receipt_manifest
        report = run_business_forensic_rea(_sample_dirty_records(), tenant_id="TENANT-SEAL-V25")
        packet_dir = tmp / "packet"
        export_cfo_audit_packet(
            report,
            out_dir=packet_dir,
            issued_at_utc="2026-12-24T00:00:00Z",
            expires_at_utc="2027-03-24T00:00:00Z",
            version=1,
        )
        sig_path = tmp / "packet.sig"
        manifest_out = tmp / "signed_receipt_manifest.json"
        code, sg = _run_trust_cli([
            "sign",
            "--private-key", str(priv_path),
            "--key-id", "ext-cfo-key-1",
            "--manifest-in", str(packet_dir / "source_manifest.json"),
            "--manifest-out", str(manifest_out),
            "--sig-out", str(sig_path),
        ])
        assert code == EXIT_OK and sg["signature_bytes"] == 64

        policy_path = tmp / "policy.json"
        policy_path.write_text(json.dumps({
            "schema": TRUST_POLICY_SCHEMA,
            "trusted_identities": {
                "ext-cfo-key-1": {
                    "public_key_pem": pub_path.read_text(encoding="utf-8"),
                    "revoked": False,
                    "scopes": [DEFAULT_PACKET_SCOPE],
                    "not_before_utc": "2026-01-01T00:00:00Z",
                    "expires_at_utc": "2028-01-01T00:00:00Z",
                }
            },
        }), encoding="utf-8")

        # Positive verify: cryptographic check passes, authority/Tier-2/PRODUCTION stay strictly LOCKED
        code, vf = _run_trust_cli([
            "verify",
            "--manifest", str(manifest_out),
            "--payload", str(packet_dir / "forensic_report.json"),
            "--signature", str(sig_path),
            "--signer-key-id", "ext-cfo-key-1",
            "--trust-policy", str(policy_path),
            "--required-scope", DEFAULT_PACKET_SCOPE,
            "--now-utc", "2026-12-24T12:00:00Z",
        ])
        assert code == EXIT_OK and vf["verified"] is True
        assert vf["algorithm"] == "Ed25519"
        assert vf["mnemosyne_tier2_unlocked"] is False
        assert vf["financial_authority"] == "NONE"
        assert vf["compliance_authority"] == "NONE"
        assert vf["permitted_effect"] == "NONE"
        assert vf["production"] == "HOLD"
        assert vf["independent_acceptance"] == "HOLD"

        # A valid signed receipt manifest MUST NOT satisfy MNEMOSYNE Tier-2 record contract
        signed_manifest = json.loads(manifest_out.read_text(encoding="utf-8"))
        ok_t2, reason_t2 = verify_mnemosyne_tier2_record(signed_manifest)
        assert ok_t2 is False and reason_t2 == "INVALID_SCHEMA"

        # Negative: single-bit tampered signature rejected fail-closed
        tampered_sig = bytearray(sig_path.read_bytes())
        tampered_sig[0] ^= 0x01
        bad_sig_path = tmp / "packet.bad.sig"
        bad_sig_path.write_bytes(bytes(tampered_sig))
        code, vf_bad = _run_trust_cli([
            "verify",
            "--manifest", str(manifest_out),
            "--payload", str(packet_dir / "forensic_report.json"),
            "--signature", str(bad_sig_path),
            "--signer-key-id", "ext-cfo-key-1",
            "--trust-policy", str(policy_path),
            "--now-utc", "2026-12-24T12:00:00Z",
        ])
        assert code == EXIT_DISPUTED and vf_bad["status"] == "DISPUTED_RECEIPT_SIGNATURE"
        assert vf_bad["verified"] is False

        # Negative: revoked key rejected even with valid cryptographic signature
        rev_path = tmp / "revoked.json"
        rev_path.write_text(json.dumps({
            "schema": REVOCATION_LIST_SCHEMA,
            "revoked_key_ids": ["ext-cfo-key-1"],
        }), encoding="utf-8")
        code, vf_rev = _run_trust_cli([
            "verify",
            "--manifest", str(manifest_out),
            "--payload", str(packet_dir / "forensic_report.json"),
            "--signature", str(sig_path),
            "--signer-key-id", "ext-cfo-key-1",
            "--trust-policy", str(policy_path),
            "--revocation-list", str(rev_path),
            "--now-utc", "2026-12-24T12:00:00Z",
        ])
        assert code == EXIT_DISPUTED and vf_rev["status"] == "DISPUTED_SIGNER_REVOKED"
        print("SEAL_V25_LIVE_ED25519_ROUNDTRIP=PASS")


def test_v25_module_manifest_locked_at_172() -> None:
    mres = verify_approved_module_manifest(ROOT)
    assert mres["ok"] is True, f"Manifest drift detected: {mres}"
    assert mres["discovered_count"] == mres["expected_count"] == 172
    assert mres["unexpected_paths"] == []
    assert mres["missing_paths"] == []
    assert mres["symlink_paths"] == []
    assert mres["vendor_paths"] == []


def _run_all() -> int:
    tests = [obj for name, obj in list(globals().items()) if name.startswith("test_") and callable(obj)]
    passed = 0
    for fn in tests:
        t0 = time.perf_counter()
        fn()
        dt = time.perf_counter() - t0
        print(f"PASS {fn.__name__} ({dt:.3f}s)")
        passed += 1
    print(f"ALL {passed}/{len(tests)} V25 SEAL TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(_run_all())
