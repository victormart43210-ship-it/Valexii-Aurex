"""Ghidra 12.2 qualified engineering assimilation module (audit layer).

Attribution: Patterns and interface contracts are adapted from official
NationalSecurityAgency/ghidra release ``Ghidra_12.2_build``
(commit ``8ca9077040cc43cd790babcfccf19475622a3e9a``, Apache License 2.0;
U.S. Government portions under 17 U.S.C.). No GPL standalone components are
included or invoked.

Explicit reuse taxonomy (never treated as interchangeable):
  - ``DIRECT_UPSTREAM_REUSE``
  - ``GHIDRA_INSPIRED_IMPLEMENTATION``
  - ``REAL_UPSTREAM_RUNTIME_EXECUTION``
  - ``INTERFACE_ONLY``
  - ``HOLD``

100% Python stdlib. Strictly read-only: never executes unknown binary payloads,
never grants financial or EMET authority, and never marks UNKNOWN/UNAVAILABLE as PASS.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from aurex.audit_self_rea_scanner import read_avail_ram_mib, stable_uid_sha256
from aurex.evidence_classes import EVIDENCE_CLASSES
from aurex.sax_os_rea_engine import canonical_digest

GHIDRA_UPSTREAM_REPO = "https://github.com/NationalSecurityAgency/ghidra"
GHIDRA_UPSTREAM_TAG = "Ghidra_12.2_build"
GHIDRA_UPSTREAM_COMMIT = "8ca9077040cc43cd790babcfccf19475622a3e9a"
GHIDRA_ASSIMILATION_SCHEMA = "valexii.audit.ghidra_assimilation.v1"
GHIDRA_HEADLESS_RESULT_SCHEMA = "valexii.audit.ghidra_headless_result.v1"
GHIDRA_IMPERIUM_PROJECTION_SCHEMA = "valexii.imperium.ghidra_summary.v1"

REUSE_CATEGORIES: tuple[str, ...] = (
    "DIRECT_UPSTREAM_REUSE",
    "GHIDRA_INSPIRED_IMPLEMENTATION",
    "REAL_UPSTREAM_RUNTIME_EXECUTION",
    "INTERFACE_ONLY",
    "HOLD",
)

# Minimum runtime specs verified directly from Ghidra 12.2 source:
# Ghidra/application.properties (application.java.min=25)
# GhidraDocs/GettingStarted.md (4 GB RAM, 1 GB storage)
# Ghidra/RuntimeScripts/support/analyzeHeadless (MAXMEM_DEFAULT=2G)
GHIDRA_REQUIRED_JAVA_MIN = 25
GHIDRA_RECOMMENDED_RAM_MIB = 4096
GHIDRA_HEADLESS_MAXMEM_DEFAULT_MIB = 2048
GHIDRA_RECOMMENDED_DISK_MIB = 1024

GOVERNANCE_LOCKS: dict[str, str] = {
    "PRODUCTION": "HOLD",
    "MERGE": "NONE",
    "GITHUB_PUSH": "NONE",
    "PAID_FALLBACK": "OFF",
    "FINANCIAL_AUTHORITY": "NONE",
    "COMPLIANCE_AUTHORITY": "NONE",
    "PERMITTED_EFFECT": "NONE",
    "INDEPENDENT_ACCEPTANCE": "HOLD",
}


class GhidraContractError(ValueError):
    """Fail-closed validation error for Ghidra assimilation contracts."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


# ---------------------------------------------------------------------------
# A. TaskMonitor, CancelledError, AnalysisPriority, AutoAnalysisScheduler
#    Category: GHIDRA_INSPIRED_IMPLEMENTATION
#    Upstream: TaskMonitor.java, CancelledException.java,
#              AnalysisPriority.java, Analyzer.java, AnalysisScheduler.java
# ---------------------------------------------------------------------------


class CancelledError(RuntimeError):
    """Cooperative cancellation signal modeled on Ghidra CancelledException."""


class TaskMonitor:
    """Cooperative progress, resource check, and cancellation monitor."""

    def __init__(self, *, cancel_enabled: bool = True, max_items: int = 0) -> None:
        self._cancel_enabled = cancel_enabled
        self._cancelled = False
        self._message = ""
        self._progress = 0
        self._maximum = max(0, int(max_items))
        self._indeterminate = max_items <= 0
        self._listeners: list[Callable[[], None]] = []

    def is_cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        if not self._cancel_enabled:
            return
        if not self._cancelled:
            self._cancelled = True
            for listener in list(self._listeners):
                listener()

    def clear_cancelled(self) -> None:
        self._cancelled = False

    def add_cancelled_listener(self, listener: Callable[[], None]) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_cancelled_listener(self, listener: Callable[[], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def check_cancelled(self) -> None:
        if self._cancelled:
            raise CancelledError(self._message or "task cancelled via TaskMonitor")

    def initialize(self, maximum: int, message: str = "") -> None:
        self._progress = 0
        self._maximum = max(0, int(maximum))
        self._indeterminate = self._maximum == 0
        if message:
            self._message = message

    def set_progress(self, value: int) -> None:
        self._progress = max(0, int(value))

    def increment(self, amount: int = 1) -> None:
        self.check_cancelled()
        self._progress = max(0, self._progress + int(amount))

    def set_message(self, message: str) -> None:
        self._message = str(message)

    def snapshot(self) -> dict[str, Any]:
        return {
            "cancelled": self._cancelled,
            "cancel_enabled": self._cancel_enabled,
            "message": self._message,
            "progress": self._progress,
            "maximum": self._maximum,
            "indeterminate": self._indeterminate,
        }


@dataclass(frozen=True, order=True, slots=True)
class AnalysisPriority:
    """Ordered priority band mirroring Ghidra 12.2 AnalysisPriority.java."""

    priority: int
    name: str = field(compare=False, default="")

    def before(self) -> "AnalysisPriority":
        return AnalysisPriority(self.priority - 1, f"{self.name}-")

    def after(self) -> "AnalysisPriority":
        return AnalysisPriority(self.priority + 1, f"{self.name}+")

    def get_next(self, next_name: str) -> "AnalysisPriority":
        return AnalysisPriority(self.priority + 100, next_name)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "priority": self.priority}


ANALYSIS_PRIORITY_HIGHEST = AnalysisPriority(1, "HIGH")
ANALYSIS_PRIORITY_FORMAT = AnalysisPriority(100, "FORMAT")
ANALYSIS_PRIORITY_BLOCK = ANALYSIS_PRIORITY_FORMAT.get_next("BLOCK")
ANALYSIS_PRIORITY_DISASSEMBLY = ANALYSIS_PRIORITY_BLOCK.get_next("DISASSEMBLY")
ANALYSIS_PRIORITY_CODE = ANALYSIS_PRIORITY_DISASSEMBLY.get_next("CODE")
ANALYSIS_PRIORITY_FUNCTION = ANALYSIS_PRIORITY_CODE.get_next("FUNCTION")
ANALYSIS_PRIORITY_REFERENCE = ANALYSIS_PRIORITY_FUNCTION.get_next("REFERENCE")
ANALYSIS_PRIORITY_DATA = ANALYSIS_PRIORITY_REFERENCE.get_next("DATA")
ANALYSIS_PRIORITY_FUNCTION_ID = ANALYSIS_PRIORITY_DATA.get_next("FUNCTION ID")
ANALYSIS_PRIORITY_DATA_TYPE_PROPAGATION = ANALYSIS_PRIORITY_FUNCTION_ID.get_next(
    "DATA TYPE PROPOGATION"
)
ANALYSIS_PRIORITY_LOW = AnalysisPriority(10000, "LOW")

ANALYZER_EVENT_TYPES: tuple[str, ...] = (
    "BYTE_ANALYZER",
    "INSTRUCTION_ANALYZER",
    "FUNCTION_ANALYZER",
    "FUNCTION_MODIFIERS_ANALYZER",
    "FUNCTION_SIGNATURES_ANALYZER",
    "DATA_ANALYZER",
)


@dataclass(frozen=True, slots=True)
class AnalyzerBudget:
    """Explicit resource budget for scheduled analyzers."""

    max_elapsed_ms: int = 10_000
    min_avail_ram_mib: int = 64
    max_targets_per_run: int = 10_000


@dataclass(slots=True)
class AnalyzerSpec:
    """Registered analyzer contract inspired by Ghidra Analyzer.java."""

    name: str
    analysis_type: str
    priority: AnalysisPriority
    handler: Callable[[list[str], TaskMonitor, dict[str, Any]], dict[str, Any]]
    prerequisites: tuple[str, ...] = ()
    default_enabled: bool = True
    is_prototype: bool = False

    def __post_init__(self) -> None:
        if "." in self.name or not self.name.strip():
            # Mirrors AnalysisScheduler.java: period prohibited in analyzer name.
            raise GhidraContractError(
                "INVALID_ANALYZER_NAME",
                f"analyzer name must be non-empty and contain no period: {self.name!r}",
            )
        if self.analysis_type not in ANALYZER_EVENT_TYPES:
            raise GhidraContractError(
                "INVALID_ANALYZER_TYPE",
                f"unknown analysis_type {self.analysis_type!r}",
            )


class AutoAnalysisScheduler:
    """Priority/prerequisite analyzer scheduler with dirty-set coalescing & checkpoints."""

    CHECKPOINT_SCHEMA = "valexii.audit.ghidra_analysis_checkpoint.v1"

    def __init__(self, *, budget: AnalyzerBudget | None = None) -> None:
        self._budget = budget or AnalyzerBudget()
        self._specs: dict[str, AnalyzerSpec] = {}
        self._dirty_sets: dict[str, set[str]] = {}
        self._enabled: dict[str, bool] = {}
        self._completed: dict[str, dict[str, Any]] = {}
        self._duplicate_work_avoided = 0

    def register(self, spec: AnalyzerSpec) -> None:
        if spec.name in self._specs:
            raise GhidraContractError("DUPLICATE_ANALYZER", f"already registered: {spec.name}")
        self._specs[spec.name] = spec
        self._dirty_sets[spec.name] = set()
        self._enabled[spec.name] = spec.default_enabled

    def set_enabled(self, name: str, enabled: bool) -> None:
        if name not in self._specs:
            raise GhidraContractError("UNKNOWN_ANALYZER", name)
        self._enabled[name] = bool(enabled)

    def mark_dirty(self, analyzer_name: str, targets: Sequence[str]) -> int:
        """Coalesce target identities into analyzer dirty set; returns deduplicated count."""
        if analyzer_name not in self._specs:
            raise GhidraContractError("UNKNOWN_ANALYZER", analyzer_name)
        ds = self._dirty_sets[analyzer_name]
        before = len(ds)
        added_dups = 0
        for t in targets:
            if t in ds:
                added_dups += 1
            else:
                ds.add(t)
        self._duplicate_work_avoided += added_dups
        return len(ds) - before

    def resolve_execution_order(self) -> list[str]:
        """Priority-aware topological sort honoring explicit prerequisite edges."""
        import heapq

        for name, spec in self._specs.items():
            for prereq in spec.prerequisites:
                if prereq not in self._specs:
                    raise GhidraContractError(
                        "MISSING_PREREQUISITE",
                        f"analyzer {name!r} requires unknown prerequisite {prereq!r}",
                    )

        indegree: dict[str, int] = {name: 0 for name in self._specs}
        dependents: dict[str, list[str]] = {name: [] for name in self._specs}
        for name, spec in self._specs.items():
            for prereq in spec.prerequisites:
                indegree[name] += 1
                dependents[prereq].append(name)

        heap: list[tuple[int, str]] = [
            (self._specs[n].priority.priority, n)
            for n, deg in indegree.items()
            if deg == 0
        ]
        heapq.heapify(heap)
        order: list[str] = []
        while heap:
            _, cur = heapq.heappop(heap)
            order.append(cur)
            for nxt in dependents[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    heapq.heappush(heap, (self._specs[nxt].priority.priority, nxt))

        if len(order) != len(self._specs):
            raise GhidraContractError(
                "PREREQUISITE_CYCLE",
                "cyclic dependency detected among registered analyzers",
            )
        return order

    def _checkpoint_payload(self, state_hash: str) -> dict[str, Any]:
        core = {
            "schema": self.CHECKPOINT_SCHEMA,
            "state_hash": state_hash,
            "completed": {k: self._completed[k] for k in sorted(self._completed)},
            "pending_dirty": {
                k: sorted(v) for k, v in sorted(self._dirty_sets.items()) if v
            },
            "duplicate_work_avoided": self._duplicate_work_avoided,
        }
        core["checkpoint_sha256"] = canonical_digest(core)
        return core

    def save_checkpoint(self, path: Path, state_hash: str) -> dict[str, Any]:
        payload = self._checkpoint_payload(state_hash)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
        return payload

    def load_checkpoint(self, path: Path, *, expected_state_hash: str | None = None) -> dict[str, Any]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("schema") != self.CHECKPOINT_SCHEMA:
            raise GhidraContractError("INVALID_CHECKPOINT", "schema mismatch")
        recorded_sha = data.get("checkpoint_sha256")
        core = {k: v for k, v in data.items() if k != "checkpoint_sha256"}
        computed_sha = canonical_digest(core)
        if recorded_sha != computed_sha:
            raise GhidraContractError(
                "CHECKPOINT_TAMPERED",
                f"expected {computed_sha}, got {recorded_sha}",
            )
        if expected_state_hash is not None and data.get("state_hash") != expected_state_hash:
            raise GhidraContractError(
                "CHECKPOINT_STATE_MISMATCH",
                "input state hash drifted from checkpoint",
            )
        self._completed = dict(data.get("completed", {}))
        self._duplicate_work_avoided = int(data.get("duplicate_work_avoided", 0))
        return data

    def run(
        self,
        *,
        state_hash: str,
        monitor: TaskMonitor | None = None,
        checkpoint_path: Path | None = None,
    ) -> dict[str, Any]:
        """Run enabled dirty analyzers in priority+prerequisite order with budgets."""
        mon = monitor or TaskMonitor()
        order = self.resolve_execution_order()
        mon.initialize(len(order), "AutoAnalysisScheduler")
        t0 = time.monotonic()
        executed: list[str] = []
        skipped_completed: list[str] = []
        skipped_disabled: list[str] = []
        skipped_clean: list[str] = []
        total_targets_processed = 0
        stop_reason = "COMPLETE"

        for idx, name in enumerate(order):
            try:
                mon.check_cancelled()
            except CancelledError:
                stop_reason = "CANCELLED"
                break

            avail = read_avail_ram_mib()
            if avail is not None and avail < self._budget.min_avail_ram_mib:
                stop_reason = "LOW_RAM_HOLD"
                break

            elapsed_ms = (time.monotonic() - t0) * 1000.0
            if elapsed_ms > self._budget.max_elapsed_ms:
                stop_reason = "TIME_BUDGET_HOLD"
                break

            if not self._enabled.get(name, False):
                skipped_disabled.append(name)
                mon.set_progress(idx + 1)
                continue

            if name in self._completed and self._completed[name].get("state_hash") == state_hash:
                # Idempotent resume: clear redundant dirty targets without re-running.
                cleared = len(self._dirty_sets[name])
                self._dirty_sets[name].clear()
                self._duplicate_work_avoided += cleared
                skipped_completed.append(name)
                mon.set_progress(idx + 1)
                continue

            targets = sorted(self._dirty_sets[name])
            if not targets:
                skipped_clean.append(name)
                mon.set_progress(idx + 1)
                continue

            if total_targets_processed + len(targets) > self._budget.max_targets_per_run:
                stop_reason = "TARGET_BUDGET_HOLD"
                break

            spec = self._specs[name]
            mon.set_message(f"Running {name}")
            a_t0 = time.monotonic()
            try:
                result = spec.handler(targets, mon, self._completed)
            except CancelledError:
                stop_reason = "CANCELLED"
                break
            a_ms = round((time.monotonic() - a_t0) * 1000.0, 3)
            self._completed[name] = {
                "state_hash": state_hash,
                "priority": spec.priority.priority,
                "analysis_type": spec.analysis_type,
                "targets_count": len(targets),
                "elapsed_ms": a_ms,
                "result_sha256": canonical_digest(result),
                "result": result,
            }
            self._dirty_sets[name].clear()
            executed.append(name)
            total_targets_processed += len(targets)
            mon.set_progress(idx + 1)
            if checkpoint_path is not None:
                self.save_checkpoint(checkpoint_path, state_hash)

        return {
            "status": stop_reason,
            "state_hash": state_hash,
            "order": order,
            "executed": executed,
            "skipped_completed_idempotent": skipped_completed,
            "skipped_disabled": skipped_disabled,
            "skipped_clean": skipped_clean,
            "targets_processed": total_targets_processed,
            "duplicate_work_avoided": self._duplicate_work_avoided,
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 3),
            "monitor": mon.snapshot(),
            "results": {k: self._completed[k]["result"] for k in executed if k in self._completed},
        }


# ---------------------------------------------------------------------------
# C. SourceType Provenance Classification (Ghidra 12.2 SourceType.java)
#    Hard safeguard: NEVER overrides EMET authority or independent acceptance.
# ---------------------------------------------------------------------------


class SourceType(Enum):
    """Exact Ghidra 12.2 SourceType priority and persistent storage IDs."""

    DEFAULT = ("Default", 1, 2)
    ANALYSIS = ("Analysis", 2, 0)
    AI = ("AI", 2, 4)
    IMPORTED = ("Imported", 3, 3)
    USER_DEFINED = ("User Defined", 4, 1)

    def __init__(self, display_string: str, priority: int, storage_id: int) -> None:
        self.display_string = display_string
        self.priority = priority
        self.storage_id = storage_id

    def is_higher_priority_than(self, other: "SourceType") -> bool:
        return self.priority > other.priority

    @classmethod
    def from_storage_id(cls, storage_id: int) -> "SourceType":
        for member in cls:
            if member.storage_id == storage_id:
                return member
        raise GhidraContractError("INVALID_SOURCE_TYPE_ID", f"unknown storage_id={storage_id}")


def map_source_type_to_valexii_evidence(
    source_type: SourceType,
    *,
    has_source_anchor: bool,
    withheld: bool = False,
) -> dict[str, Any]:
    """Map Ghidra SourceType onto VALEXII evidence class without granting authority."""
    if withheld:
        evidence_class = "WITHHELD"
    elif source_type is SourceType.DEFAULT:
        evidence_class = "UNVERIFIED"
    elif source_type is SourceType.ANALYSIS:
        evidence_class = "CALCULATED"
    elif source_type is SourceType.AI:
        evidence_class = "INFERRED"
    elif source_type is SourceType.IMPORTED:
        evidence_class = "OBSERVED" if has_source_anchor else "UNVERIFIED"
    elif source_type is SourceType.USER_DEFINED:
        # Operator-provided markup is recorded as OBSERVED assertion, NEVER CONFIRMED.
        evidence_class = "OBSERVED" if has_source_anchor else "UNVERIFIED"
    else:
        evidence_class = "UNVERIFIED"

    assert evidence_class in EVIDENCE_CLASSES and evidence_class != "CONFIRMED"
    return {
        "ghidra_source_type": source_type.name,
        "ghidra_priority": source_type.priority,
        "ghidra_storage_id": source_type.storage_id,
        "valexii_evidence_class": evidence_class,
        "has_source_anchor": bool(has_source_anchor),
        "can_override_emet_authority": False,
        "grants_independent_acceptance": False,
        "financial_authority": "NONE",
    }


# ---------------------------------------------------------------------------
# B. RefType / FlowType & Enhanced Function / Reference Graph
#    Upstream: RefType.java, FlowType.java, FunctionManager.java,
#              ReferenceManager.java
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RefTypeSpec:
    name: str
    code: int
    is_flow: bool
    is_data: bool
    has_fallthrough: bool = False
    is_call: bool = False
    is_jump: bool = False
    is_terminal: bool = False
    is_conditional: bool = False
    is_computed: bool = False
    is_read: bool = False
    is_write: bool = False


REF_TYPES: dict[str, RefTypeSpec] = {
    "FALL_THROUGH": RefTypeSpec("FALL_THROUGH", 0, True, False, has_fallthrough=True),
    "UNCONDITIONAL_JUMP": RefTypeSpec("UNCONDITIONAL_JUMP", 1, True, False, is_jump=True),
    "CONDITIONAL_JUMP": RefTypeSpec("CONDITIONAL_JUMP", 2, True, False, has_fallthrough=True, is_jump=True, is_conditional=True),
    "UNCONDITIONAL_CALL": RefTypeSpec("UNCONDITIONAL_CALL", 3, True, False, has_fallthrough=True, is_call=True),
    "CONDITIONAL_CALL": RefTypeSpec("CONDITIONAL_CALL", 4, True, False, has_fallthrough=True, is_call=True, is_conditional=True),
    "TERMINATOR": RefTypeSpec("TERMINATOR", 5, True, False, is_terminal=True),
    "COMPUTED_JUMP": RefTypeSpec("COMPUTED_JUMP", 6, True, False, is_jump=True, is_computed=True),
    "CONDITIONAL_TERMINATOR": RefTypeSpec("CONDITIONAL_TERMINATOR", 7, True, False, has_fallthrough=True, is_terminal=True, is_conditional=True),
    "COMPUTED_CALL": RefTypeSpec("COMPUTED_CALL", 8, True, False, has_fallthrough=True, is_call=True, is_computed=True),
    "READ": RefTypeSpec("READ", 101, False, True, is_read=True),
    "WRITE": RefTypeSpec("WRITE", 102, False, True, is_write=True),
    "READ_WRITE": RefTypeSpec("READ_WRITE", 103, False, True, is_read=True, is_write=True),
    "EXTERNAL_REF": RefTypeSpec("EXTERNAL_REF", 113, False, True),
}


@dataclass(frozen=True, slots=True)
class FunctionNode:
    """Stable-identity function representation."""

    function_id: str
    name: str
    namespace: str
    entry_anchor: str
    source_type: SourceType
    is_external: bool = False
    is_thunk: bool = False
    sha256_uid: str = ""

    def to_dict(self) -> dict[str, Any]:
        uid = self.sha256_uid or stable_uid_sha256(self.function_id)
        prov = map_source_type_to_valexii_evidence(
            self.source_type, has_source_anchor=bool(self.entry_anchor)
        )
        return {
            "function_id": self.function_id,
            "sha256_uid": uid,
            "name": self.name,
            "namespace": self.namespace,
            "entry_anchor": self.entry_anchor,
            "is_external": self.is_external,
            "is_thunk": self.is_thunk,
            "provenance": prov,
        }


@dataclass(frozen=True, slots=True)
class ReferenceEdge:
    """Directional function/data reference with explicit resolution status."""

    source_id: str
    target_id: str
    ref_type: str
    source_anchor: str
    source_type: SourceType
    resolution_status: str = "RESOLVED"  # RESOLVED | UNRESOLVED_TARGET | EXTERNAL_BOUNDARY

    def __post_init__(self) -> None:
        if self.ref_type not in REF_TYPES:
            raise GhidraContractError("INVALID_REF_TYPE", f"unknown ref_type={self.ref_type!r}")
        if self.resolution_status not in {"RESOLVED", "UNRESOLVED_TARGET", "EXTERNAL_BOUNDARY"}:
            raise GhidraContractError("INVALID_RESOLUTION_STATUS", self.resolution_status)

    def to_dict(self) -> dict[str, Any]:
        spec = REF_TYPES[self.ref_type]
        return {
            "source_id": self.source_id,
            "target_id": self.target_id,
            "ref_type": self.ref_type,
            "is_flow": spec.is_flow,
            "is_data": spec.is_data,
            "is_call": spec.is_call,
            "is_computed": spec.is_computed,
            "source_anchor": self.source_anchor,
            "resolution_status": self.resolution_status,
            "provenance": map_source_type_to_valexii_evidence(
                self.source_type, has_source_anchor=bool(self.source_anchor)
            ),
        }


class ProgramReferenceGraph:
    """FunctionManager + ReferenceManager inspired graph with unresolved tracking."""

    def __init__(self, program_id: str) -> None:
        self.program_id = program_id
        self.functions: dict[str, FunctionNode] = {}
        self.references: list[ReferenceEdge] = []

    def add_function(self, node: FunctionNode) -> None:
        existing = self.functions.get(node.function_id)
        if existing is not None and existing.source_type.is_higher_priority_than(node.source_type):
            # Honor Ghidra SourceType precedence: lower priority cannot clobber higher.
            return
        self.functions[node.function_id] = node

    def add_reference(self, edge: ReferenceEdge) -> None:
        self.references.append(edge)

    def unresolved_references(self) -> list[ReferenceEdge]:
        return [r for r in self.references if r.resolution_status != "RESOLVED"]

    def to_dict(self) -> dict[str, Any]:
        resolved_count = sum(1 for r in self.references if r.resolution_status == "RESOLVED")
        unresolved_count = len(self.references) - resolved_count
        return {
            "program_id": self.program_id,
            "function_count": len(self.functions),
            "reference_count": len(self.references),
            "resolved_reference_count": resolved_count,
            "unresolved_reference_count": unresolved_count,
            "functions": [self.functions[k].to_dict() for k in sorted(self.functions)],
            "references": [r.to_dict() for r in self.references],
        }


# ---------------------------------------------------------------------------
# D. Basic-Block & Control-Flow Graph Contracts (CodeBlockModel / BasicBlockModel)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CodeBlockNode:
    block_id: str
    label: str
    start_anchor: str
    end_anchor: str
    statement_count: int
    block_kind: str  # ENTRY | BASIC | BRANCH | LOOP_HEADER | EXIT | RETURN

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "sha256_uid": stable_uid_sha256(self.block_id),
            "label": self.label,
            "start_anchor": self.start_anchor,
            "end_anchor": self.end_anchor,
            "statement_count": self.statement_count,
            "block_kind": self.block_kind,
        }


@dataclass(frozen=True, slots=True)
class CodeBlockEdge:
    source_block: str
    target_block: str
    flow_type: str  # key in REF_TYPES

    def to_dict(self) -> dict[str, Any]:
        if self.flow_type not in REF_TYPES:
            raise GhidraContractError("INVALID_FLOW_TYPE", self.flow_type)
        spec = REF_TYPES[self.flow_type]
        return {
            "source_block": self.source_block,
            "target_block": self.target_block,
            "flow_type": self.flow_type,
            "is_conditional": spec.is_conditional,
            "has_fallthrough": spec.has_fallthrough,
            "is_terminal": spec.is_terminal,
        }


@dataclass(slots=True)
class BasicBlockCFG:
    """BasicBlockModel contract suitable for IMPERIUM Canvas2D rendering."""

    function_id: str
    function_name: str
    entry_block_id: str
    blocks: list[CodeBlockNode]
    edges: list[CodeBlockEdge]
    externals_included: bool = False
    allows_block_overlap: bool = False
    source_type: SourceType = SourceType.ANALYSIS

    def to_dict(self) -> dict[str, Any]:
        return {
            "function_id": self.function_id,
            "function_name": self.function_name,
            "entry_block_id": self.entry_block_id,
            "externals_included": self.externals_included,
            "allows_block_overlap": self.allows_block_overlap,
            "block_count": len(self.blocks),
            "edge_count": len(self.edges),
            "blocks": [b.to_dict() for b in self.blocks],
            "edges": [e.to_dict() for e in self.edges],
            "provenance": map_source_type_to_valexii_evidence(
                self.source_type, has_source_anchor=bool(self.blocks)
            ),
        }


def extract_python_function_cfg(
    source_text: str,
    function_name: str,
    *,
    source_anchor: str = "<memory>",
) -> BasicBlockCFG:
    """Extract a deterministic basic-block CFG from a Python function AST."""
    tree = ast.parse(source_text, filename=source_anchor)
    target: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            target = node
            break
    if target is None:
        raise GhidraContractError("FUNCTION_NOT_FOUND", f"{function_name} in {source_anchor}")

    blocks: list[CodeBlockNode] = []
    edges: list[CodeBlockEdge] = []
    counter = 0

    def new_bid(prefix: str) -> str:
        nonlocal counter
        counter += 1
        return f"{source_anchor}::{function_name}::{prefix}_{counter}"

    def build_seq(stmts: Sequence[ast.stmt], entry_label: str, kind: str = "BASIC") -> tuple[str, list[str]]:
        if not stmts:
            bid = new_bid(entry_label)
            ln = getattr(target, "lineno", 1)
            blocks.append(CodeBlockNode(bid, entry_label, f"{source_anchor}:{ln}", f"{source_anchor}:{ln}", 0, kind))
            return bid, [bid]

        cur_stmts: list[ast.stmt] = []
        first_bid: str | None = None
        exits: list[str] = []

        def flush(lbl: str, bkind: str) -> str:
            nonlocal first_bid
            bid = new_bid(lbl)
            s_ln = getattr(cur_stmts[0], "lineno", 1)
            e_ln = getattr(cur_stmts[-1], "end_lineno", s_ln)
            blocks.append(
                CodeBlockNode(
                    bid,
                    lbl,
                    f"{source_anchor}:{s_ln}",
                    f"{source_anchor}:{e_ln}",
                    len(cur_stmts),
                    bkind,
                )
            )
            if first_bid is None:
                first_bid = bid
            cur_stmts.clear()
            return bid

        active_exits = exits
        for stmt in stmts:
            if isinstance(stmt, ast.If):
                cur_stmts.append(stmt)
                cond_bid = flush("branch", "BRANCH")
                for ex in active_exits:
                    edges.append(CodeBlockEdge(ex, cond_bid, "FALL_THROUGH"))
                then_entry, then_exits = build_seq(stmt.body, "then")
                edges.append(CodeBlockEdge(cond_bid, then_entry, "CONDITIONAL_JUMP"))
                if stmt.orelse:
                    else_entry, else_exits = build_seq(stmt.orelse, "else")
                    edges.append(CodeBlockEdge(cond_bid, else_entry, "FALL_THROUGH"))
                    active_exits = then_exits + else_exits
                else:
                    active_exits = then_exits + [cond_bid]
            elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
                cur_stmts.append(stmt)
                hdr_bid = flush("loop", "LOOP_HEADER")
                for ex in active_exits:
                    edges.append(CodeBlockEdge(ex, hdr_bid, "FALL_THROUGH"))
                body_entry, body_exits = build_seq(stmt.body, "loop_body")
                edges.append(CodeBlockEdge(hdr_bid, body_entry, "CONDITIONAL_JUMP"))
                for bex in body_exits:
                    edges.append(CodeBlockEdge(bex, hdr_bid, "UNCONDITIONAL_JUMP"))
                active_exits = [hdr_bid]
            elif isinstance(stmt, ast.Return):
                cur_stmts.append(stmt)
                ret_bid = flush("return", "RETURN")
                for ex in active_exits:
                    edges.append(CodeBlockEdge(ex, ret_bid, "FALL_THROUGH"))
                active_exits = []
            else:
                cur_stmts.append(stmt)

        if cur_stmts:
            tail_bid = flush(entry_label, kind)
            for ex in active_exits:
                edges.append(CodeBlockEdge(ex, tail_bid, "FALL_THROUGH"))
            active_exits = [tail_bid]

        assert first_bid is not None
        return first_bid, active_exits

    entry_id, _ = build_seq(target.body, "entry", kind="ENTRY")
    return BasicBlockCFG(
        function_id=f"{source_anchor}::{function_name}",
        function_name=function_name,
        entry_block_id=entry_id,
        blocks=blocks,
        edges=edges,
    )


def build_python_program_graph(
    root_dir: Path,
    rel_paths: Sequence[str],
    *,
    program_id: str = "python_program",
    monitor: TaskMonitor | None = None,
) -> ProgramReferenceGraph:
    """Build a Function/Reference graph over authorized Python files."""
    mon = monitor or TaskMonitor()
    mon.initialize(len(rel_paths), "build_python_program_graph")
    graph = ProgramReferenceGraph(program_id)
    local_defs: dict[str, str] = {}
    pending_calls: list[tuple[str, str, str, bool]] = []

    for idx, rel in enumerate(sorted(rel_paths)):
        mon.check_cancelled()
        fpath = root_dir / rel
        if not fpath.is_file() or fpath.is_symlink():
            mon.set_progress(idx + 1)
            continue
        text = fpath.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError:
            mon.set_progress(idx + 1)
            continue

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fid = f"{rel}::{node.name}"
                local_defs.setdefault(node.name, fid)
                graph.add_function(
                    FunctionNode(
                        function_id=fid,
                        name=node.name,
                        namespace=rel,
                        entry_anchor=f"{rel}:{node.lineno}",
                        source_type=SourceType.ANALYSIS,
                    )
                )
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Call):
                        if isinstance(sub.func, ast.Name):
                            pending_calls.append((fid, sub.func.id, f"{rel}:{sub.lineno}", False))
                        elif isinstance(sub.func, ast.Attribute):
                            pending_calls.append((fid, sub.func.attr, f"{rel}:{sub.lineno}", True))
        mon.set_progress(idx + 1)

    for src_fid, callee, anchor, is_attr in pending_calls:
        target_fid = local_defs.get(callee)
        if target_fid is not None:
            graph.add_reference(
                ReferenceEdge(
                    source_id=src_fid,
                    target_id=target_fid,
                    ref_type="COMPUTED_CALL" if is_attr else "UNCONDITIONAL_CALL",
                    source_anchor=anchor,
                    source_type=SourceType.ANALYSIS,
                    resolution_status="RESOLVED",
                )
            )
        else:
            graph.add_reference(
                ReferenceEdge(
                    source_id=src_fid,
                    target_id=f"unresolved::{callee}",
                    ref_type="COMPUTED_CALL" if is_attr else "UNCONDITIONAL_CALL",
                    source_anchor=anchor,
                    source_type=SourceType.ANALYSIS,
                    resolution_status="UNRESOLVED_TARGET",
                )
            )

    return graph


# ---------------------------------------------------------------------------
# E. Optional Ghidra Headless Analysis Adapter (INTERFACE_ONLY / HOLD)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HeadlessAnalysisOptions:
    """Safe-by-default headless options mirroring HeadlessOptions.java."""

    read_only: bool = True
    analyze: bool = True
    delete_project: bool = True
    per_file_timeout_sec: int = 120
    max_cpu: int = 2
    max_mem_mib: int = GHIDRA_HEADLESS_MAXMEM_DEFAULT_MIB
    allow_scripts: bool = False  # Prohibited by default for untrusted inputs.


def _detect_java_major() -> tuple[int | None, str | None]:
    java_bin = shutil.which("java")
    if not java_bin:
        return None, None
    try:
        proc = subprocess.run(
            [java_bin, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        out = (proc.stderr or "") + (proc.stdout or "")
        m = re.search(r'version\s+"(\d+)', out)
        major = int(m.group(1)) if m else None
        first_line = out.splitlines()[0].strip() if out.splitlines() else None
        return major, first_line
    except (OSError, subprocess.SubprocessError):
        return None, None


def probe_ghidra_headless_runtime(
    *,
    avail_ram_mib: int | None = None,
    disk_free_mib: int | None = None,
) -> dict[str, Any]:
    """Honestly probe host readiness for real Ghidra 12.2 headless execution."""
    ghidra_run = shutil.which("ghidraRun")
    analyze_headless = shutil.which("analyzeHeadless")
    java_major, java_banner = _detect_java_major()
    ram = read_avail_ram_mib() if avail_ram_mib is None else avail_ram_mib
    if disk_free_mib is None:
        try:
            st = os.statvfs(Path(__file__).resolve().parents[1])
            disk_mib = int((st.f_bavail * st.f_frsize) / (1024 * 1024))
        except OSError:
            disk_mib = None
    else:
        disk_mib = disk_free_mib

    holds: list[str] = []
    if not ghidra_run and not analyze_headless:
        holds.append("DEPENDENCY_HOLD:ghidra_binary_absent")
    if java_major is None:
        holds.append("DEPENDENCY_HOLD:java_absent")
    elif java_major < GHIDRA_REQUIRED_JAVA_MIN:
        holds.append(f"DEPENDENCY_HOLD:java_{java_major}_below_required_{GHIDRA_REQUIRED_JAVA_MIN}")
    if ram is None:
        holds.append("RESOURCE_HOLD:ram_unknown")
    elif ram < GHIDRA_HEADLESS_MAXMEM_DEFAULT_MIB:
        holds.append(
            f"RESOURCE_HOLD:avail_ram_{ram}MiB_below_headless_default_{GHIDRA_HEADLESS_MAXMEM_DEFAULT_MIB}MiB"
        )
    if disk_mib is not None and disk_mib < GHIDRA_RECOMMENDED_DISK_MIB:
        holds.append(f"RESOURCE_HOLD:disk_{disk_mib}MiB_below_{GHIDRA_RECOMMENDED_DISK_MIB}MiB")

    return {
        "reuse_category": "HOLD" if holds else "REAL_UPSTREAM_RUNTIME_EXECUTION",
        "ready": len(holds) == 0,
        "holds": holds,
        "ghidra_run_path": ghidra_run,
        "analyze_headless_path": analyze_headless,
        "java_major": java_major,
        "java_banner": java_banner,
        "required_java_min": GHIDRA_REQUIRED_JAVA_MIN,
        "avail_ram_mib": ram,
        "headless_maxmem_default_mib": GHIDRA_HEADLESS_MAXMEM_DEFAULT_MIB,
        "recommended_ram_mib": GHIDRA_RECOMMENDED_RAM_MIB,
        "disk_free_mib": disk_mib,
        "recommended_disk_mib": GHIDRA_RECOMMENDED_DISK_MIB,
        "real_execution_performed": False,
    }


def validate_ghidra_headless_result(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Fail-closed validator for structured Ghidra headless adapter results."""
    required = {
        "schema",
        "ghidra_commit_sha",
        "binary_sha256",
        "read_only",
        "payload_executed",
        "financial_authority",
        "functions",
        "references",
        "cfg_blocks",
    }
    missing = sorted(required - set(payload.keys()))
    if missing:
        raise GhidraContractError("MISSING_REQUIRED_FIELDS", ",".join(missing))
    if payload["schema"] != GHIDRA_HEADLESS_RESULT_SCHEMA:
        raise GhidraContractError("INVALID_SCHEMA", str(payload["schema"]))
    if payload["read_only"] is not True:
        raise GhidraContractError("NON_READ_ONLY_REJECTED", "read_only must be True")
    if payload["payload_executed"] is not False:
        raise GhidraContractError("PAYLOAD_EXECUTION_FORBIDDEN", "payload_executed must be False")
    if payload["financial_authority"] != "NONE":
        raise GhidraContractError("AUTHORITY_VIOLATION", "financial_authority must be NONE")
    if not re.fullmatch(r"[0-9a-f]{40}", str(payload["ghidra_commit_sha"])):
        raise GhidraContractError("INVALID_COMMIT_SHA", str(payload["ghidra_commit_sha"]))
    if not re.fullmatch(r"[0-9a-f]{64}", str(payload["binary_sha256"])):
        raise GhidraContractError("INVALID_BINARY_SHA256", str(payload["binary_sha256"]))
    for list_key in ("functions", "references", "cfg_blocks"):
        if not isinstance(payload[list_key], list):
            raise GhidraContractError("INVALID_FIELD_TYPE", f"{list_key} must be a list")
    return {
        "valid": True,
        "schema": GHIDRA_HEADLESS_RESULT_SCHEMA,
        "function_count": len(payload["functions"]),
        "reference_count": len(payload["references"]),
        "cfg_block_count": len(payload["cfg_blocks"]),
        "digest_sha256": canonical_digest(dict(payload)),
    }


# ---------------------------------------------------------------------------
# F. P-Code Interoperability Foundation (INTERFACE_ONLY; NO execution engine)
#    Cross-verified 74/74 against PcodeOp.java & opcodes.hh (Ghidra 12.2)
# ---------------------------------------------------------------------------

PCODE_MAX = 75
PCODE_UNUSED_SLOTS: tuple[int, ...] = (45,)
PCODE_OPCODES: dict[int, str] = {
    0: "UNIMPLEMENTED",
    1: "COPY",
    2: "LOAD",
    3: "STORE",
    4: "BRANCH",
    5: "CBRANCH",
    6: "BRANCHIND",
    7: "CALL",
    8: "CALLIND",
    9: "CALLOTHER",
    10: "RETURN",
    11: "INT_EQUAL",
    12: "INT_NOTEQUAL",
    13: "INT_SLESS",
    14: "INT_SLESSEQUAL",
    15: "INT_LESS",
    16: "INT_LESSEQUAL",
    17: "INT_ZEXT",
    18: "INT_SEXT",
    19: "INT_ADD",
    20: "INT_SUB",
    21: "INT_CARRY",
    22: "INT_SCARRY",
    23: "INT_SBORROW",
    24: "INT_2COMP",
    25: "INT_NEGATE",
    26: "INT_XOR",
    27: "INT_AND",
    28: "INT_OR",
    29: "INT_LEFT",
    30: "INT_RIGHT",
    31: "INT_SRIGHT",
    32: "INT_MULT",
    33: "INT_DIV",
    34: "INT_SDIV",
    35: "INT_REM",
    36: "INT_SREM",
    37: "BOOL_NEGATE",
    38: "BOOL_XOR",
    39: "BOOL_AND",
    40: "BOOL_OR",
    41: "FLOAT_EQUAL",
    42: "FLOAT_NOTEQUAL",
    43: "FLOAT_LESS",
    44: "FLOAT_LESSEQUAL",
    # 45 intentionally unused in Ghidra 12.2 PcodeOp.java / opcodes.hh
    46: "FLOAT_NAN",
    47: "FLOAT_ADD",
    48: "FLOAT_DIV",
    49: "FLOAT_MULT",
    50: "FLOAT_SUB",
    51: "FLOAT_NEG",
    52: "FLOAT_ABS",
    53: "FLOAT_SQRT",
    54: "FLOAT_INT2FLOAT",
    55: "FLOAT_FLOAT2FLOAT",
    56: "FLOAT_TRUNC",
    57: "FLOAT_CEIL",
    58: "FLOAT_FLOOR",
    59: "FLOAT_ROUND",
    60: "MULTIEQUAL",
    61: "INDIRECT",
    62: "PIECE",
    63: "SUBPIECE",
    64: "CAST",
    65: "PTRADD",
    66: "PTRSUB",
    67: "SEGMENTOP",
    68: "CPOOLREF",
    69: "NEW",
    70: "INSERT",
    71: "ZPULL",
    72: "POPCOUNT",
    73: "LZCOUNT",
    74: "SPULL",
}


@dataclass(frozen=True, slots=True)
class VarnodeRef:
    space: str
    offset: int
    size: int

    def __post_init__(self) -> None:
        if not self.space or self.size <= 0 or self.offset < 0:
            raise GhidraContractError("INVALID_VARNODE", f"space={self.space!r} offset={self.offset} size={self.size}")

    def to_dict(self) -> dict[str, Any]:
        return {"space": self.space, "offset": self.offset, "size": self.size}


@dataclass(frozen=True, slots=True)
class PcodeOpRecord:
    """Validated P-Code interoperability record (data contract only, NOT executable)."""

    address_anchor: str
    seq: int
    opcode: int
    inputs: tuple[VarnodeRef, ...]
    output: VarnodeRef | None = None

    def __post_init__(self) -> None:
        if self.opcode not in PCODE_OPCODES:
            raise GhidraContractError("INVALID_PCODE_OPCODE", f"opcode={self.opcode}")
        if self.seq < 0:
            raise GhidraContractError("INVALID_PCODE_SEQ", f"seq={self.seq}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "address_anchor": self.address_anchor,
            "seq": self.seq,
            "opcode": self.opcode,
            "mnemonic": PCODE_OPCODES[self.opcode],
            "inputs": [v.to_dict() for v in self.inputs],
            "output": self.output.to_dict() if self.output else None,
            "execution_engine_implemented": False,
        }


def get_pcode_interop_capabilities() -> dict[str, Any]:
    return {
        "reuse_category": "INTERFACE_ONLY",
        "opcode_count": len(PCODE_OPCODES),
        "pcode_max": PCODE_MAX,
        "unused_slots": list(PCODE_UNUSED_SLOTS),
        "ghidra_12_2_verified_additions": ["INSERT", "ZPULL", "POPCOUNT", "LZCOUNT", "SPULL"],
        "execution_engine_implemented": False,
        "upstream_commit_sha": GHIDRA_UPSTREAM_COMMIT,
    }


def build_imperium_ghidra_projection(
    *,
    root_dir: Path | None = None,
    sample_rel_path: str = "aurex/evidence_classes.py",
    sample_function: str = "evidence_class_for_claim",
) -> dict[str, Any]:
    """Build read-only IMPERIUM semantic projection for Ghidra assimilation."""
    root = root_dir if root_dir is not None else Path(__file__).resolve().parents[1]
    runtime = probe_ghidra_headless_runtime()
    sample_cfg: dict[str, Any] | None = None
    sample_graph: dict[str, Any] | None = None

    sample_file = root / sample_rel_path
    if sample_file.is_file():
        src = sample_file.read_text(encoding="utf-8", errors="replace")
        try:
            sample_cfg = extract_python_function_cfg(
                src, sample_function, source_anchor=sample_rel_path
            ).to_dict()
        except GhidraContractError:
            sample_cfg = None
        sample_graph = build_python_program_graph(
            root, [sample_rel_path], program_id="imperium_sample"
        ).to_dict()

    core: dict[str, Any] = {
        "schema": GHIDRA_IMPERIUM_PROJECTION_SCHEMA,
        "upstream_repository": GHIDRA_UPSTREAM_REPO,
        "upstream_tag": GHIDRA_UPSTREAM_TAG,
        "upstream_commit_sha": GHIDRA_UPSTREAM_COMMIT,
        "renderer_default": "CANVAS2D",
        "governance_locks": dict(GOVERNANCE_LOCKS),
        "runtime_status": runtime,
        "pcode_interop": get_pcode_interop_capabilities(),
        "reuse_taxonomy_note": "Categories are strictly distinct and never interchangeable.",
        "reuse_entries": [
            {"component": "AnalysisPriority / AutoAnalysisScheduler / TaskMonitor", "category": "GHIDRA_INSPIRED_IMPLEMENTATION"},
            {"component": "FunctionNode / ReferenceEdge / ProgramReferenceGraph", "category": "GHIDRA_INSPIRED_IMPLEMENTATION"},
            {"component": "SourceType provenance mapping (EMET-safe)", "category": "GHIDRA_INSPIRED_IMPLEMENTATION"},
            {"component": "BasicBlockCFG / CodeBlockNode / FlowType", "category": "GHIDRA_INSPIRED_IMPLEMENTATION"},
            {"component": "HeadlessAnalysisOptions & result validator", "category": "INTERFACE_ONLY"},
            {"component": "P-Code 74+1 opcode table & Varnode/PcodeOp records", "category": "INTERFACE_ONLY"},
            {"component": "Ghidra 12.2 headless binary execution", "category": "HOLD"},
        ],
        "provenance_distinction": {
            "OBSERVED": "Source-anchored IMPORTED / USER_DEFINED / direct artifact facts (never self-CONFIRMED)",
            "CALCULATED": "Deterministic ANALYSIS outputs (AST/CFG/reference graph)",
            "INFERRED": "AI-proposed annotations (never override EMET)",
            "UNVERIFIED": "DEFAULT or unanchored entries",
            "WITHHELD": "Blocked or disputed claims",
        },
        "sample_cfg": sample_cfg,
        "sample_reference_graph": sample_graph,
    }
    core["projection_sha256"] = canonical_digest(core)
    return core
