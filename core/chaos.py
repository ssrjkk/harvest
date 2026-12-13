"""Deterministic offline fault injection for the real RPC smoke runner.

A PASS means the runner handled simulated faults as expected, not that any
remote endpoint is resilient. The suite has no network transport.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from uuid import uuid4

from core.scenario import run_rpc_smoke

_CHAIN = 46630
_HEIGHT = 42
_METHODS = ("eth_chainId", "eth_blockNumber", "eth_getBlockByNumber")
_CASES = (
    ("baseline", "pass", ("pass", "pass", "pass"), 3),
    ("wrong_chain", "fail", ("fail", "blocked", "blocked"), 1),
    ("rpc_failure", "inconclusive", ("pass", "inconclusive", "blocked"), 2),
    ("timeout", "inconclusive", ("inconclusive", "blocked", "blocked"), 1),
    ("invalid_block", "fail", ("pass", "pass", "fail"), 3),
    ("recovery", "pass", ("pass", "pass", "pass"), 3),
)


async def run_offline_chaos() -> dict:
    """Assert fault classification, dependent-step blocking and clean recovery."""
    started = time.monotonic()
    report = {
        "schema_version": 1, "run_id": str(uuid4()), "scenario": "rpc-chaos-offline-v1",
        "started_at": datetime.now(UTC).isoformat(), "expected_chain_id": _CHAIN,
        "execution_mode": "synthetic", "steps": [],
    }
    for name, expected, expected_steps, expected_calls in _CASES:
        calls = []

        async def fixture(method: str, params: list):
            calls.append(method)
            if name == "timeout" and method == "eth_chainId":
                raise TimeoutError
            if name == "rpc_failure" and method == "eth_blockNumber":
                raise RuntimeError("synthetic transport error")
            if method == "eth_chainId":
                return "0x1" if name == "wrong_chain" else hex(_CHAIN)
            if method == "eth_blockNumber":
                return hex(_HEIGHT)
            if method == "eth_getBlockByNumber" and params == [hex(_HEIGHT), False]:
                return {"number": hex(_HEIGHT), "hash": "invalid" if name == "invalid_block" else "0x" + "ab" * 32}
            raise AssertionError("Unexpected fixture request")

        sample = await run_rpc_smoke(_CHAIN, fixture, timeout_s=1)
        observed_steps = tuple(step["status"] for step in sample["steps"])
        ok = (sample["status"] == expected and observed_steps == expected_steps
              and tuple(calls) == _METHODS[:expected_calls])
        report["steps"].append({
            "step": name, "status": "pass" if ok else "fail",
            "reason": "expected_fault_handling" if ok else "unexpected_fault_handling",
            "duration_ms": sample["duration_ms"],
            "evidence": {"expected_status": expected, "observed_status": sample["status"],
                         "expected_steps": list(expected_steps), "observed_steps": list(observed_steps),
                         "expected_calls": expected_calls, "observed_calls": len(calls),
                         "expected_methods": list(_METHODS[:expected_calls]), "observed_methods": calls,
                         "checks": sample["steps"]},
        })
    passed = all(step["status"] == "pass" for step in report["steps"])
    report.update(status="pass" if passed else "fail",
                  reason="synthetic_fault_checks_passed" if passed else "synthetic_fault_check_failed",
                  duration_ms=round((time.monotonic() - started) * 1000, 3))
    return report
