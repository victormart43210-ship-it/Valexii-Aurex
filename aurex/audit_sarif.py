"""Standardized SARIF 2.1.0 engineering evidence exporter and validator (audit layer).

Exports qualified REA / Self-REA / engineering analysis findings into authentic
SARIF 2.1.0 documents validated against the pinned OASIS errata01 OS schema at
``docs/audit/sarif-schema-2.1.0.json``.

NON-DELEGABLE INVARIANTS:
- Preserves existing JSON and FAMIX/MSE contracts untouched.
- Never promotes unqualified hypotheses (``CANDIDATE_HYPOTHESIS``,
  ``INFERRED_RELATION``, ``MISSING_EVIDENCE``, ``HOLD``) into confirmed
  vulnerabilities or ``error``-level findings.
- Includes stable finding fingerprints, physical source locations, artifact
  SHA-256 digests, observed-vs-inferred classification, tool/rule identity, and
  existing evidence references.
- Strict fail-closed validation rejects malformed documents, path-traversal URIs,
  missing driver/message fields, and invalid line numbers.
- ``FINANCIAL_AUTHORITY=NONE``, ``PRODUCTION=HOLD``, ``INDEPENDENT_ACCEPTANCE=HOLD``.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SARIF_VERSION = "2.1.0"
SARIF_SCHEMA_URI = (
    "https://docs.oasis-open.org/sarif/sarif/v2.1.0/errata01/os/schemas/sarif-schema-2.1.0.json"
)
PINNED_SARIF_SCHEMA_SHA256 = "c3b4bb2d6093897483348925aaa73af03b3e3f4bd4ca38cef26dcb4212a2682e"
DEFAULT_SARIF_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "docs" / "audit" / "sarif-schema-2.1.0.json"

OBSERVATION_CLASSES: frozenset[str] = frozenset(
    {
        "OBSERVED_ARTIFACT",
        "INFERRED_RELATION",
        "CANDIDATE_HYPOTHESIS",
        "MISSING_EVIDENCE",
        "QUARANTINE",
        "HOLD",
    }
)
UNQUALIFIED_CLASSES: frozenset[str] = frozenset(
    {"INFERRED_RELATION", "CANDIDATE_HYPOTHESIS", "MISSING_EVIDENCE", "HOLD"}
)
ALLOWED_LEVELS: frozenset[str] = frozenset({"none", "note", "warning", "error"})
ALLOWED_QUALIFICATION_STATES: frozenset[str] = frozenset(
    {
        "CONFIRMED_OBSERVED",
        "ADVISORY_FINDING",
        "QUALIFIED_WARNING",
        "UNQUALIFIED_HYPOTHESIS",
        "MISSING_EVIDENCE",
        "HOLD",
    }
)

_SAFE_URI_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]{0,511}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
}

DEFAULT_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "REA-STRUCT-001",
        "name": "UnresolvedInternalReference",
        "shortDescription": {"text": "Static analysis observed an unresolved internal module reference."},
        "defaultConfiguration": {"level": "note"},
        "properties": {"category": "architecture", "observed_vs_inferred": "OBSERVED_ARTIFACT"},
    },
    {
        "id": "REA-SCOPE-002",
        "name": "DeferredOrTruncatedScope",
        "shortDescription": {"text": "Bounded scan deferred or excluded one or more source artifacts."},
        "defaultConfiguration": {"level": "note"},
        "properties": {"category": "coverage", "observed_vs_inferred": "MISSING_EVIDENCE"},
    },
    {
        "id": "REA-INF-003",
        "name": "InferredDependencyRelation",
        "shortDescription": {"text": "Static heuristic inferred a dependency relation requiring review."},
        "defaultConfiguration": {"level": "note"},
        "properties": {"category": "dependency", "observed_vs_inferred": "INFERRED_RELATION"},
    },
    {
        "id": "GATE-AUTH-004",
        "name": "UnverifiedAuthenticityHold",
        "shortDescription": {"text": "Local integrity digest lacks externally trusted signing identity."},
        "defaultConfiguration": {"level": "warning"},
        "properties": {"category": "authenticity", "observed_vs_inferred": "HOLD"},
    },
    {
        "id": "GATE-ENV-005",
        "name": "ReservedConfigurationKeyOverride",
        "shortDescription": {"text": "Untrusted layer attempted to override a framework-reserved key."},
        "defaultConfiguration": {"level": "warning"},
        "properties": {"category": "isolation", "observed_vs_inferred": "OBSERVED_ARTIFACT"},
    },
    {
        "id": "AUDIT-HYP-006",
        "name": "UnqualifiedCandidateHypothesis",
        "shortDescription": {"text": "Candidate hypothesis awaiting independent verification; not a confirmed vulnerability."},
        "defaultConfiguration": {"level": "note"},
        "properties": {"category": "hypothesis", "observed_vs_inferred": "CANDIDATE_HYPOTHESIS"},
    },
    {
        "id": "GATE-COLL-007",
        "name": "FirstPartyCollectionHold",
        "shortDescription": {"text": "Test module could not be collected due to missing excluded first-party directory."},
        "defaultConfiguration": {"level": "warning"},
        "properties": {"category": "verification", "observed_vs_inferred": "MISSING_EVIDENCE"},
    },
    {
        "id": "SURFACE-VIS-008",
        "name": "BrowserVerificationUnobserved",
        "shortDescription": {"text": "No authorized browser runtime available; visual rendering remains unobserved."},
        "defaultConfiguration": {"level": "note"},
        "properties": {"category": "surface", "observed_vs_inferred": "MISSING_EVIDENCE"},
    },
)
_RULES_BY_ID: dict[str, dict[str, Any]] = {r["id"]: r for r in DEFAULT_RULES}


class SarifValidationError(ValueError):
    """Fail-closed validation error for SARIF 2.1.0 export/import."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True, slots=True)
class EngineeringFinding:
    """Qualified engineering/REA finding eligible for SARIF 2.1.0 export."""

    rule_id: str
    message: str
    level: str
    observation_class: str
    qualification_state: str
    artifact_uri: str
    start_line: int = 1
    end_line: int | None = None
    artifact_sha256: str | None = None
    evidence_refs: tuple[str, ...] = ()
    function_name: str | None = None
    layer: str = "audit"
    product: str = "DISPATER"
    extra_properties: Mapping[str, Any] = field(default_factory=dict)

    def stable_finding_id(self) -> str:
        payload = json.dumps(
            {
                "rule_id": self.rule_id,
                "artifact_uri": self.artifact_uri,
                "start_line": self.start_line,
                "observation_class": self.observation_class,
                "message": self.message,
                "artifact_sha256": self.artifact_sha256 or "",
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()


def _validate_safe_uri(uri: str) -> str:
    if not isinstance(uri, str) or not uri:
        raise SarifValidationError("INVALID_ARTIFACT_URI", "artifact URI must be non-empty string")
    if uri.startswith("/") or "\\" in uri or ":" in uri.split("/", 1)[0]:
        raise SarifValidationError("UNSAFE_ARTIFACT_URI", f"absolute or scheme URI rejected: {uri!r}")
    parts = pathlib.PurePosixPath(uri).parts
    if ".." in parts or "." in parts:
        raise SarifValidationError("UNSAFE_ARTIFACT_URI", f"traversal URI rejected: {uri!r}")
    if _SAFE_URI_RE.fullmatch(uri) is None:
        raise SarifValidationError("INVALID_ARTIFACT_URI", f"URI contains disallowed characters: {uri!r}")
    return uri


def _validate_finding(finding: EngineeringFinding) -> None:
    if finding.rule_id not in _RULES_BY_ID:
        raise SarifValidationError("UNKNOWN_RULE_ID", f"unknown rule_id: {finding.rule_id!r}")
    if not isinstance(finding.message, str) or not finding.message.strip():
        raise SarifValidationError("EMPTY_MESSAGE", "finding message must be non-empty")
    if finding.level not in ALLOWED_LEVELS:
        raise SarifValidationError("INVALID_LEVEL", f"invalid level: {finding.level!r}")
    if finding.observation_class not in OBSERVATION_CLASSES:
        raise SarifValidationError("INVALID_OBSERVATION_CLASS", f"invalid class: {finding.observation_class!r}")
    if finding.qualification_state not in ALLOWED_QUALIFICATION_STATES:
        raise SarifValidationError(
            "INVALID_QUALIFICATION_STATE", f"invalid qualification_state: {finding.qualification_state!r}"
        )
    _validate_safe_uri(finding.artifact_uri)
    if isinstance(finding.start_line, bool) or not isinstance(finding.start_line, int) or finding.start_line < 1:
        raise SarifValidationError("INVALID_LINE_NUMBER", f"start_line must be int >= 1: {finding.start_line!r}")
    if finding.end_line is not None and (
        isinstance(finding.end_line, bool) or not isinstance(finding.end_line, int) or finding.end_line < finding.start_line
    ):
        raise SarifValidationError("INVALID_LINE_NUMBER", f"end_line must be int >= start_line: {finding.end_line!r}")
    if finding.artifact_sha256 is not None and _SHA256_RE.fullmatch(finding.artifact_sha256) is None:
        raise SarifValidationError("INVALID_ARTIFACT_HASH", f"artifact_sha256 must be 64 lowercase hex chars")
    # CRITICAL INVARIANT: Never promote unqualified hypotheses into confirmed vulnerabilities.
    if finding.observation_class in UNQUALIFIED_CLASSES:
        if finding.level == "error":
            raise SarifValidationError(
                "HYPOTHESIS_PROMOTION_FORBIDDEN",
                f"unqualified observation_class={finding.observation_class} cannot be exported at level='error'",
            )
        if finding.qualification_state == "CONFIRMED_OBSERVED":
            raise SarifValidationError(
                "HYPOTHESIS_PROMOTION_FORBIDDEN",
                f"unqualified observation_class={finding.observation_class} cannot be marked CONFIRMED_OBSERVED",
            )


def load_pinned_sarif_schema(schema_path: Path = DEFAULT_SARIF_SCHEMA_PATH) -> dict[str, Any]:
    """Load and SHA-256-verify the pinned authentic OASIS SARIF 2.1.0 schema."""
    if not schema_path.is_file() or schema_path.is_symlink():
        raise SarifValidationError("SCHEMA_MISSING", f"pinned SARIF schema missing: {schema_path}")
    raw = schema_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != PINNED_SARIF_SCHEMA_SHA256:
        raise SarifValidationError(
            "SCHEMA_TAMPER_DETECTED",
            f"expected {PINNED_SARIF_SCHEMA_SHA256}, got {digest}",
        )
    schema = json.loads(raw.decode("utf-8"))
    if not isinstance(schema, dict):
        raise SarifValidationError("SCHEMA_MALFORMED", "SARIF schema must be a JSON object")
    return schema


def export_sarif_document(
    findings: Sequence[EngineeringFinding],
    *,
    tool_name: str = "VALEXII-REA-ASSURANCE",
    tool_version: str = "1.0.0-wave1",
    information_uri: str = "https://github.com/ossf/oss-crs",
    rules: Sequence[dict[str, Any]] = DEFAULT_RULES,
    run_properties: Mapping[str, Any] | None = None,
    validate_schema: bool = True,
    schema_path: Path = DEFAULT_SARIF_SCHEMA_PATH,
) -> dict[str, Any]:
    """Build a deterministic SARIF 2.1.0 document from qualified engineering findings."""
    artifacts_by_uri: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for f in findings:
        _validate_finding(f)
        fid = f.stable_finding_id()
        if fid in seen_ids:
            continue
        seen_ids.add(fid)

        if f.artifact_uri not in artifacts_by_uri:
            art: dict[str, Any] = {"location": {"uri": f.artifact_uri}}
            if f.artifact_sha256 is not None:
                art["hashes"] = {"sha-256": f.artifact_sha256}
            artifacts_by_uri[f.artifact_uri] = art

        region: dict[str, Any] = {"startLine": f.start_line}
        if f.end_line is not None:
            region["endLine"] = f.end_line
        loc: dict[str, Any] = {
            "physicalLocation": {
                "artifactLocation": {"uri": f.artifact_uri},
                "region": region,
            }
        }
        if f.function_name:
            loc["logicalLocations"] = [{"name": f.function_name, "kind": "function"}]

        props: dict[str, Any] = {
            "findingId": fid,
            "observationClass": f.observation_class,
            "qualificationState": f.qualification_state,
            "observedVsInferred": (
                "INFERRED" if f.observation_class in {"INFERRED_RELATION", "CANDIDATE_HYPOTHESIS"} else "OBSERVED"
            ),
            "confirmedVulnerability": False,
            "evidenceRefs": list(f.evidence_refs),
            "layer": f.layer,
            "product": f.product,
            "financialAuthority": "NONE",
            "independentAcceptance": "HOLD",
        }
        for k, v in sorted(f.extra_properties.items()):
            if k not in props:
                props[k] = v

        results.append(
            {
                "ruleId": f.rule_id,
                "level": f.level,
                "kind": "informational" if f.observation_class in UNQUALIFIED_CLASSES else "review",
                "message": {"text": f.message},
                "locations": [loc],
                "partialFingerprints": {"valexiiFindingSha256/v1": fid},
                "properties": props,
            }
        )

    # Sort deterministically by (ruleId, artifact_uri, startLine, findingId).
    results.sort(
        key=lambda r: (
            r["ruleId"],
            r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"],
            r["locations"][0]["physicalLocation"]["region"]["startLine"],
            r["partialFingerprints"]["valexiiFindingSha256/v1"],
        )
    )
    artifacts = [artifacts_by_uri[u] for u in sorted(artifacts_by_uri)]

    # Build deterministic rule index map.
    doc: dict[str, Any] = {
        "$schema": SARIF_SCHEMA_URI,
        "version": SARIF_VERSION,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": tool_name,
                        "version": tool_version,
                        "informationUri": information_uri,
                        "rules": list(rules),
                    }
                },
                "artifacts": artifacts,
                "results": results,
                "properties": {
                    "governanceLocks": dict(GOVERNANCE_LOCKS),
                    "pinnedSchemaSha256": PINNED_SARIF_SCHEMA_SHA256,
                    "observedCount": sum(
                        1 for r in results if r["properties"]["observedVsInferred"] == "OBSERVED"
                    ),
                    "inferredCount": sum(
                        1 for r in results if r["properties"]["observedVsInferred"] == "INFERRED"
                    ),
                    "confirmedVulnerabilityCount": 0,
                    **dict(run_properties or {}),
                },
            }
        ],
    }
    if validate_schema:
        validate_sarif_document(doc, schema_path=schema_path)
    return doc


def validate_sarif_document(
    doc: Mapping[str, Any],
    *,
    schema_path: Path = DEFAULT_SARIF_SCHEMA_PATH,
    verify_pinned_schema: bool = True,
) -> dict[str, Any]:
    """Validate a SARIF 2.1.0 document semantically and against the pinned OASIS schema."""
    if not isinstance(doc, Mapping):
        raise SarifValidationError("MALFORMED_SARIF", "SARIF document must be an object")
    if doc.get("version") != SARIF_VERSION:
        raise SarifValidationError("UNSUPPORTED_SARIF_VERSION", f"expected {SARIF_VERSION!r}, got {doc.get('version')!r}")
    runs = doc.get("runs")
    if not isinstance(runs, list) or not runs:
        raise SarifValidationError("MISSING_RUNS", "'runs' must be a non-empty list")

    result_count = 0
    for ridx, run in enumerate(runs):
        if not isinstance(run, Mapping):
            raise SarifValidationError("MALFORMED_RUN", f"runs[{ridx}] must be an object")
        driver = (run.get("tool") or {}).get("driver") if isinstance(run.get("tool"), Mapping) else None
        if not isinstance(driver, Mapping) or not isinstance(driver.get("name"), str) or not driver["name"].strip():
            raise SarifValidationError("MISSING_TOOL_DRIVER", f"runs[{ridx}].tool.driver.name required")
        results = run.get("results")
        if not isinstance(results, list):
            raise SarifValidationError("MALFORMED_RESULTS", f"runs[{ridx}].results must be a list")
        for idx, res in enumerate(results):
            if not isinstance(res, Mapping):
                raise SarifValidationError("MALFORMED_RESULT", f"runs[{ridx}].results[{idx}] must be an object")
            msg = res.get("message")
            if not isinstance(msg, Mapping) or not isinstance(msg.get("text"), str) or not msg["text"].strip():
                raise SarifValidationError("EMPTY_MESSAGE", f"runs[{ridx}].results[{idx}].message.text required")
            props = res.get("properties") if isinstance(res.get("properties"), Mapping) else {}
            obs_cls = props.get("observationClass")
            if obs_cls in UNQUALIFIED_CLASSES and res.get("level") == "error":
                raise SarifValidationError(
                    "HYPOTHESIS_PROMOTION_FORBIDDEN",
                    f"runs[{ridx}].results[{idx}] promotes {obs_cls} to level='error'",
                )
            for loc in res.get("locations", []):
                if not isinstance(loc, Mapping):
                    raise SarifValidationError("MALFORMED_LOCATION", f"runs[{ridx}].results[{idx}] location invalid")
                phys = loc.get("physicalLocation")
                if isinstance(phys, Mapping):
                    art = phys.get("artifactLocation")
                    if isinstance(art, Mapping) and "uri" in art:
                        _validate_safe_uri(str(art["uri"]))
                    reg = phys.get("region")
                    if isinstance(reg, Mapping) and "startLine" in reg:
                        sl = reg["startLine"]
                        if isinstance(sl, bool) or not isinstance(sl, int) or sl < 1:
                            raise SarifValidationError("INVALID_LINE_NUMBER", f"startLine invalid: {sl!r}")
            result_count += 1

    schema_validated = False
    if verify_pinned_schema:
        schema = load_pinned_sarif_schema(schema_path)
        import jsonschema  # Installed in .venv-converged (4.26.0)

        validator = jsonschema.Draft7Validator(schema)
        errors = sorted(validator.iter_errors(dict(doc)), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            path_str = "/".join(str(p) for p in first.path)
            raise SarifValidationError("OASIS_SCHEMA_INVALID", f"{path_str}: {first.message}")
        schema_validated = True

    return {
        "valid": True,
        "version": SARIF_VERSION,
        "run_count": len(runs),
        "result_count": result_count,
        "schema_validated": schema_validated,
        "pinned_schema_sha256": PINNED_SARIF_SCHEMA_SHA256 if schema_validated else None,
    }


def parse_sarif_findings(
    doc: Mapping[str, Any],
    *,
    schema_path: Path = DEFAULT_SARIF_SCHEMA_PATH,
    verify_pinned_schema: bool = True,
) -> list[EngineeringFinding]:
    """Validate and round-trip parse a SARIF 2.1.0 document back into EngineeringFinding records."""
    validate_sarif_document(doc, schema_path=schema_path, verify_pinned_schema=verify_pinned_schema)
    parsed: list[EngineeringFinding] = []
    for run in doc["runs"]:
        art_hashes: dict[str, str] = {}
        for art in run.get("artifacts", []):
            if isinstance(art, Mapping):
                uri = (art.get("location") or {}).get("uri")
                sha = (art.get("hashes") or {}).get("sha-256")
                if isinstance(uri, str) and isinstance(sha, str):
                    art_hashes[uri] = sha
        for res in run.get("results", []):
            loc = (res.get("locations") or [{}])[0]
            phys = loc.get("physicalLocation") or {}
            uri = (phys.get("artifactLocation") or {}).get("uri", "")
            reg = phys.get("region") or {}
            props = res.get("properties") or {}
            fn_name = None
            for log_loc in loc.get("logicalLocations") or []:
                if isinstance(log_loc, Mapping) and log_loc.get("kind") == "function":
                    fn_name = str(log_loc.get("name"))
                    break
            parsed.append(
                EngineeringFinding(
                    rule_id=str(res.get("ruleId", "")),
                    message=str(res["message"]["text"]),
                    level=str(res.get("level", "note")),
                    observation_class=str(props.get("observationClass", "OBSERVED_ARTIFACT")),
                    qualification_state=str(props.get("qualificationState", "ADVISORY_FINDING")),
                    artifact_uri=uri,
                    start_line=int(reg.get("startLine", 1)),
                    end_line=int(reg["endLine"]) if isinstance(reg.get("endLine"), int) else None,
                    artifact_sha256=art_hashes.get(uri),
                    evidence_refs=tuple(str(x) for x in props.get("evidenceRefs", ())),
                    function_name=fn_name,
                    layer=str(props.get("layer", "audit")),
                    product=str(props.get("product", "DISPATER")),
                )
            )
    return parsed


def build_findings_from_scoped_self_rea(
    scoped_report: Mapping[str, Any],
    *,
    extra_findings: Sequence[EngineeringFinding] = (),
    source_root: Path | None = None,
) -> list[EngineeringFinding]:
    """Derive honest SARIF findings from a scoped Self-REA report without exaggerating claims."""
    root = source_root if source_root is not None else Path(__file__).resolve().parents[1]
    findings: list[EngineeringFinding] = []
    scopes = scoped_report.get("scopes", {}) if isinstance(scoped_report.get("scopes"), Mapping) else {}

    def _file_sha(rel: str) -> str | None:
        p = root / rel
        if p.is_file() and not p.is_symlink():
            return hashlib.sha256(p.read_bytes()).hexdigest()
        return None

    for scope_name in sorted(scopes):
        sc = scopes[scope_name]
        if not isinstance(sc, Mapping):
            continue
        source_dir = str(sc.get("source_dir", scope_name))
        anchor_map = {
            "runtime": "aurex/audit_self_rea_scanner.py",
            "tests": "tests/test_audit_self_rea_resumable.py",
            "scripts": "scripts/run_capability_lab.py",
            "frontend": "demo/dispater_surface_visual.html",
        }
        anchor_uri = anchor_map.get(scope_name, "aurex/audit_self_rea_scanner.py")
        anchor_sha = _file_sha(anchor_uri)
        unresolved = int(sc.get("unresolved_internal_ref_count", 0))
        if unresolved > 0:
            findings.append(
                EngineeringFinding(
                    rule_id="REA-STRUCT-001",
                    message=(
                        f"Scope '{scope_name}' ({source_dir}) reported {unresolved} unresolved internal "
                        f"reference(s); static AST scan cannot resolve dynamic or excluded first-party imports."
                    ),
                    level="note",
                    observation_class="OBSERVED_ARTIFACT",
                    qualification_state="ADVISORY_FINDING",
                    artifact_uri=anchor_uri,
                    start_line=1,
                    artifact_sha256=anchor_sha,
                    evidence_refs=(
                        f"self_rea:{scope_name}:checkpoint={sc.get('checkpoint_sha256', 'UNKNOWN')}",
                    ),
                    layer="audit",
                    product="DISPATER",
                )
            )
        deferred = int(sc.get("deferred_count", 0))
        excluded = int(sc.get("excluded_count", 0))
        if deferred > 0 or excluded > 0:
            findings.append(
                EngineeringFinding(
                    rule_id="REA-SCOPE-002",
                    message=(
                        f"Scope '{scope_name}' ({source_dir}) has deferred={deferred}, excluded={excluded}; "
                        f"unscanned artifacts are never interpreted as removed."
                    ),
                    level="note",
                    observation_class="MISSING_EVIDENCE",
                    qualification_state="MISSING_EVIDENCE",
                    artifact_uri=anchor_uri,
                    start_line=1,
                    artifact_sha256=anchor_sha,
                    evidence_refs=(
                        f"self_rea:{scope_name}:checkpoint={sc.get('checkpoint_sha256', 'UNKNOWN')}",
                    ),
                    layer="audit",
                    product="DISPATER",
                )
            )
        inferred = int(sc.get("inferred_relation_count", 0))
        if inferred > 0:
            findings.append(
                EngineeringFinding(
                    rule_id="REA-INF-003",
                    message=(
                        f"Scope '{scope_name}' ({source_dir}) includes {inferred} heuristic/inferred relation(s) "
                        f"distinct from {int(sc.get('observed_relation_count', 0))} exact observed relation(s)."
                    ),
                    level="note",
                    observation_class="INFERRED_RELATION",
                    qualification_state="UNQUALIFIED_HYPOTHESIS",
                    artifact_uri=anchor_uri,
                    start_line=1,
                    artifact_sha256=anchor_sha,
                    evidence_refs=(
                        f"self_rea:{scope_name}:checkpoint={sc.get('checkpoint_sha256', 'UNKNOWN')}",
                    ),
                    layer="audit",
                    product="DISPATER",
                )
            )

    findings.extend(extra_findings)
    return findings
