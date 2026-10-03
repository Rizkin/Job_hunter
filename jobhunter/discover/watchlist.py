"""The company watchlist builds itself (DISCOVERY-PLAN.md, B2-B5).

- harvest: jobs found by any channel other than a company board (alert emails, job APIs, manual)
  often link to the company's own job system. Those boards become suggestions.
- suggest / approve / reject: the user decides; approved boards are appended to
  config/companies.yaml. Optional auto-approve once a board has had N jobs.
- import: a CSV of target companies (name, careers URL); names without a URL wait as `needs_url`.
- health: discover_companies records each board's result; boards that fail or have had zero
  postings for 60 days are flagged by `jh companies check`.
"""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import httpx
import yaml

from jobhunter.config import JHError
from jobhunter.discover.ats import detect_ats, detect_from_page
from jobhunter.logging import get_logger
from jobhunter.models import Companies, Company

log = get_logger("discover")

BOARD_SOURCES = ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee",
                 "workday", "jsonld")
ZERO_DAYS = 60


def _known(companies: Companies) -> set[tuple[str, str]]:
    return {(c.ats, c.board.lower()) for c in companies.companies}


# ---------------------------------------------------------------- companies.yaml writes


def append_company(company: Company, path: Path) -> bool:
    """Append to companies.yaml unless the same board is there. Returns True if added."""
    data: dict = {"companies": []}
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {"companies": []}
        data.setdefault("companies", [])
    for existing in data["companies"]:
        if existing.get("ats") == company.ats and \
                str(existing.get("board")).lower() == company.board.lower():
            return False
    data["companies"].append(company.model_dump(exclude_none=True))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    log.info("added company %s (%s:%s)", company.name, company.ats, company.board)
    return True


# ---------------------------------------------------------------- B2 harvest


def harvest(conn: sqlite3.Connection, companies: Companies, auto_approve_min_jobs: int = 0,
            path: Path | None = None) -> dict[str, int]:
    """Scan jobs from non-board channels for links to a supported board; upsert suggestions."""
    known = _known(companies)
    seen: dict[tuple[str, str], dict] = {}
    rows = conn.execute(
        "SELECT id, company, apply_url, canonical_url, source FROM jobs"
        f" WHERE source NOT IN ({','.join('?' * len(BOARD_SOURCES))})", BOARD_SOURCES).fetchall()
    for job in rows:
        ref = None
        for url in (job["apply_url"], job["canonical_url"]):
            ref = detect_ats(url) if url else None
            if ref:
                break
        if ref is None or (ref.ats, ref.board.lower()) in known:
            continue
        entry = seen.setdefault((ref.ats, ref.board), {"name": job["company"], "jobs": 0,
                                                       "example": job["id"]})
        entry["jobs"] += 1
    added = updated = auto = 0
    for (ats, board), entry in seen.items():
        row = conn.execute("SELECT * FROM company_suggestions WHERE ats=? AND board=?",
                           (ats, board)).fetchone()
        with conn:
            if row is None:
                conn.execute(
                    "INSERT INTO company_suggestions(name, ats, board, source, jobs_seen,"
                    " example_job_id) VALUES (?,?,?,?,?,?)",
                    (entry["name"], ats, board, "harvest", entry["jobs"], entry["example"]))
                added += 1
            else:
                conn.execute("UPDATE company_suggestions SET jobs_seen=?,"
                             " updated_at=datetime('now') WHERE id=?", (entry["jobs"], row["id"]))
                updated += 1
        if auto_approve_min_jobs and entry["jobs"] >= auto_approve_min_jobs:
            sid = conn.execute("SELECT id, status FROM company_suggestions WHERE ats=? AND board=?",
                               (ats, board)).fetchone()
            if sid["status"] == "pending":
                approve(conn, sid["id"], path)
                auto += 1
    return {"added": added, "updated": updated, "auto_approved": auto}


# ---------------------------------------------------------------- B3 decide


@dataclass
class Suggestion:
    id: int
    name: str
    ats: str | None
    board: str | None
    jobs_seen: int
    status: str
    careers_url: str | None


def pending(conn: sqlite3.Connection, include_needs_url: bool = True) -> list[Suggestion]:
    states = ("pending", "needs_url") if include_needs_url else ("pending",)
    rows = conn.execute(
        f"SELECT * FROM company_suggestions WHERE status IN ({','.join('?' * len(states))})"
        " ORDER BY status, jobs_seen DESC, id", states).fetchall()
    return [Suggestion(r["id"], r["name"], r["ats"], r["board"], r["jobs_seen"], r["status"],
                       r["careers_url"]) for r in rows]


def approve(conn: sqlite3.Connection, suggestion_id: int, path: Path | None = None,
            name: str | None = None) -> Company:
    from jobhunter.discover.runner import companies_path

    row = conn.execute("SELECT * FROM company_suggestions WHERE id=?", (suggestion_id,)).fetchone()
    if row is None:
        raise JHError(f"no suggestion {suggestion_id} (see: uv run jh companies suggest)")
    if not row["ats"]:
        raise JHError(f"suggestion {suggestion_id} ({row['name']}) has no job board yet: add its"
                      " careers page with: uv run jh companies add <careers-url>")
    company = Company(name=name or row["name"], ats=row["ats"], board=row["board"],
                      careers_url=row["careers_url"])
    append_company(company, path or companies_path())
    with conn:
        conn.execute("UPDATE company_suggestions SET status='approved', updated_at=datetime('now')"
                     " WHERE id=?", (suggestion_id,))
    return company


def reject(conn: sqlite3.Connection, suggestion_id: int) -> None:
    with conn:
        cur = conn.execute("UPDATE company_suggestions SET status='rejected',"
                           " updated_at=datetime('now') WHERE id=?", (suggestion_id,))
    if not cur.rowcount:
        raise JHError(f"no suggestion {suggestion_id} (see: uv run jh companies suggest)")


# ---------------------------------------------------------------- B4 import


def import_csv(conn: sqlite3.Connection, client: httpx.Client, file: Path,
               path: Path | None = None) -> dict[str, list[str]]:
    """CSV with `name` and `careers_url` columns (header optional; one name per line is fine).
    With a URL: detect the board and add it. Without: keep the name as `needs_url`."""
    from jobhunter.discover.runner import companies_path

    if not Path(file).exists():
        raise JHError(f"no such file: {file}")
    target = path or companies_path()
    result: dict[str, list[str]] = {"added": [], "known": [], "needs_url": [], "failed": []}
    with open(file, encoding="utf-8-sig", newline="") as fh:
        rows = [r for r in csv.reader(fh) if r and any(c.strip() for c in r)]
    if rows and rows[0][0].strip().lower() in ("name", "company"):
        rows = rows[1:]
    for row in rows:
        name = row[0].strip()
        url = row[1].strip() if len(row) > 1 else ""
        if not url:
            exists = conn.execute("SELECT 1 FROM company_suggestions WHERE ats IS NULL AND"
                                  " lower(name)=lower(?)", (name,)).fetchone()
            if not exists:
                with conn:
                    conn.execute("INSERT INTO company_suggestions(name, source, status)"
                                 " VALUES (?, 'import', 'needs_url')", (name,))
            result["needs_url"].append(name)
            continue
        try:
            ref = detect_from_page(client, url)
        except httpx.HTTPError as exc:
            result["failed"].append(f"{name}: {exc}")
            continue
        if ref is None:
            result["failed"].append(f"{name}: no supported job board found on {url}")
            continue
        company = Company(name=name, ats=ref.ats, board=ref.board, careers_url=url)  # type: ignore
        (result["added"] if append_company(company, target) else result["known"]).append(name)
    return result


# ---------------------------------------------------------------- B5 health


def record_health(conn: sqlite3.Connection, company: Company, count: int | None,
                  error: str | None) -> None:
    row = conn.execute("SELECT zero_since FROM board_health WHERE ats=? AND board=?",
                       (company.ats, company.board)).fetchone()
    zero_since = None
    if count == 0:
        zero_since = (row["zero_since"] if row and row["zero_since"] else None) or "now"
    with conn:
        conn.execute(
            "INSERT INTO board_health(ats, board, company, last_run, last_count, last_error,"
            " zero_since) VALUES (?,?,?,datetime('now'),?,?,"
            " CASE WHEN ?='now' THEN datetime('now') ELSE ? END)"
            " ON CONFLICT(ats, board) DO UPDATE SET company=excluded.company,"
            " last_run=excluded.last_run, last_count=excluded.last_count,"
            " last_error=excluded.last_error, zero_since=excluded.zero_since",
            (company.ats, company.board, company.name, count, error, zero_since, zero_since))


@dataclass
class HealthIssue:
    company: str
    ats: str
    board: str
    problem: str


def health_issues(conn: sqlite3.Connection, companies: Companies,
                  zero_days: int = ZERO_DAYS) -> list[HealthIssue]:
    issues = []
    for c in companies.companies:
        row = conn.execute("SELECT *, julianday('now') - julianday(zero_since) AS zero_days"
                           " FROM board_health WHERE ats=? AND board=?",
                           (c.ats, c.board)).fetchone()
        if row is None:
            issues.append(HealthIssue(c.name, c.ats, c.board, "never fetched"))
        elif row["last_error"]:
            issues.append(HealthIssue(c.name, c.ats, c.board, f"error: {row['last_error']}"))
        elif row["zero_since"] and (row["zero_days"] or 0) >= zero_days:
            issues.append(HealthIssue(c.name, c.ats, c.board,
                                      f"no postings for {int(row['zero_days'])} days"))
    return issues
