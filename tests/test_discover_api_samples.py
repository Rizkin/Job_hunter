"""JSearch adapter and the Naukri Apify field map, against trimmed real responses saved on
3 Oct 2026 (public job data only). Mocked HTTP; no network."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from jobhunter.discover import apis

FIX = Path(__file__).parent / "fixtures" / "ats"

NAUKRI_RUN = {
    "name": "naukri", "actor": "muhammetakkurtt~naukri-job-scraper",
    "input": {"jobBoard": "naukri", "keyword": "analytics", "maxJobs": 50, "fetchDetails": True},
    "fields": {"title": "jobDetails.title", "company": "jobDetails.companyDetail.name",
               "location": "jobDetails.locations[].label", "description": "jobDetails.description",
               "url": "jobDetails.staticUrl", "apply_url": "jobDetails.applyRedirectUrl",
               "posted_at": "jobDetails.createdDate"},
}


def transport(seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        url = str(request.url)
        if url.startswith(apis.JSEARCH_API):
            return httpx.Response(200, text=(FIX / "jsearch_sample.json").read_text("utf-8"))
        if "naukri-job-scraper/run-sync-get-dataset-items" in url:
            return httpx.Response(201, text=(FIX / "apify_naukri_sample.json").read_text("utf-8"))
        return httpx.Response(404)

    return httpx.MockTransport(handler)


@pytest.fixture
def seen():
    return []


@pytest.fixture
def client(seen):
    with httpx.Client(transport=transport(seen)) as c:
        yield c


def test_jsearch_sends_key_in_header_and_maps_jobs(conn, client, seen, monkeypatch):
    monkeypatch.setenv("JH_JSEARCH_API_KEY", "test-key")
    res = apis.jsearch(conn, client, ["analytics"], "India", cap=6)
    assert res.calls == 1 and len(res.postings) == 3
    req = seen[0]
    assert req.headers["x-api-key"] == "test-key" and "test-key" not in str(req.url)
    assert req.url.params["query"] == "analytics in India"
    job = res.postings[0]
    assert job.source == "api:jsearch" and job.has_jd and job.location == "Pune, Maharashtra"
    assert job.portal == "linkedin"                                # its apply link is a portal page
    assert apis.calls_today(conn, "jsearch") == 1


def test_naukri_actor_field_map(conn, client, monkeypatch):
    monkeypatch.setenv("JH_APIFY_TOKEN", "test-token")
    res = apis.apify(conn, client, [NAUKRI_RUN], cap=1)
    assert len(res.postings) == 3
    first = res.postings[0]
    assert first.title.startswith("Data Scientist - AI and LLMs")
    assert first.company == "Philips" and first.location == "Bengaluru"
    assert first.has_jd and "<div>" not in first.description
    # its apply link goes to the company's Workday board: that feeds `jh companies suggest`
    assert first.ats == "workday" and first.ats_board.startswith("philips.wd3/")
    second = res.postings[1]                    # no company link: stays a Naukri job
    assert second.portal == "naukri" and second.ats is None


def test_pick_collects_from_lists():
    item = {"a": {"locs": [{"label": "Bengaluru"}, {"label": "Pune"}, {"x": 1}]}}
    assert apis._pick(item, "a.locs[].label") == ["Bengaluru", "Pune"]
    assert apis._pick(item, "a.missing[].label") is None
    assert apis._pick({"a": {"b": "c"}}, "a.b") == "c"


def test_saved_samples_are_trimmed_public_data():
    for name in ("jsearch_sample.json", "apify_naukri_sample.json"):
        text = (FIX / name).read_text("utf-8")
        assert "token" not in text.lower() and "api_key" not in text.lower()
        json.loads(text)


def test_partial_caps_in_settings_keep_the_other_defaults(conn, monkeypatch):
    from jobhunter.discover.runner import discover_apis
    from jobhunter.models import DEFAULT_API_CAPS, DiscoverySettings

    assert DEFAULT_API_CAPS["adzuna"] == 10
    monkeypatch.setenv("JH_JSEARCH_API_KEY", "k")
    seen: list = []
    with httpx.Client(transport=transport(seen)) as c:
        stats, notes = discover_apis(conn, c, DiscoverySettings(api_daily_caps={"adzuna": 3}),
                                     ["analytics"], ["jsearch"])
    assert notes[0].startswith("jsearch: 1 call(s)")       # jsearch kept its default cap (6)


def test_a_slow_query_is_skipped_and_the_rest_continue(conn, monkeypatch):
    monkeypatch.setenv("JH_JSEARCH_API_KEY", "k")
    timeouts: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions.get("timeout", {}).get("read"))
        if "first" in str(request.url):
            raise httpx.ReadTimeout("The read operation timed out", request=request)
        return httpx.Response(200, text=(FIX / "jsearch_sample.json").read_text("utf-8"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        res = apis.jsearch(conn, c, ["first", "second"], "India", cap=6)
    assert len(res.postings) == 3 and len(res.errors) == 1 and "ReadTimeout" in res.errors[0]
    assert timeouts == [apis.SLOW_TIMEOUT, apis.SLOW_TIMEOUT]


def test_errors_never_show_keys_from_urls(conn, monkeypatch):
    monkeypatch.setenv("JH_SERPAPI_KEY", "SECRET123")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="bad key")

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        res = apis.serpapi(conn, c, ["analytics"], "India", cap=5)
    assert res.errors and "SECRET123" not in res.errors[0] and "401" in res.errors[0]


def test_naukri_run_is_the_built_in_default():
    from jobhunter.models import DiscoverySettings

    runs = DiscoverySettings().apify_runs
    assert [r["name"] for r in runs] == ["naukri"] and runs[0]["fields"] == NAUKRI_RUN["fields"]
    assert DiscoverySettings(apify_runs=[]).apify_runs == []          # settings can turn it off
