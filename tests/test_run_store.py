"""Local QA archive tests, using only isolated temporary databases."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from uuid import uuid4

import pytest

from core.run_store import MAX_REPORT_BYTES, MAX_REPORT_STEPS, recent_runs, save_run


def report(status="pass"):
    steps = [{"step": "fixture", "status": "pass", "evidence": {"observed": True}}] if status == "pass" else []
    return {"schema_version": 1, "run_id": str(uuid4()), "status": status, "steps": steps}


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
    {"schema_version": True}, {"status": []}, {"run_id": None},
    {"steps": None}, {"steps": [None]}, {"steps": [{"evidence": []}]},
    {"steps": [{}] * (MAX_REPORT_STEPS + 1)}, {"reason": "x" * MAX_REPORT_BYTES},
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


def test_existing_wallet_db_unchanged(tmp_path):
    path = tmp_path / "wallets.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE wallets (address TEXT)")
        db.execute("INSERT INTO wallets VALUES ('fixture')")
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Not a Harvest"):
        save_run(path, report())
    with pytest.raises(ValueError, match="Not a Harvest"):
        recent_runs(path)
    assert path.read_bytes() == original


def test_foreign_application_id_rejected(tmp_path):
    path = tmp_path / "foreign.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA application_id = 123")
    with pytest.raises(ValueError, match="Not a Harvest"):
        save_run(path, report())


def test_legacy_archive_only_adopted_if_schema_matches(tmp_path):
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE qa_runs (seq INTEGER PRIMARY KEY, run_id TEXT UNIQUE, report TEXT)")
    assert recent_runs(path) == []
    item = report()
    save_run(path, item)
    assert recent_runs(path) == [item]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA application_id").fetchone()[0] == 0x48415256


def test_wrong_legacy_schema_rejected(tmp_path):
    path = tmp_path / "wrong.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE qa_runs (other TEXT)")
    with pytest.raises(ValueError, match="Not a Harvest"):
        save_run(path, report())


def test_concurrent_writes_preserve_every_report(tmp_path):
    path = tmp_path / "qa-runs.db"
    reports = [report() for _ in range(12)]
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(lambda item: save_run(path, item), reports))
    assert {r["run_id"] for r in recent_runs(path)} == {r["run_id"] for r in reports}


def test_marked_archive_with_foreign_table_is_rejected(tmp_path):
    path = tmp_path / "qa.db"
    save_run(path, report())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE unrelated (value TEXT)")
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Not a Harvest"):
        recent_runs(path)
    with pytest.raises(ValueError, match="Not a Harvest"):
        save_run(path, report())
    assert path.read_bytes() == original


@pytest.mark.parametrize("payload", [
    "not JSON", "[]", "null", '{"schema_version":1,"status":"pass","steps":[]}',
    pytest.param("x" * (MAX_REPORT_BYTES + 1), id="oversized"),
])
def test_corrupt_or_oversized_report_is_not_silently_returned(tmp_path, payload):
    path = tmp_path / "qa.db"
    save_run(path, report())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE qa_runs SET report = ?", (payload,))
    with pytest.raises(ValueError):
        recent_runs(path)


def test_archived_id_must_match_row(tmp_path):
    path = tmp_path / "qa.db"
    save_run(path, report())
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE qa_runs SET report = ?", (json.dumps(report()),))
    with pytest.raises(ValueError, match="ID mismatch"):
        recent_runs(path)


@pytest.mark.parametrize("constraint", ["", ", UNIQUE(run_id, report)", ", UNIQUE(report)"])
def test_legacy_archive_without_unique_run_id_rejected(tmp_path, constraint):
    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE qa_runs (seq INTEGER PRIMARY KEY, run_id TEXT, report TEXT" + constraint + ")")
        item = report()
        db.execute("INSERT INTO qa_runs (run_id, report) VALUES (?, ?)", (item["run_id"], json.dumps(item)))
        db.execute("INSERT INTO qa_runs (run_id, report) VALUES (?, ?)",
                   (item["run_id"], json.dumps(item | {"reason": "duplicate"})))
    original = path.read_bytes()
    with pytest.raises(ValueError, match="Not a Harvest"):
        recent_runs(path)
    with pytest.raises(ValueError, match="Not a Harvest"):
        save_run(path, report())
    assert path.read_bytes() == original


@pytest.mark.parametrize("steps", [
    [], [{}], [{"status": "pass", "evidence": {}}],
    [{"status": "fail", "evidence": {"observed": True}}],
])
def test_pass_without_passing_evidence_rejected_on_write_and_read(tmp_path, steps):
    path = tmp_path / "qa.db"
    item = report()
    invalid = item | {"steps": steps}
    with pytest.raises(ValueError, match="Passing report requires"):
        save_run(path, invalid)
    assert not path.exists()
    save_run(path, item)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE qa_runs SET report = ?", (json.dumps(invalid),))
    with pytest.raises(ValueError, match="Passing report requires"):
        recent_runs(path)


@pytest.mark.parametrize("sequence", ["INTEGER", "TEXT PRIMARY KEY", "INTEGER PRIMARY KEY DESC"])
def test_archive_rejects_sequences_not_assigned_by_sqlite(tmp_path, sequence):
    path = tmp_path / "bad-seq.db"
    previous = report()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(f"CREATE TABLE qa_runs (seq {sequence}, run_id TEXT UNIQUE, report TEXT)")
        db.execute("INSERT INTO qa_runs (run_id, report) VALUES (?, ?)",
                   (previous["run_id"], json.dumps(previous)))
    with pytest.raises(ValueError, match="Not a Harvest"):
        recent_runs(path)
    with pytest.raises(ValueError, match="Not a Harvest"):
        save_run(path, report())
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT run_id FROM qa_runs").fetchall() == [(previous["run_id"],)]
        assert db.execute("PRAGMA application_id").fetchone()[0] == 0
