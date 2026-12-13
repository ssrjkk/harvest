"""Read-only assessment of observed cycle telemetry, not a scenario test verdict.

The historical counters cannot prove that every intended action succeeded.
In particular, recovered cycles may only contain counters from the final
process segment. Never infer a successful test from an empty error counter.
"""

from __future__ import annotations

_FIELDS = ("wallets", "wallets_ok", "actions_ok", "errors", "rpc_calls", "rpc_errors")


def assess_cycle(row: dict) -> dict:
    """Return a versioned, conservative assessment without modifying the row."""
    counts = {key: row.get(key) for key in _FIELDS}
    if any(type(value) is not int or value < 0 for value in counts.values()):
        status, reason = "insufficient_data", "missing_or_invalid_counters"
    elif counts["wallets_ok"] > counts["wallets"] or counts["wallets_ok"] > counts["actions_ok"]:
        status, reason = "insufficient_data", "inconsistent_counters"
    elif counts["errors"] or counts["rpc_errors"]:
        status, reason = "issues_observed", "reported_errors"
    elif not counts["wallets"] or not counts["actions_ok"] or not counts["rpc_calls"]:
        status, reason = "insufficient_data", "no_observed_work"
    elif counts["wallets_ok"] < counts["wallets"]:
        status, reason = "insufficient_data", "partial_wallet_observation"
    else:
        status, reason = "no_observed_errors", "recorded_counters_only"
    return {"version": 1, "scope": "cycle_counters", "status": status, "reason": reason}


def assessed_history(rows: list[dict]) -> list[dict]:
    """Attach the assessment to a copy of each historical row."""
    return [{**row, "assessment": assess_cycle(row)} for row in rows]
