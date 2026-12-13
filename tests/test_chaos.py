"""Offline chaos suite validates actual smoke handling and its own verdict."""

import asyncio

import pytest
from unittest.mock import AsyncMock, patch

from core.chaos import run_offline_chaos


def test_offline_chaos_expected_faults_and_recovery():
    report = asyncio.run(run_offline_chaos())
    assert report["execution_mode"] == "synthetic"
    assert report["scenario"] == "rpc-chaos-offline-v1"
    assert report["status"] == "pass"
    assert len(report["steps"]) == 6
    assert all(step["status"] == "pass" for step in report["steps"])
    by_name = {step["step"]: step["evidence"] for step in report["steps"]}
    assert by_name["wrong_chain"]["observed_calls"] == 1
    assert by_name["baseline"]["observed_methods"] == [
        "eth_chainId", "eth_blockNumber", "eth_getBlockByNumber",
    ]
    assert by_name["rpc_failure"]["observed_status"] == "inconclusive"
    assert by_name["timeout"]["checks"][0]["reason"] == "timeout"
    assert by_name["invalid_block"]["observed_status"] == "fail"
    assert by_name["recovery"]["observed_status"] == "pass"


def test_regressed_runner_cannot_pass_chaos():
    fake = {"status": "pass", "steps": [{"status": "pass"}] * 3, "duration_ms": 0}
    with patch("core.chaos.run_rpc_smoke", new=AsyncMock(return_value=fake)):
        report = asyncio.run(run_offline_chaos())
    assert report["status"] == "fail"
    assert report["reason"] == "synthetic_fault_check_failed"
    assert any(step["status"] == "fail" for step in report["steps"])


def test_unexpected_fixture_method_cannot_be_reported_as_success():
    async def broken_runner(chain, rpc, **kwargs):
        with pytest.raises(AssertionError, match="Unexpected fixture request"):
            await rpc("unexpected_read_method", [])
        return {"status": "pass", "steps": [{"status": "pass"}] * 3, "duration_ms": 0}

    with patch("core.chaos.run_rpc_smoke", side_effect=broken_runner):
        report = asyncio.run(run_offline_chaos())
    assert report["status"] == "fail"
    assert report["steps"][0]["evidence"]["observed_methods"] == ["unexpected_read_method"]
