"""Versioned read-only RPC smoke scenario with explicit assertions and evidence.

No wallet, signer, faucet or transaction methods are needed. A passing run
only attests to the observed RPC responses, not to chain security or liveness
over time. The caller supplies the transport; credentials are never reported.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from uuid import uuid4

from core.netdiscovery import TESTNET_CHAIN_IDS

RpcCall = Callable[[str, list], Awaitable[object]]
_QUANTITY = re.compile(r"0x(?:0|[1-9a-fA-F][0-9a-fA-F]{0,63})")
_HASH = re.compile(r"0x[0-9a-fA-F]{64}")


def _quantity(value: object) -> int | None:
    if isinstance(value, str) and _QUANTITY.fullmatch(value):
        return int(value, 16)
    return None


async def run_rpc_smoke(expected_chain_id: int, rpc: RpcCall, *, timeout_s: float = 8.0) -> dict:
    """Check chain identity, block height and retrieval of that exact block.

    Failures of earlier steps block dependent checks. Timeouts and transport
    exceptions are inconclusive, while a contradictory response is a failure.
    Cancellation propagates to the caller rather than becoming a verdict.
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be positive and finite")
    started = time.monotonic()
    report = {
        "schema_version": 1,
        "run_id": str(uuid4()),
        "scenario": "rpc-smoke-v1",
        "started_at": datetime.now(UTC).isoformat(),
        "expected_chain_id": expected_chain_id if type(expected_chain_id) is int else None,
        "steps": [],
    }
    steps = report["steps"]

    def record(name: str, status: str, reason: str, elapsed: float = 0, **evidence) -> None:
        steps.append({"step": name, "status": status, "reason": reason,
                      "duration_ms": round(elapsed * 1000, 3), "evidence": evidence})

    async def check(name: str, method: str, params: list, assertion) -> bool:
        t0 = time.monotonic()
        try:
            response = await asyncio.wait_for(rpc(method, params), timeout=timeout_s)
        except TimeoutError:
            record(name, "inconclusive", "timeout", time.monotonic() - t0)
            return False
        except Exception:
            record(name, "inconclusive", "rpc_error", time.monotonic() - t0)
            return False
        ok, reason, evidence = assertion(response)
        record(name, "pass" if ok else "fail", reason, time.monotonic() - t0, **evidence)
        return ok

    height = None

    def chain_assertion(response):
        actual = _quantity(response)
        return actual == expected_chain_id, "chain_identity", {"observed_chain_id": actual}

    def height_assertion(response):
        nonlocal height
        height = _quantity(response)
        return height is not None, "block_height", {"block_number": height}

    def block_assertion(response):
        number = _quantity(response.get("number")) if isinstance(response, dict) else None
        block_hash = response.get("hash") if isinstance(response, dict) else None
        hash_valid = isinstance(block_hash, str) and bool(_HASH.fullmatch(block_hash))
        ok = number == height and hash_valid
        return ok, "block_identity", {"block_number": number, "hash_valid": hash_valid}

    approved = type(expected_chain_id) is int and expected_chain_id in TESTNET_CHAIN_IDS
    if not approved:
        record("chain_identity", "blocked", "unapproved_testnet")
    else:
        await check("chain_identity", "eth_chainId", [], chain_assertion)
    if steps[-1]["status"] == "pass":
        await check("block_height", "eth_blockNumber", [], height_assertion)
    else:
        record("block_height", "blocked", "dependency_not_passed")
    if steps[-1]["status"] == "pass":
        await check("block_identity", "eth_getBlockByNumber", [hex(height), False], block_assertion)
    else:
        record("block_identity", "blocked", "dependency_not_passed")

    statuses = {step["status"] for step in steps}
    if "fail" in statuses:
        report["status"] = "fail"
    elif not approved:
        report["status"] = "blocked"
    elif statuses == {"pass"}:
        report["status"] = "pass"
    else:
        report["status"] = "inconclusive"
    report["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
    return report
