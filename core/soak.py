"""Bounded sequential RPC observation scenario; not a stress test.

Repeated smoke checks use the same read-only transport. No concurrent requests,
wallets or transactions. A short window is evidence for that window only.
"""

from __future__ import annotations

import asyncio
import math
import time
from datetime import UTC, datetime
from uuid import uuid4

from core.netdiscovery import TESTNET_CHAIN_IDS
from core.scenario import RpcCall, run_rpc_smoke

MIN_SAMPLES = 2
MAX_SAMPLES = 12
MIN_INTERVAL = 5
MAX_INTERVAL = 60


async def run_rpc_soak(
    expected_chain_id: int, rpc: RpcCall, *, samples: int = 3,
    interval_s: float = 10.0, timeout_s: float = 8.0,
) -> dict:
    """Observe repeated smoke checks, including progress and height regression.

    Any contradictory response fails fast. All samples must pass and at least
    one height increase must be observed to pass the window. A quiet chain or
    transport failure is inconclusive, not a failed blockchain.
    """
    if type(samples) is not int or not MIN_SAMPLES <= samples <= MAX_SAMPLES:
        raise ValueError("Invalid sample count")
    if not math.isfinite(interval_s) or not MIN_INTERVAL <= interval_s <= MAX_INTERVAL:
        raise ValueError("Invalid sampling interval")
    if not math.isfinite(timeout_s) or not 0 < timeout_s <= 60:
        raise ValueError("Invalid timeout")

    started = time.monotonic()
    report = {
        "schema_version": 1, "run_id": str(uuid4()), "scenario": "rpc-soak-v1",
        "started_at": datetime.now(UTC).isoformat(),
        "expected_chain_id": expected_chain_id if type(expected_chain_id) is int else None,
        "parameters": {"samples": samples, "interval_s": interval_s, "timeout_s": timeout_s},
        "steps": [],
    }
    steps = report["steps"]
    previous = None
    progressed = False
    if type(expected_chain_id) is not int or expected_chain_id not in TESTNET_CHAIN_IDS:
        report.update(status="blocked", reason="unapproved_testnet")
    else:
        for index in range(samples):
            if index:
                await asyncio.sleep(interval_s)
            sample = await run_rpc_smoke(expected_chain_id, rpc, timeout_s=timeout_s)
            status = sample["status"]
            evidence = {"sample_run_id": sample["run_id"], "checks": sample["steps"]}
            reason = "smoke_" + status
            if status == "pass":
                height = sample["steps"][1]["evidence"]["block_number"]
                evidence["block_number"] = height
                if previous is not None:
                    if height < previous:
                        status, reason = "fail", "height_regressed"
                    elif height > previous:
                        progressed = True
                previous = height
            steps.append({"step": f"sample_{index + 1}", "status": status, "reason": reason,
                          "duration_ms": sample["duration_ms"], "evidence": evidence})
            if status == "fail":
                break
        statuses = {step["status"] for step in steps}
        if "fail" in statuses:
            report.update(status="fail", reason="sample_assertion_failed")
        elif statuses != {"pass"}:
            report.update(status="inconclusive", reason="sample_inconclusive")
        elif not progressed:
            report.update(status="inconclusive", reason="no_height_progress_observed")
        else:
            report.update(status="pass", reason="all_samples_passed_with_progress")
    report["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
    return report
