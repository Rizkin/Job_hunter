"""`jh status`, `jh export --csv`, and the daily digest in reports/."""

from __future__ import annotations

import csv
import datetime as dt
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from jobhunter import paths
from jobhunter.llm import budget_status
from jobhunter.models import Settings


def counts(conn: sqlite3.Connection) -> dict[str, Any]:
    q = lambda sql, *a: conn.execute(sql, a).fetchall()  # noqa: E731
    return {
        "jobs_by_status": {r[0]: r[1] for r in q("SELECT status, COUNT(*) FROM jobs GROUP BY 1")},
        "applications": [dict(r) for r in q(
            "SELECT COALESCE(portal, ats, '-') AS channel, mode, status, COUNT(*) AS n"
            " FROM applications GROUP BY 1,2,3 ORDER BY 1,2,3")],
        "by_resume_version": [dict(r) for r in q(
            "SELECT r.cluster, COUNT(DISTINCT a.id) AS applications, COUNT(DISTINCT r.id) AS versions"
            " FROM resume_versions r LEFT JOIN applications a ON a.resume_version_id=r.id"
            " GROUP BY r.cluster ORDER BY applications DESC")],
        "human_open": q("SELECT COUNT(*) FROM human_queue WHERE status='open'")[0][0],
        "human_by_reason": {r[0]: r[1] for r in q(
            "SELECT reason, COUNT(*) FROM human_queue WHERE status='open' GROUP BY 1")},
    }


def top_gaps(conn: sqlite3.Connection, limit: int = 10) -> list[tuple[str, int]]:
    """Skills fit-looking JDs ask for that you don't have: what to learn or add next."""
    counter: Counter[str] = Counter()
    for (raw,) in conn.execute("SELECT gaps_json FROM jobs WHERE gaps_json IS NOT NULL"
                               " AND status IN ('fit','ready','applied','human')"):
        try:
            gaps = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for name in gaps.get("missing", []):
            counter[name] += 1
        for key in (gaps.get("equivalent") or {}):
            counter[f"{key} (you have an equivalent)"] += 1
    return counter.most_common(limit)


def status_text(conn: sqlite3.Connection, settings: Settings | None) -> str:
    c = counts(conn)
    lines = ["Jobs by status:"]
    for status, n in sorted(c["jobs_by_status"].items()):
        lines.append(f"  {status:12} {n}")
    lines.append("Applications (channel / mode / status):")
    for row in c["applications"] or [{"channel": "-", "mode": "-", "status": "none", "n": 0}]:
        lines.append(f"  {row['channel']:12} {row['mode']:10} {row['status']:10} {row['n']}")
    lines.append(f"Human queue open: {c['human_open']} {c['human_by_reason'] or ''}")
    if settings is not None:
        lines.append("Budget:")
        for b in budget_status(conn, settings):
            if b["cap"] is not None:
                days = "-" if b["days_left"] is None else f"{b['days_left']:.1f} days"
                lines.append(f"  {b['provider']:11} ${b['spent']:.4f} of ${b['cap']:.2f}"
                             f" (left ${b['remaining']:.4f}, {days})")
    gaps = top_gaps(conn, 5)
    if gaps:
        lines.append("Top skill gaps in fit jobs: " + ", ".join(f"{g} ({n})" for g, n in gaps))
    return "\n".join(lines)


EXPORT_SQL = """
SELECT j.id AS job_id, j.company, j.title, j.location, j.remote, j.source, j.portal, j.ats,
       j.status, j.cluster, j.canonical_url, j.apply_url, j.created_at,
       (SELECT score FROM fit_scores f WHERE f.job_id=j.id AND f.score IS NOT NULL
        ORDER BY f.id DESC LIMIT 1) AS fit_score,
       a.mode AS app_mode, a.status AS app_status, a.submitted_at,
       r.id AS resume_version_id, r.path AS resume_docx, r.pdf_path AS resume_pdf,
       r.sha256 AS resume_sha256, r.pdf_sha256 AS resume_pdf_sha256,
       j.gaps_json
FROM jobs j
LEFT JOIN applications a ON a.id = (SELECT MAX(id) FROM applications WHERE job_id=j.id)
LEFT JOIN resume_versions r ON r.id = COALESCE(a.resume_version_id,
     (SELECT MAX(id) FROM resume_versions WHERE job_id=j.id))
ORDER BY j.id
"""


def export_csv(conn: sqlite3.Connection, path: Path) -> int:
    rows = conn.execute(EXPORT_SQL).fetchall()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel-friendly
        writer = csv.writer(fh)
        writer.writerow(rows[0].keys() if rows else [d[0] for d in
                        conn.execute(EXPORT_SQL).description])
        for r in rows:
            writer.writerow(list(r))
    return len(rows)


def digest(conn: sqlite3.Connection, settings: Settings | None, day: dt.date | None = None
           ) -> Path:
    day = day or dt.date.today()
    d = day.isoformat()
    q = lambda sql: conn.execute(sql, (d,)).fetchone()[0]  # noqa: E731
    new_jobs = q("SELECT COUNT(*) FROM jobs WHERE date(created_at)=?")
    scored = conn.execute("SELECT passed, COUNT(*) FROM fit_scores WHERE date(created_at)=?"
                          " AND stage IN ('rubric','keywords','prefilter') GROUP BY passed",
                          (d,)).fetchall()
    tailored = q("SELECT COUNT(*) FROM resume_versions WHERE date(created_at)=?")
    apps = conn.execute("SELECT COALESCE(portal, ats, '-'), mode, status, COUNT(*) FROM"
                        " applications WHERE date(created_at)=? GROUP BY 1,2,3", (d,)).fetchall()
    spend = conn.execute("SELECT provider, COALESCE(SUM(cost_usd),0), COUNT(*) FROM llm_calls"
                         " WHERE date(created_at)=? GROUP BY provider", (d,)).fetchall()
    c = counts(conn)
    lines = [f"# job-hunter digest {d}", "",
             f"- New jobs discovered: {new_jobs}",
             "- Scoring decisions: " + (", ".join(f"{'passed' if p else 'archived'} {n}"
                                                   for p, n in scored) or "none"),
             f"- Resume versions created: {tailored}",
             "- Applications: " + (", ".join(f"{ch}/{m}/{s}: {n}" for ch, m, s, n in apps)
                                   or "none"),
             f"- Human queue open: {c['human_open']} {c['human_by_reason'] or ''}",
             "- LLM spend today: " + (", ".join(f"{p} ${cost:.4f} ({n} calls)"
                                                 for p, cost, n in spend) or "$0"), ""]
    if settings is not None:
        lines.append("## Budget")
        for b in budget_status(conn, settings):
            if b["cap"] is not None:
                days = "-" if b["days_left"] is None else f"{b['days_left']:.1f}"
                lines.append(f"- {b['provider']}: ${b['spent']:.4f} of ${b['cap']:.2f},"
                             f" days left at current rate: {days}")
        lines.append("")
    gaps = top_gaps(conn)
    if gaps:
        lines += ["## Most requested skills you don't have (in fit jobs)", ""]
        lines += [f"- {g}: {n}" for g, n in gaps]
        lines.append("")
    open_items = conn.execute(
        "SELECT h.id, h.reason, h.detail, j.company, j.title FROM human_queue h LEFT JOIN jobs j"
        " ON j.id=h.job_id WHERE h.status='open' ORDER BY h.id LIMIT 20").fetchall()
    if open_items:
        lines += ["## Waiting for you", ""]
        lines += [f"- #{r['id']} {r['reason']}: {r['company']} - {r['title']}: {r['detail']}"
                  for r in open_items]
        lines.append("")
    out = paths.reports_dir() / f"digest-{d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    return out
