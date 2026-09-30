"""SQLite storage: connection, plain-SQL migrations, small helpers.

Migrations are numbered files in `jobhunter/db/migrations/` applied in order and
recorded in `schema_migrations`. The DB runs in WAL mode.
"""

from __future__ import annotations

import json
import sqlite3
from importlib import resources
from pathlib import Path
from typing import Any

from jobhunter import paths
from jobhunter.logging import get_logger, run_id

log = get_logger("db")


def migration_files() -> list[tuple[str, str]]:
    folder = resources.files("jobhunter.db") / "migrations"
    items = sorted((p.name, p.read_text(encoding="utf-8")) for p in folder.iterdir()
                   if p.name.endswith(".sql"))
    return items


def connect(path: Path | str | None = None, migrate_now: bool = True) -> sqlite3.Connection:
    target = Path(path) if path is not None else paths.db_path()
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(target) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    if migrate_now:
        migrate(conn)
    return conn


def applied_migrations(conn: sqlite3.Connection) -> list[str]:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " name TEXT PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    return [r[0] for r in conn.execute("SELECT name FROM schema_migrations ORDER BY name")]


def pending_migrations(conn: sqlite3.Connection) -> list[str]:
    done = set(applied_migrations(conn))
    return [name for name, _ in migration_files() if name not in done]


def migrate(conn: sqlite3.Connection) -> list[str]:
    done = set(applied_migrations(conn))
    applied = []
    for name, sql in migration_files():
        if name in done:
            continue
        with conn:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations(name) VALUES (?)", (name,))
        applied.append(name)
        log.debug("applied migration %s", name)
    return applied


def record_event(
    conn: sqlite3.Connection,
    kind: str,
    stage: str | None = None,
    job_id: int | None = None,
    outcome: str | None = None,
    detail: dict[str, Any] | None = None,
) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO events(run_id, stage, job_id, kind, outcome, detail_json)"
            " VALUES (?,?,?,?,?,?)",
            (run_id(), stage, job_id, kind, outcome, json.dumps(detail or {}, default=str)),
        )
    return int(cur.lastrowid or 0)


def add_human_item(
    conn: sqlite3.Connection, job_id: int | None, reason: str, detail: str = ""
) -> int:
    """Open a human-queue item unless an identical open one already exists."""
    row = conn.execute(
        "SELECT id FROM human_queue WHERE status='open' AND reason=? AND job_id IS ?",
        (reason, job_id),
    ).fetchone()
    if row:
        return int(row["id"])
    with conn:
        cur = conn.execute(
            "INSERT INTO human_queue(job_id, reason, detail) VALUES (?,?,?)",
            (job_id, reason, detail),
        )
    log.debug("human queue: %s", reason, extra={"data": {"job_id": job_id, "detail": detail}})
    record_event(conn, kind="human_queue", job_id=job_id, outcome=reason, detail={"detail": detail})
    return int(cur.lastrowid or 0)


def resolve_human_items(conn: sqlite3.Connection, job_id: int, reason: str) -> None:
    with conn:
        conn.execute(
            "UPDATE human_queue SET status='done', resolved_at=datetime('now')"
            " WHERE job_id=? AND reason=? AND status='open'",
            (job_id, reason),
        )


def set_job_status(conn: sqlite3.Connection, job_id: int, status: str) -> None:
    with conn:
        conn.execute(
            "UPDATE jobs SET status=?, updated_at=datetime('now') WHERE id=?", (status, job_id)
        )


def get_job(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
