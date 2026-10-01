"""Tailor seat: `jh tailor prepare | submit | release` (IMPLEMENTATION-PLAN.md section A).

prepare does the deterministic selection in code and hands the seat only the wording work:
which bullets to reword (and which tools each may name), the summary, the skill order and
the bullets the keyword limit cut. submit checks every word the seat wrote with the same
verifier the direct path uses, renders DOCX + PDF, verifies the files and records the
resume version. The seat cannot add a tool, number or claim: those rewrites are dropped.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from jobhunter import db, seatio
from jobhunter.context import Ctx
from jobhunter.logging import get_logger, log_context, stage
from jobhunter.tailor import pipeline as tp
from jobhunter.tailor.content import TailoredResume, numbers_in

log = get_logger("tailor")

SEAT = "tailor"
KIND = "tailor"

INSTRUCTIONS = (
    "For each item, reword ONLY the listed bullets so they fit the JD focus. Hard rules: keep"
    " every number exactly; name only tools from that bullet's allowed_tools and no tool more"
    " than once; add no claim, employer or project; at most 30 words, past tense, strong verb."
    " If critic_feedback is set, fix exactly what it says. `overflow` bullets were cut only by"
    " the keyword limit: reword each WITHOUT naming the tools in avoid_tools. Also write a 1-2"
    " sentence `summary` from summary_facts only, and `skill_order` using only skill_keys."
    " Every field except job_id is optional; omit what you cannot do honestly.")


def state_dir() -> Path:
    path = seatio.work_dir(SEAT) / "state"
    path.mkdir(parents=True, exist_ok=True)
    return path


def state_path(job_id: int) -> Path:
    return state_dir() / f"{job_id}.json"


def out_path_for(in_path: Path) -> Path:
    return in_path.with_name(in_path.name.replace(".in.json", ".out.json"))


def latest_version(conn: sqlite3.Connection, job_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY id DESC LIMIT 1",
                        (job_id,)).fetchone()


def revision_round(version: sqlite3.Row | None) -> tuple[int, dict[str, Any] | None]:
    """(round, critic feedback). Round 0 = first pass. If the job's latest version was sent
    back by the critic, the round is that version's `revisions` + 1 and the feedback is the
    critic's red flags and per-bullet suggestions."""
    if version is None or not version["critic_json"]:
        return 0, None
    critic = json.loads(version["critic_json"])
    if critic.get("verdict") != "revise":
        return 0, None
    return int(version["revisions"]) + 1, {"red_flags": critic.get("red_flags", []),
                                           "revisions": critic.get("revisions", [])}


def _candidates(conn: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    """Critic revisions first (status 'tailoring' with no state file = not claimed yet),
    then jobs in 'fit', oldest first."""
    revisions = [r for r in conn.execute(
        "SELECT * FROM jobs WHERE status='tailoring' ORDER BY id") if not state_path(r["id"]).exists()]
    fits = conn.execute("SELECT * FROM jobs WHERE status='fit' ORDER BY id").fetchall()
    return (revisions + list(fits))[:limit]


def _item(ctx: Ctx, job: sqlite3.Row, content: TailoredResume, round_: int,
          feedback: dict[str, Any] | None, missing: list[str]) -> dict[str, Any]:
    vocab, sources = ctx.vocab, ctx.profile.bullet_map()
    current = {b.id: b.text for b in content.all_bullets()}
    if round_ == 0:
        ids = missing
    else:
        asked = [r["bullet_id"] for r in (feedback or {}).get("revisions", [])
                 if r.get("bullet_id") in current]
        ids = asked or list(current)
    bullets = []
    for bid in ids:
        src = sources[bid]
        tools = {vocab.name(k) for k in src.skills} | {vocab.name(k) for k in
                                                       vocab.mentions(src.text)}
        bullets.append({"id": bid, "text": current[bid], "allowed_tools": sorted(tools),
                        "numbers": sorted(numbers_in(src.text))})
    avoid = tp.overflow_pressure(ctx, content) if content.overflow else []
    overflow = [{"id": bid, "text": sources[bid].text, "avoid_tools": avoid}
                for bid in content.overflow[:6]] if avoid else []
    facts = ctx.profile.fact_map()
    summary_facts = [{"id": i, "text": facts[i].text} for i in content.summary_fact_ids] or \
        [{"id": f.id, "text": f.text} for f in ctx.profile.summary_facts[:3]]
    return {
        "job_id": int(job["id"]), "title": job["title"], "company": job["company"],
        "cached": round_ == 0 and not missing,
        "focus": [vocab.name(k) for k in content.allowed_skill_keys[:10]],
        "keyword_limit": ctx.settings.tailor.max_keyword_repeats, "round": round_,
        "critic_feedback": feedback, "bullets": bullets, "overflow": overflow,
        "summary_facts": summary_facts, "current_summary": content.summary_text,
        "skill_keys": content.skill_keys(),
    }


def prepare(ctx: Ctx, limit: int = 5, out: Path | None = None) -> Path:
    """Claim up to `limit` jobs (status 'tailoring'), save their plan, write tailor.in."""
    items: list[dict[str, Any]] = []
    with stage("tailor", conn=ctx.conn) as st:
        for job in _candidates(ctx.conn, limit):
            job_id = int(job["id"])
            with log_context(job_id=job_id, company=job["company"]):
                version = latest_version(ctx.conn, job_id)
                round_, feedback = revision_round(version)
                if round_ > 0 and version is not None and version["content_json"]:
                    content = TailoredResume.from_json(version["content_json"])
                    missing: list[str] = []
                else:
                    content = tp.plan_content(ctx, job)
                    missing = tp.missing_rewrites(ctx, content)
                tp.record_plan(ctx, job_id, content)
                state_path(job_id).write_text(content.to_json(), encoding="utf-8")
                db.set_job_status(ctx.conn, job_id, "tailoring")
                items.append(_item(ctx, job, content, round_, feedback, missing))
        st.set("prepared", count=len(items))
    in_path = seatio.write_in(SEAT, KIND, items, "", out=out)
    answer = out_path_for(in_path)
    seatio.set_instructions(in_path, (
        f"{INSTRUCTIONS} Answer with {{\"kind\": \"tailor.out\", \"version\": 1, \"items\": [one"
        " object per job: job_id, bullets[{id, text}], overflow[{id, text}], summary,"
        f" skill_order]}} in {answer}, then run: uv run jh tailor submit --file {answer}"))
    log.info("tailor.in written: %d job(s) for the tailor: %s", len(items), in_path)
    return in_path


def _pairs(raw: Any) -> dict[str, str]:
    """{id: text} from a list of {id, text} objects; anything malformed is skipped."""
    out: dict[str, str] = {}
    for entry in raw if isinstance(raw, list) else []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) \
                and isinstance(entry.get("text"), str):
            out[entry["id"]] = entry["text"]
    return out


def _submit_item(ctx: Ctx, raw: Any, model: str) -> dict[str, Any]:
    job_id = raw.get("job_id") if isinstance(raw, dict) else None
    res: dict[str, Any] = {"job_id": job_id, "ok": False, "status": None, "errors": []}
    if not isinstance(raw, dict) or not isinstance(job_id, int):
        res["errors"].append("item must be an object with an integer job_id")
        return res
    job = ctx.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    if job is None:
        res["errors"].append(f"no job {job_id}")
        return res
    if job["status"] != "tailoring":
        res["errors"].append(f"job {job_id} is '{job['status']}', not 'tailoring'")
        return res
    if not state_path(job_id).exists():
        res["errors"].append(f"no prepared plan for job {job_id}: run jh tailor prepare")
        return res
    content = TailoredResume.from_json(state_path(job_id).read_text(encoding="utf-8"))
    round_, _ = revision_round(latest_version(ctx.conn, job_id))
    with log_context(job_id=job_id, company=job["company"]):
        accepted, rejected = tp.accept_rewrites(ctx, content, _pairs(raw.get("bullets")),
                                                cache=round_ == 0, model=model)
        before = {b.id for b in content.all_bullets()}
        extra = _pairs(raw.get("overflow"))
        tp.accept_overflow(ctx, content, extra)
        added = {b.id for b in content.all_bullets()} - before
        rejected_overflow = [bid for bid in extra if bid not in added]
        summary = raw.get("summary")
        summary_problems = tp.accept_summary(ctx, content, summary) \
            if isinstance(summary, str) and summary.strip() else []
        order = raw.get("skill_order")
        ignored = tp.apply_skill_order(ctx, content, [k for k in order if isinstance(k, str)]) \
            if isinstance(order, list) else []
        outcome = tp.finalize(ctx, job, content, revisions=round_)
    if outcome.status == "verified":
        db.set_job_status(ctx.conn, job_id, "critic_pending")
        status, ok = "critic_pending", True
    else:
        detail = "; ".join(outcome.violations[:3])
        db.add_human_item(ctx.conn, job_id, "verify_failed",
                          f"resume v{outcome.resume_version_id}: {detail}")
        db.set_job_status(ctx.conn, job_id, "human")
        status, ok = "human", False
        res["errors"] = outcome.violations
    state_path(job_id).unlink(missing_ok=True)
    res.update(ok=ok, status=status, resume_version_id=outcome.resume_version_id,
               docx=str(outcome.docx) if outcome.docx else None,
               pdf=str(outcome.pdf) if outcome.pdf else None, round=round_,
               rewrites_accepted=sorted(accepted), rejected=rejected,
               rejected_overflow=rejected_overflow, rejected_summary=summary_problems,
               ignored_skill_keys=ignored)
    return res


def submit(ctx: Ctx, path: Path) -> seatio.SubmitSummary:
    """Check, render, verify and record every job in a tailor.out file."""
    data = seatio.read_out(path, "tailor.out")
    model = f"seat:{seatio.seat_name() or 'manual'}"
    results = []
    for raw in data["items"]:
        with stage("tailor", conn=ctx.conn,
                   job_id=raw.get("job_id") if isinstance(raw, dict) and isinstance(
                       raw.get("job_id"), int) else None) as st:
            res = _submit_item(ctx, raw, model)
            st.set(res["status"] or "rejected", reason="; ".join(res["errors"][:2]) or None)
        results.append(res)
    return seatio.finish_submit(path, KIND, results)


def release(conn: sqlite3.Connection, job_id: int | None = None) -> int:
    """Return 'tailoring' jobs to 'fit' and drop their saved plans (a seat died)."""
    sql = "SELECT id FROM jobs WHERE status='tailoring'"
    args: tuple[Any, ...] = ()
    if job_id is not None:
        sql += " AND id=?"
        args = (job_id,)
    ids = [r["id"] for r in conn.execute(sql, args)]
    for i in ids:
        state_path(i).unlink(missing_ok=True)
        db.set_job_status(conn, i, "fit")
    return len(ids)
