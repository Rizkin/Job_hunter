from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from jobhunter import seatio
from jobhunter.cli import app
from jobhunter.critic import parse_verdict, seat
from jobhunter.tailor import seat as tailor_seat
from tests.tailor.conftest import add_job


def status(ctx, job_id):
    return ctx.conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


def tailored(ctx, job):
    """Run the tailor seat for a 'fit' job so it ends in 'critic_pending'. Returns version id."""
    path = tailor_seat.prepare(ctx)
    out = tailor_seat.out_path_for(path)
    out.write_text(json.dumps({"kind": "tailor.out", "version": 1,
                               "items": [{"job_id": job["id"]}]}), encoding="utf-8")
    item = tailor_seat.submit(ctx, out).items[0]
    assert item["ok"], item
    return item["resume_version_id"]


def verdict(version_id, v="pass", revisions=(), flags=()):
    return {"resume_version_id": version_id, "alignment": 0.8, "clarity": 0.7, "stuffing": False,
            "red_flags": list(flags), "revisions": list(revisions), "verdict": v}


def write_out(in_path, items, kind="critic.out"):
    out = seat.out_path_for(in_path)
    out.write_text(json.dumps({"kind": kind, "version": 1, "items": items}), encoding="utf-8")
    return out


def test_prepare_lists_the_latest_resume_of_critic_pending_jobs(ctx):
    job = add_job(ctx)
    vid = tailored(ctx, job)
    add_job(ctx, company="Globex")                          # still 'fit': not for the critic
    data = json.loads(seat.prepare(ctx).read_text(encoding="utf-8"))
    assert data["kind"] == "critic.in" and data["seat"] == "critic"
    (item,) = data["items"]
    assert item["resume_version_id"] == vid and item["job_id"] == job["id"]
    assert item["round"] == 0 and item["max_rounds"] == 2
    assert "Senior Analytics Engineer, Northwind Analytics" in item["resume_text"]
    assert "w_northwind_b2" in item["bullet_ids"] and "dbt" in item["jd"]
    assert status(ctx, job["id"]) == "critic_pending"      # prepare does not claim
    assert "critic submit --file" in data["instructions"]


def test_pass_moves_the_job_to_answers_pending_and_stores_the_verdict(ctx, monkeypatch):
    job = add_job(ctx)
    vid = tailored(ctx, job)
    monkeypatch.setenv("JH_SEAT", "critic")
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [verdict(vid)]))
    assert summary.ok and summary.items[0]["status"] == "answers_pending"
    assert status(ctx, job["id"]) == "answers_pending"
    row = ctx.conn.execute("SELECT critic_json FROM resume_versions WHERE id=?", (vid,)).fetchone()
    stored = json.loads(row[0])
    assert stored["verdict"] == "pass" and stored["model"] == "seat:critic"


def test_revise_sends_the_job_back_and_the_next_tailor_prepare_carries_the_feedback(ctx):
    job = add_job(ctx)
    vid = tailored(ctx, job)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [verdict(
        vid, "revise", [{"bullet_id": "w_northwind_b4", "suggestion": "sharper verb"}],
        ["vague impact"])]))
    assert summary.ok and summary.items[0]["status"] == "tailoring"
    assert status(ctx, job["id"]) == "tailoring"
    (item,) = json.loads(tailor_seat.prepare(ctx).read_text(encoding="utf-8"))["items"]
    assert item["round"] == 1 and item["critic_feedback"]["red_flags"] == ["vague impact"]
    assert [b["id"] for b in item["bullets"]] == ["w_northwind_b4"]


def test_third_revise_goes_to_the_human_queue(ctx):
    job = add_job(ctx)
    vid = tailored(ctx, job)
    for expected_round in (0, 1, 2):
        summary = seat.submit(ctx, write_out(seat.prepare(ctx), [verdict(
            vid, "revise", [], [f"flag {expected_round}"])]))
        item = summary.items[0]
        assert item["ok"] and item["round"] == expected_round
        if expected_round < 2:
            assert item["status"] == "tailoring"
            path = tailor_seat.prepare(ctx)
            out = tailor_seat.out_path_for(path)
            out.write_text(json.dumps({"kind": "tailor.out", "version": 1,
                                       "items": [{"job_id": job["id"]}]}), encoding="utf-8")
            vid = tailor_seat.submit(ctx, out).items[0]["resume_version_id"]
        else:
            assert item["status"] == "human"
    assert status(ctx, job["id"]) == "human"
    hq = ctx.conn.execute("SELECT * FROM human_queue WHERE reason='critic'").fetchone()
    assert hq is not None and "flag 2" in hq["detail"]
    assert ctx.conn.execute("SELECT COUNT(*) FROM resume_versions WHERE job_id=?",
                            (job["id"],)).fetchone()[0] == 3


def test_revision_ids_that_are_not_in_the_resume_are_dropped(ctx):
    job = add_job(ctx)
    vid = tailored(ctx, job)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [verdict(
        vid, "revise", [{"bullet_id": "w_fake_b1", "suggestion": "x"},
                        {"bullet_id": "w_northwind_b2", "suggestion": "tighter"}])]))
    assert summary.items[0]["dropped_revision_ids"] == ["w_fake_b1"]
    stored = json.loads(ctx.conn.execute("SELECT critic_json FROM resume_versions WHERE id=?",
                                         (vid,)).fetchone()[0])
    assert [r["bullet_id"] for r in stored["revisions"]] == ["w_northwind_b2"]


def test_bad_items_fail_without_changing_anything(ctx):
    job = add_job(ctx)
    vid = tailored(ctx, job)
    path = seatio.write_in("critic", "critic", [], "")
    bad_verdict = verdict(vid)
    bad_verdict["verdict"] = "maybe"
    summary = seat.submit(ctx, write_out(path, [verdict(9999), bad_verdict, "x",
                                                {"verdict": "pass"}]))
    assert not summary.ok and [i["ok"] for i in summary.items] == [False] * 4
    assert "no resume version" in summary.items[0]["errors"][0]
    assert "verdict must be" in summary.items[1]["errors"][0]
    assert status(ctx, job["id"]) == "critic_pending"
    # a job that is not waiting for the critic
    seat.submit(ctx, write_out(path, [verdict(vid)]))
    again = seat.submit(ctx, write_out(path, [verdict(vid)]))
    assert "not 'critic_pending'" in again.items[0]["errors"][0]


def test_only_the_latest_version_can_be_judged(ctx):
    job = add_job(ctx)
    old = tailored(ctx, job)
    with ctx.conn:
        ctx.conn.execute("INSERT INTO resume_versions(job_id, cluster, content_json, verified)"
                         " SELECT job_id, cluster, content_json, verified FROM resume_versions"
                         " WHERE id=?", (old,))
    summary = seat.submit(ctx, write_out(seatio.write_in("critic", "critic", [], ""),
                                         [verdict(old)]))
    assert "not job" in summary.items[0]["errors"][0]


def test_wrong_kind_is_rejected(ctx):
    path = seatio.write_in("critic", "critic", [], "")
    with pytest.raises(seatio.ContractError, match="critic.out"):
        seat.submit(ctx, write_out(path, [], kind="score.out"))


def test_parse_verdict_clamps_and_defaults():
    assert parse_verdict("nope", set()).verdict == "revise"
    r = parse_verdict({"verdict": "pass", "alignment": 7, "clarity": "x",
                       "red_flags": ["a"] * 20, "revisions": [
                           {"bullet_id": "b1", "suggestion": "s" * 500}]}, {"b1"}, "m")
    assert r.verdict == "pass" and r.alignment == 1.0 and r.clarity == 0.0 and r.model == "m"
    assert len(r.red_flags) == 10 and len(r.revisions[0]["suggestion"]) == 300
    assert parse_verdict({"verdict": "weird"}, set()).verdict == "revise"


def test_cli_prepare_and_submit(ctx, persona_home):
    runner = CliRunner()
    job = add_job(ctx)
    vid = tailored(ctx, job)
    res = runner.invoke(app, ["critic", "prepare"])
    assert res.exit_code == 0 and "1 resume(s) for the critic" in res.output, res.output
    in_path = max((persona_home / "data" / "rig-work" / "critic").glob("*-critic.in.json"))
    out = write_out(in_path, [verdict(vid)])
    res = runner.invoke(app, ["critic", "submit", "--file", str(out)])
    assert res.exit_code == 0 and f"job {job['id']}: pass -> answers_pending" in res.output
    assert runner.invoke(app, ["critic", "submit", "--file", str(out)]).exit_code == 1
