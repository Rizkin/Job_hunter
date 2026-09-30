"""Score jobs: prefilter -> keyword pre-score -> rubric. Writes fit_scores and job status."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from jobhunter import db
from jobhunter.fit.prefilter import prefilter
from jobhunter.fit.rubric import keyword_score, llm_rubric
from jobhunter.llm import LLMClient
from jobhunter.logging import log_context, stage
from jobhunter.models import Constraints, MasterProfile, Settings
from jobhunter.skills import Vocabulary


@dataclass
class ScoreOutcome:
    job_id: int
    status: str            # fit | archived | needs_jd
    score: float | None
    reasons: list[str]


def _record(conn: sqlite3.Connection, job_id: int, stage_name: str, passed: bool,
            score: float | None, reasons: list[str], matched=None, missing=None, nice=None,
            model: str | None = None) -> None:
    with conn:
        conn.execute(
            "INSERT INTO fit_scores(job_id, stage, passed, score, reasons_json, matched_json,"
            " missing_json, nice_json, model) VALUES (?,?,?,?,?,?,?,?,?)",
            (job_id, stage_name, int(passed), score, json.dumps(reasons),
             json.dumps(matched or []), json.dumps(missing or []), json.dumps(nice or []), model),
        )


def score_job(conn: sqlite3.Connection, job: sqlite3.Row, *, profile: MasterProfile,
              constraints: Constraints, settings: Settings, vocab: Vocabulary,
              client: LLMClient) -> ScoreOutcome:
    job_id = int(job["id"])
    with log_context(job_id=job_id, company=job["company"]):
        if not job["description"]:
            db.set_job_status(conn, job_id, "needs_jd")
            return ScoreOutcome(job_id, "needs_jd", None, ["no JD text yet"])
        with stage("filter", conn=conn, job_id=job_id) as st:
            pre = prefilter(job["company"], job["title"], job["location"], job["description"],
                            bool(job["remote"]), constraints)
            _record(conn, job_id, "prefilter", pre.passed, None, pre.reasons + pre.notes,
                    model=None)
            if not pre.passed:
                st.set("archived", reason="; ".join(pre.reasons), facts=pre.facts)
                db.set_job_status(conn, job_id, "archived")
                return ScoreOutcome(job_id, "archived", None, pre.reasons)
            st.set("passed", facts=pre.facts, notes=pre.notes)

        with stage("score", conn=conn, job_id=job_id) as st:
            ks = keyword_score(job["title"], job["description"], profile, vocab,
                               constraints.target_titles)
            gaps = {"missing": [vocab.name(k) for k in ks.missing],
                    "equivalent": {k: v for k, v in ks.equivalent.items()},
                    "missing_keys": ks.missing}
            with conn:
                conn.execute("UPDATE jobs SET gaps_json=? WHERE id=?", (json.dumps(gaps), job_id))
            if ks.score < settings.fit.min_keyword_score:
                reasons = [f"keyword pre-score {ks.score:.2f} < {settings.fit.min_keyword_score}"
                           " (no LLM call)",
                           "missing: " + ", ".join(vocab.name(k) for k in ks.missing[:8])]
                _record(conn, job_id, "keywords", False, ks.score, reasons,
                        matched=list(ks.matched), missing=ks.missing)
                st.set("archived", reason=reasons[0], score=ks.score)
                db.set_job_status(conn, job_id, "archived")
                return ScoreOutcome(job_id, "archived", ks.score, reasons)

            rubric = llm_rubric(client, company=job["company"], title=job["title"],
                                location=job["location"], description=job["description"],
                                profile=profile, vocab=vocab, ks=ks, job_id=job_id,
                                max_jd_chars=settings.fit.max_jd_chars)
            threshold = constraints.fit_threshold
            passed = rubric.score >= threshold
            reasons = [f"score {rubric.score:.2f} {'>=' if passed else '<'} threshold {threshold}"]
            reasons += [f"missing: {m['requirement']}" for m in rubric.missing[:6]]
            reasons += rubric.notes
            _record(conn, job_id, "rubric", passed, rubric.score, reasons, rubric.matched,
                    rubric.missing, rubric.nice, rubric.model)
            status = "fit" if passed else "archived"
            db.set_job_status(conn, job_id, status)
            st.set(status, score=rubric.score, reason=reasons[0])
            return ScoreOutcome(job_id, status, rubric.score, reasons)


def pending_jobs(conn: sqlite3.Connection, job_id: int | None = None, rescore: bool = False,
                 limit: int = 500) -> list[sqlite3.Row]:
    if job_id is not None:
        row = db.get_job(conn, job_id)
        return [row] if row else []
    statuses = ("new",) if not rescore else ("new", "fit", "archived")
    marks = ",".join("?" * len(statuses))
    return conn.execute(f"SELECT * FROM jobs WHERE status IN ({marks}) ORDER BY id LIMIT ?",
                        (*statuses, limit)).fetchall()
