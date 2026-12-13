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


def save_run(path: Path, report: dict) -> None:
    """Commit one finished report. Only call with trusted scenario output."""
    run_id = report["run_id"]
    if str(UUID(run_id)) != run_id:
        raise ValueError("Invalid run ID")
    if report.get("schema_version") != 1 or report.get("status") not in _STATUSES:
        raise ValueError("Unsupported run report")
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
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
        rows = db.execute("SELECT report FROM qa_runs ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
    return [json.loads(row[0]) for row in rows]
