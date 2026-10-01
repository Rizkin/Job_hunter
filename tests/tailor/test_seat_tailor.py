from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from jobhunter import seatio
from jobhunter.cli import app
from jobhunter.tailor import pipeline as tp
from jobhunter.tailor import seat
from jobhunter.tailor.content import TailoredResume
from jobhunter.tailor.verify import Violation
from tests.tailor.conftest import add_job


def status(ctx, job_id):
    return ctx.conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_out(in_path, items, kind="tailor.out"):
    out = seat.out_path_for(in_path)
    out.write_text(json.dumps({"kind": kind, "version": 1, "items": items}), encoding="utf-8")
    return out


def test_prepare_claims_the_job_and_lists_bullets_with_allowed_tools(ctx):
    job = add_job(ctx)
    path = seat.prepare(ctx)
    data = read(path)
    assert data["kind"] == "tailor.in" and data["seat"] == "tailor"
    (item,) = data["items"]
    assert item["job_id"] == job["id"] and item["round"] == 0 and item["cached"] is False
    assert item["critic_feedback"] is None and item["keyword_limit"] == 2
    bullets = {b["id"]: b for b in item["bullets"]}
    b2 = bullets["w_northwind_b2"]
    assert {"dbt", "Apache Airflow", "BigQuery", "SQL"} <= set(b2["allowed_tools"])
    assert b2["numbers"] == ["120"] and "120 GB/day" in b2["text"]
    assert item["summary_facts"] and item["skill_keys"] and item["focus"]
    assert status(ctx, job["id"]) == "tailoring"
    assert seat.state_path(job["id"]).exists()
    assert "tailor submit --file" in data["instructions"]
    assert str(seat.out_path_for(path)) in data["instructions"]


def test_second_job_in_the_same_cluster_is_cached(ctx):
    first, second = add_job(ctx, company="Acme"), add_job(ctx, company="Globex")
    path = seat.prepare(ctx, limit=1)
    assert [i["job_id"] for i in read(path)["items"]] == [first["id"]]
    summary = seat.submit(ctx, write_out(path, [{"job_id": first["id"]}]))
    assert summary.ok and status(ctx, first["id"]) == "critic_pending"
    (item,) = read(seat.prepare(ctx))["items"]
    assert item["job_id"] == second["id"] and item["cached"] is True and item["bullets"] == []


def test_submit_keeps_the_original_for_an_invented_tool_and_reports_it(ctx):
    job = add_job(ctx)
    path = seat.prepare(ctx)
    original = ctx.profile.bullet_map()
    good = original["w_northwind_b2"].text.replace("Built", "Created")
    summary = seat.submit(ctx, write_out(path, [{
        "job_id": job["id"],
        "bullets": [{"id": "w_northwind_b2", "text": good},
                    {"id": "w_northwind_b4", "text": "Wrote Python checks with Kubernetes"}]}]))
    item = summary.items[0]
    assert item["ok"] and item["rewrites_accepted"] == ["w_northwind_b2"]
    assert "invented tool" in " ".join(item["rejected"]["w_northwind_b4"])
    version = ctx.conn.execute("SELECT * FROM resume_versions WHERE id=?",
                               (item["resume_version_id"],)).fetchone()
    texts = {b.id: b.text for b in TailoredResume.from_json(version["content_json"]).all_bullets()}
    assert texts["w_northwind_b2"] == good
    assert texts["w_northwind_b4"] == original["w_northwind_b4"].text


def test_summary_with_an_invented_number_is_rejected(ctx):
    job = add_job(ctx)
    path = seat.prepare(ctx)
    summary = seat.submit(ctx, write_out(path, [{
        "job_id": job["id"], "summary": "Analytics engineer with 15 years of experience."}]))
    item = summary.items[0]
    assert item["ok"] and item["rejected_summary"]
    version = ctx.conn.execute("SELECT content_json FROM resume_versions WHERE id=?",
                               (item["resume_version_id"],)).fetchone()
    assert "15 years" not in version[0]


def test_verified_resume_goes_to_critic_pending_with_files_and_hashes(ctx):
    job = add_job(ctx)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [{
        "job_id": job["id"], "summary": "Analytics engineer building governed BI.",
        "skill_order": ["looker", "not-a-skill"]}]))
    item = summary.items[0]
    assert item["ok"] and item["status"] == "critic_pending" and item["ignored_skill_keys"] == [
        "not-a-skill"]
    assert status(ctx, job["id"]) == "critic_pending"
    row = ctx.conn.execute("SELECT * FROM resume_versions WHERE job_id=?", (job["id"],)).fetchone()
    assert row["verified"] == 1 and len(row["sha256"]) == 64 and len(row["pdf_sha256"]) == 64
    assert row["path"].endswith(".docx") and row["pdf_path"].endswith(".pdf")
    assert "governed BI" in row["content_json"]
    assert not seat.state_path(job["id"]).exists()
    assert summary.path.name.endswith("-tailor.result.json")


def test_forced_verify_failure_goes_to_the_human_queue(ctx, monkeypatch):
    monkeypatch.setattr(tp, "verify_docx", lambda *a, **k: [Violation("protected field", "x")])
    job = add_job(ctx)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [{"job_id": job["id"]}]))
    item = summary.items[0]
    assert not summary.ok and item["status"] == "human" and "protected field" in item["errors"][0]
    assert status(ctx, job["id"]) == "human"
    assert ctx.conn.execute("SELECT COUNT(*) FROM human_queue WHERE reason='verify_failed'"
                            " AND job_id=?", (job["id"],)).fetchone()[0] == 1


def test_job_not_tailoring_or_without_plan_is_a_failed_item(ctx):
    job = add_job(ctx)                                    # 'fit': never prepared
    path = seatio.write_in("tailor", "tailor", [], "")
    summary = seat.submit(ctx, write_out(path, [{"job_id": job["id"]}, {"job_id": 999}, 5]))
    assert not summary.ok and [i["ok"] for i in summary.items] == [False, False, False]
    assert "not 'tailoring'" in summary.items[0]["errors"][0]
    with ctx.conn:
        ctx.conn.execute("UPDATE jobs SET status='tailoring' WHERE id=?", (job["id"],))
    again = seat.submit(ctx, write_out(path, [{"job_id": job["id"]}]))
    assert "no prepared plan" in again.items[0]["errors"][0]


def test_wrong_kind_is_rejected(ctx):
    job = add_job(ctx)
    path = seat.prepare(ctx)
    with pytest.raises(seatio.ContractError, match="tailor.out"):
        seat.submit(ctx, write_out(path, [{"job_id": job["id"]}], kind="score.out"))
    assert status(ctx, job["id"]) == "tailoring"


def test_release_resets_status_and_removes_the_plan(ctx):
    job = add_job(ctx)
    seat.prepare(ctx)
    assert seat.release(ctx.conn, job["id"]) == 1
    assert status(ctx, job["id"]) == "fit" and not seat.state_path(job["id"]).exists()
    assert seat.release(ctx.conn) == 0


def test_a_job_sent_back_by_the_critic_comes_back_with_feedback(ctx):
    job = add_job(ctx)
    first = seat.submit(ctx, write_out(seat.prepare(ctx), [{"job_id": job["id"]}])).items[0]
    verdict = {"verdict": "revise", "alignment": 0.5, "clarity": 0.6, "stuffing": False,
               "red_flags": ["vague impact"],
               "revisions": [{"bullet_id": "w_northwind_b4", "suggestion": "sharper verb"}]}
    with ctx.conn:      # what `jh critic submit` does on "revise" (P1-06)
        ctx.conn.execute("UPDATE resume_versions SET critic_json=? WHERE id=?",
                         (json.dumps(verdict), first["resume_version_id"]))
        ctx.conn.execute("UPDATE jobs SET status='tailoring' WHERE id=?", (job["id"],))
    path = seat.prepare(ctx)
    (item,) = read(path)["items"]
    assert item["job_id"] == job["id"] and item["round"] == 1
    assert item["critic_feedback"]["red_flags"] == ["vague impact"]
    assert [b["id"] for b in item["bullets"]] == ["w_northwind_b4"]
    new_text = "Authored Python data-quality checks that caught 95% of broken loads"
    second = seat.submit(ctx, write_out(path, [{
        "job_id": job["id"], "bullets": [{"id": "w_northwind_b4", "text": new_text}]}])).items[0]
    assert second["ok"] and second["round"] == 1
    row = ctx.conn.execute("SELECT revisions FROM resume_versions WHERE id=?",
                           (second["resume_version_id"],)).fetchone()
    assert row[0] == 1
    # revision rewrites are not cached for the cluster
    cached = ctx.conn.execute("SELECT content_json FROM tailor_variants").fetchone()[0]
    assert new_text not in cached


def test_cli_prepare_submit_release_and_the_direct_command(ctx, persona_home):
    runner = CliRunner()
    job = add_job(ctx)
    res = runner.invoke(app, ["tailor", "prepare", "--limit", "3"])
    assert res.exit_code == 0 and "1 job(s) for the tailor" in res.output, res.output
    in_path = max((persona_home / "data" / "rig-work" / "tailor").glob("*-tailor.in.json"))
    out = write_out(in_path, [{"job_id": job["id"]}])
    res = runner.invoke(app, ["tailor", "submit", "--file", str(out)])
    assert res.exit_code == 0 and "critic_pending" in res.output, res.output
    assert runner.invoke(app, ["tailor", "submit", "--file", str(out)]).exit_code == 1
    assert runner.invoke(app, ["tailor", "release"]).exit_code != 0
    assert "released 0" in runner.invoke(app, ["tailor", "release", "--all"]).output
    other = add_job(ctx, company="Globex")
    res = runner.invoke(app, ["tailor", "--job", str(other["id"]), "--no-critic"])
    assert res.exit_code == 0 and f"job {other['id']}: ready" in res.output, res.output
