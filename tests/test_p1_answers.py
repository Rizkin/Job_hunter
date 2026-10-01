from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from jobhunter import seatio
from jobhunter.apply import seat
from jobhunter.apply.answers import FieldInfo, Resolver, answer_key
from jobhunter.cli import app
from jobhunter.config import load_answers

JD = "Requirements: 6+ years. SQL, dbt, BigQuery, Looker, Airflow. " * 4
STAKEHOLDER = "Describe a time you disagreed with a stakeholder. *"
CLEARANCE = "Security clearance level *"
UNKNOWN = [
    {"label": STAKEHOLDER, "type": "textarea", "options": [], "required": True},
    {"label": CLEARANCE, "type": "text", "options": [], "required": True},
    {"label": "Cover letter", "type": "file", "options": [], "required": False},
    {"label": "I agree to the privacy policy", "type": "checkbox", "options": [],
     "required": True},
]
STD_KEY = "std:why_this_role"


def make_job(ctx, ats="greenhouse", status="answers_pending", unknown=None, dry=True,
             company="Acme"):
    with ctx.conn:
        cur = ctx.conn.execute(
            "INSERT INTO jobs(dedupe_key, company, title, source, ats, status, description,"
            " apply_url) VALUES (?,?,?,?,?,?,?,?)",
            (f"k-{company}-{ats}", company, "Senior Analytics Engineer", "manual", ats, status,
             JD, "https://example.test/job"))
        job_id = cur.lastrowid
        if dry:
            ctx.conn.execute("INSERT INTO applications(job_id, ats, mode, status,"
                             " unknown_fields_json) VALUES (?,?,?,?,?)",
                             (job_id, ats, "dry_run", "human", json.dumps(unknown or [])))
    return job_id


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_out(in_path, items, kind="answers.out"):
    out = seat.out_path_for(in_path)
    out.write_text(json.dumps({"kind": kind, "version": 1, "items": items}), encoding="utf-8")
    return out


def ans(key, text="I worked it out with the stakeholder and we shipped.", conf=0.9, facts=()):
    return {"key": key, "answer": text, "confidence": conf, "fact_ids": list(facts)}


def status(ctx, job_id):
    return ctx.conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


def test_form_job_without_a_dry_run_gets_the_command(ctx):
    job = make_job(ctx, dry=False)
    path = seat.prepare(ctx)
    (item,) = read(path)["items"]
    assert item["needs_dry_run"] is True and item["questions"] == [] and item["channel"] == "form"
    assert item["command"] == f"uv run jh apply run --job {job} --dry-run --headless"
    assert status(ctx, job) == "answers_pending"
    summary = seat.submit(ctx, write_out(path, [{"job_id": job, "answers": []}]))
    assert not summary.ok and "no dry run" in summary.items[0]["errors"][0]


def test_questions_come_from_stored_unknown_fields_and_null_standard_answers(ctx):
    job = make_job(ctx, unknown=UNKNOWN)
    data = read(seat.prepare(ctx))
    (item,) = data["items"]
    qs = {q["key"]: q for q in item["questions"]}
    assert set(qs) == {answer_key(STAKEHOLDER), answer_key(CLEARANCE), STD_KEY}
    assert qs[answer_key(STAKEHOLDER)]["required"] is True
    assert qs[answer_key(STAKEHOLDER)]["type"] == "textarea"
    assert qs[STD_KEY]["required"] is False
    assert "std:why_leaving_current_role" not in qs          # already has a value: code answers it
    assert item["job_id"] == job and item["needs_dry_run"] is False
    assert any(f["id"] == "s_years" for f in item["facts"])
    assert 1 <= sum(1 for f in item["facts"] if f["id"].startswith("w_")) <= 8
    assert item["logistics"] == {"notice_period_days": 0, "relocate": True,
                                 "work_authorization_india": "Indian citizen; no sponsorship"
                                                             " needed"}
    assert "answers submit --file" in data["instructions"]


def test_portal_job_gets_only_standard_questions(ctx):
    job = make_job(ctx, ats=None, dry=False, company="Portal Co")
    (item,) = read(seat.prepare(ctx))["items"]
    assert item["job_id"] == job and item["channel"] == "portal"
    assert [q["key"] for q in item["questions"]] == [STD_KEY]


def test_a_job_with_nothing_to_draft_goes_straight_to_ready(ctx):
    job = make_job(ctx)                                   # clean dry run, no unknown fields
    with ctx.conn:
        ctx.conn.execute("INSERT INTO drafted_answers(job_id, key, label, answer, confidence)"
                         " VALUES (?,?,?,?,?)", (job, STD_KEY, "Why this role?", "x", 0.9))
    data = read(seat.prepare(ctx))
    assert data["items"] == [] and data["auto_ready"] == [job]
    assert status(ctx, job) == "ready"


def test_limit_and_other_statuses(ctx):
    ids = [make_job(ctx, unknown=UNKNOWN, company=f"Co{i}") for i in range(3)]
    make_job(ctx, status="fit", company="Other")
    assert [i["job_id"] for i in read(seat.prepare(ctx, limit=2))["items"]] == ids[:2]


def test_answers_with_invented_facts_are_rejected(ctx):
    job = make_job(ctx, unknown=UNKNOWN)
    key = answer_key(STAKEHOLDER)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [{"job_id": job, "answers": [
        ans(key, "I led 500 analysts across three continents."),
        ans(answer_key(CLEARANCE), "Cleared, using Kafka and Spark daily."),
        ans(STD_KEY, "I built governed BI used by 300+ people on Looker and BigQuery.",
            facts=["s_bi"]),
        ans("q:made up", "x"), ans("q:empty", " ")]}]))
    item = summary.items[0]
    assert item["ok"] and item["stored"] == [STD_KEY]
    assert "numbers not in the profile" in " ".join(item["rejected"][key])
    assert "tools not in the profile" in " ".join(item["rejected"][answer_key(CLEARANCE)])
    assert item["rejected"]["q:made up"] == ["not a question of this job"]
    rows = ctx.conn.execute("SELECT key FROM drafted_answers WHERE job_id=?", (job,)).fetchall()
    assert [r[0] for r in rows] == [STD_KEY]


def test_numbers_from_the_users_logistics_are_allowed(ctx):
    job = make_job(ctx, unknown=UNKNOWN)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [{"job_id": job, "answers": [
        ans(STD_KEY, "I can join immediately, and I have 10 years of experience.")]}]))
    assert summary.items[0]["stored"] == [STD_KEY]


def test_a_required_question_without_a_confident_answer_goes_to_the_human_queue(ctx):
    job = make_job(ctx, unknown=UNKNOWN)
    summary = seat.submit(ctx, write_out(seat.prepare(ctx), [{"job_id": job, "answers": [
        ans(answer_key(STAKEHOLDER), conf=0.3), ans(STD_KEY)]}]))
    item = summary.items[0]
    assert item["ok"] and item["status"] == "human" and len(item["unanswered"]) == 2
    assert status(ctx, job) == "human"
    hq = ctx.conn.execute("SELECT * FROM human_queue WHERE reason='low_confidence'").fetchone()
    assert hq and "Describe a time" in hq["detail"] and "Security clearance" in hq["detail"]


def test_all_required_answered_goes_to_ready_and_resolves_the_dry_run_human_items(ctx):
    from jobhunter import db

    job = make_job(ctx, unknown=UNKNOWN)
    db.add_human_item(ctx.conn, job, "unknown_field", "from the dry run")
    path = seat.prepare(ctx)
    summary = seat.submit(ctx, write_out(path, [{"job_id": job, "answers": [
        ans(answer_key(STAKEHOLDER)), ans(answer_key(CLEARANCE), "None", 0.8), ans(STD_KEY)]}]))
    item = summary.items[0]
    assert item["ok"] and item["status"] == "ready" and len(item["stored"]) == 3
    assert status(ctx, job) == "ready"
    assert ctx.conn.execute("SELECT status FROM human_queue WHERE reason='unknown_field'"
                            ).fetchone()[0] == "done"
    row = ctx.conn.execute("SELECT * FROM drafted_answers WHERE key=?",
                           (answer_key(STAKEHOLDER),)).fetchone()
    assert row["label"] == STAKEHOLDER and row["confidence"] == 0.9 and row["seat"] == "seat:manual"


def test_resolver_uses_drafted_answers(ctx):
    job = make_job(ctx, unknown=UNKNOWN)
    seat.submit(ctx, write_out(seat.prepare(ctx), [{"job_id": job, "answers": [
        ans(answer_key(STAKEHOLDER), "We aligned on data and shipped.", 0.85),
        ans(answer_key(CLEARANCE), "None", 0.8), ans(STD_KEY, "Looker and BigQuery fit me.", 0.9)]}]))

    def resolver(job_id):
        return Resolver(ctx.profile, load_answers(), ctx.vocab, None, None, "T", "C", job_id,
                        0.7, conn=ctx.conn)

    got = resolver(job).resolve(FieldInfo(0, "textarea", "textarea", "q", STAKEHOLDER, True))
    assert got.value == "We aligned on data and shipped." and got.source == "drafted_answers"
    assert got.confidence == 0.85
    text = resolver(job).resolve(FieldInfo(1, "input", "text", "c", CLEARANCE, True))
    assert text.value == "None"
    std = resolver(job).resolve(FieldInfo(2, "textarea", "textarea", "w", "Why this role?", False))
    assert std.value == "Looker and BigQuery fit me." and std.source == "drafted_answers"
    # a value in answers.yaml still wins over a draft for the same standard question
    given = resolver(job).resolve(FieldInfo(3, "textarea", "textarea", "x",
                                            "Why are you leaving your current role?", False))
    assert given.source == "standard_answer"
    # drafts are per job
    assert resolver(job + 100).resolve(
        FieldInfo(0, "textarea", "textarea", "q", STAKEHOLDER, True)) is None


def test_resolver_fits_a_drafted_answer_to_a_select(ctx):
    job = make_job(ctx, unknown=[{"label": "Preferred team *", "type": "select-one",
                                  "options": ["Data", "Platform"], "required": True}])
    key = answer_key("Preferred team *")
    path = seat.prepare(ctx)
    bad = seat.submit(ctx, write_out(path, [{"job_id": job, "answers": [ans(key, "Analytics")]}]))
    assert "one of the options" in " ".join(bad.items[0]["rejected"][key])
    assert status(ctx, job) == "human"                    # required question still unanswered
    with ctx.conn:                                        # a human sends it back to the seat
        ctx.conn.execute("UPDATE jobs SET status='answers_pending' WHERE id=?", (job,))
    seat.submit(ctx, write_out(path, [{"job_id": job, "answers": [ans(key, "Data")]}]))
    r = Resolver(ctx.profile, load_answers(), ctx.vocab, None, None, "T", "C", job, 0.7,
                 conn=ctx.conn)
    got = r.resolve(FieldInfo(0, "select", "select-one", "t", "Preferred team *", True,
                              ["Please select", "Data", "Platform"]))
    assert got.value == "Data" and got.source == "drafted_answers"


def test_wrong_kind_and_wrong_status(ctx):
    job = make_job(ctx, unknown=UNKNOWN)
    path = seat.prepare(ctx)
    with pytest.raises(seatio.ContractError, match="answers.out"):
        seat.submit(ctx, write_out(path, [], kind="score.out"))
    other = make_job(ctx, status="ready", company="Done")
    summary = seat.submit(ctx, write_out(path, [{"job_id": other, "answers": []}, {"job_id": 999},
                                                "x"]))
    assert [i["ok"] for i in summary.items] == [False, False, False]
    assert "not 'answers_pending'" in summary.items[0]["errors"][0]
    assert status(ctx, job) == "answers_pending"


def test_cli_prepare_and_submit(ctx, persona_home):
    runner = CliRunner()
    job = make_job(ctx, unknown=UNKNOWN)
    res = runner.invoke(app, ["answers", "prepare"])
    assert res.exit_code == 0 and "1 job(s) for the answers seat" in res.output, res.output
    in_path = max((persona_home / "data" / "rig-work" / "answers").glob("*-answers.in.json"))
    out = write_out(in_path, [{"job_id": job, "answers": [
        ans(answer_key(STAKEHOLDER)), ans(answer_key(CLEARANCE), "None"), ans(STD_KEY)]}])
    res = runner.invoke(app, ["answers", "submit", "--file", str(out)])
    assert res.exit_code == 0 and f"job {job}: ready (3 answer(s) stored)" in res.output, res.output
    assert runner.invoke(app, ["answers", "submit", "--file", str(out)]).exit_code == 1
