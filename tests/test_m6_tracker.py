from __future__ import annotations

import csv
import threading

import httpx
import pytest
from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.config import load_settings
from jobhunter.tailor.pipeline import tailor_job
from jobhunter.ui.report import digest, export_csv, status_text, top_gaps
from jobhunter.ui.web import App, serve, word_diff
from tests.tailor.conftest import add_job


@pytest.fixture
def filled(ctx):
    job = add_job(ctx)
    out = tailor_job(ctx, job)
    assert out.status == "ready"
    with ctx.conn:
        ctx.conn.execute("INSERT INTO applications(job_id, ats, mode, status, resume_version_id)"
                         " VALUES (?, 'greenhouse', 'dry_run', 'filled', ?)",
                         (job["id"], out.resume_version_id))
    return ctx, job, out


def test_status_export_digest(filled, persona_home):
    ctx, job, out = filled
    text = status_text(ctx.conn, load_settings())
    assert "ready" in text and "dry_run" in text and "openrouter" in text
    assert top_gaps(ctx.conn)[0][0].startswith("dagster")
    path = persona_home / "reports" / "jobs.csv"
    assert export_csv(ctx.conn, path) == 1
    rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
    assert rows[0]["company"] == "Acme" and len(rows[0]["resume_sha256"]) == 64
    assert rows[0]["app_mode"] == "dry_run"
    d = digest(ctx.conn, load_settings())
    body = d.read_text(encoding="utf-8")
    assert d.name.startswith("digest-") and "Resume versions created: 1" in body
    assert "dagster" in body


def test_cli_status_export_digest(filled, persona_home):
    runner = CliRunner()
    assert "Jobs by status" in runner.invoke(app, ["status"]).output
    res = runner.invoke(app, ["export", "--csv", str(persona_home / "x.csv")])
    assert res.exit_code == 0 and "wrote 1 rows" in res.output
    assert "digest:" in runner.invoke(app, ["digest"]).output


def test_word_diff():
    assert word_diff("a b c", "a x c") == "a <del>b</del> <ins>x</ins> c"


@pytest.fixture
def server(filled, allow_local_port):
    ctx, job, out = filled
    web = App(ctx_loader=lambda conn: _ctx_with(conn, ctx))
    srv = serve(0, web)
    port = srv.server_address[1]
    allow_local_port(port)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", follow_redirects=False) as client:
        yield client, web, ctx, job, out
    srv.shutdown()
    srv.server_close()


def _ctx_with(conn, ctx):
    from jobhunter.context import load_ctx

    new = load_ctx(conn=conn)
    return new


def test_pages_render(server):
    client, web, ctx, job, out = server
    for path in ("/", "/review", "/queue", "/applications", "/jobs", f"/job/{job['id']}",
                 f"/edit/{out.resume_version_id}"):
        res = client.get(path)
        assert res.status_code == 200, path
    assert "Acme" in client.get("/review").text
    assert "Budgets" in client.get("/").text


def test_approve_needs_token(server):
    client, web, ctx, job, out = server
    vid = out.resume_version_id
    assert client.post(f"/resume/{vid}/approve", data={"token": "nope"}).status_code == 403
    res = client.post(f"/resume/{vid}/approve", data={"token": web.token})
    assert res.status_code == 303
    row = ctx.conn.execute("SELECT review_status FROM resume_versions WHERE id=?", (vid,)).fetchone()
    assert row[0] == "approved"


def test_unverified_cannot_be_approved(server):
    client, web, ctx, job, out = server
    with ctx.conn:
        ctx.conn.execute("UPDATE resume_versions SET verified=0 WHERE id=?", (out.resume_version_id,))
    client.post(f"/resume/{out.resume_version_id}/approve", data={"token": web.token})
    row = ctx.conn.execute("SELECT review_status FROM resume_versions WHERE id=?",
                           (out.resume_version_id,)).fetchone()
    assert row[0] == "pending"


def test_edit_is_verified(server, monkeypatch):
    import jobhunter.tailor.pipeline as pipeline
    from tests.pdfhelper import fake_to_pdf

    monkeypatch.setattr(pipeline, "to_pdf", fake_to_pdf)
    client, web, ctx, job, out = server
    vid = out.resume_version_id
    res = client.post(f"/resume/{vid}/edit", data={
        "token": web.token, "summary": "Kafka and Spark expert with 20 years"})
    assert res.status_code == 400 and "invented" in res.text
    res = client.post(f"/resume/{vid}/edit", data={
        "token": web.token, "b:w_northwind_b4": "Built Python data-quality checks catching 95% of"
                                                " broken loads before business hours"})
    assert res.status_code == 303, res.text
    new = ctx.conn.execute("SELECT * FROM resume_versions ORDER BY id DESC LIMIT 1").fetchone()
    assert new["id"] != vid and new["review_status"] == "approved" and new["verified"] == 1
    assert "catching 95%" in new["content_json"]


def test_queue_done(server):
    client, web, ctx, job, out = server
    from jobhunter import db

    item = db.add_human_item(ctx.conn, job["id"], "captcha", "x")
    assert "captcha" in client.get("/queue").text
    client.post(f"/queue/{item}/done", data={"token": web.token})
    assert ctx.conn.execute("SELECT status FROM human_queue WHERE id=?", (item,)).fetchone()[0] \
        == "done"
