"""Discovery: company job boards (Greenhouse, Lever, Ashby public JSON APIs), portal
alert emails (parse only, never visit the portal), and manual input."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class JobPosting:
    company: str
    title: str
    source: str                      # greenhouse | lever | ashby | email:<portal> | manual
    url: str | None = None
    location: str | None = None
    description: str | None = None
    apply_url: str | None = None
    portal: str | None = None
    ats: str | None = None
    ats_board: str | None = None
    external_id: str | None = None
    posted_at: str | None = None
    remote: bool = False
    source_ref: str | None = None    # e.g. email Message-ID or board token
    partial: bool = False            # description is only a snippet (e.g. a job API's excerpt)

    @property
    def has_jd(self) -> bool:
        return not self.partial and bool(self.description and len(self.description.strip()) >= 200)
