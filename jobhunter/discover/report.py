"""`jh discover report`: is discovery delivering? Per channel, for jobs first seen in the window:
how many are new, how many arrived with a full job description, how many pass the rule
prefilter (location, years, salary, dealbreakers, blocked companies), and how many were also
found by another channel. Totals are compared with the sign-off targets in settings.

Leads (user decision, 3 Oct 2026): jobs from a job API that still have no full description (Adzuna
gives snippets only) are listed in their channel row but left out of the totals and targets, since
no resume can be tailored for them. A lead that later gets a full JD counts normally."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from jobhunter.fit.prefilter import prefilter
from jobhunter.models import Constraints

MIN_JD_CHARS = 200          # same rule as JobPosting.has_jd


def channel_of(source: str) -> str:
    """greenhouse -> board:greenhouse; email:<portal>, api:<name>, portal:<name> and manual stay."""
    if ":" in source or source == "manual":
        return source
    return f"board:{source}"


@dataclass
class Row:
    channel: str
    new: int = 0
    with_jd: int = 0
    relevant: int | None = 0
    overlap: int = 0

    @property
    def jd_share(self) -> float:
        return self.with_jd / self.new if self.new else 0.0


@dataclass
class Report:
    days: int
    rows: list[Row] = field(default_factory=list)
    total: Row = field(default_factory=lambda: Row("total"))
    target_per_week: int = 100
    target_jd_share: float = 0.8
    runs: int = 0
    failed_runs: int = 0
    leads: int = 0

    @property
    def relevant_per_week(self) -> float | None:
        if self.total.relevant is None:
            return None
        return round(self.total.relevant * 7 / self.days, 1) if self.days else 0.0

    @property
    def meets_volume(self) -> bool | None:
        per_week = self.relevant_per_week
        return None if per_week is None else per_week >= self.target_per_week

    @property
    def meets_jd_share(self) -> bool:
        return self.total.new > 0 and self.total.jd_share >= self.target_jd_share

    def render(self) -> str:
        def pct(x: float) -> str:
            return f"{round(x * 100)}%"

        def rel(r: Row) -> str:
            return "?" if r.relevant is None else str(r.relevant)

        lines = [f"Discovery, last {self.days} day(s) (jobs first seen in that window)", "",
                 f"{'channel':<22} {'new':>5} {'full JD':>8} {'relevant':>9} {'also elsewhere':>15}"]
        for r in self.rows:
            lines.append(f"{r.channel:<22} {r.new:>5} {pct(r.jd_share):>8} {rel(r):>9}"
                         f" {r.overlap:>15}")
        t = self.total
        label = "total without leads" if self.leads else "total"
        lines.append(f"{label:<22} {t.new:>5} {pct(t.jd_share):>8} {rel(t):>9} {t.overlap:>15}")
        lines.append("")
        per_week = self.relevant_per_week
        if per_week is None:
            lines.append("relevance unknown: profile/constraints.yaml is missing, so the prefilter"
                         " can't run")
        else:
            shown = int(per_week) if float(per_week).is_integer() else per_week
            verdict = "OK" if self.meets_volume else "SHORT"
            lines.append(f"{verdict:<6} {shown} / {self.target_per_week} relevant jobs per week")
        verdict = "OK" if self.meets_jd_share else "SHORT"
        lines.append(f"{verdict:<6} {pct(t.jd_share)} / {pct(self.target_jd_share)} arrive with a"
                     " full job description")
        if self.leads:
            lines.append(f"       {self.leads} lead(s) not counted: job-API jobs without a full"
                         " job description")
        if self.runs:
            lines.append(f"       {self.runs} discovery run(s), {self.failed_runs} failed"
                         " (details: uv run jh logs tail)")
        return "\n".join(lines)


def build_report(conn: sqlite3.Connection, constraints: Constraints | None, days: int = 7,
                 target_per_week: int = 100, target_jd_share: float = 0.8) -> Report:
    report = Report(days=days, target_per_week=target_per_week, target_jd_share=target_jd_share)
    window = f"-{int(days)} days"
    jobs = conn.execute(
        "SELECT j.*, (SELECT COUNT(DISTINCT s.source) FROM job_sources s WHERE s.job_id=j.id)"
        " AS n_sources FROM jobs j WHERE j.created_at >= datetime('now', ?) ORDER BY j.id",
        (window,)).fetchall()
    rows: dict[str, Row] = {}
    for job in jobs:
        row = rows.setdefault(channel_of(job["source"]), Row(channel_of(job["source"])))
        full = not job["needs_jd"] and bool(job["description"]) \
            and len(job["description"].strip()) >= MIN_JD_CHARS
        lead = job["source"].startswith("api:") and not full
        report.leads += int(lead)
        for target in ((row,) if lead else (row, report.total)):
            target.new += 1
            if full:
                target.with_jd += 1
            if (job["n_sources"] or 0) > 1:
                target.overlap += 1
            if constraints is None:
                target.relevant = None
            elif target.relevant is not None:
                result = prefilter(job["company"], job["title"], job["location"],
                                   job["description"], bool(job["remote"]), constraints)
                target.relevant += int(result.passed)
    report.rows = sorted(rows.values(), key=lambda r: (-r.new, r.channel))
    if constraints is None:
        report.total.relevant = None
    runs = conn.execute(
        "SELECT outcome FROM events WHERE stage='discover' AND kind='stage'"
        " AND ts >= datetime('now', ?)", (window,)).fetchall()
    report.runs = len(runs)
    report.failed_runs = sum(1 for r in runs if r["outcome"] == "error")
    return report
