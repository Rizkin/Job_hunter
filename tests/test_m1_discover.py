from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml
from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.config import load_companies
from jobhunter.discover.ats import detect_ats
from jobhunter.discover.email_alerts import iter_messages, match_portal_url, parse_message
from jobhunter.discover.normalize import canonical_url, dedupe_key, html_to_text
from jobhunter.discover.runner import add_company, add_paste, add_url, discover_companies, import_mail

FIX = Path(__file__).parent / "fixtures"


def board_transport(calls: list[str] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if calls is not None:
            calls.append(url)
        if "boards-api.greenhouse.io/v1/boards/acmedata/jobs/4001" in url:
            job = json.loads((FIX / "ats/greenhouse_board.json").read_text(encoding="utf-8"))["jobs"][0]
            return httpx.Response(200, json=job)
        if "boards-api.greenhouse.io/v1/boards/acmedata/jobs" in url:
            return httpx.Response(200, text=(FIX / "ats/greenhouse_board.json").read_text(encoding="utf-8"))
        if "api.lever.co/v0/postings/leverco" in url:
            return httpx.Response(200, text=(FIX / "ats/lever_board.json").read_text(encoding="utf-8"))
        if "api.ashbyhq.com/posting-api/job-board/ashbyco" in url:
            return httpx.Response(200, text=(FIX / "ats/ashby_board.json").read_text(encoding="utf-8"))
        if url.startswith("https://example.com/careers"):
            return httpx.Response(200, text=(FIX / "ats/careers_page.html").read_text(encoding="utf-8"))
        return httpx.Response(404, text="not found")

    return httpx.MockTransport(handler)


@pytest.fixture
def client():
    with httpx.Client(transport=board_transport()) as c:
        yield c


def test_canonical_url_strips_tracking():
    assert canonical_url("HTTPS://Boards.Greenhouse.io/acme/jobs/1/?gh_src=x&utm_source=y#top") == \
        "https://boards.greenhouse.io/acme/jobs/1"


def test_dedupe_key_normalizes():
    assert dedupe_key("Acme Data Pvt Ltd", "Senior Analytics Engineer", "Bengaluru, Karnataka") == \
        dedupe_key("acme data", "Senior  Analytics Engineer", "Bangalore, India")


def test_html_to_text():
    text = html_to_text("&lt;p&gt;Hi&lt;/p&gt;&lt;ul&gt;&lt;li&gt;SQL&lt;/li&gt;&lt;/ul&gt;")
    assert "Hi" in text and "- SQL" in text


@pytest.mark.parametrize("url,ats,board,job", [
    ("https://boards.greenhouse.io/acmedata/jobs/4001", "greenhouse", "acmedata", "4001"),
    ("https://job-boards.greenhouse.io/acmedata", "greenhouse", "acmedata", None),
    ("https://jobs.lever.co/leverco/0b3a3f0e-1111-4c1d-9e1a-aaaaaaaaaaaa/apply", "lever", "leverco",
     "0b3a3f0e-1111-4c1d-9e1a-aaaaaaaaaaaa"),
    ("https://jobs.ashbyhq.com/ashbyco", "ashby", "ashbyco", None),
    ('<script src="https://boards.greenhouse.io/embed/job_board/js?for=exampleco">', "greenhouse",
     "exampleco", None),
])
def test_detect_ats(url, ats, board, job):
    ref = detect_ats(url)
    assert ref and (ref.ats, ref.board, ref.job_id) == (ats, board, job)


def test_discover_companies_all_three(conn, client):
    stats = discover_companies(conn, load_companies(), client)
    assert stats.created == 4 and not stats.errors
    rows = {r["title"]: r for r in conn.execute("SELECT * FROM jobs")}
    gh = rows["Senior Analytics Engineer"]
    assert gh["ats"] == "greenhouse" and gh["status"] == "new" and "dbt" in gh["description"]
    assert gh["canonical_url"] == "https://boards.greenhouse.io/acmedata/jobs/4001"
    lever = rows["BI Developer (Looker)"]
    assert lever["remote"] == 1 and "LookML" in lever["description"] and "35-45 LPA" in lever["description"]
    ashby = rows["Analytics Lead"]
    assert "Hyderabad" in ashby["location"] and "INR 40L" in ashby["description"]
    assert "Hidden" not in rows


def test_reimport_creates_no_duplicates(conn, client):
    discover_companies(conn, load_companies(), client)
    stats = discover_companies(conn, load_companies(), client)
    assert stats.created == 0 and stats.merged == 4
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 4


def test_board_error_is_reported_not_fatal(conn):
    def handler(request):
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        stats = discover_companies(conn, load_companies(), c)
    assert len(stats.errors) == 3 and stats.created == 0


EXPECTED_MAIL = {
    "linkedin.eml": ("linkedin", {("Senior Analytics Engineer", "Acme Data", "Bengaluru, Karnataka, India"),
                                  ("Looker Developer", "Globex", "Remote")}),
    "naukri.eml": ("naukri", {("Data Engineer", "Initech", "Bengaluru"), ("BI Analyst", "Hooli", "Pune")}),
    "indeed.eml": ("indeed", {("Analytics Engineer", "Umbrella Corp", "Hyderabad, Telangana"),
                              ("Data Analyst", "Stark Industries", "Mumbai")}),
    "instahyre.eml": ("instahyre", {("Analytics Engineer", "Wayne Enterprises", "Bangalore")}),
    "foundit.eml": ("foundit", {("Senior Data Analyst", "Cyberdyne", "Chennai")}),
    "wellfound.eml": ("wellfound", {("Analytics Engineer", "Pied Piper", "Remote (India)")}),
}


@pytest.mark.parametrize("name", list(EXPECTED_MAIL))
def test_parse_each_portal_alert(name):
    portal_expected, jobs_expected = EXPECTED_MAIL[name]
    (msg,) = list(iter_messages(FIX / "mail" / name))
    portal, jobs = parse_message(msg)
    assert portal == portal_expected
    assert {(j.title, j.company, j.location) for j in jobs} == jobs_expected
    assert all(j.description is None and j.portal == portal for j in jobs)


def test_linkedin_urls_are_canonical():
    (msg,) = list(iter_messages(FIX / "mail" / "linkedin.eml"))
    _, jobs = parse_message(msg)
    assert {j.url for j in jobs} == {"https://www.linkedin.com/jobs/view/3901234567",
                                     "https://www.linkedin.com/jobs/view/3907654321"}


def test_non_alert_email_ignored():
    (msg,) = list(iter_messages(FIX / "mail" / "newsletter.eml"))
    assert parse_message(msg) == (None, [])


def test_import_mail_folder_and_needs_jd(conn):
    stats = import_mail(conn, FIX / "mail")
    assert stats.created == 9
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE needs_jd=1").fetchone()[0] == 9
    assert conn.execute("SELECT COUNT(*) FROM human_queue WHERE reason='needs_jd' AND status='open'"
                        ).fetchone()[0] == 9
    again = import_mail(conn, FIX / "mail")
    assert again.created == 0
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 9
    assert conn.execute("SELECT COUNT(*) FROM human_queue").fetchone()[0] == 9


def test_mbox_import(conn):
    stats = import_mail(conn, FIX / "mail" / "alerts.mbox")
    assert stats.created == 4


def test_portal_job_merges_with_board_job_and_gets_jd(conn, client):
    import_mail(conn, FIX / "mail" / "linkedin.eml")
    discover_companies(conn, load_companies(), client)
    row = conn.execute("SELECT * FROM jobs WHERE title='Senior Analytics Engineer'").fetchall()
    assert len(row) == 1
    job = row[0]
    assert job["needs_jd"] == 0 and job["status"] == "new" and job["ats"] == "greenhouse"
    sources = {r["source"] for r in conn.execute("SELECT source FROM job_sources WHERE job_id=?",
                                                   (job["id"],))}
    assert sources == {"email:linkedin", "greenhouse"}
    assert conn.execute("SELECT status FROM human_queue WHERE job_id=?", (job["id"],)).fetchone()[0] \
        == "done"


def test_add_url_board_job(conn, client):
    job_id, msg = add_url(conn, "https://boards.greenhouse.io/acmedata/jobs/4001", client,
                          load_companies())
    assert "Acme Data" in msg
    again, msg2 = add_url(conn, "https://boards.greenhouse.io/acmedata/jobs/4001?gh_src=z", client,
                          load_companies())
    assert again == job_id and "already known" in msg2


def test_add_url_portal_is_never_fetched(conn):
    calls: list[str] = []
    with httpx.Client(transport=board_transport(calls)) as c:
        job_id, msg = add_url(conn, "https://www.linkedin.com/jobs/view/123456/?trk=x", c,
                              load_companies(), company="Globex", title="Analyst")
    assert calls == [], "portal pages must never be fetched"
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["portal"] == "linkedin" and row["needs_jd"] == 1


def test_add_paste(conn):
    jd = "We need an analytics engineer with SQL and dbt. " * 10
    job_id, created = add_paste(conn, jd, "Paste Co", "Analytics Engineer", "Remote India")
    assert created
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    assert row["status"] == "new" and row["remote"] == 1


def test_match_portal_url():
    assert match_portal_url("https://in.indeed.com/viewjob?jk=abc123&from=x")[0] == "indeed"
    assert match_portal_url("https://example.com/jobs/1") is None


def test_add_company_from_careers_page(persona_home, client):
    path = persona_home / "config" / "companies.yaml"
    company, added = add_company(client, "https://example.com/careers", "Example Co", path)
    assert added and company.ats == "greenhouse" and company.board == "exampleco"
    _, added_again = add_company(client, "https://boards.greenhouse.io/exampleco", None, path)
    assert not added_again
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert [c["board"] for c in data["companies"]].count("exampleco") == 1


def test_cli_import_mail_and_queue(persona_home):
    runner = CliRunner()
    res = runner.invoke(app, ["discover", "import-mail", str(FIX / "mail" / "naukri.eml")])
    assert res.exit_code == 0 and "2 new" in res.output
    res = runner.invoke(app, ["queue"])
    assert "needs_jd" in res.output
    res = runner.invoke(app, ["jobs", "list"])
    assert "Initech" in res.output
    jd = persona_home / "jd.txt"
    jd.write_text("Data Engineer JD with SQL, Airflow and BigQuery. " * 8, encoding="utf-8")
    res = runner.invoke(app, ["jd", "set", "1", "--file", str(jd)])
    assert res.exit_code == 0, res.output
    res = runner.invoke(app, ["jobs", "show", "1"])
    assert "status         new" in res.output


def test_gmail_import_with_mock_api(conn, persona_home):
    import base64
    import time

    from jobhunter.discover.email_alerts import gmail
    from jobhunter.discover.runner import import_messages

    raw = (FIX / "mail" / "wellfound.eml").read_bytes()
    gmail.save_token({"access_token": "ya29.test-token-value", "expires_in": 3600,
                      "obtained_at": time.time()})
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        if request.url.path.endswith("/messages/m1"):
            return httpx.Response(200, json={"raw": base64.urlsafe_b64encode(raw).decode()})
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        stats = import_messages(conn, gmail.fetch_alert_messages(c, days=3), source="gmail")
    assert stats.created == 1
    assert all(r.method == "GET" for r in seen), "Gmail access must be read-only"
    assert "newer_than:3d" in seen[0].url.params["q"]


def test_gmail_missing_client_secret_is_clear(persona_home):
    from jobhunter.config import JHError
    from jobhunter.discover.email_alerts import gmail

    with pytest.raises(JHError, match="gmail_client_secret.json"):
        gmail._load_client()
