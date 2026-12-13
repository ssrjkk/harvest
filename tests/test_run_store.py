"""Local QA archive tests, using only isolated temporary databases."""

import sqlite3
from uuid import uuid4

import pytest

from core.run_store import recent_runs, save_run


def report(status="pass"):
    return {"schema_version": 1, "run_id": str(uuid4()), "status": status, "steps": []}


def test_missing_history_does_not_create_file(tmp_path):
    path = tmp_path / "qa-runs.db"
    assert recent_runs(path) == []
    assert not path.exists()


def test_persists_all_verdicts_and_orders_by_insert(tmp_path):
    path = tmp_path / "qa-runs.db"
    reports = [report(status) for status in ("pass", "fail", "blocked", "inconclusive")]
    for item in reports:
        save_run(path, item)
    assert recent_runs(path) == reports[::-1]
    assert recent_runs(path, 2) == reports[-2:][::-1]


def test_duplicate_id_never_overwrites(tmp_path):
    path = tmp_path / "qa-runs.db"
    original = report()
    save_run(path, original)
    with pytest.raises(sqlite3.IntegrityError):
        save_run(path, original | {"status": "fail"})
    assert recent_runs(path) == [original]


@pytest.mark.parametrize("changes", [
    {"run_id": "../escape"},
    {"run_id": "AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA"},
    {"schema_version": 2},
    {"status": "running"},
    {"duration_ms": float("nan")},
])
def test_invalid_report_not_saved(tmp_path, changes):
    path = tmp_path / "qa-runs.db"
    with pytest.raises(ValueError):
        save_run(path, report() | changes)
    assert not path.exists()


@pytest.mark.parametrize("limit", [0, 101, True, "10"])
def test_history_limit(tmp_path, limit):
    with pytest.raises(ValueError):
        recent_runs(tmp_path / "qa-runs.db", limit)
