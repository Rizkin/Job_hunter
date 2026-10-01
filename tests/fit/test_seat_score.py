from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from jobhunter import seatio
from jobhunter.cli import app
from jobhunter.context import load_ctx
from jobhunter.discover import JobPosting
from jobhunter.discover.store import upsert_job
from jobhunter.fit import seat

GOOD_JD = ("Requirements: 6+ years. SQL, dbt, BigQuery, Looker, Airflow. " * 5)


def add(ctx, company="Acme", title="Analytics Engineer", jd=GOOD_JD, location="Bangalore"):
    job_id, _ = upsert_job(ctx.conn, JobPosting(company=company, title=title, source="manual",
                                                location=location, description=jd))
    return job_id


@pytest.fixture
def sctx(persona_home):
    c = load_ctx()
    yield c
    c.conn.close()


def status(ctx, job_id):
    return ctx.conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


def items_of(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_out(in_path, items, kind="score.out"):
    out = seat.out_path_for(in_path)
    out.write_text(json.dumps({"kind": kind, "version": 1, "items": items}), encoding="utf-8")
    return out


def rubric(job_id, score=0.9, evidence=("w_northwind_b2",), requirement="SQL and dbt"):
    return {"job_id": job_id, "must_haves_matched": [{"requirement": requirement,
                                                      "evidence": list(evidence)}],
            "must_haves_missing": [], "nice_to_haves": [], "score": score, "summary": "ok"}


def test_prepare_hands_over_only_survivors(sctx):
    good = add(sctx)
    blocked = add(sctx, company="Blocked Corp")
    weak = add(sctx, company="Weak", title="ML Engineer",
               jd="Requirements: 6+ years PyTorch, TensorFlow, Kubernetes, MLflow. " * 5)
    path = seat.prepare(sctx)
    data = items_of(path)
    assert data["kind"] == "score.in" and data["seat"] == "screener"
    assert [i["job_id"] for i in data["items"]] == [good]
    assert status(sctx, good) == "screening"
    assert status(sctx, blocked) == "archived" and status(sctx, weak) == "archived"
    item = data["items"][0]
    assert item["company"] == "Acme" and "SQL" in item["jd"]
    assert {"matched", "equivalent", "missing"} <= set(item["keyword_hint"])
    assert "sql" in item["keyword_hint"]["matched"]
    assert data["threshold"] == 0.6 and "must_haves_matched" in data["rubric_schema"]
    assert "SKILLS (key | name | level | evidence)" in data["profile_slice"]
    assert "score submit --file" in data["instructions"]
    assert str(seat.out_path_for(path)) in data["instructions"]


def test_second_prepare_does_not_repeat_jobs_and_limit_applies(sctx):
    ids = [add(sctx, company=f"Co{i}") for i in range(3)]
    first = items_of(seat.prepare(sctx, limit=2))
    assert [i["job_id"] for i in first["items"]] == ids[:2]
    second = items_of(seat.prepare(sctx, limit=2))
    assert [i["job_id"] for i in second["items"]] == ids[2:]
    assert items_of(seat.prepare(sctx))["items"] == []


def test_prepare_skips_jobs_without_jd(sctx):
    with sctx.conn:
        sctx.conn.execute("INSERT INTO jobs(dedupe_key, company, title, source, status)"
                          " VALUES ('x','Nojd','T','manual','needs_jd')")
    assert items_of(seat.prepare(sctx))["items"] == []


def test_submit_threshold_decides_fit_or_archived(sctx):
    a, b = add(sctx, company="A"), add(sctx, company="B")
    path = seat.prepare(sctx)
    out = write_out(path, [rubric(a, 0.9), rubric(b, 0.3)])
    summary = seat.submit(sctx, out)
    assert summary.ok and summary.counts() == {"fit": 1, "archived": 1}
    assert status(sctx, a) == "fit" and status(sctx, b) == "archived"
    assert summary.path.name.endswith("-score.result.json") and summary.path.parent == out.parent
    row = sctx.conn.execute("SELECT * FROM fit_scores WHERE job_id=? AND stage='rubric'",
                            (a,)).fetchone()
    assert row["score"] == 0.9 and row["model"] == "seat:manual"


def test_submit_records_the_seat_name(sctx, monkeypatch):
    job = add(sctx)
    monkeypatch.setenv("JH_SEAT", "screener")
    out = write_out(seat.prepare(sctx), [rubric(job)])
    seat.submit(sctx, out)
    row = sctx.conn.execute("SELECT model FROM fit_scores WHERE job_id=? AND stage='rubric'",
                            (job,)).fetchone()
    assert row[0] == "seat:screener"


def test_submit_invented_evidence_demotes_the_match_and_scales_the_score(sctx):
    job = add(sctx)
    item = rubric(job, 0.9)
    item["must_haves_matched"].append({"requirement": "Kafka", "evidence": ["w_fake_b9"]})
    out = write_out(seat.prepare(sctx), [item])
    summary = seat.submit(sctx, out)
    row = sctx.conn.execute("SELECT * FROM fit_scores WHERE job_id=? AND stage='rubric'",
                            (job,)).fetchone()
    assert row["score"] == pytest.approx(0.45)          # 0.9 scaled by 1 valid of 2
    assert status(sctx, job) == "archived"              # 0.45 < threshold 0.6
    assert "Kafka" in row["missing_json"] and "w_fake_b9" in " ".join(summary.items[0]["notes"])


def test_job_not_in_screening_or_unknown_is_a_failed_item(sctx):
    job = add(sctx)                                      # still 'new': never prepared
    path = seatio.write_in("screener", "score", [], "")
    out = write_out(path, [rubric(job), rubric(9999), "not an object"])
    summary = seat.submit(sctx, out)
    assert not summary.ok and [i["ok"] for i in summary.items] == [False, False, False]
    assert "not 'screening'" in summary.items[0]["errors"][0]
    assert "no job 9999" in summary.items[1]["errors"][0]
    assert status(sctx, job) == "new"


def test_wrong_kind_is_rejected_before_anything_changes(sctx):
    job = add(sctx)
    path = seat.prepare(sctx)
    out = write_out(path, [rubric(job)], kind="tailor.out")
    with pytest.raises(seatio.ContractError, match="score.out"):
        seat.submit(sctx, out)
    assert status(sctx, job) == "screening"


def test_release_resets_stuck_claims(sctx):
    a, b = add(sctx, company="A"), add(sctx, company="B")
    seat.prepare(sctx)
    assert seat.release(sctx.conn, a) == 1
    assert status(sctx, a) == "new" and status(sctx, b) == "screening"
    assert seat.release(sctx.conn) == 1 and status(sctx, b) == "new"


def test_cli_prepare_submit_release_and_exit_codes(sctx, persona_home):
    runner = CliRunner()
    job = add(sctx)
    res = runner.invoke(app, ["score", "prepare", "--limit", "5"])
    assert res.exit_code == 0 and "1 job(s) for the screener" in res.output, res.output
    in_path = max((persona_home / "data" / "rig-work" / "screener").glob("*-score.in.json"))
    out = write_out(in_path, [rubric(job, 0.9)])
    res = runner.invoke(app, ["score", "submit", "--file", str(out)])
    assert res.exit_code == 0 and f"job {job}: fit" in res.output, res.output
    # a failed item gives exit code 1
    bad = write_out(in_path, [rubric(job, 0.9)])
    res = runner.invoke(app, ["score", "submit", "--file", str(bad)])
    assert res.exit_code == 1 and "FAILED" in res.output
    # release needs --job or --all
    assert runner.invoke(app, ["score", "release"]).exit_code != 0
    assert "released 0" in runner.invoke(app, ["score", "release", "--all"]).output


def test_direct_score_command_still_works(sctx, persona_home):
    job = add(sctx)
    res = CliRunner().invoke(app, ["score"])
    assert res.exit_code == 0 and "fit: 1" in res.output, res.output
    assert status(sctx, job) == "fit"
    res = CliRunner().invoke(app, ["score", "--job", str(job), "--rescore"])
    assert res.exit_code == 0
