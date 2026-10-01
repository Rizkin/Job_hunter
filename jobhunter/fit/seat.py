"""Screener seat: `jh score prepare | submit | release` (IMPLEMENTATION-PLAN.md section A).

prepare runs the rule prefilter and keyword pre-score in code and hands only the survivors to
the seat (job status `screening`). The seat writes a rubric per job; submit validates every
claimed match against the master profile and records fit / archived. No LLM call happens here.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from jobhunter import seatio
from jobhunter.context import Ctx
from jobhunter.fit.pipeline import record_rubric, run_rules
from jobhunter.fit.rubric import profile_slice, validate_rubric
from jobhunter.llm import LLMError
from jobhunter.logging import get_logger, log_context, stage

log = get_logger("fit")

SEAT = "screener"
KIND = "score"

RUBRIC_SCHEMA: dict[str, Any] = {
    "job_id": 0,
    "must_haves_matched": [{"requirement": "text", "evidence": ["bullet id or skill:<key>"]}],
    "must_haves_missing": [{"requirement": "text", "equivalent": "skill key or null"}],
    "nice_to_haves": ["text"],
    "score": 0.0,
    "summary": "one line",
}


def out_path_for(in_path: Path) -> Path:
    return in_path.with_name(in_path.name.replace(".in.json", ".out.json"))


def prepare(ctx: Ctx, limit: int = 20, out: Path | None = None) -> Path:
    """Run the rules over `new` jobs (oldest first) until `limit` survive; write score.in."""
    items: list[dict[str, Any]] = []
    keys: list[str] = []
    with stage("score", conn=ctx.conn) as st:
        rows = ctx.conn.execute(
            "SELECT * FROM jobs WHERE status='new' AND description IS NOT NULL"
            " AND TRIM(description) != '' ORDER BY id").fetchall()
        archived = 0
        for job in rows:
            if len(items) >= limit:
                break
            with log_context(job_id=int(job["id"]), company=job["company"]):
                rules = run_rules(ctx.conn, job, profile=ctx.profile,
                                  constraints=ctx.constraints, settings=ctx.settings,
                                  vocab=ctx.vocab)
                if not rules.passed:
                    archived += 1
                    continue
                ks = rules.ks
                assert ks is not None
                db_set_screening(ctx.conn, int(job["id"]))
                keys += ks.jd.must + ks.jd.nice
                items.append({
                    "job_id": int(job["id"]), "company": job["company"], "title": job["title"],
                    "location": job["location"],
                    "jd": (job["description"] or "")[: ctx.settings.fit.max_jd_chars],
                    "keyword_hint": {"matched": sorted(ks.matched),
                                     "equivalent": dict(ks.equivalent),
                                     "missing": list(ks.missing)},
                })
        st.set("prepared", count=len(items), archived_by_rules=archived)
    in_path = seatio.write_in(
        SEAT, KIND, items, "", out=out,
        extra={"profile_slice": profile_slice(ctx.profile, sorted(set(keys)), max_bullets=20),
               "threshold": ctx.constraints.fit_threshold, "rubric_schema": RUBRIC_SCHEMA})
    # now that the path is known, tell the seat where to answer
    answer = out_path_for(in_path)
    seatio.set_instructions(in_path, (
        "Judge each JD in `items` against `profile_slice` only. A must-have is matched only"
        " with evidence: bullet ids from the slice or skill:<key>. A close equivalent is NOT a"
        " match. Answer with {\"kind\": \"score.out\", \"version\": 1, \"items\": [one"
        f" object per job shaped like rubric_schema]}} in {answer}, then run:"
        f" uv run jh score submit --file {answer}"))
    log.info("score.in written: %d job(s) for the screener: %s", len(items), in_path)
    return in_path


def db_set_screening(conn: sqlite3.Connection, job_id: int) -> None:
    from jobhunter import db

    db.set_job_status(conn, job_id, "screening")


def submit(ctx: Ctx, path: Path) -> seatio.SubmitSummary:
    """Validate and record every rubric in a score.out file."""
    data = seatio.read_out(path, "score.out")
    seat = seatio.seat_name()
    model = f"seat:{seat or 'manual'}"
    results: list[dict[str, Any]] = []
    for raw in data["items"]:
        job_id = raw.get("job_id") if isinstance(raw, dict) else None
        res: dict[str, Any] = {"job_id": job_id, "ok": False, "status": None, "errors": []}
        results.append(res)
        if not isinstance(raw, dict) or not isinstance(job_id, int):
            res["errors"].append("item must be an object with an integer job_id")
            continue
        job = ctx.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            res["errors"].append(f"no job {job_id}")
            continue
        if job["status"] != "screening":
            res["errors"].append(f"job {job_id} is '{job['status']}', not 'screening'")
            continue
        with log_context(job_id=job_id, company=job["company"]), \
                stage("score", conn=ctx.conn, job_id=job_id) as st:
            try:
                rubric = validate_rubric(raw, ctx.profile, model=model)
            except LLMError as exc:
                res["errors"].append(str(exc))
                st.set("rejected", reason=str(exc))
                continue
            outcome = record_rubric(ctx.conn, job_id, rubric, ctx.constraints.fit_threshold)
            st.set(outcome.status, score=rubric.score, reason=outcome.reasons[0])
        res.update(ok=True, status=outcome.status, score=rubric.score, notes=rubric.notes)
    return seatio.finish_submit(path, KIND, results)


def release(conn: sqlite3.Connection, job_id: int | None = None) -> int:
    """Return `screening` jobs to `new` (a seat died or its file was lost)."""
    sql = "UPDATE jobs SET status='new', updated_at=datetime('now') WHERE status='screening'"
    args: tuple[Any, ...] = ()
    if job_id is not None:
        sql += " AND id=?"
        args = (job_id,)
    with conn:
        return conn.execute(sql, args).rowcount
