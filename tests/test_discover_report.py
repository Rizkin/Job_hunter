"""R1: `jh discover report` - per channel: new jobs, full-JD share, relevant share, overlap."""

from __future__ import annotations

from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.config import load_constraints
from jobhunter.discover import JobPosting
from jobhunter.discover.report import build_report, channel_of
from jobhunter.discover.store import upsert_job

JD = "Requirements: 5+ years. SQL, dbt, Looker, BigQuery. Build analytics models. " * 4


def add(conn, company, title, source, *, jd=JD, location="Bangalore", url=None, days_ago=0, **kw):
    job_id, _ = upsert_job(conn, JobPosting(company=company, title=title, source=source,
                                            location=location, description=jd, url=url, **kw))
    if days_ago:
        with conn:
            conn.execute("UPDATE jobs SET created_at=datetime('now', ?) WHERE id=?",
                         (f"-{days_ago} days", job_id))
    return job_id


def test_channel_names():
    assert channel_of("greenhouse") == "board:greenhouse"
    assert channel_of("workday") == "board:workday"
    assert channel_of("email:linkedin") == "email:linkedin"
    assert channel_of("api:adzuna") == "api:adzuna"
    assert channel_of("manual") == "manual"


def test_report_counts_per_channel(conn):
    add(conn, "Acme", "Analytics Engineer", "greenhouse", ats="greenhouse")
    add(conn, "Globex", "BI Engineer", "lever", ats="lever")
    add(conn, "Initech", "Data Engineer", "email:linkedin", jd=None, portal="linkedin")
    add(conn, "Hooli", "Analytics Engineer", "greenhouse", location="Berlin, Germany")  # not relevant
    add(conn, "Old Co", "Analytics Engineer", "greenhouse", days_ago=30)               # outside window

    report = build_report(conn, load_constraints(), days=7)
    rows = {r.channel: r for r in report.rows}
    assert rows["board:greenhouse"].new == 2
    assert rows["board:greenhouse"].with_jd == 2
    assert rows["board:greenhouse"].relevant == 1
    assert rows["email:linkedin"].new == 1 and rows["email:linkedin"].with_jd == 0
    assert report.total.new == 4
    assert report.total.with_jd == 3
    assert "Old Co" not in [r.channel for r in report.rows]


def test_job_seen_by_two_channels_counts_once_and_shows_overlap(conn):
    url = "https://boards.greenhouse.io/acme/jobs/1"
    add(conn, "Acme", "Analytics Engineer", "greenhouse", url=url, ats="greenhouse")
    add(conn, "Acme", "Analytics Engineer", "email:linkedin", url=url, jd=None)   # same job again
    report = build_report(conn, load_constraints(), days=7)
    assert report.total.new == 1
    assert report.total.overlap == 1


def test_targets_short_and_met(conn, persona_home):
    add(conn, "Acme", "Analytics Engineer", "greenhouse", ats="greenhouse")
    report = build_report(conn, load_constraints(), days=7, target_per_week=100, target_jd_share=0.8)
    assert report.relevant_per_week == 1
    assert report.meets_volume is False and report.meets_jd_share is True
    text = report.render()
    assert "1 / 100 relevant jobs per week" in text and "SHORT" in text


def test_relevance_is_unknown_without_constraints(conn):
    add(conn, "Acme", "Analytics Engineer", "greenhouse")
    report = build_report(conn, None, days=7)
    assert report.total.relevant is None
    assert "relevance unknown" in report.render()


def test_cli_report(persona_home, conn):
    add(conn, "Acme", "Analytics Engineer", "greenhouse", ats="greenhouse")
    res = CliRunner().invoke(app, ["discover", "report", "--days", "7"])
    assert res.exit_code == 0, res.output
    assert "board:greenhouse" in res.output and "relevant jobs per week" in res.output


def test_api_jobs_without_a_full_jd_are_leads_outside_the_targets(conn):
    add(conn, "Acme", "Analytics Engineer", "greenhouse", ats="greenhouse")
    add(conn, "PayCo", "BI Engineer", "api:adzuna", jd="short snippet", partial=True)
    add(conn, "Finly", "Data Engineer", "api:serpapi")
    add(conn, "Initech", "Data Engineer", "email:linkedin", jd=None, portal="linkedin")
    report = build_report(conn, load_constraints(), days=7)
    rows = {r.channel: r for r in report.rows}
    assert rows["api:adzuna"].new == 1                    # still listed in its own row
    assert report.leads == 1
    assert report.total.new == 3 and report.total.with_jd == 2     # email job still counts
    text = report.render()
    assert "total without leads" in text and "1 lead(s) not counted" in text
