"""RPC smoke scenario tests: deterministic, no real requests or transactions."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from core.scenario import run_rpc_smoke

CHAIN = 46630
BLOCK = {"number": "0x2a", "hash": "0x" + "ab" * 32}


@pytest.mark.parametrize("chain", [1, 8453, 99999, True, "46630", None])
def test_unapproved_never_calls_rpc(chain):
    rpc = AsyncMock()
    report = asyncio.run(run_rpc_smoke(chain, rpc))
    assert report["status"] == "blocked"
    assert [s["status"] for s in report["steps"]] == ["blocked"] * 3
    rpc.assert_not_awaited()


def test_invalid_config_value_is_not_echoed():
    report = asyncio.run(run_rpc_smoke({"secret": "do-not-print"}, AsyncMock()))
    assert report["expected_chain_id"] is None
    assert "do-not-print" not in json.dumps(report)


def test_pass_has_explicit_evidence():
    rpc = AsyncMock(side_effect=[hex(CHAIN), "0x2a", BLOCK])
    report = asyncio.run(run_rpc_smoke(CHAIN, rpc))
    assert report["status"] == "pass"
    assert report["schema_version"] == 1
    assert report["scenario"] == "rpc-smoke-v1"
    assert report["run_id"]
    assert report["duration_ms"] >= 0
    assert [s["status"] for s in report["steps"]] == ["pass"] * 3
    assert report["steps"][1]["evidence"] == {"block_number": 42}
    assert [c.args for c in rpc.await_args_list] == [
        ("eth_chainId", []), ("eth_blockNumber", []), ("eth_getBlockByNumber", ["0x2a", False]),
    ]


@pytest.mark.parametrize("value", ["0x1", "0x00", 46630, None, "0x" + "a" * 65])
def test_bad_chain_blocks_later_steps(value):
    rpc = AsyncMock(return_value=value)
    report = asyncio.run(run_rpc_smoke(CHAIN, rpc))
    assert report["status"] == "fail"
    assert [s["status"] for s in report["steps"]] == ["fail", "blocked", "blocked"]
    rpc.assert_awaited_once_with("eth_chainId", [])


def test_bad_height_blocks_block_lookup():
    rpc = AsyncMock(side_effect=[hex(CHAIN), "-1"])
    report = asyncio.run(run_rpc_smoke(CHAIN, rpc))
    assert [s["status"] for s in report["steps"]] == ["pass", "fail", "blocked"]
    assert report["status"] == "fail"


@pytest.mark.parametrize("block", [None, [], {"number": "0x2b", "hash": BLOCK["hash"]},
                                  {"number": "0x2a", "hash": "bad"}])
def test_bad_block_is_failure(block):
    rpc = AsyncMock(side_effect=[hex(CHAIN), "0x2a", block])
    report = asyncio.run(run_rpc_smoke(CHAIN, rpc))
    assert report["status"] == "fail"
    assert report["steps"][-1]["status"] == "fail"


def test_transport_error_is_inconclusive_and_does_not_leak():
    rpc = AsyncMock(side_effect=RuntimeError("secret-rpc-key"))
    report = asyncio.run(run_rpc_smoke(CHAIN, rpc))
    assert report["status"] == "inconclusive"
    assert report["steps"][0]["reason"] == "rpc_error"
    assert "secret-rpc-key" not in json.dumps(report)


def test_timeout():
    async def slow(method, params):
        await asyncio.sleep(10)

    report = asyncio.run(run_rpc_smoke(CHAIN, slow, timeout_s=0.001))
    assert report["status"] == "inconclusive"
    assert report["steps"][0]["reason"] == "timeout"


def test_cancel_propagates():
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_rpc_smoke(CHAIN, AsyncMock(side_effect=asyncio.CancelledError)))


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_invalid_timeout(timeout):
    with pytest.raises(ValueError):
        asyncio.run(run_rpc_smoke(CHAIN, AsyncMock(), timeout_s=timeout))
