"""A1-A4, A8: SmartRecruiters, Workable, Recruitee, Workday and JSON-LD careers pages.
All HTTP goes to an httpx.MockTransport serving saved fixtures; no network."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml

from jobhunter.discover.ats import detect_ats, detect_from_page, fetch_board, fetch_single
from jobhunter.discover.boards import BoardOptions, fetch_jsonld, job_postings_in
from jobhunter.discover.runner import add_company, discover_companies
from jobhunter.models import Companies

FIX = Path(__file__).parent / "fixtures" / "ats"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def transport(calls: list[tuple[str, str]] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if calls is not None:
            calls.append((request.method, url))
        if "api.smartrecruiters.com/v1/companies/PayCo/postings/744000011" in url:
            return httpx.Response(200, text=fx("smartrecruiters_job.json"))
        if "api.smartrecruiters.com/v1/companies/PayCo/postings" in url:
            return httpx.Response(200, text=fx("smartrecruiters_list.json"))
        if "www.workable.com/api/accounts/ledgerly" in url:
            return httpx.Response(200, text=fx("workable_account.json"))
        if url.startswith("https://saasly.recruitee.com/api/offers"):
            return httpx.Response(200, text=fx("recruitee_offers.json"))
        if url.endswith("/wday/cxs/bigbank/External/jobs") and request.method == "POST":
            return httpx.Response(200, text=fx("workday_list.json"))
        if "/wday/cxs/bigbank/External/job/" in url:
            info = json.loads(fx("workday_job.json"))
            if "R-1002" in url:
                info["jobPostingInfo"].update(title="Analytics Engineer", jobReqId="R-1002",
                                              location="Remote - India", remoteType="Fully Remote",
                                              externalUrl=url.replace("/wday/cxs/bigbank", ""))
            return httpx.Response(200, json=info)
        if url == "https://finly.example/careers":
            return httpx.Response(200, text=fx("jsonld_listing.html"))
        if url == "https://finly.example/careers/jobs/analytics-manager":
            return httpx.Response(200, text=fx("jsonld_job.html"))
        if url == "https://inline.example/jobs":
            return httpx.Response(200, text=fx("jsonld_inline.html"))
        if url == "https://bigbank.example/careers":
            return httpx.Response(200, text=fx("workday_careers.html"))
        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


@pytest.fixture
def client():
    with httpx.Client(transport=transport()) as c:
        yield c


NO_WAIT = BoardOptions(sleep=lambda s: None)


@pytest.mark.parametrize("url,ats,board,job", [
    ("https://jobs.smartrecruiters.com/PayCo/744000011-senior-analytics-engineer",
     "smartrecruiters", "PayCo", "744000011"),
    ("https://careers.smartrecruiters.com/PayCo", "smartrecruiters", "PayCo", None),
    ("https://apply.workable.com/ledgerly/j/A1B2C3D4E5/", "workable", "ledgerly", "A1B2C3D4E5"),
    ("https://ledgerly.workable.com", "workable", "ledgerly", None),
    ("https://saasly.recruitee.com/o/bi-engineer", "recruitee", "saasly", "bi-engineer"),
    ("https://bigbank.wd3.myworkdayjobs.com/en-US/External", "workday", "bigbank.wd3/External", None),
    ("https://bigbank.wd3.myworkdayjobs.com/External/job/Bengaluru/Lead-Data-Analyst_R-1001",
     "workday", "bigbank.wd3/External", "/job/Bengaluru/Lead-Data-Analyst_R-1001"),
])
def test_detect_new_systems(url, ats, board, job):
    ref = detect_ats(url)
    assert ref and (ref.ats, ref.board, ref.job_id) == (ats, board, job)


def test_old_systems_still_win_detection():
    assert detect_ats("https://boards.greenhouse.io/acme/jobs/1").ats == "greenhouse"


def test_smartrecruiters_keeps_matching_locations_with_full_text(client):
    jobs = fetch_board(client, "smartrecruiters", "PayCo", "PayCo", NO_WAIT)
    assert [j.title for j in jobs] == ["Senior Analytics Engineer"]      # Austin job skipped
    job = jobs[0]
    assert job.has_jd and "dbt" in job.description and "BigQuery" in job.description
    assert job.ats == "smartrecruiters" and job.external_id == "744000011"
    assert job.location == "Bengaluru, Karnataka, in"


def test_workable_reads_descriptions_in_one_call(client):
    calls: list = []
    with httpx.Client(transport=transport(calls)) as c:
        jobs = fetch_board(c, "workable", "ledgerly", "Ledgerly")
    assert len(calls) == 1
    assert jobs[0].title == "Analytics Engineer" and jobs[0].has_jd
    assert jobs[0].location == "Bengaluru, Karnataka, India"
    assert jobs[0].apply_url.endswith("/apply")


def test_recruitee(client):
    jobs = fetch_board(client, "recruitee", "saasly", "Saasly")
    assert jobs[0].title == "BI Engineer" and jobs[0].has_jd and "Looker" in jobs[0].description


def test_workday_filters_by_location_and_reads_each_job(client):
    calls: list = []
    with httpx.Client(transport=transport(calls)) as c:
        jobs = fetch_board(c, "workday", "bigbank.wd3/External", "BigBank", NO_WAIT)
    assert [j.title for j in jobs] == ["Lead Data Analyst", "Analytics Engineer"]   # Dallas skipped
    assert all(j.has_jd for j in jobs)
    assert jobs[1].remote is True
    assert not any("Dallas" in u for _, u in calls)


def test_workday_respects_max_jobs_and_pacing(client):
    waits: list[float] = []
    opts = BoardOptions(max_jobs=1, delay=0.5, sleep=waits.append)
    jobs = fetch_board(client, "workday", "bigbank.wd3/External", "BigBank", opts)
    assert len(jobs) == 1 and waits == []
    opts = BoardOptions(max_jobs=5, delay=0.5, sleep=waits.append)
    fetch_board(client, "workday", "bigbank.wd3/External", "BigBank", opts)
    assert waits and all(w == 0.5 for w in waits)


def test_workday_bad_board_id_is_a_clear_error(client):
    with pytest.raises(ValueError, match="tenant"):
        fetch_board(client, "workday", "bigbank", "BigBank", NO_WAIT)


def test_jsonld_follows_job_links_on_the_same_site(client):
    jobs = fetch_jsonld(client, "https://finly.example/careers", "", NO_WAIT)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.company == "Finly" and job.title == "Analytics Manager" and job.has_jd
    assert job.location == "Bengaluru, KA, IN" and job.external_id == "FIN-77"


def test_jsonld_reads_graph_on_the_page_itself(client):
    jobs = fetch_jsonld(client, "https://inline.example/jobs", "Finly", NO_WAIT)
    assert [j.title for j in jobs] == ["Analytics Manager"]


def test_job_postings_in_ignores_broken_json():
    html = '<script type="application/ld+json">{not json}</script>' + fx("jsonld_job.html")
    assert len(job_postings_in(html)) == 1


def test_fetch_single_workday_job(client):
    ref = detect_ats("https://bigbank.wd3.myworkdayjobs.com/External/job/Bengaluru/"
                     "Lead-Data-Analyst_R-1001")
    job = fetch_single(client, ref, "BigBank")
    assert job and job.title == "Lead Data Analyst" and job.external_id == "R-1001"


def test_add_company_detects_workday_from_a_careers_page(client, tmp_path):
    company, added = add_company(client, "https://bigbank.example/careers", "BigBank",
                                 path=tmp_path / "companies.yaml")
    assert added and (company.ats, company.board) == ("workday", "bigbank.wd3/External")


def test_add_company_falls_back_to_jsonld(client, tmp_path):
    ref = detect_from_page(client, "https://inline.example/jobs")
    assert ref and ref.ats == "jsonld" and ref.board == "https://inline.example/jobs"
    company, added = add_company(client, "https://inline.example/jobs", "Finly",
                                 path=tmp_path / "companies.yaml")
    data = yaml.safe_load((tmp_path / "companies.yaml").read_text())
    assert added and data["companies"][0]["ats"] == "jsonld"


def test_discover_companies_mixes_old_and_new_systems(conn, client):
    companies = Companies.model_validate({"companies": [
        {"name": "PayCo", "ats": "smartrecruiters", "board": "PayCo"},
        {"name": "Ledgerly", "ats": "workable", "board": "ledgerly"},
        {"name": "Saasly", "ats": "recruitee", "board": "saasly"},
        {"name": "BigBank", "ats": "workday", "board": "bigbank.wd3/External"},
        {"name": "Finly", "ats": "jsonld", "board": "https://finly.example/careers"},
        {"name": "Broken", "ats": "workday", "board": "nope"},
    ]})
    stats = discover_companies(conn, companies, client, opts=NO_WAIT)
    assert stats.created == 6 and stats.needs_jd == 0
    assert len(stats.errors) == 1 and "Broken" in stats.errors[0]
    sources = {r["source"] for r in conn.execute("SELECT source FROM jobs")}
    assert sources == {"smartrecruiters", "workable", "recruitee", "workday", "jsonld"}
