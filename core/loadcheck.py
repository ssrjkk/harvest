"""Bounded offline concurrency check of the real RPC smoke runner.

This measures local execution against synthetic responses. It does not
benchmark a blockchain, public endpoint, or HTTP transport.
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, datetime
from uuid import uuid4

from core.scenario import run_rpc_smoke

_CHAIN = 46630
_METHODS = ("eth_chainId", "eth_blockNumber", "eth_getBlockByNumber")
MAX_RUNS = 24
MAX_CONCURRENCY = 4


async def run_offline_load(*, runs: int = 12, concurrency: int = 3) -> dict:
    """Check correctness and isolation across bounded concurrent smoke runs."""
    if type(runs) is not int or not 1 <= runs <= MAX_RUNS:
        raise ValueError("Invalid number of runs")
    if type(concurrency) is not int or not 1 <= concurrency <= min(runs, MAX_CONCURRENCY):
        raise ValueError("Invalid concurrency")
    started_at = datetime.now(UTC).isoformat()
    started = time.monotonic()
    slots = asyncio.Semaphore(concurrency)
    active = peak = 0

    async def sample(index: int) -> dict:
        nonlocal active, peak
        height = index + 1
        calls = []

        async def fixture(method: str, params: list):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            calls.append(method)
            try:
                # Yield to other local tasks; no external I/O.
                await asyncio.sleep(0)
                if method == "eth_chainId" and params == []:
                    return hex(_CHAIN)
                if method == "eth_blockNumber" and params == []:
                    return hex(height)
                if method == "eth_getBlockByNumber" and params == [hex(height), False]:
                    return {"number": hex(height), "hash": "0x" + "ab" * 32}
                raise AssertionError("Unexpected fixture request")
            finally:
                active -= 1

        async with slots:
            result = await run_rpc_smoke(_CHAIN, fixture, timeout_s=1)
        checks = result["steps"]
        heights = [step["evidence"].get("block_number") for step in checks if "block_number" in step["evidence"]]
        ok = (result["status"] == "pass" and tuple(calls) == _METHODS
              and [step["status"] for step in checks] == ["pass"] * 3
              and heights == [height, height])
        return {
            "step": f"sample_{index + 1}", "status": "pass" if ok else "fail",
            "reason": "isolated_smoke_passed" if ok else "unexpected_sample_result",
            "duration_ms": result["duration_ms"],
            "evidence": {"sample_run_id": result["run_id"], "expected_height": height,
                         "observed_heights": heights, "methods": calls, "checks": checks},
        }

    steps = await asyncio.gather(*(sample(index) for index in range(runs)))
    durations = sorted(step["duration_ms"] for step in steps)
    passed = (all(step["status"] == "pass" for step in steps)
              and peak == concurrency and len({s["evidence"]["sample_run_id"] for s in steps}) == runs)
    return {
        "schema_version": 1, "run_id": str(uuid4()), "scenario": "rpc-load-offline-v1",
        "started_at": started_at, "expected_chain_id": _CHAIN,
        "execution_mode": "synthetic", "status": "pass" if passed else "fail",
        "reason": "concurrent_samples_passed" if passed else "concurrent_sample_invariant_failed",
        "parameters": {"runs": runs, "concurrency": concurrency},
        "metrics": {"peak_fixture_calls": peak, "completed_runs": len(steps),
                    "p50_sample_ms": durations[math.ceil(runs * .5) - 1],
                    "p95_sample_ms": durations[math.ceil(runs * .95) - 1]},
        "duration_ms": round((time.monotonic() - started) * 1000, 3), "steps": steps,
    }
