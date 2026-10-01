"""Phase 1 acceptance: the whole seat flow, offline, with scripted seats.

Four jobs go through `jh score | tailor | critic | answers prepare/submit` and `jh pack`.
Scripted "seats" read each `.in.json` and write the `.out.json` the real OpenRig seats would:
  screener = keyword scores, tailor = original wording, critic = revise once then pass,
  answers = confidence 0.9. No LLM is called: the `llm_calls` table stays empty.
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.discover import JobPosting
from jobhunter.discover.store import upsert_job
from tests.tailor.conftest import AE_JD

runner = CliRunner()

SPARK_JD = "Requirements: 6+ years. SQL, Python, Kafka, Spark, Scala. " * 4
STAKEHOLDER = "Describe a time you disagreed with a stakeholder. *"


def cli(*args: str) -> str:
    res = runner.invoke(app, list(args))
    assert res.exit_code == 0, f"jh {' '.join(args)} failed ({res.exit_code}):\n{res.output}"
    return res.output


def prepare(step: str, *extra: str) -> tuple[Path, dict]:
    """Run `jh <step> prepare`; the last output line ends with the in-file path."""
    output = cli(step, "prepare", *extra)
    path = Path(output.strip().splitlines()[-1].rsplit(": ", 1)[-1])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["kind"] == f"{step if step != 'score' else 'score'}.in" and data["instructions"]
    return path, data


def answer(in_path: Path, kind: str, items: list[dict]) -> Path:
    out = Path(str(in_path).replace(".in.json", ".out.json"))
    out.write_text(json.dumps({"kind": kind, "version": 1, "items": items}), encoding="utf-8")
    return out


# ---------------------------------------------------------------- scripted seats


def screener(data: dict) -> list[dict]:
    items = []
    for item in data["items"]:
        hint = item["keyword_hint"]
        n = len(hint["matched"]) + len(hint["equivalent"]) + len(hint["missing"])
        score = (len(hint["matched"]) + 0.5 * len(hint["equivalent"])) / n if n else 0.5
        items.append({
            "job_id": item["job_id"], "score": round(score, 2),
            "must_haves_matched": [{"requirement": k, "evidence": [f"skill:{k}"]}
                                   for k in hint["matched"]],
            "must_haves_missing": [{"requirement": k, "equivalent": hint["equivalent"].get(k)}
                                   for k in hint["missing"]],
            "nice_to_haves": [], "summary": "scripted"})
    return items


def tailor(data: dict) -> list[dict]:
    return [{"job_id": item["job_id"]} for item in data["items"]]     # original wording


def critic(data: dict) -> list[dict]:
    items = []
    for item in data["items"]:
        revise = item["round"] == 0                                  # revise once, then pass
        items.append({
            "resume_version_id": item["resume_version_id"], "alignment": 0.8, "clarity": 0.8,
            "stuffing": False, "red_flags": ["vague impact"] if revise else [],
            "revisions": [{"bullet_id": item["bullet_ids"][0], "suggestion": "sharper verb"}]
            if revise else [], "verdict": "revise" if revise else "pass"})
    return items


def answers_seat(data: dict) -> list[dict]:
    return [{"job_id": item["job_id"], "answers": [
        {"key": q["key"], "answer": "We aligned on the data and shipped on time.",
         "confidence": 0.9, "fact_ids": [item["facts"][0]["id"]]} for q in item["questions"]]}
        for item in data["items"]]


# ---------------------------------------------------------------- the test


def add(ctx, company, title, jd, **extra) -> int:
    job_id, _ = upsert_job(ctx.conn, JobPosting(company=company, title=title, source="manual",
                                                location="Bangalore", description=jd, **extra))
    return job_id


def status(ctx, job_id: int) -> str:
    return ctx.conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]


def test_whole_seat_flow_offline(ctx, persona_home):
    portal = add(ctx, "Acme", "Senior Analytics Engineer", AE_JD * 2, portal="linkedin")
    form = add(ctx, "Globex", "Senior Analytics Engineer", AE_JD * 2, ats="greenhouse",
               ats_board="globex", apply_url="https://boards.example.test/globex/jobs/1")
    blocked = add(ctx, "Blocked Corp", "Senior Analytics Engineer", AE_JD * 2)   # rules: blocked
    weak = add(ctx, "Spark Co", "Data Engineer", SPARK_JD)                       # seat: low score

    # 1. screener ---------------------------------------------------------------------
    in_path, data = prepare("score")
    assert {i["job_id"] for i in data["items"]} == {portal, form, weak}
    assert status(ctx, blocked) == "archived"                      # never reached a seat
    assert {status(ctx, j) for j in (portal, form, weak)} == {"screening"}
    cli("score", "submit", "--file", str(answer(in_path, "score.out", screener(data))))
    assert status(ctx, portal) == status(ctx, form) == "fit"
    assert status(ctx, weak) == "archived"                         # scored below the threshold

    # 2. tailor <-> critic (the critic sends each resume back once) --------------------
    for _ in range(4):
        in_path, data = prepare("tailor")
        if not data["items"]:
            break
        cli("tailor", "submit", "--file", str(answer(in_path, "tailor.out", tailor(data))))
        in_path, data = prepare("critic")
        cli("critic", "submit", "--file", str(answer(in_path, "critic.out", critic(data))))
    assert status(ctx, portal) == status(ctx, form) == "answers_pending"
    for job_id in (portal, form):
        rounds = ctx.conn.execute("SELECT revisions, critic_json, verified, sha256 FROM"
                                  " resume_versions WHERE job_id=? ORDER BY id",
                                  (job_id,)).fetchall()
        assert [r["revisions"] for r in rounds] == [0, 1] and all(r["verified"] for r in rounds)
        assert [json.loads(r["critic_json"])["verdict"] for r in rounds] == ["revise", "pass"]
        assert all(len(r["sha256"]) == 64 for r in rounds)

    # 3. answers (the form job needs a dry run first) -----------------------------------
    in_path, data = prepare("answers")
    todo = {i["job_id"]: i for i in data["items"]}
    assert todo[form]["needs_dry_run"] is True and f"--job {form} --dry-run" in todo[form]["command"]
    with ctx.conn:      # what `jh apply run --dry-run --headless` would have stored
        ctx.conn.execute(
            "INSERT INTO applications(job_id, ats, mode, status, unknown_fields_json)"
            " VALUES (?, 'greenhouse', 'dry_run', 'human', ?)",
            (form, json.dumps([{"label": STAKEHOLDER, "type": "textarea", "options": [],
                                "required": True}])))
    in_path, data = prepare("answers")
    assert {i["job_id"] for i in data["items"]} == {portal, form}
    assert not any(i["needs_dry_run"] for i in data["items"])
    cli("answers", "submit", "--file", str(answer(in_path, "answers.out", answers_seat(data))))
    assert status(ctx, portal) == status(ctx, form) == "ready"

    # 4. pack: apply pages and the index -------------------------------------------------
    cli("pack")
    index = (persona_home / "output" / "index.html").read_text(encoding="utf-8")
    assert "Ready to apply (2)" in index and "Blocked Corp" not in index and "Spark Co" not in index
    for job_id, folder in ((portal, "acme"), (form, "globex")):
        page = persona_home / "output" / f"{job_id}-{folder}" / "APPLY.html"
        assert page.exists() and "We aligned on the data" in page.read_text(encoding="utf-8")

    # nothing was asked of a model; nothing is waiting for a human --------------------------
    assert ctx.conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0
    assert ctx.conn.execute("SELECT COUNT(*) FROM human_queue WHERE status='open'"
                            ).fetchone()[0] == 0
    assert {status(ctx, blocked), status(ctx, weak)} == {"archived"}
    results = list((persona_home / "data" / "rig-work").glob("*/*.result.json"))
    assert len(results) == 6                                       # 1 score, 2+2 tailor/critic, 1 answers
    assert "ready" in cli("status")
