"""Parse job-alert emails from portals (LinkedIn, Naukri, Indeed, Instahyre, Foundit,
Wellfound). Parse only: this code never opens, logs in to or scrapes a portal page.
Portal jobs arrive here without the full JD and go to the human queue (`needs_jd`).
"""

from __future__ import annotations

import email
import email.policy
import mailbox
import re
from collections.abc import Iterator
from dataclasses import dataclass
from email.message import EmailMessage
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from jobhunter.discover import JobPosting
from jobhunter.discover.normalize import canonical_url, looks_remote

PORTALS: dict[str, dict[str, object]] = {
    "linkedin": {
        "senders": ("linkedin.com",),
        "job_url": re.compile(r"linkedin\.com/(?:comm/)?jobs/view/(?:[\w\-%]*?-)?(\d{6,})", re.I),
        "canonical": lambda m, u: f"https://www.linkedin.com/jobs/view/{m.group(1)}",
    },
    "naukri": {
        "senders": ("naukri.com",),
        "job_url": re.compile(r"naukri\.com/job-listings-[\w\-]+?-(\d{6,})", re.I),
        "canonical": lambda m, u: _strip_query(u),
    },
    "indeed": {
        "senders": ("indeed.com", "indeed.co.in", "indeedemail.com"),
        "job_url": re.compile(r"indeed\.(?:com|co\.in)/(?:[\w/]*?)(?:viewjob|rc/clk|pagead/clk)\?"
                              r"(?:.*?&)?jk=([0-9a-f]+)", re.I),
        "canonical": lambda m, u: f"https://in.indeed.com/viewjob?jk={m.group(1)}",
    },
    "instahyre": {
        "senders": ("instahyre.com",),
        "job_url": re.compile(r"instahyre\.com/job-(\d+)[\w\-]*", re.I),
        "canonical": lambda m, u: _strip_query(u),
    },
    "foundit": {
        "senders": ("foundit.in", "monsterindia.com"),
        "job_url": re.compile(r"foundit\.in/job/[\w\-]+?-(\d{5,})", re.I),
        "canonical": lambda m, u: _strip_query(u),
    },
    "wellfound": {
        "senders": ("wellfound.com", "angel.co"),
        "job_url": re.compile(r"wellfound\.com/(?:jobs|company/[\w\-]+/jobs)/(\d+)[\w\-]*", re.I),
        "canonical": lambda m, u: _strip_query(u),
    },
}

GENERIC_LINK_TEXT = re.compile(
    r"^(view( job)?|apply( now)?|see (job|more)|easy apply|view details|more|details|"
    r"apply on company site|\s*)$", re.I)


def _strip_query(url: str) -> str:
    parts = urlsplit(url)
    return f"https://{parts.netloc.lower()}{parts.path.rstrip('/')}"


@dataclass
class _Token:
    kind: str          # text | link
    text: str
    href: str = ""


class _AlertHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[_Token] = []
        self._href: str | None = None
        self._link_text: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "head"):
            self._skip += 1
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._link_text = []

    def handle_endtag(self, tag):
        if tag in ("style", "script", "head") and self._skip:
            self._skip -= 1
        if tag == "a" and self._href is not None:
            text = " ".join("".join(self._link_text).split())
            self.tokens.append(_Token("link", text, self._href))
            self._href = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._href is not None:
            self._link_text.append(data)
            return
        text = " ".join(data.split())
        if text:
            self.tokens.append(_Token("text", text))


def detect_portal(sender: str, body: str) -> str | None:
    sender = sender.lower()
    for name, spec in PORTALS.items():
        if any(s in sender for s in spec["senders"]):  # type: ignore[attr-defined]
            return name
    for name, spec in PORTALS.items():
        if spec["job_url"].search(body):  # type: ignore[attr-defined]
            return name
    return None


def match_portal_url(url: str) -> tuple[str, str, str] | None:
    """(portal, canonical_url, portal_job_id) if the URL is a portal job page. No fetching."""
    href = _unwrap(url)
    for name, spec in PORTALS.items():
        m = spec["job_url"].search(href)  # type: ignore[attr-defined]
        if m:
            canon = canonical_url(spec["canonical"](m, href))  # type: ignore[operator]
            return name, canon or href, m.group(1)
    return None


def _unwrap(href: str) -> str:
    """Some alert links wrap the target in a redirect parameter (url=, u=, dest=)."""
    try:
        qs = parse_qs(urlsplit(href).query)
    except ValueError:
        return href
    for key in ("url", "u", "dest", "destination", "target"):
        if key in qs and qs[key][0].startswith("http"):
            return qs[key][0]
    return href


def _split_company_location(parts: list[str]) -> tuple[str | None, str | None]:
    company = location = None
    cleaned: list[str] = []
    for part in parts:
        for piece in re.split(r"\s+[·•|]\s+|\s+-\s+", part):
            piece = piece.strip(" ,")
            if piece and not re.match(r"^(\d+ (applicants?|days?|hours?) ago|new|promoted|"
                                      r"actively recruiting|easy apply|be an early applicant)$",
                                      piece, re.I):
                cleaned.append(piece)
    if cleaned:
        company = cleaned[0]
    if len(cleaned) > 1:
        location = cleaned[1]
    return company, location


def parse_html_alert(portal: str, html_body: str, ref: str) -> list[JobPosting]:
    spec = PORTALS[portal]
    parser = _AlertHTML()
    parser.feed(html_body)
    tokens = parser.tokens
    jobs: dict[str, JobPosting] = {}
    for i, tok in enumerate(tokens):
        if tok.kind != "link":
            continue
        href = _unwrap(tok.href)
        m = spec["job_url"].search(href)  # type: ignore[attr-defined]
        if not m:
            continue
        url = canonical_url(spec["canonical"](m, href))  # type: ignore[operator]
        assert url is not None
        title = tok.text if not GENERIC_LINK_TEXT.match(tok.text or "") else ""
        if not title and url in jobs:
            continue
        following: list[str] = []
        for nxt in tokens[i + 1 :]:
            if nxt.kind == "link" and spec["job_url"].search(_unwrap(nxt.href)):  # type: ignore
                break
            if nxt.kind == "text":
                following.append(nxt.text)
            if len(following) >= 3:
                break
        company, location = _split_company_location(following)
        if not title:
            continue
        existing = jobs.get(url)
        if existing and existing.company:
            continue
        jobs[url] = JobPosting(
            company=company or "Unknown", title=title, source=f"email:{portal}", url=url,
            location=location, portal=portal, remote=looks_remote(location, title),
            external_id=m.group(1), source_ref=f"{ref}:{m.group(1)}",
        )
    return list(jobs.values())


URL_RE = re.compile(r"https?://[^\s<>\"')]+")


def parse_text_alert(portal: str, text_body: str, ref: str) -> list[JobPosting]:
    spec = PORTALS[portal]
    jobs: dict[str, JobPosting] = {}
    lines = [line.strip() for line in text_body.splitlines()]
    for idx, line in enumerate(lines):
        for raw in URL_RE.findall(line):
            href = _unwrap(raw)
            m = spec["job_url"].search(href)  # type: ignore[attr-defined]
            if not m:
                continue
            url = canonical_url(spec["canonical"](m, href))  # type: ignore[operator]
            prev = [x for x in lines[max(0, idx - 3) : idx] if x and not URL_RE.search(x)]
            before = line[: line.find(raw)].strip(" :-")
            title = before or (prev[0] if prev else "")
            rest = prev[1:] if not before else prev
            company, location = _split_company_location(rest)
            if title and url not in jobs:
                jobs[url] = JobPosting(
                    company=company or "Unknown", title=title, source=f"email:{portal}", url=url,
                    location=location, portal=portal, remote=looks_remote(location, title),
                    external_id=m.group(1), source_ref=f"{ref}:{m.group(1)}",
                )
    return list(jobs.values())


def _bodies(msg: EmailMessage) -> tuple[str, str]:
    html_body = text_body = ""
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.is_multipart():
            continue
        try:
            payload = part.get_content()
        except (LookupError, KeyError):
            payload = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if ctype == "text/html" and not html_body:
            html_body = payload
        elif ctype == "text/plain" and not text_body:
            text_body = payload
    return html_body, text_body


def parse_message(msg: EmailMessage) -> tuple[str | None, list[JobPosting]]:
    sender = str(msg.get("From", ""))
    ref = str(msg.get("Message-ID", "")).strip("<>") or str(msg.get("Subject", ""))
    html_body, text_body = _bodies(msg)
    portal = detect_portal(sender, html_body + text_body)
    if not portal:
        return None, []
    jobs = parse_html_alert(portal, html_body, ref) if html_body else []
    if not jobs and text_body:
        jobs = parse_text_alert(portal, text_body, ref)
    return portal, jobs


def iter_messages(path: Path) -> Iterator[EmailMessage]:
    """Messages from a .eml file, a .mbox file, or a folder of them."""
    path = Path(path)
    if path.is_dir():
        for child in sorted(path.iterdir()):
            if child.suffix.lower() in (".eml", ".mbox"):
                yield from iter_messages(child)
        return
    if path.suffix.lower() == ".mbox":
        box = mailbox.mbox(str(path), factory=None, create=False)
        try:
            for raw in box:
                yield email.message_from_bytes(raw.as_bytes(), policy=email.policy.default)  # type: ignore
        finally:
            box.close()
        return
    with open(path, "rb") as fh:
        yield email.message_from_binary_file(fh, policy=email.policy.default)  # type: ignore
