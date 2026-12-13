"""No HTTP transport: test bounded concurrency and sample isolation."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from core.loadcheck import run_offline_load


@pytest.mark.parametrize(("runs", "concurrency"), [(1, 1), (12, 3), (24, 4)])
def test_isolated_samples_and_peak(runs, concurrency):
    report = asyncio.run(run_offline_load(runs=runs, concurrency=concurrency))
    assert report["scenario"] == "rpc-load-offline-v1"
    assert report["execution_mode"] == "synthetic"
    assert report["status"] == "pass"
    assert report["metrics"]["peak_fixture_calls"] == concurrency
    assert report["metrics"]["completed_runs"] == runs
    assert 0 <= report["metrics"]["p50_sample_ms"] <= report["metrics"]["p95_sample_ms"]
    assert len({s["evidence"]["sample_run_id"] for s in report["steps"]}) == runs
    for i, step in enumerate(report["steps"], 1):
        assert step["evidence"]["observed_heights"] == [i, i]


@pytest.mark.parametrize("kwargs", [
    {"runs": 0}, {"runs": 25}, {"runs": True}, {"concurrency": 0},
    {"concurrency": 5}, {"concurrency": True}, {"runs": 2, "concurrency": 3},
])
def test_invalid_limits(kwargs):
    with pytest.raises(ValueError):
        asyncio.run(run_offline_load(**kwargs))


def test_runner_regression_fails():
    fake = {"status": "pass", "steps": [], "run_id": "duplicate", "duration_ms": 0}
    with patch("core.loadcheck.run_rpc_smoke", new=AsyncMock(return_value=fake)):
        report = asyncio.run(run_offline_load(runs=2, concurrency=2))
    assert report["status"] == "fail"
    assert all(s["status"] == "fail" for s in report["steps"])


def test_cancel_propagates():
    with patch("core.loadcheck.run_rpc_smoke", new=AsyncMock(side_effect=asyncio.CancelledError)):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(run_offline_load(runs=1, concurrency=1))


def test_unexpected_fixture_call_and_wrong_params_fail():
    async def broken_runner(chain, rpc, **kwargs):
        with pytest.raises(AssertionError, match="Unexpected fixture request"):
            await rpc("eth_getBlockByNumber", ["0x999", False])
        return {"status": "pass", "steps": [], "run_id": "fixture", "duration_ms": 0}

    with patch("core.loadcheck.run_rpc_smoke", side_effect=broken_runner):
        report = asyncio.run(run_offline_load(runs=1, concurrency=1))
    assert report["status"] == "fail"
    assert report["steps"][0]["evidence"]["methods"] == ["eth_getBlockByNumber"]
