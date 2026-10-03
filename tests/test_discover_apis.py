"""C1-C4: Adzuna, SerpApi Google Jobs, Apify actors, daily caps. Mocked HTTP only."""

from __future__ import annotations

import httpx
import pytest
from typer.testing import CliRunner

import jobhunter.cli_pipeline as cli_pipeline
from jobhunter.cli import app
from jobhunter.discover import apis
from jobhunter.discover.runner import discover_apis
from jobhunter.models import DiscoverySettings

FULL_JD = ("We need an analytics engineer for our payments data platform. You will build dbt"
           " models on BigQuery, Looker dashboards for finance, and own data quality. 5+ years"
           " of SQL. You will partner with product and risk teams and mentor two analysts."
           " Bangalore, hybrid.")

ADZUNA = {"results": [
    {"id": "4711", "title": "<strong>Analytics</strong> Engineer",
     "company": {"display_name": "PayCo"}, "location": {"display_name": "Bangalore, Karnataka"},
     "description": "We need an analytics engineer for our payments data platform. You will build"
                    " dbt models on BigQuery and Looker dashboards for finance teams in Bangalore"
                    " with five plus years of SQL experience ...",
     "redirect_url": "https://www.adzuna.in/land/ad/4711?se=x", "created": "2026-10-01T08:00:00Z"},
    {"id": "4712", "title": "No company", "company": {}, "location": {}},
]}

SERP = {"jobs_results": [
    {"title": "Senior Analytics Engineer", "company_name": "Ledgerly", "location": "Bengaluru",
     "description": FULL_JD, "job_id": "eyJqb2IiOjF9",
     "detected_extensions": {"posted_at": "2 days ago"},
     "apply_options": [{"title": "LinkedIn", "link": "https://www.linkedin.com/jobs/view/3901234567"},
                       {"title": "Ledgerly", "link": "https://boards.greenhouse.io/ledgerly/jobs/77"}]},
    {"title": "BI Lead", "company_name": "Finly", "location": "Anywhere", "description": FULL_JD,
     "job_id": "eyJqb2IiOjJ9", "detected_extensions": {"work_from_home": True},
     "apply_options": [{"title": "LinkedIn", "link": "https://in.linkedin.com/jobs/view/3909999999"}]},
]}

APIFY = [
    {"title": "Data Analyst", "companyName": "Saasly", "location": "Bengaluru, Karnataka",
     "descriptionText": FULL_JD, "jobUrl": "https://www.linkedin.com/jobs/view/3905555555",
     "applyUrl": None, "postedAt": "2026-10-02"},
    {"title": "", "companyName": "Empty"},
]


def make_transport(calls: list[str]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        calls.append(url)
        if url.startswith("https://api.adzuna.com/v1/api/jobs/in/search/1"):
            return httpx.Response(200, json=ADZUNA)
        if url.startswith("https://serpapi.com/search.json"):
            return httpx.Response(200, json=SERP)
        if url.startswith("https://api.apify.com/v2/acts/someone~linkedin-jobs/"):
            return httpx.Response(200, json=APIFY)
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.fixture
def keys(monkeypatch):
    for name in ("JH_ADZUNA_APP_ID", "JH_ADZUNA_APP_KEY", "JH_SERPAPI_KEY", "JH_APIFY_TOKEN"):
        monkeypatch.setenv(name, "test-" + name.lower())


@pytest.fixture
def calls():
    return []


@pytest.fixture
def client(calls):
    with httpx.Client(transport=make_transport(calls)) as c:
        yield c


DISC = DiscoverySettings(apify_runs=[{"name": "linkedin", "actor": "someone/linkedin-jobs",
                                      "input": {"keywords": "analytics"},
                                      "fields": {"description": "descriptionText",
                                                 "url": "jobUrl"}}])


def test_adzuna_jobs_are_partial_and_skip_incomplete_rows(conn, keys, client):
    res = apis.adzuna(conn, client, ["analytics engineer"], "Bangalore", cap=5)
    (job,) = res.postings
    assert (job.company, job.title, job.source) == ("PayCo", "Analytics Engineer", "api:adzuna")
    assert job.partial and not job.has_jd               # a snippet is not a full JD


def test_serpapi_prefers_the_company_board_link(conn, keys, client):
    res = apis.serpapi(conn, client, ["analytics engineer"], "Bangalore, Karnataka, India", cap=5)
    by_company = {j.company: j for j in res.postings}
    ledgerly = by_company["Ledgerly"]
    assert ledgerly.has_jd and ledgerly.ats == "greenhouse" and ledgerly.ats_board == "ledgerly"
    assert ledgerly.apply_url == "https://boards.greenhouse.io/ledgerly/jobs/77"
    finly = by_company["Finly"]
    assert finly.portal == "linkedin" and finly.remote is True and finly.ats is None


def test_apify_maps_actor_fields(conn, keys, client, calls):
    res = apis.apify(conn, client, DISC.apify_runs, cap=1)
    (job,) = res.postings
    assert job.source == "api:apify:linkedin" and job.has_jd and job.portal == "linkedin"
    assert any("someone~linkedin-jobs" in u and "token=" in u for u in calls)


def test_daily_cap_stops_and_counts(conn, keys, client, calls):
    res = apis.serpapi(conn, client, ["a", "b", "c"], "Bangalore", cap=2)
    assert res.calls == 2 and "daily cap reached (2/2)" in res.stopped
    assert apis.calls_today(conn, "serpapi") == 2
    again = apis.serpapi(conn, client, ["d"], "Bangalore", cap=2)
    assert again.calls == 0 and again.stopped
    assert len([u for u in calls if "serpapi" in u]) == 2


def test_missing_key_is_a_clear_error(conn, client, monkeypatch):
    monkeypatch.delenv("JH_SERPAPI_KEY", raising=False)
    with pytest.raises(Exception, match="JH_SERPAPI_KEY is not set"):
        apis.serpapi(conn, client, ["a"], "Bangalore", cap=5)


def test_discover_apis_stores_jobs_without_flooding_the_human_queue(conn, keys, client):
    stats, notes = discover_apis(conn, client, DISC, ["analytics engineer"],
                                 ["adzuna", "serpapi", "apify"])
    assert stats.created == 4 and not stats.errors
    assert len(notes) == 3 and notes[0].startswith("adzuna: 1 call(s), 1 job(s)")
    adz = conn.execute("SELECT * FROM jobs WHERE source='api:adzuna'").fetchone()
    assert adz["status"] == "needs_jd" and adz["needs_jd"] == 1
    assert conn.execute("SELECT COUNT(*) FROM human_queue").fetchone()[0] == 0


def test_full_jd_from_a_board_replaces_an_api_snippet(conn, keys, client):
    from jobhunter.discover import JobPosting
    from jobhunter.discover.store import upsert_job

    apis_res = apis.adzuna(conn, client, ["x"], "Bangalore", cap=5)
    job_id, _ = upsert_job(conn, apis_res.postings[0])
    upsert_job(conn, JobPosting(company="PayCo", title="Analytics Engineer", source="greenhouse",
                                location="Bangalore, Karnataka", description=FULL_JD * 2))
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["needs_jd"] == 0 and row["status"] == "new" and row["description"] == FULL_JD * 2


def test_cli_discover_apis_uses_keys_present(persona_home, keys, monkeypatch, calls):
    monkeypatch.delenv("JH_APIFY_TOKEN")
    monkeypatch.setattr(cli_pipeline, "http_client",
                        lambda: httpx.Client(transport=make_transport(calls)))
    res = CliRunner().invoke(app, ["discover", "apis"])
    assert res.exit_code == 0, res.output
    assert "adzuna:" in res.output and "serpapi:" in res.output and "apify" not in res.output
