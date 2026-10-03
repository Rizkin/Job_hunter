"""Public job-board APIs (JSON, no login): Greenhouse, Lever, Ashby here; SmartRecruiters,
Workable, Recruitee, Workday and schema.org JSON-LD pages in `boards.py`.

Every function takes an `httpx.Client` so tests can inject a MockTransport.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx

from jobhunter.discover import JobPosting
from jobhunter.discover.normalize import html_to_text, looks_remote
from jobhunter.logging import get_logger

log = get_logger("discover")

USER_AGENT = "job-hunter/0.1 (personal job search; reads public job-board APIs)"

GREENHOUSE_API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
LEVER_API = "https://api.lever.co/v0/postings/{board}"
ASHBY_API = "https://api.ashbyhq.com/posting-api/job-board/{board}"


def make_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT},
                        follow_redirects=True)


@dataclass
class AtsRef:
    ats: str
    board: str
    job_id: str | None = None


_PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?!embed)([\w\-]+)"
                              r"(?:/jobs/(\d+))?", re.I)),
    ("greenhouse", re.compile(r"boards(?:-api)?\.greenhouse\.io/(?:v1/boards/)?embed/job_board"
                              r"(?:/js)?\?for=([\w\-]+)", re.I)),
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/([\w\-]+)(?:/jobs/(\d+))?",
                              re.I)),
    ("lever", re.compile(r"jobs(?:\.eu)?\.lever\.co/([\w\-.]+)(?:/([0-9a-f\-]{36}))?", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w\-.%]+)(?:/([0-9a-f\-]{36}))?", re.I)),
]


def detect_ats(url_or_html: str) -> AtsRef | None:
    """Find a supported job board (and job id) in a URL or page HTML."""
    from jobhunter.discover import boards

    for ats, pattern in _PATTERNS:
        m = pattern.search(url_or_html)
        if m:
            board = m.group(1)
            job_id = m.group(2) if m.lastindex and m.lastindex >= 2 else None
            if board.lower() in ("v1", "embed", "api"):
                continue
            return AtsRef(ats, board, job_id)
    found = boards.detect(url_or_html)
    return AtsRef(*found) if found else None


def detect_from_page(client: httpx.Client, careers_url: str) -> AtsRef | None:
    """Detect the ATS from a URL, else from the (public) careers page HTML."""
    ref = detect_ats(careers_url)
    if ref:
        return ref
    resp = client.get(careers_url)
    resp.raise_for_status()
    ref = detect_ats(resp.text)
    if ref:
        return AtsRef(ref.ats, ref.board)
    from jobhunter.discover import boards

    if boards.job_postings_in(resp.text):
        return AtsRef("jsonld", careers_url)
    gh = parse_qs(urlsplit(careers_url).query).get("gh_jid")
    if gh:
        log.info("careers page uses Greenhouse (gh_jid) but the board token is not visible")
    return None


# ---------------------------------------------------------------- greenhouse


def _gh_posting(item: dict, board: str, company: str) -> JobPosting:
    location = (item.get("location") or {}).get("name")
    description = html_to_text(item.get("content"))
    return JobPosting(
        company=company, title=item.get("title", "").strip(), source="greenhouse",
        url=item.get("absolute_url"), location=location, description=description or None,
        apply_url=item.get("absolute_url"), ats="greenhouse", ats_board=board,
        external_id=str(item.get("id")), posted_at=item.get("updated_at") or item.get("first_published"),
        remote=looks_remote(location), source_ref=f"greenhouse:{board}:{item.get('id')}",
    )


def fetch_greenhouse(client: httpx.Client, board: str, company: str) -> list[JobPosting]:
    resp = client.get(GREENHOUSE_API.format(board=board), params={"content": "true"})
    resp.raise_for_status()
    return [_gh_posting(i, board, company) for i in resp.json().get("jobs", [])]


def fetch_greenhouse_job(client: httpx.Client, board: str, job_id: str, company: str) -> JobPosting:
    resp = client.get(GREENHOUSE_API.format(board=board) + f"/{job_id}")
    resp.raise_for_status()
    return _gh_posting(resp.json(), board, company)


# ---------------------------------------------------------------- lever


def _ms_to_iso(value: object) -> str | None:
    if isinstance(value, int | float):
        return dt.datetime.fromtimestamp(value / 1000, tz=dt.UTC).isoformat()
    return None


def _lever_posting(item: dict, board: str, company: str) -> JobPosting:
    cats = item.get("categories") or {}
    location = cats.get("location") or ", ".join(cats.get("allLocations") or []) or None
    parts = [item.get("descriptionPlain") or html_to_text(item.get("description"))]
    for block in item.get("lists") or []:
        parts.append(f"{block.get('text', '')}\n{html_to_text(block.get('content'))}")
    parts.append(item.get("additionalPlain") or html_to_text(item.get("additional")))
    description = "\n\n".join(p for p in parts if p).strip()
    workplace = (item.get("workplaceType") or "").lower()
    return JobPosting(
        company=company, title=item.get("text", "").strip(), source="lever",
        url=item.get("hostedUrl"), location=location, description=description or None,
        apply_url=item.get("applyUrl") or item.get("hostedUrl"), ats="lever", ats_board=board,
        external_id=item.get("id"), posted_at=_ms_to_iso(item.get("createdAt")),
        remote=workplace == "remote" or looks_remote(location),
        source_ref=f"lever:{board}:{item.get('id')}",
    )


def fetch_lever(client: httpx.Client, board: str, company: str) -> list[JobPosting]:
    resp = client.get(LEVER_API.format(board=board), params={"mode": "json"})
    resp.raise_for_status()
    return [_lever_posting(i, board, company) for i in resp.json()]


def fetch_lever_job(client: httpx.Client, board: str, job_id: str, company: str) -> JobPosting:
    resp = client.get(LEVER_API.format(board=board) + f"/{job_id}", params={"mode": "json"})
    resp.raise_for_status()
    return _lever_posting(resp.json(), board, company)


# ---------------------------------------------------------------- ashby


def _ashby_posting(item: dict, board: str, company: str) -> JobPosting:
    location = item.get("location")
    secondary = [s.get("location") for s in item.get("secondaryLocations") or []
                 if isinstance(s, dict) and s.get("location")]
    if secondary:
        location = ", ".join([location or "", *secondary]).strip(", ")
    description = item.get("descriptionPlain") or html_to_text(item.get("descriptionHtml"))
    comp = (item.get("compensation") or {}).get("compensationTierSummary")
    if comp:
        description = f"{description}\n\nCompensation: {comp}"
    workplace = (item.get("workplaceType") or "").lower()
    return JobPosting(
        company=company, title=item.get("title", "").strip(), source="ashby",
        url=item.get("jobUrl"), location=location, description=description or None,
        apply_url=item.get("applyUrl") or item.get("jobUrl"), ats="ashby", ats_board=board,
        external_id=item.get("id"), posted_at=item.get("publishedAt"),
        remote=bool(item.get("isRemote")) or workplace == "remote" or looks_remote(location),
        source_ref=f"ashby:{board}:{item.get('id')}",
    )


def fetch_ashby(client: httpx.Client, board: str, company: str) -> list[JobPosting]:
    resp = client.get(ASHBY_API.format(board=board), params={"includeCompensation": "true"})
    resp.raise_for_status()
    return [_ashby_posting(i, board, company) for i in resp.json().get("jobs", [])
            if i.get("isListed", True)]


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}


def fetch_board(client: httpx.Client, ats: str, board: str, company: str,
                opts=None) -> list[JobPosting]:
    from jobhunter.discover import boards

    if ats in boards.FETCHERS:
        return boards.FETCHERS[ats](client, board, company, opts)
    return FETCHERS[ats](client, board, company)


def fetch_single(client: httpx.Client, ref: AtsRef, company: str) -> JobPosting | None:
    from jobhunter.discover import boards

    if not ref.job_id:
        return None
    if ref.ats in boards.FETCHERS:
        return boards.fetch_single(client, ref.ats, ref.board, ref.job_id, company)
    if ref.ats == "greenhouse":
        return fetch_greenhouse_job(client, ref.board, ref.job_id, company)
    if ref.ats == "lever":
        return fetch_lever_job(client, ref.board, ref.job_id, company)
    for job in fetch_ashby(client, ref.board, company):
        if job.external_id == ref.job_id:
            return job
    return None
