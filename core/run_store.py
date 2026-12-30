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
MAX_REPORT_BYTES = 128 * 1024
MAX_REPORT_STEPS = 100
# HARV, a SQLite application identifier for the dedicated archive.
_APPLICATION_ID = 0x48415256


def _check_archive(db: sqlite3.Connection, *, allow_empty: bool = False) -> None:
    app_id = db.execute("PRAGMA application_id").fetchone()[0]
    if app_id not in (0, _APPLICATION_ID):
        raise ValueError("Not a Harvest QA archive")
    objects = db.execute("SELECT name, type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
    if allow_empty and app_id == 0 and not objects:
        return
    # Accept the initial unmarked QA-only format, but never wallet databases.
    if objects == [("qa_runs", "table")]:
        columns = db.execute("PRAGMA table_info(qa_runs)").fetchall()
        if (
            [column[1] for column in columns] == ["seq", "run_id", "report"]
            and columns[0][2].upper() == "INTEGER" and columns[0][5] == 1
        ):
            # A legacy archive must actually enforce unique run IDs, not just
            # have the expected column names. Reject malformed archives intact.
            unique_id = db.execute("""
                SELECT 1 FROM pragma_index_list('qa_runs') AS idx
                WHERE idx."unique" = 1 AND idx.partial = 0
                  -- seq must alias rowid so inserts receive increasing sequence
                  -- numbers. A separate PK index (including INTEGER PRIMARY KEY
                  -- DESC and WITHOUT ROWID) does not give us that guarantee.
                  AND NOT EXISTS (SELECT 1 FROM pragma_index_list('qa_runs') WHERE origin = 'pk')
                  AND (SELECT count(*) FROM pragma_index_info(idx.name)) = 1
                  AND EXISTS (SELECT 1 FROM pragma_index_info(idx.name) WHERE name = 'run_id')
            """).fetchone()
            if unique_id:
                return
    raise ValueError("Not a Harvest QA archive")


def _encode_report(report: dict) -> str:
    """Check the minimal v1 report envelope, including legacy reports."""
    if not isinstance(report, dict):
        raise ValueError("Invalid run report")
    run_id = report.get("run_id")
    if not isinstance(run_id, str) or str(UUID(run_id)) != run_id:
        raise ValueError("Invalid run ID")
    status = report.get("status")
    if type(report.get("schema_version")) is not int or report["schema_version"] != 1:
        raise ValueError("Unsupported report version")
    if not isinstance(status, str) or status not in _STATUSES:
        raise ValueError("Unsupported run verdict")
    steps = report.get("steps")
    if not isinstance(steps, list) or len(steps) > MAX_REPORT_STEPS:
        raise ValueError("Invalid report steps")
    if any(not isinstance(step, dict) or not isinstance(step.get("evidence", {}), dict) for step in steps):
        raise ValueError("Invalid step evidence")
    if status == "pass" and (not steps or any(
        step.get("status") != "pass" or not step.get("evidence") for step in steps
    )):
        raise ValueError("Passing report requires passing steps with evidence")
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
    if len(payload.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("Report too large")
    return payload


def save_run(path: Path, report: dict) -> None:
    """Commit one finished report. Only call with trusted scenario output."""
    payload = _encode_report(report)
    run_id = report["run_id"]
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
        rows = db.execute("""
            SELECT run_id, CASE WHEN length(CAST(report AS BLOB)) <= ? THEN report END
            FROM qa_runs ORDER BY seq DESC LIMIT ?
        """, (MAX_REPORT_BYTES, limit)).fetchall()
    reports = []
    for run_id, payload in rows:
        if not isinstance(payload, str):
            raise ValueError("Invalid or oversized archived report")
        report = json.loads(payload)
        _encode_report(report)
        if report["run_id"] != run_id:
            raise ValueError("Archived run ID mismatch")
        reports.append(report)
    return reports
