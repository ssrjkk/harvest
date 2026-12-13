"""Deterministic RPC observation tests, no live endpoints or delays."""

import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from core.soak import run_rpc_soak

CHAIN = 46630


def sample(height):
    return [hex(CHAIN), hex(height), {"number": hex(height), "hash": "0x" + "ab" * 32}]


def run(values, **kwargs):
    rpc = AsyncMock(side_effect=values)
    with patch("core.soak.asyncio.sleep", new_callable=AsyncMock) as sleep:
        report = asyncio.run(run_rpc_soak(CHAIN, rpc, **kwargs))
    return report, rpc, sleep


def test_progress_pass_and_bounded_sequential_requests():
    report, rpc, sleep = run(sample(2) + sample(2) + sample(3), samples=3, interval_s=5)
    assert report["status"] == "pass"
    assert report["scenario"] == "rpc-soak-v1"
    assert rpc.await_count == 9
    assert sleep.await_count == 2
    assert all(c.args == (5,) for c in sleep.await_args_list)
    assert [s["evidence"]["block_number"] for s in report["steps"]] == [2, 2, 3]
    assert all(len(s["evidence"]["checks"]) == 3 for s in report["steps"])


def test_stalled_chain_is_inconclusive():
    report, _, _ = run(sample(5) * 2, samples=2)
    assert report["status"] == "inconclusive"
    assert report["reason"] == "no_height_progress_observed"


def test_regression_fails_fast():
    report, rpc, _ = run(sample(5) + sample(4), samples=3)
    assert report["status"] == "fail"
    assert report["steps"][-1]["reason"] == "height_regressed"
    assert rpc.await_count == 6


def test_wrong_chain_fails_fast():
    report, rpc, sleep = run(["0x1"], samples=3)
    assert report["status"] == "fail"
    assert rpc.await_count == 1
    sleep.assert_not_awaited()


def test_partial_observation_never_passes_and_does_not_leak():
    report, _, _ = run(sample(5) + [RuntimeError("secret-value")] + sample(6))
    assert report["status"] == "inconclusive"
    assert report["reason"] == "sample_inconclusive"
    assert "secret-value" not in json.dumps(report)


@pytest.mark.parametrize("chain", [1, 99999, True, {"secret": "hidden"}])
def test_unapproved_no_requests(chain):
    rpc = AsyncMock()
    report = asyncio.run(run_rpc_soak(chain, rpc))
    assert report["status"] == "blocked"
    assert report["steps"] == []
    assert "hidden" not in json.dumps(report)
    rpc.assert_not_awaited()


@pytest.mark.parametrize("kwargs", [
    {"samples": 1}, {"samples": 13}, {"samples": True}, {"interval_s": 0},
    {"interval_s": 61}, {"interval_s": float("nan")}, {"timeout_s": 0},
    {"timeout_s": 61}, {"timeout_s": float("inf")},
])
def test_invalid_parameters(kwargs):
    rpc = AsyncMock()
    with pytest.raises(ValueError):
        asyncio.run(run_rpc_soak(CHAIN, rpc, **kwargs))
    rpc.assert_not_awaited()


def test_cancel_propagates():
    rpc = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_rpc_soak(CHAIN, rpc))
