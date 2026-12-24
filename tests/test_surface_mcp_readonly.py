"""Tests for official upstream MCP v2 read-only server and client bound to DISPATER fixtures."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import sys
from pathlib import Path

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from aurex.surface_mcp_readonly import (
    DEFAULT_TOKEN_ENV,
    FixtureSummaryOutput,
    ReconciliationVerificationOutput,
    build_readonly_mcp_server,
)

ROOT = Path(__file__).resolve().parents[1]


def test_mcp_in_process_roundtrip_auth_validation_and_write_rejection() -> None:
    token = secrets.token_urlsafe(24)
    server = build_readonly_mcp_server(read_token=token)

    async def _run() -> None:
        async with Client(server) as client:
            tools_res = await client.list_tools()
            tool_names = sorted(t.name for t in tools_res.tools)
            assert tool_names == [
                "dispater_get_fixture_summary",
                "dispater_list_findings",
                "dispater_verify_reconciliation",
            ]
            for tool in tools_res.tools:
                assert tool.annotations is not None
                assert tool.annotations.read_only_hint is True
                assert tool.annotations.destructive_hint is False
                assert tool.annotations.open_world_hint is False

            # Valid read-only summary + structured Pydantic validation
            sum_res = await client.call_tool(
                "dispater_get_fixture_summary",
                {"dataset": "mesa_october", "auth_token": token},
            )
            assert sum_res.is_error is False
            summary = FixtureSummaryOutput.model_validate(sum_res.structured_content)
            assert summary.finding_count == 9
            assert summary.identified_exposure_usd == "19100.25"
            assert summary.confirmed_recovery_usd == "0.00"
            assert summary.financial_authority == "NONE"
            assert summary.production == "HOLD"

            # Valid findings filter
            f_res = await client.call_tool(
                "dispater_list_findings",
                {
                    "dataset": "mesa_october",
                    "auth_token": token,
                    "exposure_class": "POTENTIAL_OVERBILLING",
                },
            )
            assert f_res.is_error is False
            assert f_res.structured_content["count"] == 1
            assert f_res.structured_content["findings"][0]["exposure_usd"] == "625.25"

            # Valid DuckDB cross-check reconciliation via MCP
            rec_res = await client.call_tool(
                "dispater_verify_reconciliation",
                {"dataset": "mesa_october", "auth_token": token},
            )
            assert rec_res.is_error is False
            rec = ReconciliationVerificationOutput.model_validate(rec_res.structured_content)
            assert rec.reconciled is True
            assert rec.reconciliation_status == "RECONCILED_EXACT_CENTS"
            assert rec.duckdb_total_usd == rec.decimal_reference_usd == "19100.25"
            assert rec.financial_authority == "NONE"

            # Read-only resource fetch
            res_out = await client.read_resource("dispater://fixtures/mesa_october/summary")
            res_json = json.loads(res_out.contents[0].text)
            assert res_json["identified_exposure_usd"] == "19100.25"

            # Invalid / missing authorization token MUST fail closed
            bad_auth = await client.call_tool(
                "dispater_get_fixture_summary",
                {"dataset": "mesa_october", "auth_token": "wrong-token-value"},
            )
            assert bad_auth.is_error is True

            # Unauthorized fixture / schema validation failure
            bad_ds = await client.call_tool(
                "dispater_get_fixture_summary",
                {"dataset": "customer_live_prod", "auth_token": token},
            )
            assert bad_ds.is_error is True

            # Unauthorized write tool MUST be rejected
            write_res = await client.call_tool(
                "dispater_approve_payment",
                {"dataset": "mesa_october", "amount_usd": "19100.25"},
            )
            assert write_res.is_error is True

    asyncio.run(_run())


def test_mcp_real_stdio_subprocess_roundtrip() -> None:
    token = secrets.token_urlsafe(24)
    env = dict(os.environ)
    env[DEFAULT_TOKEN_ENV] = token
    env["PYTHONPATH"] = str(ROOT)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "aurex.surface_mcp_readonly"],
        env=env,
    )

    async def _run_stdio() -> None:
        async with Client(params, read_timeout_seconds=15.0) as client:
            res = await client.call_tool(
                "dispater_get_fixture_summary",
                {"dataset": "mesa_revised", "auth_token": token},
            )
            assert res.is_error is False
            parsed = FixtureSummaryOutput.model_validate(res.structured_content)
            assert parsed.dataset == "mesa_revised"
            assert parsed.financial_authority == "NONE"
            assert parsed.confirmed_recovery_usd == "0.00"

    asyncio.run(_run_stdio())


def test_mcp_rejects_short_token() -> None:
    with pytest.raises(ValueError, match="INVALID_READ_TOKEN"):
        build_readonly_mcp_server(read_token="short")
