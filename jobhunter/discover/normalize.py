"""Normalization and dedupe keys."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_PARAMS = re.compile(
    r"^(utm_.*|gh_src|gh_jid_src|trk|trkInfo|refid|refId|trackingid|trackingId|lipi|src|source|"
    r"ref|referrer|lever-source.*|lever-origin|ashby_jid_src|mc_cid|mc_eid|fbclid|gclid|"
    r"campaign|medium|originalSubdomain|alertid|eid|midToken|midSig|otpToken|ssid|cid)$",
    re.I,
)


def canonical_url(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
             if not TRACKING_PARAMS.match(k)]
    path = re.sub(r"/+$", "", parts.path) or "/"
    return urlunsplit(("https", parts.netloc.lower(), path, urlencode(sorted(query)), ""))


def norm_text(value: str | None) -> str:
    value = (value or "").lower()
    value = re.sub(r"\(.*?\)", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


COMPANY_SUFFIXES = re.compile(
    r"\b(private limited|pvt ltd|pvt|ltd|limited|inc|llc|llp|technologies|technology|"
    r"solutions|labs|corp|corporation|co|india)\b"
)


def norm_company(value: str | None) -> str:
    return re.sub(r"\s+", " ", COMPANY_SUFFIXES.sub(" ", norm_text(value))).strip()


def norm_location(value: str | None) -> str:
    text = norm_text(value)
    text = text.replace("bengaluru", "bangalore").replace("gurugram", "gurgaon")
    text = re.sub(r"\b(karnataka|india|in|maharashtra|telangana|tamil nadu|haryana)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def dedupe_key(company: str, title: str, location: str | None) -> str:
    return f"{norm_company(company)}|{norm_text(title)}|{norm_location(location)}"


class _TextExtractor(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr",
             "section", "article", "table"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag == "li":
            self.parts.append("\n- ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(value: str | None) -> str:
    if not value:
        return ""
    text = html.unescape(value) if "&lt;" in value else value
    parser = _TextExtractor()
    parser.feed(text)
    out = "".join(parser.parts)
    out = re.sub(r"[ \t\xa0]+", " ", out)
    out = re.sub(r"\n\s*\n+", "\n\n", out)
    return "\n".join(line.strip() for line in out.splitlines()).strip()


REMOTE_RE = re.compile(r"\b(remote|work from home|wfh|anywhere)\b", re.I)


def looks_remote(*values: str | None) -> bool:
    return any(v and REMOTE_RE.search(v) for v in values)
