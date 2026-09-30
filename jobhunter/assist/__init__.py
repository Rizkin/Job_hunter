"""Assist mode for portal jobs (LinkedIn, Naukri, Indeed, Instahyre, Foundit, Wellfound).

The app never logs in to, scrapes or clicks on a portal. `jh assist next` opens the job
page in YOUR normal browser, shows the tailored resume path and your standard answers,
and records the outcome you report. You do the clicking.
"""

from __future__ import annotations

import sqlite3
import webbrowser
from dataclasses import dataclass
from typing import Any

from jobhunter import db
from jobhunter.models import Answers, is_todo

PORTAL_NAMES = {
    "linkedin": "LinkedIn (linkedin.com)", "naukri": "Naukri (naukri.com)",
    "indeed": "Indeed (indeed.com)", "instahyre": "Instahyre (instahyre.com)",
    "foundit": "Foundit (foundit.in)", "wellfound": "Wellfound (wellfound.com)",
}
OUTCOMES = ("applied", "skipped", "later", "failed")


@dataclass
class AssistItem:
    job: sqlite3.Row
    resume: sqlite3.Row | None
    answers: dict[str, Any]


def next_item(conn: sqlite3.Connection, answers: Answers, portal: str | None = None
              ) -> AssistItem | None:
    """Next ready job that needs a human: portal jobs, or boards without an adapter."""
    sql = ("SELECT j.* FROM jobs j WHERE j.status='ready' AND (j.ats IS NULL)"
           " AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id=j.id AND a.mode='assist'"
           " AND a.status IN ('applied','skipped','failed'))")
    args: list[Any] = []
    if portal:
        sql += " AND j.portal=?"
        args.append(portal)
    sql += " ORDER BY (SELECT COUNT(*) FROM applications a WHERE a.job_id=j.id), j.id LIMIT 1"
    job = conn.execute(sql, args).fetchone()
    if job is None:
        return None
    resume = conn.execute("SELECT * FROM resume_versions WHERE job_id=? AND verified=1"
                          " ORDER BY id DESC LIMIT 1", (job["id"],)).fetchone()
    return AssistItem(job, resume, answer_sheet(answers))


def answer_sheet(a: Answers) -> dict[str, Any]:
    sheet = {
        "Notice period (days)": a.notice_period_days,
        "Current CTC (LPA)": a.current_ctc_lpa,
        "Expected CTC (LPA)": a.expected_ctc_lpa,
        "Total experience (years)": a.total_experience_years,
        "Willing to relocate (India)": a.willing_to_relocate_within_india,
        "Earliest start": a.earliest_start,
        "Work authorization (India)": (a.work_authorization or {}).get("india"),
    }
    for key, value in (a.links or {}).items():
        sheet[f"Link: {key}"] = value
    for key, value in (a.standard_answers or {}).items():
        sheet[f"Answer: {key}"] = value
    return {k: v for k, v in sheet.items() if v not in (None, "") and not is_todo(v)}


def open_job(url: str, opener=None) -> None:
    """Open the job page in the user's default browser. Nothing is automated there."""
    (opener or webbrowser.open)(url)


def record_outcome(conn: sqlite3.Connection, item: AssistItem, outcome: str, note: str = ""
                   ) -> int:
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}")
    status = {"later": "later"}.get(outcome, outcome)
    job = item.job
    with conn:
        cur = conn.execute(
            "INSERT INTO applications(job_id, portal, ats, mode, status, submitted_at,"
            " resume_version_id, notes) VALUES (?,?,?,?,?,?,?,?)",
            (job["id"], job["portal"], job["ats"], "assist", status,
             db_now() if outcome == "applied" else None,
             item.resume["id"] if item.resume else None, note),
        )
    if outcome == "applied":
        db.set_job_status(conn, job["id"], "applied")
    elif outcome == "skipped":
        db.set_job_status(conn, job["id"], "skipped")
    db.record_event(conn, kind="assist", stage="assist", job_id=job["id"], outcome=outcome,
                    detail={"note": note, "portal": job["portal"]})
    return int(cur.lastrowid or 0)


def db_now() -> str:
    import time

    return time.strftime("%Y-%m-%d %H:%M:%S")
