"""Typed Pydantic AI agent contracts for AUESKLIS orchestration (audit layer).

Uses official upstream ``pydantic-ai-slim`` with NO provider extras and executes
strictly against a deterministic ``TestModel``.

NON-DELEGABLE INVARIANTS:
- Clearly separates ``real_framework_execution: True`` from
  ``external_ai_inference_performed: False``.
- Read-only model-independent tool contracts bound to existing AUESKLIS
  checkpoint/handoff receipts and authorized synthetic DISPATER fixtures.
- Unknown or unavailable quota strictly maps to ``HOLD`` (never ``ALLOW``).
- Preserves ``financial_authority == "NONE"``, ``production == "HOLD"``,
  ``paid_fallback == "OFF"``, ``confirmed_recovery_usd == "0.00"``.
"""

from __future__ import annotations

import importlib.metadata
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.models.test import TestModel

from aurex.audit_duckdb_reconcile import load_authorized_fixture
from aurex.auesklis import AuesklisOrchestrator

AUESKLIS_AGENT_SCHEMA = "valexii.audit.auesklis_agent.v1"

QuotaState = Literal["UNKNOWN_HOLD", "EXHAUSTED_HOLD", "UNAVAILABLE_HOLD", "LOCAL_ONLY"]
TriageAction = Literal["HOLD", "REVIEW_CHECKPOINT", "REVIEW_DISCREPANCY"]


class AuesklisTriageOutput(BaseModel):
    """Strict typed output contract for AUESKLIS advisory triage runs."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["valexii.audit.auesklis_agent.v1"] = AUESKLIS_AGENT_SCHEMA
    task_id: str = Field(min_length=1, max_length=128)
    generation: int = Field(ge=1)
    recommended_action: TriageAction
    latest_checkpoint_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    rationale: str = Field(min_length=1, max_length=512)
    quota_state: QuotaState = "UNKNOWN_HOLD"
    real_framework_execution: Literal[True] = True
    external_ai_inference_performed: Literal[False] = False
    financial_authority: Literal["NONE"] = "NONE"
    production: Literal["HOLD"] = "HOLD"
    paid_fallback: Literal["OFF"] = "OFF"
    confirmed_recovery_usd: Literal["0.00"] = "0.00"


@dataclass(frozen=True, slots=True)
class AuesklisAgentDeps:
    """Strictly read-only dependencies injected into AUESKLIS agent tools."""

    orchestrator: AuesklisOrchestrator
    task_id: str
    generation: int
    dataset: Literal["mesa_october", "mesa_revised"] = "mesa_october"
    observed_quota_state: str = "UNKNOWN"


def enforce_quota_hold(raw_quota_state: str | None) -> tuple[QuotaState, bool]:
    """Fail-closed quota gate: UNKNOWN/UNAVAILABLE never defaults to ALLOW."""
    normalized = str(raw_quota_state or "UNKNOWN").strip().upper()
    if normalized in ("EXHAUSTED", "RATE_LIMITED", "QUOTA_EXHAUSTED"):
        return "EXHAUSTED_HOLD", False
    if normalized in ("UNAVAILABLE", "OFFLINE", "ABSENT"):
        return "UNAVAILABLE_HOLD", False
    if normalized == "LOCAL_ONLY_NO_EXTERNAL_CALL":
        return "LOCAL_ONLY", True
    return "UNKNOWN_HOLD", False


def build_auesklis_triage_agent() -> Agent[AuesklisAgentDeps, AuesklisTriageOutput]:
    """Build a model-independent Pydantic AI Agent with read-only tool contracts."""
    agent: Agent[AuesklisAgentDeps, AuesklisTriageOutput] = Agent(
        model=None,
        deps_type=AuesklisAgentDeps,
        output_type=AuesklisTriageOutput,
        instructions=(
            "You are a strictly read-only VALEXII/AUESKLIS advisory triage agent. "
            "Never grant authority, never confirm financial recovery, always keep "
            "PRODUCTION=HOLD and PAID_FALLBACK=OFF."
        ),
        defer_model_check=True,
    )

    @agent.tool
    def get_handoff_receipt(ctx: RunContext[AuesklisAgentDeps]) -> dict[str, object]:
        """Read-only AUESKLIS handoff receipt bound to the latest checkpoint SHA-256."""
        return ctx.deps.orchestrator.export_handoff_receipt(
            ctx.deps.task_id,
            ctx.deps.generation,
        )

    @agent.tool
    def get_fixture_reconciliation_summary(ctx: RunContext[AuesklisAgentDeps]) -> dict[str, object]:
        """Read-only summary of an authorized synthetic DISPATER fixture."""
        fixture, fixture_sha = load_authorized_fixture(ctx.deps.dataset)
        fin = fixture.get("financial_summary", {})
        return {
            "dataset": ctx.deps.dataset,
            "fixture_sha256": fixture_sha,
            "finding_count": int(fixture.get("finding_count", len(fixture.get("findings", [])))),
            "identified_exposure_usd": str(fin["identified_exposure_usd"]),
            "confirmed_recovery_usd": "0.00",
            "financial_authority": "NONE",
            "production": "HOLD",
        }

    return agent


def run_deterministic_auesklis_triage(
    deps: AuesklisAgentDeps,
    *,
    prompt: str = "Inspect checkpoint handoff and fixture reconciliation summary (read-only).",
) -> dict[str, object]:
    """Execute the real upstream pydantic-ai-slim framework with deterministic TestModel."""
    quota_state, external_allowed = enforce_quota_hold(deps.observed_quota_state)
    receipt = deps.orchestrator.export_handoff_receipt(deps.task_id, deps.generation)
    latest_sha = receipt.get("latest_checkpoint_sha256")
    if receipt.get("authority") != "NONE" or receipt.get("production") != "HOLD":
        raise ValueError("AUTHORITY_INVARIANT_VIOLATION: handoff receipt escaped HOLD/NONE")

    agent = build_auesklis_triage_agent()
    recommended: TriageAction = "HOLD" if not external_allowed else "REVIEW_CHECKPOINT"
    deterministic_output = {
        "schema_version": AUESKLIS_AGENT_SCHEMA,
        "task_id": deps.task_id,
        "generation": deps.generation,
        "recommended_action": recommended,
        "latest_checkpoint_sha256": latest_sha,
        "rationale": (
            f"Deterministic TestModel executed read-only tools for {deps.task_id} "
            f"(gen={deps.generation}, checkpoints={receipt.get('checkpoint_count')}, "
            f"quota_state={quota_state}). No external AI inference performed."
        ),
        "quota_state": quota_state,
        "real_framework_execution": True,
        "external_ai_inference_performed": False,
        "financial_authority": "NONE",
        "production": "HOLD",
        "paid_fallback": "OFF",
        "confirmed_recovery_usd": "0.00",
    }

    test_model = TestModel(
        call_tools="all",
        custom_output_args=deterministic_output,
        model_name="deterministic_test_model",
    )
    run_result = agent.run_sync(prompt, deps=deps, model=test_model)
    output: AuesklisTriageOutput = run_result.output

    # Extract actual tool calls invoked by Pydantic AI's execution loop
    tool_calls_observed: list[str] = []
    tool_returns_observed: list[str] = []
    for msg in run_result.all_messages():
        for part in getattr(msg, "parts", ()):
            pk = getattr(part, "part_kind", None)
            if pk == "tool-call":
                tool_calls_observed.append(str(getattr(part, "tool_name", "")))
            elif pk == "tool-return":
                tool_returns_observed.append(str(getattr(part, "tool_name", "")))

    ver = str(importlib.metadata.version("pydantic-ai-slim"))
    return {
        "pydantic_ai_slim_version": ver,
        "model_used": "TestModel(deterministic_test_model)",
        "real_framework_execution": True,
        "external_ai_inference_performed": False,
        "external_inference_allowed": False,
        "quota_state": quota_state,
        "tool_calls_observed": sorted(set(tool_calls_observed)),
        "tool_returns_observed": sorted(set(tool_returns_observed)),
        "output": output.model_dump(),
        "handoff_receipt": receipt,
    }
