"""Explainable $0 TF-IDF and nearest-neighbor baseline for incident discovery.

Pure analysis: finding a similar case NEVER proves it applies, that its previous
remedy succeeded, or that its source was independently verified. The caller must
perform trusted admission, tenant scoping, and redaction before supplying cases.
No copied curriculum content, remote calls, or learned model weights.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_WORD = re.compile(r"[^\W_]{2,}", re.UNICODE)
MAX_CASES = 1000
MAX_TEXT = 4096
MAX_QUERY = 512


@dataclass(frozen=True, slots=True)
class Incident:
    case_id: str
    description: str
    remedy_id: str
    evidence_sha256: str
    lineage_group: str


@dataclass(frozen=True, slots=True)
class Match:
    case_id: str
    remedy_id: str
    evidence_sha256: str
    lineage_group: str
    similarity: float
    status: str = "CANDIDATE_ONLY_NOT_VERIFIED"


def _tokens(value: str) -> Counter[str]:
    return Counter(m.group().casefold() for m in _WORD.finditer(value))


def _vector(counts: Counter[str], idf: dict[str, float]) -> dict[str, float]:
    raw = {
        token: (1 + math.log(freq)) * idf[token]
        for token, freq in counts.items()
        if token in idf and freq > 0
    }
    norm = math.sqrt(sum(weight * weight for weight in raw.values()))
    return {token: weight / norm for token, weight in raw.items()} if norm else {}


def retrieve_incidents(
    query: str, cases: Sequence[Incident], *, limit: int = 5, distinct_lineages: bool = True
) -> tuple[Match, ...]:
    """Cosine TF-IDF neighbors, deterministic ties, bounded input and output.

    IDF is fit ONLY to the supplied corpus. This does not use incident outcomes
    as a training label and does not assert remediation success.
    """
    if not isinstance(query, str) or not 0 < len(query) <= MAX_QUERY:
        raise ValueError("query must have 1-512 characters")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 20:
        raise ValueError("limit must be an integer from 1 to 20")
    if len(cases) > MAX_CASES:
        raise ValueError("too many incident records")
    if not isinstance(distinct_lineages, bool):
        raise ValueError("distinct_lineages must be bool")
    seen: set[str] = set()
    docs: list[Counter[str]] = []
    for case in cases:
        if not isinstance(case, Incident):
            raise ValueError("cases must contain Incident records")
        if (
            not case.case_id or case.case_id in seen or not case.remedy_id
            or not case.lineage_group or not case.description
            or len(case.description) > MAX_TEXT
            or not re.fullmatch(r"[0-9a-f]{64}", case.evidence_sha256)
        ):
            raise ValueError("invalid, duplicate or oversized incident record")
        seen.add(case.case_id)
        docs.append(_tokens(case.description))
    terms = _tokens(query)
    if not terms or not docs:
        return ()
    df = Counter(token for doc in docs for token in doc)
    idf = {term: math.log((len(docs) + 1) / (n + 1)) + 1 for term, n in df.items()}
    target = _vector(terms, idf)
    if not target:
        return ()
    matches: list[Match] = []
    for case, counts in zip(cases, docs, strict=True):
        doc = _vector(counts, idf)
        score = math.fsum(value * doc.get(term, 0.0) for term, value in target.items())
        if score > 0:
            matches.append(
                Match(
                    case.case_id,
                    case.remedy_id,
                    case.evidence_sha256,
                    case.lineage_group,
                    round(min(1.0, max(0.0, score)), 8),
                )
            )
    matches.sort(key=lambda m: (-m.similarity, m.case_id))
    if distinct_lineages:
        used: set[str] = set()
        unique: list[Match] = []
        for match in matches:
            if match.lineage_group not in used:
                unique.append(match)
                used.add(match.lineage_group)
            if len(unique) >= limit:
                break
        return tuple(unique)
    return tuple(matches[:limit])


def source_context(
    query: str,
    analyses: Sequence[dict[str, object]],
    *,
    depth: int = 5,
    budget_bytes: int = 2400,
    protected: frozenset[str] = frozenset(),
) -> bytes:
    """Rank admitted native REA metadata only. Never load bodies or change admission.

    A host can lower depth or context bytes under pressure. Protected baseline
    digests must still fit and match. No durable tuning or memory admission.
    """
    from aurex.evidence_kernel import canonical_json

    if type(budget_bytes) is not int or not 128 <= budget_bytes <= 12000 or len(analyses) > 64:
        raise ValueError("invalid context budget")
    if not isinstance(query, str) or not 1 <= len(query) <= MAX_QUERY:
        raise ValueError("invalid query")
    query_terms = set(_tokens(query))

    def relevant(names: list[str]) -> list[str]:
        if len(names) > 5000 or any(not isinstance(name, str) or len(name) > 256 for name in names):
            raise ValueError("invalid metadata")
        return sorted(names, key=lambda name: -len(query_terms.intersection(_tokens(name))))[:12]

    records: dict[str, dict[str, object]] = {}
    paths: dict[str, set[str]] = {}
    terms: dict[str, list[str]] = {}
    for analysis in analyses:
        identity = analysis["raw_sha256"]
        provenance = analysis["source_provenance"]
        info = analysis["symbol_intelligence"]
        imports = analysis["imports"]
        if (analysis.get("analysis_status") != "ANALYZED" or not isinstance(identity, str)
                or not isinstance(provenance, dict) or not isinstance(info, dict) or not isinstance(imports,list)):
            raise ValueError("invalid analysis")
        path = provenance.get("path")
        if not isinstance(path, str) or not 1 <= len(path) <= 256:
            raise ValueError("missing provenance")
        paths.setdefault(identity, set()).add(path)
        if len(info["symbols"]) > 2000:
            raise ValueError("invalid symbol inventory")
        symbols = relevant([symbol["symbol_id"] for symbol in info["symbols"]])
        dependencies = relevant(imports)
        terms[identity] = [*symbols, *dependencies]
        record = {
            "sha256": identity,
            "symbols": symbols,
            "imports": dependencies,
            "truncated": len(info["symbols"]) > 12 or len(imports) > 12,
            "unresolved": len(info["unresolved_references"]),
            "ambiguous": len(info["ambiguous_references"]),
            "qualification": "HOLD",
            "authority": "NONE",
        }
        if records.setdefault(identity, record) != record:
            raise ValueError("conflicting evidence")
    cases = []
    for identity, record in records.items():
        record["paths"] = sorted(paths[identity])
        metadata = " ".join([*sorted(paths[identity]), *terms[identity]])[:MAX_TEXT]
        cases.append(Incident(identity, metadata, "inspect", identity, identity))
    selected: list[dict[str, object]] = []
    for match in retrieve_incidents(query, cases, limit=depth):
        candidate = [*selected, records[match.case_id]]
        if len(canonical_json(candidate)) <= budget_bytes:
            selected = candidate
    if not protected.issubset({item["sha256"] for item in selected}):
        raise ValueError("BASELINE_RETENTION_HOLD")
    return canonical_json(selected)


_DISCLOSURE_STAGES = frozenset({"metadata", "symbols", "diagnostics"})
_HEAVY_OR_HOLD_SPECIALISTS = frozenset(
    {"ithaca", "aeneas", "ghidra", "joern", "moose", "jadx", "code-property-graph", "docling"}
)


def progressive_disclosure(
    query: str,
    analyses: Sequence[dict[str, object]],
    *,
    stage: str = "metadata",
    depth: int = 5,
    budget_bytes: int = 2400,
    protected: frozenset[str] = frozenset(),
) -> bytes:
    """Metadata-first progressive disclosure for REA source analyses.

    Stage ``metadata`` emits compact provenance/status records first; ``symbols``
    delegates to ``source_context``; ``diagnostics`` adds bounded unresolved
    counts without ever loading raw file bodies or altering authority.
    """
    from aurex.evidence_kernel import canonical_json

    if stage not in _DISCLOSURE_STAGES:
        raise ValueError("unsupported disclosure stage")
    if stage == "symbols":
        return source_context(
            query, analyses, depth=depth, budget_bytes=budget_bytes, protected=protected
        )
    if type(budget_bytes) is not int or not 128 <= budget_bytes <= 12000 or len(analyses) > 64:
        raise ValueError("invalid context budget")
    if not isinstance(query, str) or not 1 <= len(query) <= MAX_QUERY:
        raise ValueError("invalid query")

    records: dict[str, dict[str, object]] = {}
    paths: dict[str, set[str]] = {}
    terms: dict[str, list[str]] = {}
    for analysis in analyses:
        identity = analysis["raw_sha256"]
        provenance = analysis["source_provenance"]
        info = analysis["symbol_intelligence"]
        imports = analysis["imports"]
        if (
            analysis.get("analysis_status") != "ANALYZED"
            or not isinstance(identity, str)
            or not isinstance(provenance, dict)
            or not isinstance(info, dict)
            or not isinstance(imports, list)
        ):
            raise ValueError("invalid analysis")
        path = provenance.get("path")
        if not isinstance(path, str) or not 1 <= len(path) <= 256:
            raise ValueError("missing provenance")
        paths.setdefault(identity, set()).add(path)
        symbol_ids = [str(symbol["symbol_id"]) for symbol in info["symbols"]]
        terms[identity] = [*symbol_ids[:12], *[str(x) for x in imports[:12]]]
        record: dict[str, object] = {
            "sha256": identity,
            "stage": stage,
            "analysis_status": "ANALYZED",
            "unresolved": len(info["unresolved_references"]),
            "ambiguous": len(info["ambiguous_references"]),
            "qualification": "HOLD",
            "authority": "NONE",
        }
        if stage == "diagnostics":
            deps = analysis.get("dependencies")
            unresolved_deps = len(deps.get("unresolved", [])) if isinstance(deps, dict) else 0
            record["symbol_count"] = len(info["symbols"])
            record["import_count"] = len(imports)
            record["unresolved_dependencies"] = unresolved_deps
        if records.setdefault(identity, record) != record:
            raise ValueError("conflicting evidence")

    cases = []
    for identity, record in records.items():
        record["paths"] = sorted(paths[identity])
        metadata_text = " ".join([*sorted(paths[identity]), *terms[identity]])[:MAX_TEXT]
        cases.append(Incident(identity, metadata_text, "inspect", identity, identity))

    selected: list[dict[str, object]] = []
    for match in retrieve_incidents(query, cases, limit=depth):
        candidate = [*selected, records[match.case_id]]
        if len(canonical_json(candidate)) <= budget_bytes:
            selected = candidate
    if not protected.issubset({item["sha256"] for item in selected}):
        raise ValueError("BASELINE_RETENTION_HOLD")
    return canonical_json(selected)


def adapt_route(
    operation: str,
    *,
    budget_bytes: int = 2400,
    depth: int = 5,
    pressure: float = 0.0,
    qualified_adapters: Sequence[str] = (),
    available_adapters: Sequence[str] = (),
    rule_overrides: object = None,
    access_overrides: object = None,
    policy_overrides: object = None,
) -> dict[str, Any]:
    """Bounded SKYDIVE/REA resource-aware routing and qualified adapter selection.

    Adaptive execution may adjust retrieval depth/budget and select among
    pre-qualified adapters, but never alters financial rules, access rights, or
    governance policies. Heavy specialists (ITHACA/AENEAS/ghidra/joern) stay HOLD.
    """
    if rule_overrides is not None or access_overrides is not None or policy_overrides is not None:
        raise PermissionError("GOVERNANCE_MUTATION_REFUSED")
    if isinstance(depth, bool) or not isinstance(depth, int) or not 1 <= depth <= 10:
        raise ValueError("depth must be an integer in 1..10")
    if isinstance(budget_bytes, bool) or not isinstance(budget_bytes, int) or not 256 <= budget_bytes <= 12000:
        raise ValueError("budget_bytes must be an integer in 256..12000")
    if isinstance(pressure, bool) or not isinstance(pressure, int | float) or not 0.0 <= float(pressure) <= 1.0:
        raise ValueError("pressure must be in 0.0..1.0")

    try:
        from tools.rea_capability_router import OPERATIONS, plan
    except ImportError as exc:
        raise RuntimeError(
            "UNAVAILABLE_CAPABILITY_ROUTER: tools.rea_capability_router is absent in this checkout"
        ) from exc

    if operation not in OPERATIONS:
        raise ValueError("unsupported operation")
    base_plan = plan(operation)
    p = float(pressure)
    effective_depth = max(1, min(depth, round(depth * (1.0 - 0.6 * p))))
    effective_budget = max(256, min(12000, round(budget_bytes * (1.0 - 0.5 * p))))

    qualified_set = set(qualified_adapters)
    available_set = set(available_adapters)
    selected_adapter = base_plan["builtin"]
    selection_reason = "BUILTIN_DETERMINISTIC"
    held_heavy: list[str] = []

    for candidate in base_plan["candidates"]:
        if candidate.casefold() in _HEAVY_OR_HOLD_SPECIALISTS:
            held_heavy.append(candidate)
            continue
        if (
            selection_reason == "BUILTIN_DETERMINISTIC"
            and candidate in qualified_set
            and candidate in available_set
        ):
            selected_adapter = candidate
            selection_reason = "QUALIFIED_ADAPTER_SELECTED"

    return {
        "schema": "aurex.skydive.adaptation.v1",
        "operation": operation,
        "selected_adapter": selected_adapter,
        "selection_reason": selection_reason,
        "held_heavy_specialists": sorted(set(held_heavy) | {"ithaca", "aeneas"}),
        "effective_depth": effective_depth,
        "effective_budget_bytes": effective_budget,
        "pressure": p,
        "persistent": False,
        "rules_immutable": True,
        "access_immutable": True,
        "policy_immutable": True,
        "qualification": "HOLD",
        "authority": "NONE",
    }


def propose_persistent_adaptation(
    *,
    candidate_revision: str,
    baseline_retained: bool,
    verifier_id: str,
    writer_id: str,
    tenant_id: str,
    registry: Any,
    now: datetime,
    adapted_depth: int,
    adapted_budget_bytes: int,
    rule_mutation_requested: bool = False,
) -> dict[str, Any]:
    """Gate persistent adaptation behind independent qualification and baseline retention."""
    from aurex.emet import VerifierRegistry

    if rule_mutation_requested:
        raise PermissionError("GOVERNANCE_MUTATION_REFUSED")
    if not isinstance(registry, VerifierRegistry):
        raise TypeError("registry must be a VerifierRegistry")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be a timezone-aware datetime")
    if not isinstance(candidate_revision, str) or not re.fullmatch(r"[0-9a-f]{40}", candidate_revision):
        raise ValueError("candidate_revision must be a 40-char lowercase hex SHA")
    if isinstance(adapted_depth, bool) or not isinstance(adapted_depth, int) or not 1 <= adapted_depth <= 10:
        raise ValueError("adapted_depth out of bounds")
    if (
        isinstance(adapted_budget_bytes, bool)
        or not isinstance(adapted_budget_bytes, int)
        or not 256 <= adapted_budget_bytes <= 12000
    ):
        raise ValueError("adapted_budget_bytes out of bounds")

    refusal = registry.check(verifier_id, tenant_id, writer_id, now)
    if refusal:
        raise PermissionError(refusal)
    if baseline_retained is not True:
        raise ValueError("BASELINE_RETENTION_HOLD")

    return {
        "schema": "aurex.skydive.persistent_proposal.v1",
        "status": "QUALIFIED_PROPOSAL",
        "candidate_revision": candidate_revision,
        "verifier_id": verifier_id,
        "tenant_id": tenant_id,
        "adapted_depth": adapted_depth,
        "adapted_budget_bytes": adapted_budget_bytes,
        "baseline_retained": True,
        "persisted": False,
        "requires_human_promotion": True,
        "authority": "NONE",
        "production": "HOLD",
    }
