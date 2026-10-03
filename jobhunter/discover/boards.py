"""More company job systems (public career-site endpoints, no login): SmartRecruiters, Workable,
Recruitee, Workday, and a generic reader for careers pages that publish schema.org JobPosting
JSON-LD. Each fetcher takes an `httpx.Client` so tests inject a MockTransport.

Board ids, as stored in config/companies.yaml (`board:`):
- smartrecruiters: the company identifier          e.g. `AcmeIndia`
- workable:        the account subdomain            e.g. `acme`
- recruitee:       the company subdomain            e.g. `acme`
- workday:         `<tenant>.<wdN>/<site>`           e.g. `acme.wd3/External`
- jsonld:          the careers page URL             e.g. `https://acme.com/careers`

Workday and SmartRecruiters need one request per job for the description, so they keep only
postings whose location matches `discovery.location_keywords` and stop at `max_jobs`.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from jobhunter.discover import JobPosting
from jobhunter.discover.normalize import html_to_text, looks_remote
from jobhunter.logging import get_logger

log = get_logger("discover")

SMARTRECRUITERS_API = "https://api.smartrecruiters.com/v1/companies/{board}/postings"
WORKABLE_API = "https://www.workable.com/api/accounts/{board}"
RECRUITEE_API = "https://{board}.recruitee.com/api/offers/"
WORKDAY_LIST = "https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
WORKDAY_JOB = "https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{path}"
WORKDAY_PAGE = "https://{tenant}.{wd}.myworkdayjobs.com/{site}{path}"


@dataclass
class BoardOptions:
    location_keywords: tuple[str, ...] = ("bangalore", "bengaluru", "india", "remote")
    max_jobs: int = 200              # per company per run, for per-job fetchers
    delay: float = 0.3               # seconds between per-job requests (polite pacing)
    sleep: Callable[[float], None] = field(default=time.sleep)

    def location_ok(self, text: str | None) -> bool:
        if not self.location_keywords:
            return True
        low = (text or "").lower()
        return any(k.lower() in low for k in self.location_keywords)


# ---------------------------------------------------------------- detection

# (ats, regex, group of the board, group of the job id); first match wins
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("smartrecruiters", re.compile(
        r"(?:jobs|careers)\.smartrecruiters\.com/(?!oneclick)([\w\-]+)(?:/(\d{6,}))?", re.I)),
    ("smartrecruiters", re.compile(
        r"api\.smartrecruiters\.com/v1/companies/([\w\-]+)(?:/postings/(\d+))?", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/(?!api)([\w\-]+)(?:/j/([0-9A-F]{6,}))?", re.I)),
    ("workable", re.compile(r"https?://(?!www\.|apply\.)([\w\-]+)\.workable\.com", re.I)),
    ("recruitee", re.compile(r"https?://([\w\-]+)\.recruitee\.com(?:/o/([\w\-]+))?", re.I)),
    ("workday", re.compile(
        r"([\w\-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:wday/cxs/[\w\-]+/)?(?:[a-z]{2}-[A-Z]{2}/)?"
        r"(?!wday\b)([\w\-]+)(/job/[^\s\"'?#<]+)?", re.I)),
]


def detect(url_or_html: str) -> tuple[str, str, str | None] | None:
    """(ats, board, job_id) for the systems in this module, or None."""
    for ats, pattern in PATTERNS:
        m = pattern.search(url_or_html)
        if not m:
            continue
        if ats == "workday":
            tenant, wd, site, path = m.group(1), m.group(2).lower(), m.group(3), m.group(4)
            return ats, f"{tenant}.{wd}/{site}", path
        return ats, m.group(1), m.group(2) if m.lastindex and m.lastindex >= 2 else None
    return None


# ---------------------------------------------------------------- smartrecruiters


def _sr_location(loc: dict) -> str:
    parts = [loc.get("city"), loc.get("region"), loc.get("country")]
    text = ", ".join(str(p) for p in parts if p)
    return f"{text} (remote)" if loc.get("remote") else text


def _sr_detail(client: httpx.Client, board: str, posting_id: str, company: str,
               summary: dict | None = None) -> JobPosting:
    resp = client.get(f"{SMARTRECRUITERS_API.format(board=board)}/{posting_id}")
    resp.raise_for_status()
    item = resp.json()
    sections = ((item.get("jobAd") or {}).get("sections")) or {}
    parts = []
    for key in ("jobDescription", "qualifications", "additionalInformation"):
        sec = sections.get(key) or {}
        if sec.get("text"):
            parts.append(f"{sec.get('title') or ''}\n{html_to_text(sec['text'])}".strip())
    loc = item.get("location") or (summary or {}).get("location") or {}
    location = _sr_location(loc)
    url = item.get("postingUrl") or f"https://jobs.smartrecruiters.com/{board}/{posting_id}"
    return JobPosting(
        company=company, title=(item.get("name") or "").strip(), source="smartrecruiters",
        url=url, location=location or None, description="\n\n".join(parts) or None,
        apply_url=item.get("applyUrl") or url, ats="smartrecruiters", ats_board=board,
        external_id=str(posting_id), posted_at=item.get("releasedDate"),
        remote=bool(loc.get("remote")) or looks_remote(location),
        source_ref=f"smartrecruiters:{board}:{posting_id}")


def fetch_smartrecruiters(client: httpx.Client, board: str, company: str,
                          opts: BoardOptions | None = None) -> list[JobPosting]:
    opts = opts or BoardOptions()
    out: list[JobPosting] = []
    offset = 0
    while len(out) < opts.max_jobs:
        resp = client.get(SMARTRECRUITERS_API.format(board=board),
                          params={"limit": 100, "offset": offset})
        resp.raise_for_status()
        data = resp.json()
        content = data.get("content") or []
        for item in content:
            if len(out) >= opts.max_jobs:
                break
            if not opts.location_ok(_sr_location(item.get("location") or {})):
                continue
            if out:
                opts.sleep(opts.delay)
            out.append(_sr_detail(client, board, str(item["id"]), company, item))
        offset += len(content)
        if not content or offset >= int(data.get("totalFound") or 0):
            break
    return out


# ---------------------------------------------------------------- workable


def fetch_workable(client: httpx.Client, board: str, company: str,
                   opts: BoardOptions | None = None) -> list[JobPosting]:
    resp = client.get(WORKABLE_API.format(board=board), params={"details": "true"})
    resp.raise_for_status()
    out = []
    for item in resp.json().get("jobs") or []:
        location = ", ".join(str(p) for p in (item.get("city"), item.get("state"),
                                              item.get("country")) if p)
        remote = bool(item.get("telecommuting"))
        description = "\n\n".join(html_to_text(item.get(k)) for k in
                                  ("description", "requirements", "benefits") if item.get(k))
        url = item.get("url") or item.get("shortlink")
        out.append(JobPosting(
            company=company, title=(item.get("title") or "").strip(), source="workable",
            url=url, location=location or None, description=description or None,
            apply_url=item.get("application_url") or url, ats="workable", ats_board=board,
            external_id=item.get("shortcode"), posted_at=item.get("published_on"),
            remote=remote or looks_remote(location),
            source_ref=f"workable:{board}:{item.get('shortcode')}"))
    return out


# ---------------------------------------------------------------- recruitee


def fetch_recruitee(client: httpx.Client, board: str, company: str,
                    opts: BoardOptions | None = None) -> list[JobPosting]:
    resp = client.get(RECRUITEE_API.format(board=board))
    resp.raise_for_status()
    out = []
    for item in resp.json().get("offers") or []:
        location = item.get("location") or ", ".join(
            str(p) for p in (item.get("city"), item.get("country")) if p)
        description = "\n\n".join(html_to_text(item.get(k)) for k in
                                  ("description", "requirements") if item.get(k))
        url = item.get("careers_url") or f"https://{board}.recruitee.com/o/{item.get('slug')}"
        out.append(JobPosting(
            company=company, title=(item.get("title") or "").strip(), source="recruitee",
            url=url, location=location or None, description=description or None,
            apply_url=item.get("careers_apply_url") or url, ats="recruitee", ats_board=board,
            external_id=str(item.get("id")), posted_at=item.get("published_at"),
            remote=bool(item.get("remote")) or looks_remote(location),
            source_ref=f"recruitee:{board}:{item.get('id')}"))
    return out


# ---------------------------------------------------------------- workday


def _wd_parts(board: str) -> tuple[str, str, str]:
    host, _, site = board.partition("/")
    tenant, _, wd = host.partition(".")
    if not (tenant and wd and site):
        raise ValueError(f"workday board must look like <tenant>.<wdN>/<site>, got {board!r}")
    return tenant, wd, site


def _wd_detail(client: httpx.Client, board: str, path: str, company: str) -> JobPosting:
    tenant, wd, site = _wd_parts(board)
    resp = client.get(WORKDAY_JOB.format(tenant=tenant, wd=wd, site=site, path=path))
    resp.raise_for_status()
    info = resp.json().get("jobPostingInfo") or {}
    location = info.get("location") or ""
    extra = info.get("additionalLocations") or []
    if extra:
        location = ", ".join([location, *extra]).strip(", ")
    url = info.get("externalUrl") or WORKDAY_PAGE.format(tenant=tenant, wd=wd, site=site, path=path)
    remote_type = (info.get("remoteType") or "").lower()
    return JobPosting(
        company=company, title=(info.get("title") or "").strip(), source="workday", url=url,
        location=location or None, description=html_to_text(info.get("jobDescription")) or None,
        apply_url=url, ats="workday", ats_board=board,
        external_id=info.get("jobReqId") or path.rsplit("_", 1)[-1],
        posted_at=info.get("startDate") or info.get("postedOn"),
        remote="remote" in remote_type or looks_remote(location),
        source_ref=f"workday:{board}:{path}")


def fetch_workday(client: httpx.Client, board: str, company: str,
                  opts: BoardOptions | None = None) -> list[JobPosting]:
    opts = opts or BoardOptions()
    tenant, wd, site = _wd_parts(board)
    out: list[JobPosting] = []
    offset, page = 0, 20             # Workday serves at most 20 per page
    while len(out) < opts.max_jobs:
        resp = client.post(WORKDAY_LIST.format(tenant=tenant, wd=wd, site=site),
                           json={"appliedFacets": {}, "limit": page, "offset": offset,
                                 "searchText": ""})
        resp.raise_for_status()
        data = resp.json()
        postings = data.get("jobPostings") or []
        for item in postings:
            if len(out) >= opts.max_jobs:
                break
            if not item.get("externalPath") or not opts.location_ok(item.get("locationsText")):
                continue
            if out:
                opts.sleep(opts.delay)
            out.append(_wd_detail(client, board, item["externalPath"], company))
        offset += len(postings)
        total = int(data.get("total") or 0)
        if not postings or offset >= total:
            break
        opts.sleep(opts.delay)
    return out


# ---------------------------------------------------------------- schema.org JSON-LD


_LD_RE = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>",
                    re.I | re.S)
_HREF_RE = re.compile(r"href=[\"']([^\"'#]+)[\"']", re.I)
_JOBLIKE = re.compile(r"/(job|jobs|career|careers|opening|openings|position|positions|vacanc)"
                      r"[\w\-]*/[\w\-%.]{4,}", re.I)


def _iter_ld(obj) -> Iterable[dict]:
    if isinstance(obj, list):
        for x in obj:
            yield from _iter_ld(x)
    elif isinstance(obj, dict):
        kind = obj.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        if "JobPosting" in kinds:
            yield obj
        for key in ("@graph", "itemListElement", "item"):
            if key in obj:
                yield from _iter_ld(obj[key])


def job_postings_in(html_text: str) -> list[dict]:
    found = []
    for block in _LD_RE.findall(html_text):
        try:
            found.extend(_iter_ld(json.loads(block.strip())))
        except json.JSONDecodeError:
            continue
    return found


def _ld_location(item: dict) -> str:
    locs = item.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    names = []
    for loc in locs:
        addr = (loc or {}).get("address") or {}
        if isinstance(addr, str):
            names.append(addr)
            continue
        parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
        parts = [p.get("name") if isinstance(p, dict) else p for p in parts]
        text = ", ".join(str(p) for p in parts if p)
        if text:
            names.append(text)
    return "; ".join(names)


def _ld_posting(item: dict, page_url: str, board: str, company: str) -> JobPosting:
    org = item.get("hiringOrganization") or {}
    name = org.get("name") if isinstance(org, dict) else None
    location = _ld_location(item)
    remote = str(item.get("jobLocationType") or "").upper() == "TELECOMMUTE"
    ident = item.get("identifier")
    ident = ident.get("value") if isinstance(ident, dict) else ident
    url = item.get("url") or page_url
    return JobPosting(
        company=company or name or urlsplit(board).netloc, title=(item.get("title") or "").strip(),
        source="jsonld", url=url, location=location or None,
        description=html_to_text(item.get("description")) or None, apply_url=url, ats="jsonld",
        ats_board=board, external_id=str(ident) if ident else None,
        posted_at=item.get("datePosted"), remote=remote or looks_remote(location),
        source_ref=f"jsonld:{url}")


def fetch_jsonld(client: httpx.Client, board: str, company: str,
                 opts: BoardOptions | None = None) -> list[JobPosting]:
    """`board` is a careers page URL. Use its JobPosting JSON-LD; if it has none, follow
    same-site job-looking links (up to max_jobs) and read theirs."""
    opts = opts or BoardOptions()
    resp = client.get(board)
    resp.raise_for_status()
    items = [(i, board) for i in job_postings_in(resp.text)]
    if not items:
        host = urlsplit(board).netloc
        links: list[str] = []
        for href in _HREF_RE.findall(resp.text):
            url = urljoin(board, href)
            if urlsplit(url).netloc == host and _JOBLIKE.search(urlsplit(url).path) \
                    and url not in links and url.rstrip("/") != board.rstrip("/"):
                links.append(url)
        for n, url in enumerate(links[: opts.max_jobs]):
            if n:
                opts.sleep(opts.delay)
            try:
                page = client.get(url)
                page.raise_for_status()
            except httpx.HTTPError as exc:
                log.debug("skipped %s: %s", url, exc)
                continue
            items.extend((i, url) for i in job_postings_in(page.text))
    return [_ld_posting(i, url, board, company) for i, url in items if i.get("title")]


FETCHERS: dict[str, Callable[..., list[JobPosting]]] = {
    "smartrecruiters": fetch_smartrecruiters,
    "workable": fetch_workable,
    "recruitee": fetch_recruitee,
    "workday": fetch_workday,
    "jsonld": fetch_jsonld,
}


def fetch_single(client: httpx.Client, ats: str, board: str, job_id: str,
                 company: str) -> JobPosting | None:
    if ats == "workday":
        return _wd_detail(client, board, job_id, company)
    if ats == "smartrecruiters":
        return _sr_detail(client, board, job_id, company)
    for job in FETCHERS[ats](client, board, company):
        if job.external_id == job_id or (job.url or "").rstrip("/").endswith(job_id):
            return job
    return None
