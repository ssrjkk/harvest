"""Conservative historical telemetry assessment; no RPC or wallet operations."""

import pytest

from core.verdict import assess_cycle, assessed_history

BASE = dict(wallets=2, wallets_ok=2, actions_ok=4, errors=0, rpc_calls=8, rpc_errors=0)


@pytest.mark.parametrize(("changes", "status", "reason"), [
    ({}, "no_observed_errors", "recorded_counters_only"),
    ({"errors": 1}, "issues_observed", "reported_errors"),
    ({"rpc_errors": 1}, "issues_observed", "reported_errors"),
    ({"wallets": None}, "insufficient_data", "missing_or_invalid_counters"),
    ({"errors": -1}, "insufficient_data", "missing_or_invalid_counters"),
    ({"errors": False}, "insufficient_data", "missing_or_invalid_counters"),
    ({"wallets_ok": 3}, "insufficient_data", "inconsistent_counters"),
    ({"actions_ok": 1}, "insufficient_data", "inconsistent_counters"),
    ({"wallets": 0, "wallets_ok": 0}, "insufficient_data", "no_observed_work"),
    ({"actions_ok": 0, "wallets_ok": 0}, "insufficient_data", "no_observed_work"),
    ({"rpc_calls": 0}, "insufficient_data", "no_observed_work"),
    ({"wallets_ok": 1}, "insufficient_data", "partial_wallet_observation"),
])
def test_assessment(changes, status, reason):
    result = assess_cycle(BASE | changes)
    assert result == {"version": 1, "scope": "cycle_counters", "status": status, "reason": reason}


def test_history_is_non_mutating_and_missing_values_are_not_success():
    rows = [{"id": 7, **BASE}, {"id": 6, "errors": 0}]
    result = assessed_history(rows)
    assert result[0]["assessment"]["status"] == "no_observed_errors"
    assert result[1]["assessment"]["status"] == "insufficient_data"
    assert result[0]["id"] == 7
    assert "assessment" not in rows[0]
    assert assessed_history([]) == []
