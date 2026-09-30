"""Tailor one job end to end:

select (deterministic) -> cluster variant rewording (LLM, cached per cluster, verified)
-> per-job summary + skill order (cheap LLM, verified) -> verify content -> render DOCX
-> PDF -> verify DOCX + PDF -> critic (different provider) with up to N revision loops
-> resume_versions row. Anything failing goes to the human queue, never to an application.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from jobhunter import db, paths
from jobhunter.context import Ctx
from jobhunter.critic import CriticResult, critique
from jobhunter.fit.jd import split_skills
from jobhunter.logging import get_logger, log_context, stage
from jobhunter.skills import group_skills
from jobhunter.tailor.content import BulletOut, SkillLine, TailoredResume, resume_text
from jobhunter.tailor.render import render_docx, sha256, to_pdf
from jobhunter.tailor.rewrite import job_pass, rewrite_bullets
from jobhunter.tailor.select import select
from jobhunter.tailor.verify import Violation, verify_content, verify_docx, verify_pdf

log = get_logger("tailor")


@dataclass
class TailorOutcome:
    job_id: int
    status: str                       # ready | human | failed
    resume_version_id: int | None = None
    docx: Path | None = None
    pdf: Path | None = None
    violations: list[str] = field(default_factory=list)
    critic: CriticResult | None = None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "job"


def _apply_texts(content: TailoredResume, texts: dict[str, str]) -> None:
    for b in content.all_bullets():
        if b.id in texts:
            b.text = texts[b.id]


def _cluster_variant(ctx: Ctx, content: TailoredResume, title: str, job_id: int) -> dict[str, str]:
    row = ctx.conn.execute("SELECT content_json FROM tailor_variants WHERE cluster=?",
                           (content.cluster,)).fetchone()
    cached: dict[str, str] = json.loads(row["content_json"]) if row else {}
    missing = [b.id for b in content.all_bullets() if b.id not in cached]
    if missing:
        new = rewrite_bullets(ctx.client, ctx.settings, content, ctx.profile, ctx.vocab, title,
                              bullet_ids=missing, job_id=job_id)
        for bid in missing:
            cached[bid] = new.get(bid) or ctx.profile.bullet_map()[bid].text
        with ctx.conn:
            ctx.conn.execute(
                "INSERT INTO tailor_variants(cluster, content_json, model) VALUES (?,?,?)"
                " ON CONFLICT(cluster) DO UPDATE SET content_json=excluded.content_json",
                (content.cluster, json.dumps(cached), ctx.settings.models["tailor"].model
                 if "tailor" in ctx.settings.models else None),
            )
        originals = ctx.profile.bullet_map()
        changed = sum(1 for bid, text in new.items() if text != originals[bid].text)
        log.info("cluster %s: %d new bullet(s), %d reworded, %d reused from cache",
                 content.cluster, len(missing), changed, len(content.all_bullets()) - len(missing))
    else:
        log.info("cluster %s: reused cached variant", content.cluster)
    return cached


def _enforce_limits(ctx: Ctx, content: TailoredResume) -> list[Violation]:
    """Reworded text can shift keyword counts; revert to originals where needed."""
    problems = verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor)
    if any(v.check == "keyword stuffing" for v in problems):
        originals = ctx.profile.bullet_map()
        for b in content.all_bullets():
            b.text = originals[b.id].text
        problems = verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor)
    return problems


def _add_overflow(ctx: Ctx, content: TailoredResume, title: str, job_id: int) -> int:
    """Ask for tool-light rewordings of strong bullets that were cut only by the keyword
    limit; add back the ones that pass verification and fit the limit."""
    if not content.overflow:
        return 0
    bullets, owner = ctx.profile.bullet_map(), ctx.profile.bullet_owner()
    counts = ctx.vocab.find(resume_text(content, ctx.profile, ctx.vocab.name))
    limit = ctx.settings.tailor.max_keyword_repeats
    full = sorted(ctx.vocab.name(k) for k in content.jd_keywords if counts.get(k, 0) >= limit)
    if not full:
        return 0
    row = ctx.conn.execute("SELECT content_json FROM tailor_variants WHERE cluster=?",
                           (content.cluster,)).fetchone()
    cache: dict[str, str] = json.loads(row["content_json"]) if row else {}
    wanted = content.overflow[:6]
    new = {bid: cache[f"{bid}#lite"] for bid in wanted if cache.get(f"{bid}#lite")}
    todo = [bid for bid in wanted if f"{bid}#lite" not in cache]
    if todo:
        targets = [BulletOut(bid, bullets[bid].text) for bid in todo]
        feedback = ("These tools are already named enough elsewhere on the resume; rephrase each"
                    " bullet WITHOUT naming them (describe the work instead): " + ", ".join(full))
        fresh = rewrite_bullets(ctx.client, ctx.settings, content, ctx.profile, ctx.vocab, title,
                                feedback=feedback, job_id=job_id, targets=targets)
        new.update(fresh)
        for bid in todo:
            cache[f"{bid}#lite"] = fresh.get(bid, "")
        with ctx.conn:
            ctx.conn.execute("UPDATE tailor_variants SET content_json=? WHERE cluster=?",
                             (json.dumps(cache), content.cluster))
    added = 0
    roles = {r.work_id: r for r in content.experience}
    for bid, text in new.items():
        role = roles.get(owner[bid])
        if role is None or len(role.bullets) >= ctx.settings.tailor.max_bullets_per_role:
            continue
        found = ctx.vocab.find(text)
        if any(counts.get(k, 0) + n > limit for k, n in found.items() if k in content.jd_keywords):
            continue
        order = [b.id for b in ctx.profile.work_map()[role.work_id].bullets]
        role.bullets.append(BulletOut(bid, text))
        role.bullets.sort(key=lambda b: order.index(b.id))
        for k, n in found.items():
            counts[k] = counts.get(k, 0) + n
        added += 1
    content.overflow = [b for b in content.overflow if b not in new]
    return added


def build_content(ctx: Ctx, job: sqlite3.Row) -> TailoredResume:
    jd = split_skills(f"{job['title']}\n{job['description']}", ctx.vocab)
    content = select(ctx.profile, ctx.vocab, jd, job["title"], ctx.settings.tailor, int(job["id"]))
    texts = _cluster_variant(ctx, content, job["title"], int(job["id"]))
    _apply_texts(content, texts)
    _add_overflow(ctx, content, job["title"], int(job["id"]))
    extra = job_pass(ctx.client, ctx.settings, content, ctx.profile, ctx.vocab, job["title"],
                     job["company"], job_id=int(job["id"]))
    if extra.get("summary"):
        content.summary_text = extra["summary"]
    if extra.get("skill_order"):
        content.skills = [SkillLine(label, keys) for label, keys in
                          group_skills(extra["skill_order"], ctx.vocab,
                                       ctx.settings.tailor.max_skill_lines)]
    return content


def render_and_verify(ctx: Ctx, job: sqlite3.Row, content: TailoredResume, version: int
                      ) -> tuple[Path, Path | None, list[Violation]]:
    out_dir = paths.output_dir() / f"{job['id']}-{slug(job['company'])}"
    name = f"resume-{slug(job['company'])}-{slug(job['title'])}-v{version}"
    docx_path = render_docx(paths.home() / "profile" / "base_resume.docx", out_dir / f"{name}.docx",
                            content, ctx.raw_profile, ctx.vocab, ctx.settings.tailor)
    problems = verify_docx(docx_path, content, ctx.raw_profile, ctx.profile, ctx.vocab,
                           ctx.settings.tailor)
    pdf_path = None
    try:
        pdf_path = to_pdf(docx_path, ctx.settings.libreoffice_path)
        problems += verify_pdf(pdf_path, ctx.settings.tailor)
    except Exception as exc:  # noqa: BLE001 - missing LibreOffice etc.
        problems.append(Violation("pdf", str(exc)))
    return docx_path, pdf_path, problems


def tailor_job(ctx: Ctx, job: sqlite3.Row, *, skip_critic: bool = False) -> TailorOutcome:
    job_id = int(job["id"])
    conn = ctx.conn
    with log_context(job_id=job_id, company=job["company"]):
        with stage("tailor", conn=conn, job_id=job_id) as st:
            content = build_content(ctx, job)
            st.set("ok", cluster=content.cluster, skills=len(content.skill_keys()),
                   bullets=len(content.all_bullets()), gaps=content.gaps.get("missing", []))
        with conn:
            conn.execute("UPDATE jobs SET cluster=?, gaps_json=? WHERE id=?",
                         (content.cluster, json.dumps(content.gaps), job_id))

        critic: CriticResult | None = None
        revisions = 0
        version = 1 + conn.execute("SELECT COUNT(*) FROM resume_versions WHERE job_id=?",
                                   (job_id,)).fetchone()[0]
        while True:
            with stage("verify", conn=conn, job_id=job_id) as st:
                problems = _enforce_limits(ctx, content)
                docx_path = pdf_path = None
                if not problems:
                    docx_path, pdf_path, problems = render_and_verify(ctx, job, content, version)
                st.set("passed" if not problems else "failed",
                       reason="; ".join(map(str, problems[:3])) or None)
            if problems or skip_critic:
                break
            with stage("critic", conn=conn, job_id=job_id) as st:
                text = resume_text(content, ctx.raw_profile, ctx.vocab.name, include_protected=True)
                critic = critique(ctx.client, ctx.settings, title=job["title"],
                                  company=job["company"], jd=job["description"], resume=text,
                                  bullet_ids={b.id for b in content.all_bullets()}, job_id=job_id)
                st.set(critic.verdict, alignment=critic.alignment, red_flags=critic.red_flags)
            if critic.verdict == "pass" or revisions >= ctx.settings.tailor.max_critic_revisions:
                break
            revisions += 1
            feedback = "; ".join([*critic.red_flags,
                                  *(f"{r['bullet_id']}: {r['suggestion']}" for r in critic.revisions)])
            ids = [r["bullet_id"] for r in critic.revisions] or None
            new = rewrite_bullets(ctx.client, ctx.settings, content, ctx.profile, ctx.vocab,
                                  job["title"], bullet_ids=ids, feedback=feedback, job_id=job_id)
            _apply_texts(content, new)
            version += 1

        verified = not problems
        passed = verified and (skip_critic or (critic is not None and critic.verdict == "pass"))
        with conn:
            cur = conn.execute(
                "INSERT INTO resume_versions(job_id, cluster, path, pdf_path, sha256, pdf_sha256,"
                " content_json, verified, review_status, violations_json, critic_json, revisions)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, content.cluster, str(docx_path) if docx_path else None,
                 str(pdf_path) if pdf_path else None,
                 sha256(docx_path) if docx_path else None, sha256(pdf_path) if pdf_path else None,
                 content.to_json(), int(verified), "pending",
                 json.dumps([str(p) for p in problems]),
                 json.dumps(critic.to_json()) if critic else None, revisions),
            )
        version_id = int(cur.lastrowid or 0)
        if passed:
            db.set_job_status(conn, job_id, "ready")
            status = "ready"
        else:
            reason = "verify_failed" if problems else "critic"
            detail = "; ".join(map(str, problems[:3])) if problems else \
                "; ".join(critic.red_flags[:3]) if critic else ""
            db.add_human_item(conn, job_id, reason, f"resume v{version_id}: {detail}")
            db.set_job_status(conn, job_id, "human")
            status = "human"
        return TailorOutcome(job_id, status, version_id, docx_path, pdf_path,
                             [str(p) for p in problems], critic)


def tailor_pending(ctx: Ctx, job_id: int | None = None, limit: int = 50,
                   skip_critic: bool = False) -> list[TailorOutcome]:
    if job_id is not None:
        rows = [db.get_job(ctx.conn, job_id)]
    else:
        rows = ctx.conn.execute("SELECT * FROM jobs WHERE status='fit' ORDER BY id LIMIT ?",
                                (limit,)).fetchall()
    return [tailor_job(ctx, r, skip_critic=skip_critic) for r in rows if r is not None]
