"""Local read-only MCP server & client connected to DISPATER evidence and reconciliation (surface layer).

Built on official upstream ``mcp`` SDK (v2 ``MCPServer`` / ``Client``).

NON-DELEGABLE INVARIANTS:
- Strictly read-only tools and resources (zero writes, zero mutations, zero network calls).
- Every tool call requires an explicit bearer token verified via ``hmac.compare_digest``.
- Structured Pydantic output validation enforces ``financial_authority == "NONE"``,
  ``confirmed_recovery_usd == "0.00"``, and ``production == "HOLD"``.
- Rejects unauthorized write/mutation attempts fail-closed.
"""

from __future__ import annotations

import hmac
import json
import os
from typing import Any, Literal

from mcp.client import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from aurex.audit_duckdb_reconcile import (
    AUTHORIZED_FIXTURES,
    load_authorized_fixture,
    reconcile_fixture_with_duckdb,
)

MCP_READONLY_SCHEMA = "valexii.surface.mcp_readonly.v1"
DEFAULT_TOKEN_ENV = "DISPATER_MCP_READ_TOKEN"

DatasetName = Literal["mesa_october", "mesa_revised"]


class FixtureSummaryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["valexii.surface.mcp_readonly.v1"] = MCP_READONLY_SCHEMA
    dataset: DatasetName
    fixture_sha256: str = Field(min_length=64, max_length=64)
    dataset_type: Literal["SYNTHETIC_ONLY"] = "SYNTHETIC_ONLY"
    finding_count: int = Field(ge=0)
    identified_exposure_usd: str
    confirmed_recovery_usd: Literal["0.00"] = "0.00"
    financial_authority: Literal["NONE"] = "NONE"
    production: Literal["HOLD"] = "HOLD"


class FindingEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str
    code: str
    exposure_class: str
    exposure_usd: str
    qualification: str
    finding_sha256: str


class FindingsListOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["valexii.surface.mcp_readonly.v1"] = MCP_READONLY_SCHEMA
    dataset: DatasetName
    fixture_sha256: str = Field(min_length=64, max_length=64)
    count: int = Field(ge=0)
    findings: list[FindingEntry]
    confirmed_recovery_usd: Literal["0.00"] = "0.00"
    financial_authority: Literal["NONE"] = "NONE"
    production: Literal["HOLD"] = "HOLD"


class ReconciliationVerificationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["valexii.surface.mcp_readonly.v1"] = MCP_READONLY_SCHEMA
    dataset: DatasetName
    fixture_sha256: str = Field(min_length=64, max_length=64)
    reconciliation_status: Literal["RECONCILED_EXACT_CENTS", "DISPUTED_FINDING"]
    reconciled: bool
    duckdb_version: str
    duckdb_total_usd: str
    decimal_reference_usd: str
    fixture_reported_usd: str
    by_exposure_class_match: bool
    confirmed_recovery_usd: Literal["0.00"] = "0.00"
    financial_authority: Literal["NONE"] = "NONE"
    production: Literal["HOLD"] = "HOLD"


class AuthorizationDeniedError(PermissionError):
    """Raised when an MCP read token is missing or invalid."""


class UnauthorizedWriteError(PermissionError):
    """Raised when any write or mutation tool is requested on the read-only server."""


def _require_read_token(supplied: str, expected: str) -> None:
    if not expected or not isinstance(supplied, str) or not supplied:
        raise AuthorizationDeniedError("AUTHORIZATION_DENIED: missing or empty read token")
    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        raise AuthorizationDeniedError("AUTHORIZATION_DENIED: invalid read token")


def _read_only_annotations() -> ToolAnnotations:
    return ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )


def build_readonly_mcp_server(*, read_token: str) -> MCPServer:
    """Create a local read-only MCPServer bound to authorized DISPATER synthetic fixtures."""
    if not isinstance(read_token, str) or len(read_token) < 16:
        raise ValueError("INVALID_READ_TOKEN: read_token must be a string of >= 16 characters")

    server = MCPServer(
        name="dispater-readonly-evidence",
        instructions=(
            "Strictly read-only DISPATER evidence and reconciliation interface. "
            "No writes, no financial authority (NONE), PRODUCTION=HOLD."
        ),
    )
    ro = _read_only_annotations()

    @server.tool(
        name="dispater_get_fixture_summary",
        description="Read summary totals and SHA-256 provenance for an authorized synthetic DISPATER fixture.",
        annotations=ro,
        structured_output=True,
    )
    def dispater_get_fixture_summary(dataset: DatasetName, auth_token: str) -> FixtureSummaryOutput:
        _require_read_token(auth_token, read_token)
        fixture, fixture_sha = load_authorized_fixture(dataset)
        fin = fixture.get("financial_summary", {})
        return FixtureSummaryOutput(
            dataset=dataset,
            fixture_sha256=fixture_sha,
            finding_count=int(fixture.get("finding_count", len(fixture.get("findings", [])))),
            identified_exposure_usd=str(fin["identified_exposure_usd"]),
        )

    @server.tool(
        name="dispater_list_findings",
        description="List findings for an authorized synthetic DISPATER fixture with optional exposure_class filter.",
        annotations=ro,
        structured_output=True,
    )
    def dispater_list_findings(
        dataset: DatasetName,
        auth_token: str,
        exposure_class: str | None = None,
    ) -> FindingsListOutput:
        _require_read_token(auth_token, read_token)
        fixture, fixture_sha = load_authorized_fixture(dataset)
        raw_findings = fixture.get("findings", [])
        out: list[FindingEntry] = []
        for item in raw_findings:
            if exposure_class is not None and item.get("exposure_class") != exposure_class:
                continue
            out.append(
                FindingEntry(
                    finding_id=str(item["finding_id"]),
                    code=str(item["code"]),
                    exposure_class=str(item["exposure_class"]),
                    exposure_usd=str(item["exposure_usd"]),
                    qualification=str(item["qualification"]),
                    finding_sha256=str(item["finding_sha256"]),
                )
            )
        return FindingsListOutput(
            dataset=dataset,
            fixture_sha256=fixture_sha,
            count=len(out),
            findings=out,
        )

    @server.tool(
        name="dispater_verify_reconciliation",
        description="Independently cross-check synthetic DISPATER fixture totals using locked DuckDB vs Python Decimal.",
        annotations=ro,
        structured_output=True,
    )
    def dispater_verify_reconciliation(
        dataset: DatasetName,
        auth_token: str,
    ) -> ReconciliationVerificationOutput:
        _require_read_token(auth_token, read_token)
        res = reconcile_fixture_with_duckdb(dataset, query_id="fixture_by_exposure_class_v1")
        return ReconciliationVerificationOutput(
            dataset=dataset,
            fixture_sha256=str(res["fixture_sha256"]),
            reconciliation_status=res["reconciliation_status"],
            reconciled=bool(res["reconciled"]),
            duckdb_version=str(res["duckdb_version"]),
            duckdb_total_usd=str(res["duckdb_total_usd"]),
            decimal_reference_usd=str(res["decimal_reference_usd"]),
            fixture_reported_usd=str(res["fixture_reported_usd"]),
            by_exposure_class_match=bool(res["by_exposure_class_match"]),
        )

    @server.resource(
        "dispater://fixtures/{dataset}/summary",
        name="dispater_fixture_summary_resource",
        description="Read-only JSON summary resource for an authorized synthetic DISPATER fixture.",
        mime_type="application/json",
    )
    def fixture_summary_resource(dataset: str) -> str:
        if dataset not in AUTHORIZED_FIXTURES:
            raise ValueError(f"UNAUTHORIZED_FIXTURE: {dataset!r}")
        fixture, fixture_sha = load_authorized_fixture(dataset)
        fin = fixture.get("financial_summary", {})
        payload = FixtureSummaryOutput(
            dataset=dataset,  # type: ignore[arg-type]
            fixture_sha256=fixture_sha,
            finding_count=int(fixture.get("finding_count", len(fixture.get("findings", [])))),
            identified_exposure_usd=str(fin["identified_exposure_usd"]),
        )
        return json.dumps(payload.model_dump(), sort_keys=True)

    return server


async def query_readonly_mcp(
    server: MCPServer,
    *,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Execute one real upstream MCP Client request against the given MCPServer."""
    async with Client(server) as client:
        result = await client.call_tool(tool_name, arguments)
        return {
            "is_error": bool(result.is_error),
            "structured_content": result.structured_content,
            "content_text": [getattr(c, "text", "") for c in (result.content or [])],
        }


def main() -> None:
    token = os.environ.get(DEFAULT_TOKEN_ENV, "")
    if len(token) < 16:
        raise SystemExit(f"{DEFAULT_TOKEN_ENV} must be set to a token of >= 16 characters")
    server = build_readonly_mcp_server(read_token=token)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
