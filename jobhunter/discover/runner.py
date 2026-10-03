"""Discovery entry points used by the CLI."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yaml

from jobhunter import paths
from jobhunter.config import JHError
from jobhunter.discover import JobPosting
from jobhunter.discover.ats import (
    AtsRef,
    detect_ats,
    detect_from_page,
    fetch_board,
    fetch_single,
)
from jobhunter.discover.email_alerts import iter_messages, match_portal_url, parse_message
from jobhunter.discover.normalize import canonical_url, looks_remote
from jobhunter.discover.store import upsert_job
from jobhunter.discover.watchlist import append_company, record_health
from jobhunter.logging import get_logger, log_context, stage
from jobhunter.models import Companies, Company

log = get_logger("discover")


@dataclass
class DiscoverStats:
    seen: int = 0
    created: int = 0
    merged: int = 0
    needs_jd: int = 0
    errors: list[str] = field(default_factory=list)
    job_ids: list[int] = field(default_factory=list)

    def add(self, conn: sqlite3.Connection, job: JobPosting) -> int:
        job_id, created = upsert_job(conn, job)
        self.seen += 1
        self.job_ids.append(job_id)
        if created:
            self.created += 1
        else:
            self.merged += 1
        row = conn.execute("SELECT needs_jd FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row and row["needs_jd"] and created:
            self.needs_jd += 1
        return job_id

    def summary(self) -> str:
        text = f"{self.seen} seen, {self.created} new, {self.merged} already known"
        if self.needs_jd:
            text += f", {self.needs_jd} without a full JD"
        if self.errors:
            text += f", {len(self.errors)} error(s)"
        return text


def discover_companies(conn: sqlite3.Connection, companies: Companies, client: httpx.Client,
                       only: str | None = None, opts=None) -> DiscoverStats:
    stats = DiscoverStats()
    with stage("discover", conn=conn, source="companies") as st:
        for company in companies.companies:
            if only and company.name.lower() != only.lower():
                continue
            with log_context(company=company.name):
                try:
                    postings = fetch_board(client, company.ats, company.board, company.name,
                                           opts)
                except (httpx.HTTPError, ValueError) as exc:
                    msg = f"{company.name} ({company.ats}:{company.board}): {exc}"
                    stats.errors.append(msg)
                    log.warning("board fetch failed: %s", msg)
                    record_health(conn, company, None, str(exc)[:300])
                    continue
                record_health(conn, company, len(postings), None)
                for posting in postings:
                    stats.add(conn, posting)
                log.info("%s: %d postings", company.name, len(postings))
        st.set("ok", **{k: v for k, v in stats.__dict__.items() if k != "job_ids"})
    return stats


def discover_apis(conn: sqlite3.Connection, client: httpx.Client, disc, queries: list[str],
                  sources: list[str]) -> tuple[DiscoverStats, list[str]]:
    """Run the chosen job-search APIs within their daily caps. Returns (stats, notes)."""
    from jobhunter.discover import apis

    stats, notes = DiscoverStats(), []
    from jobhunter.models import DEFAULT_API_CAPS

    caps = {**DEFAULT_API_CAPS, **disc.api_daily_caps}
    with stage("discover", conn=conn, source="apis") as st:
        for source in sources:
            with log_context(source=source):
                try:
                    if source == "adzuna":
                        res = apis.adzuna(conn, client, queries, disc.adzuna_where,
                                          caps.get("adzuna", 0))
                    elif source == "serpapi":
                        res = apis.serpapi(conn, client, queries, disc.serpapi_location,
                                           caps.get("serpapi", 0))
                    elif source == "jsearch":
                        res = apis.jsearch(conn, client, queries, disc.jsearch_where,
                                           caps.get("jsearch", 0))
                    elif source == "apify":
                        res = apis.apify(conn, client, disc.apify_runs, caps.get("apify", 0))
                    else:
                        raise JHError(f"unknown source {source!r} (adzuna, serpapi, jsearch, apify)")
                except httpx.HTTPError as exc:
                    msg = apis.safe_error(source, exc)
                    stats.errors.append(msg)
                    log.warning("%s failed: %s", source, msg)
                    continue
                for posting in res.postings:
                    stats.add(conn, posting)
                stats.errors.extend(f"{source}: {e}" for e in res.errors)
                notes.append(f"{source}: {res.calls} call(s), {len(res.postings)} job(s)"
                             + (f"; stopped: {res.stopped}" if res.stopped else ""))
        st.set("ok", seen=stats.seen, created=stats.created, errors=len(stats.errors))
    return stats, notes


def import_mail(conn: sqlite3.Connection, path: Path) -> DiscoverStats:
    if not Path(path).exists():
        raise JHError(f"no such file or folder: {path}")
    return import_messages(conn, iter_messages(Path(path)), source="mail")


def import_messages(conn: sqlite3.Connection, messages, source: str = "mail") -> DiscoverStats:
    stats = DiscoverStats()
    with stage("discover", conn=conn, source=source) as st:
        count = 0
        for msg in messages:
            count += 1
            portal, postings = parse_message(msg)
            if portal is None:
                log.debug("skipped non-alert email: %s", msg.get("Subject"))
                continue
            for posting in postings:
                stats.add(conn, posting)
            log.info("%s alert %r: %d jobs", portal, str(msg.get("Subject", ""))[:60],
                     len(postings))
        st.set("ok", messages=count, seen=stats.seen, created=stats.created,
               needs_jd=stats.needs_jd)
    return stats


def _company_for_board(companies: Companies, ref: AtsRef) -> str:
    for c in companies.companies:
        if c.ats == ref.ats and c.board.lower() == ref.board.lower():
            return c.name
    return ref.board.replace("-", " ").title()


def add_url(conn: sqlite3.Connection, url: str, client: httpx.Client, companies: Companies,
            company: str | None = None, title: str | None = None,
            location: str | None = None) -> tuple[int, str]:
    """Add one job by URL. Company-board URLs are fetched through the public API; portal
    URLs are stored without fetching (needs_jd); other URLs are stored as needs_jd."""
    with stage("discover", conn=conn, source="manual") as st:
        portal = match_portal_url(url)
        if portal:
            name, canon, pid = portal
            job = JobPosting(company=company or "Unknown", title=title or f"{name} job {pid}",
                             source="manual", url=canon, portal=name, location=location,
                             external_id=pid, remote=looks_remote(location))
            job_id, _ = upsert_job(conn, job)
            st.set("needs_jd", reason=f"{name} job: portals are never fetched; paste the JD")
            return job_id, f"added {name} job {job_id} (paste the JD: uv run jh jd set {job_id})"
        ref = detect_ats(url)
        if ref and ref.job_id:
            posting = fetch_single(client, ref, company or _company_for_board(companies, ref))
            if posting:
                posting.source = "manual"
                job_id, created = upsert_job(conn, posting)
                st.set("ok", ats=ref.ats)
                verb = "added" if created else "already known:"
                return job_id, f"{verb} job {job_id}: {posting.title} at {posting.company}"
        job = JobPosting(company=company or "Unknown", title=title or "Unknown role",
                         source="manual", url=canonical_url(url), location=location,
                         remote=looks_remote(location))
        job_id, _ = upsert_job(conn, job)
        st.set("needs_jd", reason="not a known job board URL; paste the JD")
        return job_id, f"added job {job_id} (paste the JD: uv run jh jd set {job_id})"


def add_paste(conn: sqlite3.Connection, text: str, company: str, title: str,
              location: str | None = None, url: str | None = None) -> tuple[int, bool]:
    if not text.strip():
        raise JHError("the pasted JD is empty")
    job = JobPosting(company=company, title=title, source="manual", url=url, location=location,
                     description=text.strip(), remote=looks_remote(location, text[:500]))
    portal = match_portal_url(url) if url else None
    if portal:
        job.portal, job.url, job.external_id = portal
    with stage("discover", conn=conn, source="paste") as st:
        from jobhunter.discover.store import set_description

        job_id, created = upsert_job(conn, job)
        set_description(conn, job_id, text)  # a pasted JD always counts, however short
        st.set("ok", job_id=job_id, created=created)
    return job_id, created


# ---------------------------------------------------------------- companies.yaml


def companies_path() -> Path:
    return paths.home() / "config" / "companies.yaml"


def add_company(client: httpx.Client, careers_url: str, name: str | None,
                path: Path | None = None) -> tuple[Company, bool]:
    ref = detect_from_page(client, careers_url)
    if ref is None:
        raise JHError(
            f"could not find a supported job board on {careers_url} (Greenhouse, Lever, Ashby,"
            " SmartRecruiters, Workable, Recruitee, Workday, or job data in the page). Open the"
            " page, click any job, and pass that job's URL instead (it usually shows the board)."
        )
    target = path or companies_path()
    for existing in (yaml.safe_load(target.read_text(encoding="utf-8")) or {}).get("companies", []) \
            if target.exists() else []:
        if existing.get("ats") == ref.ats and str(existing.get("board")).lower() == ref.board.lower():
            return Company.model_validate(existing), False
    company = Company(name=name or ref.board.replace("-", " ").title(), ats=ref.ats,  # type: ignore
                      board=ref.board, careers_url=careers_url)
    append_company(company, target)
    return company, True
