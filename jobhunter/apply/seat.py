"""Answers seat: `jh answers prepare | submit` (IMPLEMENTATION-PLAN.md section A).

The questions come from two places: the form questions a dry run could not answer
(`applications.unknown_fields_json`, written by `jh apply run --dry-run --headless`) and the
null entries of `standard_answers` in answers.yaml. The seat drafts answers from profile facts
only; submit fact-checks every answer (numbers and tools must come from the profile), stores
the good ones in `drafted_answers` (the apply Resolver reads them) and moves the job to
`ready`, or to the human queue when a required question has no confident answer.
Logistics (notice period, CTC, relocation...) are never drafted by a seat: code answers them.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from jobhunter import db, seatio
from jobhunter.apply.adapters import ADAPTERS
from jobhunter.apply.answers import answer_key
from jobhunter.config import load_answers
from jobhunter.context import Ctx
from jobhunter.fit.jd import split_skills
from jobhunter.logging import get_logger, log_context, stage
from jobhunter.models import Answers, is_todo
from jobhunter.tailor.content import numbers_with_units
from jobhunter.tailor.verify import profile_mentions, profile_number_units

log = get_logger("apply")

SEAT = "answers"
KIND = "answers"
MAX_ANSWER_CHARS = 1500
SKIPPED_TYPES = ("file", "checkbox", "hidden")

INSTRUCTIONS = (
    "Answer each question in `questions` using ONLY `facts` and `logistics`: first person, 1-4"
    " sentences (max 120 words), no number, tool, employer or claim that is not in the facts."
    " For select/radio questions answer with exactly one of `options`. confidence is your honest"
    " 0.0-1.0; if the facts do not support an answer, say so briefly and give a low confidence."
    " fact_ids lists the facts you used. Never state salary figures. If an item has"
    " needs_dry_run, run its `command` first and then `uv run jh answers prepare` again.")


def out_path_for(in_path: Path) -> Path:
    return in_path.with_name(in_path.name.replace(".in.json", ".out.json"))


def channel_of(job: sqlite3.Row) -> str:
    return "form" if job["ats"] in ADAPTERS else "portal"


def dry_run_row(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM applications WHERE job_id=? AND mode='dry_run'"
                        " ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()


def questions_for(ctx: Ctx, job: sqlite3.Row, answers: Answers,
                  include_answered: bool = False) -> list[dict[str, Any]]:
    """Questions a seat may draft for a job: unanswered form fields from the stored dry run
    (required as the form says) + standard answers that are still null (optional)."""
    job_id = int(job["id"])
    done = {r["key"] for r in ctx.conn.execute("SELECT key FROM drafted_answers WHERE job_id=?",
                                               (job_id,))}
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(q: dict[str, Any]) -> None:
        if q["key"] in seen or (q["key"] in done and not include_answered):
            return
        seen.add(q["key"])
        out.append(q)

    row = dry_run_row(ctx.conn, job_id) if channel_of(job) == "form" else None
    for f in json.loads(row["unknown_fields_json"] or "[]") if row else []:
        if f.get("type") in SKIPPED_TYPES or not f.get("label"):
            continue
        add({"key": answer_key(f["label"]), "label": f["label"], "type": f.get("type", "text"),
             "options": f.get("options") or [], "required": bool(f.get("required"))})
    for key, value in (answers.standard_answers or {}).items():
        if value is None or is_todo(value):
            add({"key": f"std:{key}", "label": key.replace("_", " ").capitalize() + "?",
                 "type": "textarea", "options": [], "required": False})
    return out


def facts_for(ctx: Ctx, job: sqlite3.Row) -> list[dict[str, str]]:
    """Summary facts + the 8 profile bullets that overlap most with the JD's skills."""
    jd = split_skills(f"{job['title']}\n{job['description'] or ''}", ctx.vocab)
    wanted = set(jd.must) | set(jd.nice)
    bullets = sorted(ctx.profile.bullet_map().values(),
                     key=lambda b: -len(wanted & set(b.skills)))[:8]
    return ([{"id": f.id, "text": f.text} for f in ctx.profile.summary_facts]
            + [{"id": b.id, "text": b.text} for b in bullets])


def prepare(ctx: Ctx, limit: int = 5, out: Path | None = None,
            answers: Answers | None = None) -> Path:
    answers = answers or load_answers()
    items: list[dict[str, Any]] = []
    auto_ready: list[int] = []
    with stage("answers", conn=ctx.conn) as st:
        jobs = ctx.conn.execute("SELECT * FROM jobs WHERE status='answers_pending' ORDER BY id"
                                ).fetchall()
        for job in jobs:
            job_id = int(job["id"])
            with log_context(job_id=job_id, company=job["company"]):
                channel = channel_of(job)
                needs_dry_run = channel == "form" and dry_run_row(ctx.conn, job_id) is None
                questions = [] if needs_dry_run else questions_for(ctx, job, answers)
                if not needs_dry_run and not questions:
                    db.set_job_status(ctx.conn, job_id, "ready")      # nothing for a seat to do
                    auto_ready.append(job_id)
                    continue
                if len(items) >= limit:
                    continue
                item: dict[str, Any] = {
                    "job_id": job_id, "title": job["title"], "company": job["company"],
                    "channel": channel, "needs_dry_run": needs_dry_run, "questions": questions,
                    "facts": [], "logistics": {}}
                if needs_dry_run:
                    item["command"] = f"uv run jh apply run --job {job_id} --dry-run --headless"
                else:
                    item["facts"] = facts_for(ctx, job)
                    item["logistics"] = {
                        "notice_period_days": answers.notice_period_days,
                        "relocate": answers.willing_to_relocate_within_india,
                        "work_authorization_india": (answers.work_authorization or {}).get("india")}
                items.append(item)
        st.set("prepared", count=len(items), auto_ready=len(auto_ready))
    in_path = seatio.write_in(SEAT, KIND, items, "", out=out, extra={"auto_ready": auto_ready})
    answer = out_path_for(in_path)
    seatio.set_instructions(in_path, (
        f"{INSTRUCTIONS} Answer with {{\"kind\": \"answers.out\", \"version\": 1, \"items\": [one"
        " object per job: job_id, answers[{key, answer, confidence, fact_ids}]]}"
        f" in {answer}, then run: uv run jh answers submit --file {answer}"))
    log.info("answers.in written: %d job(s) for the answers seat, %d went straight to ready: %s",
             len(items), len(auto_ready), in_path)
    return in_path


def check_answer(ctx: Ctx, text: str, answers: Answers) -> list[str]:
    """Why a drafted answer is unacceptable (empty list = fine): too long, a number that is not
    in the profile (or the user's notice period / experience), or a tool the profile lacks."""
    problems: list[str] = []
    if len(text) > MAX_ANSWER_CHARS:
        problems.append("too long")
    allowed_values = {str(v).rstrip("0").rstrip(".") if "." in str(v) else str(v)
                      for v in (answers.notice_period_days, answers.total_experience_years)
                      if isinstance(v, int | float) and not isinstance(v, bool)}
    extra = {(n, u) for n, u in numbers_with_units(text) - profile_number_units(ctx.profile)
             if n not in allowed_values}
    if extra:
        problems.append("numbers not in the profile: " + ", ".join(
            sorted(f"{n} {u}".strip() for n, u in extra)))
    known = profile_mentions(ctx.profile, ctx.vocab)
    unknown = sorted(ctx.vocab.name(k) for k in ctx.vocab.mentions(text) if k not in known)
    if unknown:
        problems.append(f"tools not in the profile: {unknown}")
    return problems


def _clamp(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def _submit_item(ctx: Ctx, raw: Any, answers: Answers, model: str) -> dict[str, Any]:
    job_id = raw.get("job_id") if isinstance(raw, dict) else None
    res: dict[str, Any] = {"job_id": job_id, "ok": False, "status": None, "errors": []}
    if not isinstance(raw, dict) or not isinstance(job_id, int):
        res["errors"].append("item must be an object with an integer job_id")
        return res
    job = db.get_job(ctx.conn, job_id)
    if job is None:
        res["errors"].append(f"no job {job_id}")
        return res
    if job["status"] != "answers_pending":
        res["errors"].append(f"job {job_id} is '{job['status']}', not 'answers_pending'")
        return res
    if channel_of(job) == "form" and dry_run_row(ctx.conn, job_id) is None:
        res["errors"].append(f"no dry run for job {job_id} yet: uv run jh apply run --job"
                             f" {job_id} --dry-run --headless")
        return res
    known = {q["key"]: q for q in questions_for(ctx, job, answers, include_answered=True)}
    stored: list[str] = []
    rejected: dict[str, list[str]] = {}
    for entry in raw.get("answers") if isinstance(raw.get("answers"), list) else []:
        key = entry.get("key") if isinstance(entry, dict) else None
        text = entry.get("answer") if isinstance(entry, dict) else None
        if not isinstance(key, str) or key not in known:
            rejected[str(key)] = ["not a question of this job"]
            continue
        if not isinstance(text, str) or not text.strip():
            rejected[key] = ["empty answer"]
            continue
        text = " ".join(text.split())
        problems = check_answer(ctx, text, answers)
        options = known[key]["options"]
        if options and text not in options:
            problems.append("must be exactly one of the options")
        if problems:
            rejected[key] = problems
            continue
        fact_ids = [f for f in entry.get("fact_ids", []) if isinstance(f, str)] \
            if isinstance(entry.get("fact_ids"), list) else []
        with ctx.conn:
            ctx.conn.execute(
                "INSERT INTO drafted_answers(job_id, key, label, answer, confidence,"
                " fact_ids_json, seat) VALUES (?,?,?,?,?,?,?) ON CONFLICT(job_id, key) DO UPDATE"
                " SET answer=excluded.answer, confidence=excluded.confidence,"
                " label=excluded.label, fact_ids_json=excluded.fact_ids_json,"
                " seat=excluded.seat, status='draft'",
                (job_id, key, known[key]["label"], text, _clamp(entry.get("confidence")),
                 json.dumps(fact_ids), model))
        stored.append(key)
    threshold = ctx.settings.apply.answer_confidence_threshold
    have = {r["key"]: r["confidence"] for r in ctx.conn.execute(
        "SELECT key, confidence FROM drafted_answers WHERE job_id=?", (job_id,))}
    unanswered = [q["label"] for q in known.values()
                  if q["required"] and have.get(q["key"], -1.0) < threshold]
    with log_context(job_id=job_id, company=job["company"]):
        if unanswered:
            db.add_human_item(ctx.conn, job_id, "low_confidence",
                              "no confident answer for: " + "; ".join(unanswered[:5]))
            status = "human"
        else:
            for reason in ("unknown_field", "low_confidence"):
                db.resolve_human_items(ctx.conn, job_id, reason)
            status = "ready"
        db.set_job_status(ctx.conn, job_id, status)
    res.update(ok=True, status=status, stored=stored, rejected=rejected, unanswered=unanswered)
    return res


def submit(ctx: Ctx, path: Path, answers: Answers | None = None) -> seatio.SubmitSummary:
    """Fact-check and store the drafted answers; move each job to ready or human."""
    answers = answers or load_answers()
    data = seatio.read_out(path, "answers.out")
    model = f"seat:{seatio.seat_name() or 'manual'}"
    results = []
    for raw in data["items"]:
        with stage("answers", conn=ctx.conn) as st:
            res = _submit_item(ctx, raw, answers, model)
            st.set(res["status"] or "rejected", reason="; ".join(res["errors"][:2]) or None)
        results.append(res)
    return seatio.finish_submit(path, KIND, results)
