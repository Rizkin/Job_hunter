"""Per-adapter mode, promotion and demotion rules, and polite per-domain pacing."""

from __future__ import annotations

import sqlite3
import time
from urllib.parse import urlsplit

from jobhunter.config import JHError
from jobhunter.db import record_event
from jobhunter.logging import get_logger
from jobhunter.models import ApplySettings

log = get_logger("apply")

MODES = ("dry_run", "supervised", "auto")
ADAPTERS = ("greenhouse", "lever", "ashby")


def get_state(conn: sqlite3.Connection, adapter: str, settings: ApplySettings) -> tuple[str, int]:
    row = conn.execute("SELECT mode, clean_streak FROM adapter_trust WHERE adapter=?",
                       (adapter,)).fetchone()
    if row is None:
        return settings.default_mode, 0
    return row["mode"], int(row["clean_streak"])


def get_mode(conn: sqlite3.Connection, adapter: str, settings: ApplySettings) -> str:
    return get_state(conn, adapter, settings)[0]


def _save(conn: sqlite3.Connection, adapter: str, mode: str, streak: int, note: str) -> None:
    with conn:
        conn.execute(
            "INSERT INTO adapter_trust(adapter, mode, clean_streak, note) VALUES (?,?,?,?)"
            " ON CONFLICT(adapter) DO UPDATE SET mode=excluded.mode,"
            " clean_streak=excluded.clean_streak, note=excluded.note,"
            " updated_at=datetime('now')",
            (adapter, mode, streak, note),
        )
    record_event(conn, kind="trust", stage="apply", outcome=mode,
                 detail={"adapter": adapter, "clean_streak": streak, "note": note})
    log.info("adapter %s: mode=%s streak=%d (%s)", adapter, mode, streak, note)


def set_mode_by_operator(conn: sqlite3.Connection, adapter: str, mode: str,
                         settings: ApplySettings) -> str:
    """Only the operator changes modes from the CLI. `auto` must be earned."""
    if adapter not in ADAPTERS:
        raise JHError(f"unknown adapter '{adapter}' (one of {', '.join(ADAPTERS)})")
    if mode not in MODES:
        raise JHError(f"unknown mode '{mode}' (one of {', '.join(MODES)})")
    current, streak = get_state(conn, adapter, settings)
    if mode == "auto" and streak < settings.promote_after_clean_approvals:
        raise JHError(f"{adapter} has {streak} clean supervised approvals in a row; auto needs"
                      f" {settings.promote_after_clean_approvals} (it is promoted automatically)")
    _save(conn, adapter, mode, 0 if mode != current else streak, f"set by operator from {current}")
    return mode


def record_supervised(conn: sqlite3.Connection, adapter: str, clean: bool,
                      settings: ApplySettings) -> str:
    """After a supervised submission: clean approval counts toward auto; any human edit or
    rejection resets the streak."""
    mode, streak = get_state(conn, adapter, settings)
    if not clean:
        new_mode = "supervised" if mode == "auto" else mode
        _save(conn, adapter, new_mode, 0, "human corrected or rejected")
        return new_mode
    streak += 1
    if mode == "supervised" and streak >= settings.promote_after_clean_approvals:
        _save(conn, adapter, "auto", streak, f"promoted after {streak} clean approvals")
        return "auto"
    _save(conn, adapter, mode, streak, "clean approval")
    return mode


def record_error(conn: sqlite3.Connection, adapter: str, settings: ApplySettings,
                 reason: str) -> str:
    mode, _ = get_state(conn, adapter, settings)
    if settings.demote_on_any_error_or_edit and mode == "auto":
        _save(conn, adapter, "supervised", 0, f"demoted: {reason}")
        return "supervised"
    if mode == "supervised":
        _save(conn, adapter, mode, 0, f"streak reset: {reason}")
    return mode


def domain_of(url: str) -> str:
    return urlsplit(url).netloc.lower()


def seconds_until_allowed(conn: sqlite3.Connection, url: str, settings: ApplySettings,
                          now: float | None = None) -> float:
    row = conn.execute("SELECT last_submitted_at FROM domain_pacing WHERE domain=?",
                       (domain_of(url),)).fetchone()
    if row is None:
        return 0.0
    now = time.time() if now is None else now
    wait = settings.min_seconds_between_submissions_per_domain - (now - float(row[0]))
    return max(0.0, wait)


def mark_submitted(conn: sqlite3.Connection, url: str, now: float | None = None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO domain_pacing(domain, last_submitted_at) VALUES (?,?)"
            " ON CONFLICT(domain) DO UPDATE SET last_submitted_at=excluded.last_submitted_at",
            (domain_of(url), time.time() if now is None else now),
        )
