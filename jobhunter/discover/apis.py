"""Job-search APIs with free tiers (DISCOVERY-PLAN.md, C1-C4): Adzuna, SerpApi Google Jobs and
Apify actors. Keys come from `.env` (never from settings); every call is counted in `api_usage`
and stops at the daily cap in settings, so free tiers are never exceeded.

- Adzuna: title, company, location and a snippet (`partial`: not a full job description).
  Personal use only under Adzuna's terms.
- SerpApi Google Jobs: full descriptions and apply links across the boards Google indexes.
- JSearch (OpenWebNinja): Google for Jobs data too (full descriptions, apply links incl. LinkedIn).
- Apify: runs the actors you configure (for example a LinkedIn or Naukri jobs scraper, no login)
  and maps their fields with the `fields:` table you give, since every actor differs.

Portal links are recognised with `email_alerts.match_portal_url` (portal code lives there).
"""

from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

import httpx

from jobhunter.config import JHError
from jobhunter.discover import JobPosting
from jobhunter.discover.ats import detect_ats
from jobhunter.discover.email_alerts import match_portal_url
from jobhunter.discover.normalize import html_to_text, looks_remote
from jobhunter.logging import get_logger

log = get_logger("discover")

ADZUNA_API = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"
SERPAPI_API = "https://serpapi.com/search.json"
JSEARCH_API = "https://api.openwebninja.com/jsearch/search-v2"
APIFY_RUN = "https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"

KEYS = {"adzuna": ("JH_ADZUNA_APP_ID", "JH_ADZUNA_APP_KEY"), "serpapi": ("JH_SERPAPI_KEY",),
        "jsearch": ("JH_JSEARCH_API_KEY",), "apify": ("JH_APIFY_TOKEN",)}


class BudgetExhausted(JHError):
    pass


def key_present(api: str) -> bool:
    return all(os.environ.get(k) for k in KEYS[api])


def _key(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise JHError(f"{name} is not set: add it to .env (see .env.example)")
    return value


# ---------------------------------------------------------------- C4 daily caps


def calls_today(conn: sqlite3.Connection, api: str) -> int:
    row = conn.execute("SELECT calls FROM api_usage WHERE api=? AND day=?",
                       (api, dt.datetime.now(dt.UTC).date().isoformat())).fetchone()
    return int(row["calls"]) if row else 0


def spend_call(conn: sqlite3.Connection, api: str, cap: int) -> None:
    """Count one call, or raise BudgetExhausted if today's cap is reached (cap 0 = disabled)."""
    used = calls_today(conn, api)
    if used >= cap:
        raise BudgetExhausted(f"{api}: daily cap reached ({used}/{cap});"
                              f" raise discovery.api_daily_caps.{api} or wait until tomorrow")
    day = dt.datetime.now(dt.UTC).date().isoformat()
    with conn:
        conn.execute("INSERT INTO api_usage(api, day, calls) VALUES (?,?,1) ON CONFLICT(api, day)"
                     " DO UPDATE SET calls=calls+1", (api, day))


# ---------------------------------------------------------------- helpers


def _apply_info(job: JobPosting, links: list[str]) -> JobPosting:
    """Prefer a link to the company's own job system, then a portal page, then the first link.
    Sets ats/ats_board (company system) or portal accordingly."""
    links = [u for u in links if u]
    board = next((u for u in links if detect_ats(u)), None)
    portal = next((u for u in links if match_portal_url(u)), None)
    chosen = board or portal or (links[0] if links else None)
    if chosen:
        job.url = job.url or chosen
        job.apply_url = chosen
    if board:
        ref = detect_ats(board)
        assert ref is not None
        job.ats, job.ats_board = ref.ats, ref.board
    if portal and not board:
        name, canon, pid = match_portal_url(portal)  # type: ignore[misc]
        job.portal, job.url, job.external_id = name, canon, job.external_id or pid
    return job


@dataclass
class ApiResult:
    postings: list[JobPosting] = field(default_factory=list)
    calls: int = 0
    stopped: str | None = None       # why the run stopped early (cap reached)
    errors: list[str] = field(default_factory=list)   # per-query failures (the run goes on)


SLOW_TIMEOUT = 60.0                  # JSearch and SerpApi can take 20-40 s per search


def safe_error(query: str, exc: Exception) -> str:
    """Error text without URL query strings: Adzuna and SerpApi carry the key in the URL."""
    text = re.sub(r"\?[^\s'\"]*", "?...", f"{type(exc).__name__}: {exc}")
    return f"{query!r}: {text}"[:200]


# ---------------------------------------------------------------- C1 Adzuna


def adzuna(conn: sqlite3.Connection, client: httpx.Client, queries: list[str], where: str,
           cap: int, country: str = "in") -> ApiResult:
    app_id, app_key = _key("JH_ADZUNA_APP_ID"), _key("JH_ADZUNA_APP_KEY")
    result = ApiResult()
    for query in queries:
        try:
            spend_call(conn, "adzuna", cap)
        except BudgetExhausted as exc:
            result.stopped = str(exc)
            break
        result.calls += 1
        try:
            resp = client.get(ADZUNA_API.format(country=country), params={
                "app_id": app_id, "app_key": app_key, "what": query, "where": where,
                "results_per_page": 50, "content-type": "application/json"})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            result.errors.append(safe_error(query, exc))
            continue
        for item in resp.json().get("results") or []:
            company = ((item.get("company") or {}).get("display_name") or "").strip()
            title = (item.get("title") or "").strip()
            if not (company and title):
                continue
            location = (item.get("location") or {}).get("display_name")
            job = JobPosting(
                company=company, title=html_to_text(title), source="api:adzuna",
                location=location, description=html_to_text(item.get("description")) or None,
                partial=True, external_id=str(item.get("id")), posted_at=item.get("created"),
                remote=looks_remote(location), source_ref=f"adzuna:{item.get('id')}")
            result.postings.append(_apply_info(job, [item.get("redirect_url")]))
    return result


# ---------------------------------------------------------------- C2 SerpApi Google Jobs


def serpapi(conn: sqlite3.Connection, client: httpx.Client, queries: list[str], where: str,
            cap: int) -> ApiResult:
    key = _key("JH_SERPAPI_KEY")
    result = ApiResult()
    for query in queries:
        try:
            spend_call(conn, "serpapi", cap)
        except BudgetExhausted as exc:
            result.stopped = str(exc)
            break
        result.calls += 1
        try:
            resp = client.get(SERPAPI_API, params={"engine": "google_jobs", "q": query,
                                                   "location": where, "hl": "en", "gl": "in",
                                                   "api_key": key}, timeout=SLOW_TIMEOUT)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            result.errors.append(safe_error(query, exc))
            continue
        for item in resp.json().get("jobs_results") or []:
            company, title = item.get("company_name"), item.get("title")
            if not (company and title):
                continue
            ext = item.get("detected_extensions") or {}
            posted = ext.get("posted_at") or next(
                (e for e in item.get("extensions") or [] if "ago" in str(e)), None)
            links = [o.get("link") for o in item.get("apply_options") or []]
            job = JobPosting(
                company=company.strip(), title=title.strip(), source="api:serpapi",
                location=item.get("location"), description=item.get("description") or None,
                external_id=item.get("job_id"), posted_at=posted,
                remote=bool(ext.get("work_from_home")) or looks_remote(item.get("location")),
                source_ref=f"serpapi:{(item.get('job_id') or '')[:200]}")
            result.postings.append(_apply_info(job, links or [item.get("share_link")]))
    return result


# ---------------------------------------------------------------- JSearch (OpenWebNinja)


def jsearch(conn: sqlite3.Connection, client: httpx.Client, queries: list[str], where: str,
            cap: int, country: str = "in") -> ApiResult:
    """One call per query: `<query> in <where>`, first page (about 10 jobs)."""
    key = _key("JH_JSEARCH_API_KEY")
    result = ApiResult()
    for query in queries:
        try:
            spend_call(conn, "jsearch", cap)
        except BudgetExhausted as exc:
            result.stopped = str(exc)
            break
        result.calls += 1
        try:
            resp = client.get(JSEARCH_API, headers={"x-api-key": key},
                              params={"query": f"{query} in {where}" if where else query,
                                      "country": country, "num_pages": 1},
                              timeout=SLOW_TIMEOUT)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            result.errors.append(safe_error(query, exc))
            continue
        data = resp.json().get("data") or {}
        for item in (data.get("jobs") if isinstance(data, dict) else data) or []:
            company, title = item.get("employer_name"), item.get("job_title")
            if not (company and title):
                continue
            location = item.get("job_location") or ", ".join(
                str(p) for p in (item.get("job_city"), item.get("job_state")) if p)
            links = [item.get("job_apply_link")] + [o.get("apply_link")
                                                    for o in item.get("apply_options") or []]
            job = JobPosting(
                company=company.strip(), title=title.strip(), source="api:jsearch",
                location=location or None, description=item.get("job_description") or None,
                external_id=item.get("job_id"), posted_at=item.get("job_posted_at_datetime_utc"),
                remote=bool(item.get("job_is_remote")) or looks_remote(location),
                source_ref=f"jsearch:{(item.get('job_id') or '')[:200]}")
            result.postings.append(_apply_info(job, links))
    return result


# ---------------------------------------------------------------- C3 Apify actors


DEFAULT_FIELDS = {"title": "title", "company": "companyName", "location": "location",
                  "description": "description", "url": "url", "apply_url": "applyUrl",
                  "posted_at": "postedAt"}


def _pick(item: dict, path: str | None) -> Any:
    """`a.b.c` lookup in nested dicts; `a.list[].b` collects `b` from each list element."""
    value: Any = item
    for part in (path or "").split("."):
        if not part:
            return None
        if part.endswith("[]"):
            value = value.get(part[:-2]) if isinstance(value, dict) else None
            value = value if isinstance(value, list) else None
            continue
        if isinstance(value, list):
            value = [v.get(part) for v in value if isinstance(v, dict) and v.get(part)]
        else:
            value = value.get(part) if isinstance(value, dict) else None
    return value


def apify(conn: sqlite3.Connection, client: httpx.Client, runs: list[dict], cap: int,
          timeout: float = 300.0) -> ApiResult:
    """`runs`: [{name, actor, input, fields}] from settings.discovery.apify_runs."""
    token = _key("JH_APIFY_TOKEN")
    result = ApiResult()
    for run in runs:
        name, actor = run.get("name") or run.get("actor"), run.get("actor")
        if not actor:
            raise JHError(f"discovery.apify_runs entry {name!r} has no actor")
        try:
            spend_call(conn, "apify", cap)
        except BudgetExhausted as exc:
            result.stopped = str(exc)
            break
        result.calls += 1
        fields = {**DEFAULT_FIELDS, **(run.get("fields") or {})}
        resp = client.post(APIFY_RUN.format(actor=actor.replace("/", "~")),
                           params={"token": token}, json=run.get("input") or {}, timeout=timeout)
        resp.raise_for_status()
        for item in resp.json() or []:
            title, company = _pick(item, fields["title"]), _pick(item, fields["company"])
            if not (title and company):
                continue
            text = _pick(item, fields["description"])
            text = html_to_text(text) if text and "<" in str(text) else text
            location = _pick(item, fields["location"])
            location = ", ".join(map(str, location)) if isinstance(location, list) else location
            url, apply = _pick(item, fields["url"]), _pick(item, fields["apply_url"])
            job = JobPosting(
                company=str(company).strip(), title=str(title).strip(),
                source=f"api:apify:{name}", location=location, description=text or None,
                posted_at=_pick(item, fields["posted_at"]), remote=looks_remote(location),
                source_ref=f"apify:{name}:{url or title}")
            result.postings.append(_apply_info(job, [apply, url]))
    return result
