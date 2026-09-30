from __future__ import annotations

from typer.testing import CliRunner

from jobhunter import assist
from jobhunter.cli import app
from jobhunter.config import load_answers


def _portal_job(conn, portal="linkedin"):
    with conn:
        cur = conn.execute(
            "INSERT INTO jobs(canonical_url, dedupe_key, company, title, source, portal, status,"
            " description) VALUES (?,?,?,?,?,?,'ready','jd')",
            (f"https://www.linkedin.com/jobs/view/{portal}1", f"k-{portal}", "Globex", "Looker Dev",
             f"email:{portal}", portal))
        conn.execute("INSERT INTO resume_versions(job_id, path, pdf_path, content_json, verified)"
                     " VALUES (?,?,?,?,1)", (cur.lastrowid, "r.docx", "r.pdf", "{}"))
    return cur.lastrowid


def test_next_item_and_outcome(conn):
    job_id = _portal_job(conn)
    item = assist.next_item(conn, load_answers())
    assert item.job["id"] == job_id and item.resume["pdf_path"] == "r.pdf"
    assert item.answers["Expected CTC (LPA)"] == 36
    opened = []
    assist.open_job(item.job["canonical_url"], opener=opened.append)
    assert opened == ["https://www.linkedin.com/jobs/view/linkedin1"]
    assist.record_outcome(conn, item, "applied", "done")
    assert conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0] == "applied"
    assert assist.next_item(conn, load_answers()) is None
    row = conn.execute("SELECT * FROM applications WHERE job_id=?", (job_id,)).fetchone()
    assert row["mode"] == "assist" and row["submitted_at"]


def test_later_keeps_job_in_queue(conn):
    _portal_job(conn)
    item = assist.next_item(conn, load_answers())
    assist.record_outcome(conn, item, "later")
    assert assist.next_item(conn, load_answers()) is not None


def test_cli_assist_next(persona_home, conn, monkeypatch):
    _portal_job(conn, "naukri")
    opened = []
    monkeypatch.setattr(assist.webbrowser, "open", opened.append)
    res = CliRunner().invoke(app, ["assist", "next"], input="skipped\nnot a fit\n")
    assert res.exit_code == 0, res.output
    assert "resume PDF:  r.pdf" in res.output and "recorded: skipped" in res.output
    assert opened


def test_cli_apply_mode(persona_home):
    runner = CliRunner()
    res = runner.invoke(app, ["apply", "mode"])
    assert "greenhouse  dry_run" in res.output
    res = runner.invoke(app, ["apply", "mode", "lever", "supervised"])
    assert "lever       supervised" in res.output
    res = runner.invoke(app, ["apply", "mode", "lever", "auto"])
    assert res.exit_code != 0
