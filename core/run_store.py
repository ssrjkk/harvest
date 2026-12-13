"""Local SQLite archive for completed, internally generated QA run reports.

Independent of wallet databases. Run IDs are immutable; a duplicate insert
is an error, never a replacement. No network operations are performed here.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

_STATUSES = {"pass", "fail", "blocked", "inconclusive"}
MAX_HISTORY = 100
# HARV, a SQLite application identifier for the dedicated archive.
_APPLICATION_ID = 0x48415256


def _check_archive(db: sqlite3.Connection, *, allow_empty: bool = False) -> None:
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    if app_id == _APPLICATION_ID:
        return
    if app_id != 0:
        raise ValueError("Not a Harvest QA archive")
    objects = db.execute("SELECT name, type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    if allow_empty and not objects:
        return
    # Accept the initial unmarked QA-only format, but never wallet databases.
    if objects == [("qa_runs", "table")]:
        columns = db.execute("PRAGMA table_info(qa_runs)").fetchall()
        if [column[1] for column in columns] == ["seq", "run_id", "report"]:
            return
    raise ValueError("Not a Harvest QA archive")


def save_run(path: Path, report: dict) -> None:
    """Commit one finished report. Only call with trusted scenario output."""
    run_id = report["run_id"]
    if str(UUID(run_id)) != run_id:
        raise ValueError("Invalid run ID")
    if report.get("schema_version") != 1 or report.get("status") not in _STATUSES:
        raise ValueError("Unsupported run report")
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        # Serialize initial schema selection and inserts across CLI processes.
        db.execute("BEGIN IMMEDIATE")
        _check_archive(db, allow_empty=True)
        db.execute("PRAGMA application_id = 1212240470")
        db.execute("""
            CREATE TABLE IF NOT EXISTS qa_runs (
                seq INTEGER PRIMARY KEY,
                run_id TEXT NOT NULL UNIQUE,
                report TEXT NOT NULL
            )
        """)
        db.execute("INSERT INTO qa_runs (run_id, report) VALUES (?, ?)", (run_id, payload))


def recent_runs(path: Path, limit: int = 20) -> list[dict]:
    """Newest saved first. A missing archive is empty; never create it on read."""
    if type(limit) is not int or not 1 <= limit <= MAX_HISTORY:
        raise ValueError("Invalid history limit")
    if not path.exists():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        _check_archive(db)
        rows = db.execute("SELECT report FROM qa_runs ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
    return [json.loads(row[0]) for row in rows]
