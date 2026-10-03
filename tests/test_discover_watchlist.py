"""B1-B5: the company watchlist builds itself (suggest / approve / reject / import / check)."""

from __future__ import annotations

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.config import load_companies
from jobhunter.discover import JobPosting
from jobhunter.discover.runner import discover_companies
from jobhunter.discover.store import upsert_job
from jobhunter.discover.watchlist import (
    approve,
    harvest,
    health_issues,
    import_csv,
    pending,
    reject,
)
from jobhunter.models import Companies
from tests.test_discover_boards import NO_WAIT, transport

runner = CliRunner()


def add_job(conn, company, title, source, apply_url=None, url=None):
    job_id, _ = upsert_job(conn, JobPosting(company=company, title=title, source=source,
                                            location="Bangalore", url=url, apply_url=apply_url))
    return job_id


@pytest.fixture
def client():
    with httpx.Client(transport=transport()) as c:
        yield c


def test_harvest_turns_linked_boards_into_suggestions(conn, persona_home):
    add_job(conn, "BigBank", "Lead Data Analyst", "email:linkedin",
            apply_url="https://bigbank.wd3.myworkdayjobs.com/External/job/Bengaluru/X_R-1")
    add_job(conn, "BigBank", "BI Engineer", "api:adzuna",
            apply_url="https://bigbank.wd3.myworkdayjobs.com/External/job/Bengaluru/Y_R-2")
    add_job(conn, "Nolink", "Analyst", "email:naukri", url="https://example.org/job/1")
    counts = harvest(conn, load_companies())
    assert counts == {"added": 1, "updated": 0, "auto_approved": 0}
    (s,) = pending(conn)
    assert (s.name, s.ats, s.board, s.jobs_seen) == ("BigBank", "workday", "bigbank.wd3/External", 2)
    assert harvest(conn, load_companies())["updated"] == 1          # second scan: no duplicate


def test_harvest_skips_boards_already_watched_and_board_sources(conn, persona_home):
    watched = load_companies().companies[0]
    url = {"greenhouse": f"https://boards.greenhouse.io/{watched.board}/jobs/1",
           "lever": f"https://jobs.lever.co/{watched.board}",
           "ashby": f"https://jobs.ashbyhq.com/{watched.board}"}[watched.ats]
    add_job(conn, watched.name, "Analytics Engineer", "email:linkedin", apply_url=url)
    add_job(conn, "Ledgerly", "Analytics Engineer", "workable",
            apply_url="https://apply.workable.com/ledgerly/j/A1B2C3D4E5")   # a board job itself
    assert harvest(conn, load_companies())["added"] == 0


def test_approve_appends_to_companies_yaml_and_reject_sticks(conn, persona_home):
    add_job(conn, "PayCo", "Analytics Engineer", "email:linkedin",
            apply_url="https://jobs.smartrecruiters.com/PayCo/744000011-x")
    add_job(conn, "Saasly", "BI Engineer", "email:linkedin",
            apply_url="https://saasly.recruitee.com/o/bi-engineer")
    harvest(conn, load_companies())
    ids = {s.name: s.id for s in pending(conn)}
    company = approve(conn, ids["PayCo"])
    assert (company.ats, company.board) == ("smartrecruiters", "PayCo")
    assert any(c.board == "PayCo" for c in load_companies().companies)
    reject(conn, ids["Saasly"])
    harvest(conn, load_companies())
    assert pending(conn) == []                                   # rejected stays rejected


def test_auto_approve_after_n_jobs(conn, persona_home):
    for n in (1, 2):
        add_job(conn, "Saasly", f"Role {n}", "api:adzuna",
                apply_url=f"https://saasly.recruitee.com/o/role-{n}")
    counts = harvest(conn, load_companies(), auto_approve_min_jobs=2)
    assert counts["auto_approved"] == 1
    assert any(c.board == "saasly" for c in load_companies().companies)


def test_import_csv(conn, client, tmp_path):
    csv_file = tmp_path / "targets.csv"
    csv_file.write_text("name,careers_url\nBigBank,https://bigbank.example/careers\n"
                        "Finly,https://inline.example/jobs\nMystery Fintech,\n"
                        "Down Co,https://down.example/careers\n", encoding="utf-8")
    target = tmp_path / "companies.yaml"
    result = import_csv(conn, client, csv_file, path=target)
    assert result["added"] == ["BigBank", "Finly"]
    assert result["needs_url"] == ["Mystery Fintech"]
    assert len(result["failed"]) == 1 and "Down Co" in result["failed"][0]
    data = yaml.safe_load(target.read_text())
    assert [c["ats"] for c in data["companies"]] == ["workday", "jsonld"]
    again = import_csv(conn, client, csv_file, path=target)
    assert again["known"] == ["BigBank", "Finly"]
    needs = [s for s in pending(conn) if s.status == "needs_url"]
    assert [s.name for s in needs] == ["Mystery Fintech"]
    with pytest.raises(Exception, match="no job board yet"):
        approve(conn, needs[0].id, path=target)


def test_health_flags_errors_zero_streaks_and_never_fetched(conn, client):
    companies = Companies.model_validate({"companies": [
        {"name": "Saasly", "ats": "recruitee", "board": "saasly"},
        {"name": "Broken", "ats": "workday", "board": "nope"},
        {"name": "Quiet", "ats": "recruitee", "board": "quiet"},
        {"name": "New", "ats": "workable", "board": "new"},
    ]})
    discover_companies(conn, Companies(companies=companies.companies[:3]), client, opts=NO_WAIT)
    with conn:   # pretend Quiet has been empty for 90 days
        conn.execute("UPDATE board_health SET last_error=NULL, last_count=0,"
                     " zero_since=datetime('now','-90 days') WHERE board='quiet'")
    problems = {i.company: i.problem for i in health_issues(conn, companies)}
    assert "Saasly" not in problems
    assert problems["Broken"].startswith("error:")
    assert problems["Quiet"] == "no postings for 90 days"
    assert problems["New"] == "never fetched"


def test_cli_suggest_approve_check(conn, persona_home):
    add_job(conn, "Saasly", "BI Engineer", "email:linkedin",
            apply_url="https://saasly.recruitee.com/o/bi-engineer")
    res = runner.invoke(app, ["companies", "suggest"])
    assert res.exit_code == 0 and "Saasly" in res.output and "recruitee:saasly" in res.output
    sid = pending(conn)[0].id
    res = runner.invoke(app, ["companies", "approve", str(sid)])
    assert res.exit_code == 0 and "added Saasly" in res.output
    res = runner.invoke(app, ["companies", "check"])
    assert res.exit_code == 0 and "never fetched" in res.output
