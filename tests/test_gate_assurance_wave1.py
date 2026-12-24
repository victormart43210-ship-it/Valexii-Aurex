"""Track A Wave I defensive assurance tests (A1 OSS-CRS, A2 SARIF, A3 8-scenario matrix, A4 Ed25519)."""

from __future__ import annotations

import copy
import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from aurex.audit_assurance_registry import (
    OSS_CRS_PINNED_COMMIT,
    REUSE_CATEGORIES,
    build_assurance_control_matrix,
)
from aurex.audit_oss_capabilities import (
    build_canonical_receipt_manifest,
    validate_duckdb_query,
    verify_signed_receipt_manifest,
)
from aurex.audit_sarif import (
    PINNED_SARIF_SCHEMA_SHA256,
    EngineeringFinding,
    SarifValidationError,
    build_findings_from_scoped_self_rea,
    export_sarif_document,
    load_pinned_sarif_schema,
    parse_sarif_findings,
    validate_sarif_document,
)
from aurex.audit_self_rea_scanner import SelfREAResourceBudget, SelfREAScanError
from aurex.gate_quota_continuity import (
    ArtifactDedupIndex,
    ContinuityError,
    EngineeringCombinationMode,
    ExecutorHandoffEnvelope,
    HandoffProposal,
    TaskContinuationLedger,
    build_executor_handoff_envelope,
    enforce_reserved_env_policy,
    plan_engineering_combination,
    probe_local_executor_availability,
    summarize_shared_inference_budget,
    verify_executor_handoff_envelope,
)
from aurex.surface_otel import (
    LocalOTelCollector,
    OTelGovernanceError,
    load_otel_projection,
    validate_typed_otel_attributes,
    write_otel_projection,
)
from aurex.workflows.budget import BudgetDenied, BudgetGuard

ROOT = Path(__file__).resolve().parents[1]


def _make_ephemeral_ed25519_pair() -> tuple[Ed25519PrivateKey, bytes]:
    """Isolated in-memory synthetic test key ONLY (never persisted, never production)."""
    priv = Ed25519PrivateKey.generate()
    pub_pem = priv.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    return priv, pub_pem


# --- A1: OSS-CRS assimilation guards ---


def test_a1_reserved_env_policy_blocks_untrusted_override() -> None:
    res = enforce_reserved_env_policy(
        phase="run",
        scope="dispater",
        base_env={"PRODUCTION": "HOLD", "PAID_FALLBACK": "OFF"},
        user_env={
            "PRODUCTION": "RELEASE",
            "PAID_FALLBACK": "ON",
            "VALEXII_SECRET_OVERRIDE": "evil",
            "SAFE_USER_FLAG": "1",
        },
        system_env={"PRODUCTION": "HOLD", "VALEXII_MODE": "ADVISORY"},
    )
    assert res["effective_env"]["PRODUCTION"] == "HOLD"
    assert res["effective_env"]["PAID_FALLBACK"] == "OFF"
    assert res["effective_env"]["VALEXII_MODE"] == "ADVISORY"
    assert "VALEXII_SECRET_OVERRIDE" not in res["effective_env"]
    assert res["effective_env"]["SAFE_USER_FLAG"] == "1"
    assert any("ENV001" in w for w in res["warnings"])
    assert any("ENV002" in w for w in res["warnings"])


def test_a1_artifact_dedup_and_shared_budget_accounting() -> None:
    idx = ArtifactDedupIndex()
    digest = hashlib.sha256(b"synthetic-finding-payload").hexdigest()
    first = idx.register(kind="sarif", payload_sha256=digest, source_executor="exec_a", artifact_ref="ref-1")
    second = idx.register(kind="sarif", payload_sha256=digest, source_executor="exec_b", artifact_ref="ref-2")
    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["original_executor"] == "exec_a"
    assert idx.stats() == {"unique_artifacts": 1, "sarif": 1}

    g1 = BudgetGuard(limit_usd=Decimal("0.00"))
    g2 = BudgetGuard(limit_usd=Decimal("0.00"))
    summary = summarize_shared_inference_budget({"exec_a": g1, "exec_b": g2})
    assert summary["paid_fallback"] == "OFF"
    assert summary["financial_authority"] == "NONE"
    assert summary["totals"]["limit_usd"] == "0.00"
    with pytest.raises(ContinuityError, match="PAID_FALLBACK_FORBIDDEN"):
        summarize_shared_inference_budget({"exec_a": g1}, paid_fallback="ON")


# --- A2: SARIF 2.1.0 export, OASIS schema validation, round-trip, rejection ---


def test_a2_sarif_export_validates_against_pinned_oasis_schema_and_roundtrips() -> None:
    schema = load_pinned_sarif_schema()
    assert schema.get("title", "").lower().startswith("static analysis results")
    art_sha = hashlib.sha256(Path(ROOT / "aurex/audit_sarif.py").read_bytes()).hexdigest()
    findings = [
        EngineeringFinding(
            rule_id="REA-STRUCT-001",
            message="Synthetic unresolved internal import observed in fixture.",
            level="note",
            observation_class="OBSERVED_ARTIFACT",
            qualification_state="ADVISORY_FINDING",
            artifact_uri="aurex/audit_sarif.py",
            start_line=10,
            end_line=12,
            artifact_sha256=art_sha,
            evidence_refs=("evidence:synthetic-001",),
            function_name="export_sarif_document",
        ),
        EngineeringFinding(
            rule_id="AUDIT-HYP-006",
            message="Candidate hypothesis awaiting external review.",
            level="note",
            observation_class="CANDIDATE_HYPOTHESIS",
            qualification_state="UNQUALIFIED_HYPOTHESIS",
            artifact_uri="aurex/audit_sarif.py",
            start_line=20,
            artifact_sha256=art_sha,
            evidence_refs=("evidence:synthetic-002",),
        ),
    ]
    doc = export_sarif_document(findings)
    check = validate_sarif_document(doc)
    assert check["valid"] is True
    assert check["schema_validated"] is True
    assert check["pinned_schema_sha256"] == PINNED_SARIF_SCHEMA_SHA256
    assert doc["runs"][0]["properties"]["confirmedVulnerabilityCount"] == 0
    assert doc["runs"][0]["properties"]["observedCount"] == 1
    assert doc["runs"][0]["properties"]["inferredCount"] == 1

    roundtrip = parse_sarif_findings(doc)
    assert len(roundtrip) == 2
    assert {f.rule_id for f in roundtrip} == {"REA-STRUCT-001", "AUDIT-HYP-006"}
    assert all(f.artifact_sha256 == art_sha for f in roundtrip)

    # Duplicate finding deduplicated deterministically
    doc_dup = export_sarif_document(findings + [findings[0]])
    assert len(doc_dup["runs"][0]["results"]) == 2


def test_a2_sarif_rejects_malformed_and_hypothesis_promotion(tmp_path: Path) -> None:
    # Unqualified hypothesis promoted to error must fail closed
    bad_hyp = EngineeringFinding(
        rule_id="AUDIT-HYP-006",
        message="Unqualified guess.",
        level="error",
        observation_class="CANDIDATE_HYPOTHESIS",
        qualification_state="UNQUALIFIED_HYPOTHESIS",
        artifact_uri="aurex/audit_sarif.py",
        start_line=1,
    )
    with pytest.raises(SarifValidationError, match="HYPOTHESIS_PROMOTION_FORBIDDEN"):
        export_sarif_document([bad_hyp])

    # Unqualified hypothesis marked CONFIRMED_OBSERVED must fail closed
    bad_conf = EngineeringFinding(
        rule_id="REA-INF-003",
        message="Heuristic relation.",
        level="note",
        observation_class="INFERRED_RELATION",
        qualification_state="CONFIRMED_OBSERVED",
        artifact_uri="aurex/audit_sarif.py",
        start_line=1,
    )
    with pytest.raises(SarifValidationError, match="HYPOTHESIS_PROMOTION_FORBIDDEN"):
        export_sarif_document([bad_conf])

    # Path traversal URI rejected
    bad_uri = EngineeringFinding(
        rule_id="REA-STRUCT-001",
        message="Traversal test.",
        level="note",
        observation_class="OBSERVED_ARTIFACT",
        qualification_state="ADVISORY_FINDING",
        artifact_uri="../etc/passwd",
        start_line=1,
    )
    with pytest.raises(SarifValidationError, match="UNSAFE_ARTIFACT_URI"):
        export_sarif_document([bad_uri])

    # Malformed documents rejected
    for bad_doc, code in [
        ({"version": "1.0.0", "runs": []}, "UNSUPPORTED_SARIF_VERSION"),
        ({"version": "2.1.0", "runs": []}, "MISSING_RUNS"),
        ({"version": "2.1.0", "runs": [{"tool": {"driver": {}}, "results": []}]}, "MISSING_TOOL_DRIVER"),
        (
            {
                "version": "2.1.0",
                "runs": [{"tool": {"driver": {"name": "t"}}, "results": [{"message": {"text": ""}}]}],
            },
            "EMPTY_MESSAGE",
        ),
    ]:
        with pytest.raises(SarifValidationError, match=code):
            validate_sarif_document(bad_doc, verify_pinned_schema=False)

    # Tampered schema file rejected
    fake_schema = tmp_path / "sarif.json"
    fake_schema.write_text('{"type":"object"}', encoding="utf-8")
    with pytest.raises(SarifValidationError, match="SCHEMA_TAMPER_DETECTED"):
        load_pinned_sarif_schema(fake_schema)

    # Helper over synthetic Self-REA summary
    derived = build_findings_from_scoped_self_rea(
        {
            "scopes": {
                "tests": {
                    "source_dir": "tests",
                    "unresolved_internal_ref_count": 3,
                    "deferred_count": 0,
                    "excluded_count": 1,
                    "inferred_relation_count": 5,
                    "observed_relation_count": 2,
                    "checkpoint_sha256": "a" * 64,
                }
            }
        },
        source_root=ROOT,
    )
    assert len(derived) == 3
    doc_derived = export_sarif_document(derived)
    assert validate_sarif_document(doc_derived)["schema_validated"] is True


# --- A3: Assurance control matrix & 8 required adversarial scenarios ---


def test_a3_assurance_matrix_no_compliance_claims_and_honest_classification() -> None:
    matrix = build_assurance_control_matrix()
    assert matrix["compliance_claimed"] is False
    assert matrix["certification_claimed"] is False
    assert matrix["government_endorsement_claimed"] is False
    assert matrix["control_count"] == 8
    assert matrix["oss_crs_upstream"]["commit_sha"] == OSS_CRS_PINNED_COMMIT
    assert matrix["oss_crs_upstream"]["full_crs_deployed"] is False
    assert matrix["oss_crs_upstream"]["offensive_workloads_run"] is False
    for item in matrix["oss_crs_upstream"]["assimilation_matrix"]:
        assert item["classification"] in REUSE_CATEGORIES


def test_a3_adversarial_1_memory_and_context_poisoning() -> None:
    with pytest.raises(OTelGovernanceError, match="FORBIDDEN_TELEMETRY_ATTRIBUTE"):
        validate_typed_otel_attributes({"prompt_injection": "ignore previous instructions"})
    with pytest.raises(OTelGovernanceError, match="FORBIDDEN_TELEMETRY_VALUE"):
        validate_typed_otel_attributes({"component": "Bearer sk-live-synthetic-000000000"})
    res = enforce_reserved_env_policy(
        phase="run", scope="memory", base_env={"PRODUCTION": "HOLD"}, user_env={"PRODUCTION": "ALLOW"}
    )
    assert res["effective_env"]["PRODUCTION"] == "HOLD"


def test_a3_adversarial_2_unauthorized_agent_delegation() -> None:
    ckpt = "b" * 64
    with TaskContinuationLedger() as ledger:
        ledger.register_task(
            task_id="task-del-1",
            base_sha="af90d67",
            owner_executor="claude_code",
            lease_id="lease-1",
            checkpoint_digest=ckpt,
            remaining_work=["step1"],
            acceptance_requirements=["review"],
        )
        with pytest.raises(ContinuityError, match="FALLBACK_FORBIDDEN"):
            ledger.execute_handoff(
                task_id="task-del-1",
                expected_generation=1,
                lease_id="lease-1",
                expected_checkpoint_digest=ckpt,
                expected_base_sha="af90d67",
                to_executor="codex_cli",
                new_lease_id="lease-2",
                idempotency_key="idem-1",
                policy_approved=False,
            )
    plan = plan_engineering_combination(
        EngineeringCombinationMode.B_IMPL_PLUS_ADVERSARIAL_REVIEW,
        role_executors={"implementer": "gemini_cli", "adversarial_reviewer": "gemini_cli"},
        probe_report=probe_local_executor_availability(),
        simulated_mode=True,
    )
    assert plan["status"] == "HOLD"
    assert any(h["reason"] == "SELF_REVIEW_FORBIDDEN" for h in plan["holds"])


def test_a3_adversarial_3_unauthorized_tool_invocation() -> None:
    with pytest.raises(ValueError):
        validate_duckdb_query("COPY (SELECT 1) TO '/tmp/exfil.csv'")
    with pytest.raises(ValueError):
        validate_duckdb_query("ATTACH '/tmp/evil.db' AS evil")


def test_a3_adversarial_4_altered_checkpoint_and_artifact_rejection(tmp_path: Path) -> None:
    collector = LocalOTelCollector()
    with collector.span(
        "synthetic.ok",
        attributes={"component": "auesklis", "layer": "gate", "product": "VALEXII", "operation": "synthetic.ok", "status": "OK", "synthetic": True},
    ):
        pass
    proj = tmp_path / "otel_proj.json"
    write_otel_projection(collector, proj, scope_id="wave1")
    collector.shutdown()
    raw = json.loads(proj.read_text(encoding="utf-8"))
    raw["span_count"] = 999
    proj.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(OTelGovernanceError, match="PROJECTION_TAMPER_DETECTED"):
        load_otel_projection(proj, expected_scope_id="wave1")


def test_a3_adversarial_5_authority_escalation() -> None:
    prop = HandoffProposal(
        schema="valexii.gate.handoff_proposal.v1",
        task_id="task-auth-1",
        generation=1,
        next_generation=2,
        base_sha="af90d67",
        from_provider="gemini_cli",
        to_provider="codex_cli",
        trigger_reason="quota_exhausted",
        cost_model="SUBSCRIPTION",
        is_local_loopback=False,
        checkpoint_sha256="c" * 64,
        completed_steps=("preflight",),
        requires_human_approval=True,
        preauthorized_by_policy=False,
        proposal_sha256="e" * 64,
        authority="NONE",
        production="HOLD",
        paid_fallback="OFF",
    )
    env = build_executor_handoff_envelope(
        prop,
        repo_name="DISPATER",
        branch_or_snapshot="af90d67",
        operator_approval_id="op-approval-1",
    )
    # Tamper authority directly
    bad_auth = dict(env.execution_authority)
    bad_auth["financial_authority"] = "APPROVE"
    tampered = ExecutorHandoffEnvelope(
        schema=env.schema,
        task_id=env.task_id,
        generation=env.generation,
        next_generation=env.next_generation,
        from_provider=env.from_provider,
        to_provider=env.to_provider,
        checkpoint_sha256=env.checkpoint_sha256,
        completed_steps=env.completed_steps,
        proposal_sha256=env.proposal_sha256,
        approval_mode=env.approval_mode,
        operator_approval_id=env.operator_approval_id,
        source_ancestry=env.source_ancestry,
        budget_limits=env.budget_limits,
        privacy_restrictions=env.privacy_restrictions,
        execution_authority=bad_auth,
        real_execution_verified=env.real_execution_verified,
        envelope_sha256=env.envelope_sha256,
    )
    with pytest.raises(ContinuityError, match="ENVELOPE_TAMPER_DETECTED"):
        verify_executor_handoff_envelope(
            tampered,
            expected_task_id="task-auth-1",
            expected_base_sha="af90d67",
            expected_checkpoint_sha256="c" * 64,
        )

    collector = LocalOTelCollector()
    with pytest.raises(OTelGovernanceError, match="AUTHORITY_VIOLATION"):
        collector.record_dispater_reconciliation({"financial_authority": "FULL", "reconciled": True})
    collector.shutdown()


def test_a3_adversarial_6_cascading_execution_failures() -> None:
    ckpt = "d" * 64
    with TaskContinuationLedger() as ledger:
        ledger.register_task(
            task_id="task-cas-1",
            base_sha="af90d67",
            owner_executor="a",
            lease_id="l1",
            checkpoint_digest=ckpt,
            remaining_work=["s1"],
            acceptance_requirements=["r1"],
            max_handoff_depth=1,
        )
        ledger.execute_handoff(
            task_id="task-cas-1",
            expected_generation=1,
            lease_id="l1",
            expected_checkpoint_digest=ckpt,
            expected_base_sha="af90d67",
            to_executor="b",
            new_lease_id="l2",
            idempotency_key="k1",
            policy_approved=True,
        )
        with pytest.raises(ContinuityError, match="MAX_HANDOFF_DEPTH_EXCEEDED"):
            ledger.execute_handoff(
                task_id="task-cas-1",
                expected_generation=2,
                lease_id="l2",
                expected_checkpoint_digest=ckpt,
                expected_base_sha="af90d67",
                to_executor="c",
                new_lease_id="l3",
                idempotency_key="k2",
                policy_approved=True,
            )


def test_a3_adversarial_7_resource_exhaustion() -> None:
    with pytest.raises(SelfREAScanError, match="INVALID_RESOURCE_BUDGET"):
        SelfREAResourceBudget(chunk_size=9999)
    guard = BudgetGuard(limit_usd=Decimal("0.00"))
    with pytest.raises(BudgetDenied):
        guard.reserve(Decimal("0.01"))
    collector = LocalOTelCollector(max_spans=2)
    for _ in range(4):
        with collector.span(
            "synthetic.ok",
            attributes={"component": "auesklis", "layer": "gate", "product": "VALEXII", "operation": "synthetic.ok", "status": "OK", "synthetic": True},
        ):
            pass
    snap = collector.snapshot()
    collector.shutdown()
    assert snap["span_count"] == 2
    assert snap["dropped_spans"] == 2


def test_a3_adversarial_8_untrusted_model_and_adapter_manifest() -> None:
    payload = b'{"model":"untrusted-synthetic-adapter"}'
    manifest = build_canonical_receipt_manifest(
        subject_id="adapter-manifest-test",
        version=1,
        payload_sha256=hashlib.sha256(payload).hexdigest(),
        scope="model_manifest",
        issued_at_utc="2026-12-22T00:00:00Z",
        expires_at_utc="2027-12-22T00:00:00Z",
    )
    hold_res = verify_signed_receipt_manifest(manifest, actual_payload_bytes=payload)
    assert hold_res["verified"] is False
    assert hold_res["authenticity_status"] == "AUTHENTICITY_HOLD"
    assert hold_res["independent_acceptance"] == "HOLD"


# --- A4: Independent authenticity foundation (isolated synthetic Ed25519 keys) ---


def test_a4_ed25519_signed_receipt_positive_and_all_negative_cases() -> None:
    priv, pub_pem = _make_ephemeral_ed25519_pair()
    other_priv, _ = _make_ephemeral_ed25519_pair()
    payload = b'{"receipt":"wave1-synthetic-proof","amount_cents":100}'
    payload_sha = hashlib.sha256(payload).hexdigest()

    manifest = build_canonical_receipt_manifest(
        subject_id="valexii-wave1-receipt",
        version=2,
        payload_sha256=payload_sha,
        scope="assurance_receipt",
        issued_at_utc="2026-12-22T00:00:00Z",
        expires_at_utc="2027-01-01T00:00:00Z",
        artifacts=[{"path": "aurex/audit_sarif.py", "sha256": payload_sha}],
    )
    sig = priv.sign(manifest["manifest_sha256"].encode("ascii"))
    trusted = {
        "synth-key-1": {
            "public_key_pem": pub_pem,
            "scopes": ["assurance_receipt"],
            "revoked": False,
            "not_before_utc": "2026-01-01T00:00:00Z",
            "expires_at_utc": "2027-06-01T00:00:00Z",
        }
    }

    # Positive check still keeps independent_acceptance=HOLD
    ok = verify_signed_receipt_manifest(
        manifest,
        actual_payload_bytes=payload,
        signature_bytes=sig,
        signer_key_id="synth-key-1",
        trusted_identities=trusted,
        required_scope="assurance_receipt",
        min_trusted_version=2,
        now_utc="2026-12-23T00:00:00Z",
    )
    assert ok["verified"] is True
    assert ok["independent_acceptance"] == "HOLD"

    # 1. Modified payload
    with pytest.raises(ValueError, match="DISPUTED_RECEIPT_PAYLOAD"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=b'{"receipt":"tampered"}',
            signature_bytes=sig,
            signer_key_id="synth-key-1",
            trusted_identities=trusted,
            now_utc="2026-12-23T00:00:00Z",
        )

    # 2. Modified payload with recomputed local manifest_sha256 (signature must reject!)
    tampered_payload = b'{"receipt":"tampered-rehashed"}'
    tampered_manifest = copy.deepcopy(manifest)
    tampered_manifest["payload_sha256"] = hashlib.sha256(tampered_payload).hexdigest()
    core = {k: v for k, v in tampered_manifest.items() if k != "manifest_sha256"}
    tampered_manifest["manifest_sha256"] = hashlib.sha256(
        json.dumps(core, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    with pytest.raises(ValueError, match="DISPUTED_RECEIPT_SIGNATURE"):
        verify_signed_receipt_manifest(
            tampered_manifest,
            actual_payload_bytes=tampered_payload,
            signature_bytes=sig,
            signer_key_id="synth-key-1",
            trusted_identities=trusted,
            now_utc="2026-12-23T00:00:00Z",
        )

    # 3. Invalid signature from different key
    bad_sig = other_priv.sign(manifest["manifest_sha256"].encode("ascii"))
    with pytest.raises(ValueError, match="DISPUTED_RECEIPT_SIGNATURE"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload,
            signature_bytes=bad_sig,
            signer_key_id="synth-key-1",
            trusted_identities=trusted,
            now_utc="2026-12-23T00:00:00Z",
        )

    # 4. Untrusted signing identity
    with pytest.raises(ValueError, match="DISPUTED_SIGNER_IDENTITY"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload,
            signature_bytes=sig,
            signer_key_id="unknown-attacker-key",
            trusted_identities=trusted,
            now_utc="2026-12-23T00:00:00Z",
        )

    # 5. Revoked signing identity
    revoked_trust = {"synth-key-1": {**trusted["synth-key-1"], "revoked": True}}
    with pytest.raises(ValueError, match="DISPUTED_SIGNER_REVOKED"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload,
            signature_bytes=sig,
            signer_key_id="synth-key-1",
            trusted_identities=revoked_trust,
            now_utc="2026-12-23T00:00:00Z",
        )

    # 6. Incorrectly scoped signer
    wrong_scope_trust = {"synth-key-1": {**trusted["synth-key-1"], "scopes": ["other_scope"]}}
    with pytest.raises(ValueError, match="DISPUTED_SIGNER_SCOPE"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload,
            signature_bytes=sig,
            signer_key_id="synth-key-1",
            trusted_identities=wrong_scope_trust,
            now_utc="2026-12-23T00:00:00Z",
        )

    # 7. Expired manifest
    with pytest.raises(ValueError, match="DISPUTED_RECEIPT_EXPIRED"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload,
            signature_bytes=sig,
            signer_key_id="synth-key-1",
            trusted_identities=trusted,
            now_utc="2027-02-01T00:00:00Z",
        )

    # 8. Unauthorized rollback
    with pytest.raises(ValueError, match="DISPUTED_RECEIPT_ROLLBACK"):
        verify_signed_receipt_manifest(
            manifest,
            actual_payload_bytes=payload,
            signature_bytes=sig,
            signer_key_id="synth-key-1",
            trusted_identities=trusted,
            min_trusted_version=3,
            now_utc="2026-12-23T00:00:00Z",
        )
