"""Critic seat: `jh critic prepare | submit` (IMPLEMENTATION-PLAN.md section A).

prepare hands the seat the latest verified resume of every `critic_pending` job. submit
turns the seat's verdict into a job status: pass -> `answers_pending`; revise -> back to
`tailoring` (the tailor seat gets the feedback) until `tailor.max_critic_revisions` rounds
are used, then the human queue. Prepare does not claim jobs, so running it twice hands out
the same jobs; submit only accepts a verdict for the job's current resume version.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from jobhunter import db, seatio
from jobhunter.context import Ctx
from jobhunter.critic import parse_verdict
from jobhunter.logging import get_logger, log_context, stage
from jobhunter.tailor.content import TailoredResume, resume_text

log = get_logger("critic")

SEAT = "critic"
KIND = "critic"

INSTRUCTIONS = (
    "For each item judge the resume against the JD: alignment and clarity (0.0-1.0), keyword"
    " stuffing (same tool repeated, tool lists inside bullets), and red flags (vague claims,"
    " inconsistent dates, buzzwords). Never ask for skills or facts the resume does not"
    " contain. verdict is \"pass\" or \"revise\"; for \"revise\" give revisions[{bullet_id,"
    " suggestion}] using only ids from bullet_ids. Be strict and brief.")


def out_path_for(in_path: Path) -> Path:
    return in_path.with_name(in_path.name.replace(".in.json", ".out.json"))


def _latest_version(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY id DESC LIMIT 1",
                        (job_id,)).fetchone()


def prepare(ctx: Ctx, limit: int = 5, out: Path | None = None) -> Path:
    items: list[dict[str, Any]] = []
    with stage("critic", conn=ctx.conn) as st:
        jobs = ctx.conn.execute("SELECT * FROM jobs WHERE status='critic_pending' ORDER BY id"
                                ).fetchall()
        for job in jobs:
            if len(items) >= limit:
                break
            version = _latest_version(ctx.conn, int(job["id"]))
            if version is None or not version["verified"] or not version["content_json"]:
                continue
            content = TailoredResume.from_json(version["content_json"])
            items.append({
                "resume_version_id": int(version["id"]), "job_id": int(job["id"]),
                "title": job["title"], "company": job["company"],
                "jd": (job["description"] or "")[:5000],
                "resume_text": resume_text(content, ctx.raw_profile, ctx.vocab.name,
                                           include_protected=True)[:6000],
                "bullet_ids": [b.id for b in content.all_bullets()],
                "round": int(version["revisions"]),
                "max_rounds": ctx.settings.tailor.max_critic_revisions,
            })
        st.set("prepared", count=len(items))
    in_path = seatio.write_in(SEAT, KIND, items, "", out=out)
    answer = out_path_for(in_path)
    seatio.set_instructions(in_path, (
        f"{INSTRUCTIONS} Answer with {{\"kind\": \"critic.out\", \"version\": 1, \"items\": [one"
        " object per resume: resume_version_id, alignment, clarity, stuffing, red_flags[],"
        f" revisions[{{bullet_id, suggestion}}], verdict]}} in {answer}, then run:"
        f" uv run jh critic submit --file {answer}"))
    log.info("critic.in written: %d resume(s) for the critic: %s", len(items), in_path)
    return in_path


def _submit_item(ctx: Ctx, raw: Any, model: str) -> dict[str, Any]:
    version_id = raw.get("resume_version_id") if isinstance(raw, dict) else None
    res: dict[str, Any] = {"job_id": None, "resume_version_id": version_id, "ok": False,
                           "status": None, "errors": []}
    if not isinstance(raw, dict) or not isinstance(version_id, int):
        res["errors"].append("item must be an object with an integer resume_version_id")
        return res
    version = ctx.conn.execute("SELECT * FROM resume_versions WHERE id=?",
                               (version_id,)).fetchone()
    if version is None:
        res["errors"].append(f"no resume version {version_id}")
        return res
    job_id = int(version["job_id"])
    res["job_id"] = job_id
    job = db.get_job(ctx.conn, job_id)
    latest = _latest_version(ctx.conn, job_id)
    if job is None or job["status"] != "critic_pending":
        res["errors"].append(f"job {job_id} is '{job['status'] if job else '?'}', not"
                             " 'critic_pending'")
        return res
    if latest is None or int(latest["id"]) != version_id:
        res["errors"].append(f"resume version {version_id} is not job {job_id}'s latest")
        return res
    if str(raw.get("verdict", "")).lower() not in ("pass", "revise"):
        res["errors"].append("verdict must be \"pass\" or \"revise\"")
        return res
    content = TailoredResume.from_json(version["content_json"])
    verdict = parse_verdict(raw, {b.id for b in content.all_bullets()}, model)
    round_ = int(version["revisions"])
    with ctx.conn:
        ctx.conn.execute("UPDATE resume_versions SET critic_json=? WHERE id=?",
                         (json.dumps(verdict.to_json()), version_id))
    with log_context(job_id=job_id, company=job["company"]):
        if verdict.verdict == "pass":
            status = "answers_pending"
        elif round_ < ctx.settings.tailor.max_critic_revisions:
            status = "tailoring"
            from jobhunter.tailor.seat import state_path

            state_path(job_id).unlink(missing_ok=True)   # not claimed: tailor prepare takes it
        else:
            status = "human"
            detail = "; ".join(verdict.red_flags[:3]) or "critic asked for more revisions"
            db.add_human_item(ctx.conn, job_id, "critic", f"resume v{version_id}: {detail}")
        db.set_job_status(ctx.conn, job_id, status)
    res.update(ok=True, status=status, verdict=verdict.verdict, round=round_,
               dropped_revision_ids=sorted(
                   {str(r.get("bullet_id")) for r in raw.get("revisions") or []
                    if isinstance(r, dict)} - {r["bullet_id"] for r in verdict.revisions}))
    return res


def submit(ctx: Ctx, path: Path) -> seatio.SubmitSummary:
    """Record every verdict in a critic.out file and move the jobs on."""
    data = seatio.read_out(path, "critic.out")
    model = f"seat:{seatio.seat_name() or 'manual'}"
    results = []
    for raw in data["items"]:
        with stage("critic", conn=ctx.conn) as st:
            res = _submit_item(ctx, raw, model)
            st.set(res["status"] or "rejected", reason="; ".join(res["errors"][:2]) or None)
        results.append(res)
    return seatio.finish_submit(path, KIND, results)
