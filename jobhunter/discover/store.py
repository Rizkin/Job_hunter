"""Insert or merge discovered jobs (dedupe by canonical URL, then company+title+location)."""

from __future__ import annotations

import sqlite3

from jobhunter import db
from jobhunter.discover import JobPosting
from jobhunter.discover.normalize import canonical_url, dedupe_key
from jobhunter.logging import get_logger

log = get_logger("discover")


def upsert_job(conn: sqlite3.Connection, job: JobPosting) -> tuple[int, bool]:
    """Returns (job_id, created). Never creates a duplicate; merges missing fields."""
    url = canonical_url(job.url)
    key = dedupe_key(job.company, job.title, job.location)
    row = None
    if url:
        row = conn.execute("SELECT * FROM jobs WHERE canonical_url=?", (url,)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM jobs WHERE dedupe_key=?", (key,)).fetchone()
    has_jd = job.has_jd
    created = False
    if row is None:
        with conn:
            cur = conn.execute(
                "INSERT INTO jobs(canonical_url, dedupe_key, company, title, location, remote,"
                " description, source, portal, ats, ats_board, external_id, apply_url, posted_at,"
                " status, needs_jd) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (url, key, job.company.strip(), job.title.strip(), job.location, int(job.remote),
                 job.description, job.source, job.portal, job.ats, job.ats_board,
                 job.external_id, job.apply_url or job.url, job.posted_at,
                 "new" if has_jd else "needs_jd", int(not has_jd)),
            )
        job_id = int(cur.lastrowid or 0)
        created = True
    else:
        job_id = int(row["id"])
        updates: dict[str, object] = {}
        if has_jd and (row["needs_jd"] or not (row["description"]
                                               and len(row["description"]) >= 200)):
            updates.update(description=job.description, needs_jd=0)
            if row["status"] == "needs_jd":
                updates["status"] = "new"
        for field in ("ats", "ats_board", "external_id", "posted_at", "portal", "location"):
            value = getattr(job, field)
            if value and not row[field]:
                updates[field] = value
        if job.ats and job.apply_url and row["ats"] is None:
            updates["apply_url"] = job.apply_url
        if url and not row["canonical_url"]:
            clash = conn.execute("SELECT 1 FROM jobs WHERE canonical_url=?", (url,)).fetchone()
            if not clash:
                updates["canonical_url"] = url
        if updates:
            sets = ", ".join(f"{k}=?" for k in updates)
            with conn:
                conn.execute(f"UPDATE jobs SET {sets}, updated_at=datetime('now') WHERE id=?",
                             (*updates.values(), job_id))
            if updates.get("needs_jd") == 0:
                db.resolve_human_items(conn, job_id, "needs_jd")
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO job_sources(job_id, source, source_ref) VALUES (?,?,?)",
            (job_id, job.source, job.source_ref or url or key),
        )
    current = db.get_job(conn, job_id)
    # jobs from job-search APIs come in volume: no human-queue item per job (the report shows
    # the share without a full JD, and a company board or another source may fill it in)
    if current is not None and current["needs_jd"] and not job.source.startswith("api:"):
        db.add_human_item(
            conn, job_id, "needs_jd",
            f"{job.company}: {job.title}. Paste the JD: uv run jh jd set {job_id} --file jd.txt",
        )
    if created:
        log.debug("new job %s: %s at %s", job_id, job.title, job.company,
                  extra={"data": {"job_id": job_id, "source": job.source, "has_jd": has_jd}})
    return job_id, created


def set_description(conn: sqlite3.Connection, job_id: int, text: str) -> None:
    text = text.strip()
    with conn:
        conn.execute(
            "UPDATE jobs SET description=?, needs_jd=0,"
            " status=CASE WHEN status='needs_jd' THEN 'new' ELSE status END,"
            " updated_at=datetime('now') WHERE id=?",
            (text, job_id),
        )
    db.resolve_human_items(conn, job_id, "needs_jd")
