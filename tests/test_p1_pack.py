from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest
from typer.testing import CliRunner

from jobhunter import assist, paths
from jobhunter.assist.links import city_of, search_links
from jobhunter.assist.pack import build_pack
from jobhunter.cli import app
from jobhunter.config import JHError, load_answers
from jobhunter.tailor.pipeline import tailor_job
from tests.tailor.conftest import add_job


def ready_job(ctx, company="Acme", jd=None):
    kwargs = {"company": company}
    if jd:
        kwargs["jd"] = jd
    job = add_job(ctx, **kwargs)
    out = tailor_job(ctx, job, skip_critic=True)
    assert out.status == "ready", out.violations
    return ctx.conn.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone()


def test_city_of():
    assert city_of("Bangalore, Karnataka, India") == "Bangalore"
    assert city_of("Remote - India") == "India"
    assert city_of("Remote (India)") == "India"
    assert city_of("Pune / Mumbai") == "Pune"
    assert city_of(None) == "" and city_of("Remote") == ""


def test_search_links_are_encoded_and_cover_every_portal():
    links = search_links("R&D Data Engineer", "Smith & Sons", "Navi Mumbai")
    assert set(links) == {"LinkedIn", "Indeed (India)", "Naukri", "Instahyre", "Foundit",
                          "Wellfound", "Google Jobs"}
    for url in links.values():
        assert url.startswith("https://") and " " not in url and "&D" not in url.split("?", 1)[-1]
    q = parse_qs(urlsplit(links["LinkedIn"]).query)
    assert q["keywords"] == ["R&D Data Engineer Smith & Sons"] and q["location"] == ["Navi Mumbai"]
    assert "R%26D" in links["LinkedIn"] and "+" in links["LinkedIn"]
    assert parse_qs(urlsplit(links["Indeed (India)"]).query)["l"] == ["Navi Mumbai"]
    assert urlsplit(links["Naukri"]).path == "/r-d-data-engineer-jobs-in-navi-mumbai"
    assert "ibp=htl%3Bjobs" in links["Google Jobs"]
    no_city = search_links("Analytics Engineer", "Acme")
    assert "location" not in no_city["LinkedIn"] and urlsplit(no_city["Naukri"]).path == (
        "/analytics-engineer-jobs")


def test_apply_page_has_everything_for_applying_by_hand(ctx):
    job = ready_job(ctx)
    with ctx.conn:
        ctx.conn.execute("INSERT INTO drafted_answers(job_id, key, label, answer, confidence)"
                         " VALUES (?,?,?,?,?)", (job["id"], "std:why_this_role", "Why this role?",
                                                 "Looker and BigQuery fit me.", 0.9))
    result = build_pack(ctx.conn, load_answers())
    (page,) = result.packs
    assert page == paths.output_dir() / f"{job['id']}-acme" / "APPLY.html"
    html = page.read_text(encoding="utf-8")
    assert "Senior Analytics Engineer" in html and "Acme" in html
    for portal in ("LinkedIn", "Indeed (India)", "Naukri", "Instahyre", "Foundit", "Wellfound",
                   "Google Jobs"):
        assert portal in html
    assert 'href="resume-acme-senior-analytics-engineer-v1.pdf"' in html       # relative links
    assert 'href="resume-acme-senior-analytics-engineer-v1.docx"' in html
    assert (page.parent / "resume-acme-senior-analytics-engineer-v1.pdf").exists()
    assert "Expected CTC (LPA)" in html and ">36<" in html                       # answer sheet
    assert "Looker and BigQuery fit me." in html and "Drafted answers" in html
    assert "Don't claim these" in html and "dagster" in html.lower()            # skill gap
    assert 'data-t="Looker and BigQuery fit me."' in html                         # copy button


def test_job_description_and_values_are_html_escaped(ctx):
    nasty = ("<script>alert(1)</script> Requirements: 6+ years. SQL, dbt, BigQuery, Looker "
             "& Airflow. \"quoted\" " * 3)
    job = ready_job(ctx, company="Evil <b>Co</b>", jd=nasty)
    html = build_pack(ctx.conn, load_answers(), job_id=job["id"]).packs[0].read_text(
        encoding="utf-8")
    assert "<script" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "Evil <b>" not in html and "Evil &lt;b&gt;Co&lt;/b&gt;" in html
    assert "&amp; Airflow" in html


def test_index_lists_every_ready_job_and_only_those(ctx):
    a, b = ready_job(ctx, "Acme"), ready_job(ctx, "Globex")
    add_job(ctx, company="StillFit")                       # status 'fit': not ready
    result = build_pack(ctx.conn, load_answers())
    assert len(result.packs) == 2
    html = result.index.read_text(encoding="utf-8")
    assert "Ready to apply (2)" in html and "StillFit" not in html
    for job in (a, b):
        assert f'href="{job["id"]}-{job["company"].lower()}/APPLY.html"' in html
    with ctx.conn:
        ctx.conn.execute("UPDATE jobs SET status='applied' WHERE id=?", (a["id"],))
    again = build_pack(ctx.conn, load_answers())
    assert len(again.packs) == 1 and "Ready to apply (1)" in again.index.read_text(
        encoding="utf-8")


def test_index_with_no_ready_jobs(ctx):
    result = build_pack(ctx.conn, load_answers())
    assert result.packs == [] and "no ready jobs yet" in result.index.read_text(encoding="utf-8")


def test_single_job_needs_a_verified_resume(ctx):
    job = add_job(ctx)                                     # 'fit', never tailored
    with pytest.raises(JHError, match="no verified resume"):
        build_pack(ctx.conn, load_answers(), job_id=job["id"])
    with pytest.raises(JHError, match="no job 999"):
        build_pack(ctx.conn, load_answers(), job_id=999)


def test_company_careers_link_from_companies_yaml(ctx):
    from jobhunter.config import load_companies

    job = ready_job(ctx, "Acme Data")                      # persona companies.yaml has Acme Data
    html = build_pack(ctx.conn, load_answers(), companies=load_companies()).packs[0].read_text(
        encoding="utf-8")
    assert "https://acme.example/careers" in html and "Company careers page" in html
    assert job["company"] == "Acme Data"


def test_pack_never_calls_the_network_or_a_portal(ctx, monkeypatch):
    """The links are strings in a page: building a pack makes no request at all."""
    import socket

    ready_job(ctx)
    calls = []
    monkeypatch.setattr(socket.socket, "connect", lambda *a, **k: calls.append(a))
    build_pack(ctx.conn, load_answers())
    assert calls == []


def test_cli_pack(ctx, persona_home, monkeypatch):
    runner = CliRunner()
    job = ready_job(ctx)
    opened = []
    monkeypatch.setattr(assist.webbrowser, "open", opened.append)
    import webbrowser

    monkeypatch.setattr(webbrowser, "open", opened.append)
    res = runner.invoke(app, ["pack", "--open"])
    assert res.exit_code == 0 and "1 pack(s)" in res.output, res.output
    assert opened and opened[0].endswith("index.html")
    res = runner.invoke(app, ["pack", "--job", str(job["id"])])
    assert res.exit_code == 0 and f"{job['id']}-acme" in res.output
    assert runner.invoke(app, ["pack", "--job", "999"]).exit_code != 0
