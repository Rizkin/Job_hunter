"""Deterministic selection: which bullets, projects, summary facts and skills to feature
for a JD, within the anti-stuffing limits. No LLM; the LLM only rewords afterwards."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from jobhunter.fit.jd import JdSkills
from jobhunter.models import MasterProfile, TailorSettings
from jobhunter.skills import Vocabulary, equivalents, group_skills
from jobhunter.tailor.content import (
    BulletOut,
    ProjectOut,
    RoleOut,
    SkillLine,
    TailoredResume,
    work_sorted,
)

FAMILIES = [
    ("analytics_lead", r"\b(lead|manager|head|director|principal)\b.*"
                       r"\b(analytics|bi|business intelligence|data)\b|"
                       r"\b(analytics|bi|data)\b.*\b(lead|manager|head|director)\b"),
    ("bi_developer", r"\b(bi|business intelligence|looker|tableau|power bi|dashboard|reporting)\b"),
    ("analytics_engineer", r"\banalytics engineer"),
    ("data_engineer", r"\bdata (platform )?engineer"),
    ("data_scientist", r"\b(data scien|machine learning|ml engineer|ai engineer)"),
    ("data_analyst", r"\b(analyst|analytics)\b"),
]


def family(title: str) -> str:
    low = title.lower()
    for name, pattern in FAMILIES:
        if re.search(pattern, low):
            return name
    return "general"


@dataclass
class Plan:
    """JD skills mapped onto the profile."""
    featured: list[str]            # profile skill keys to feature, most important first
    weights: dict[str, float]      # profile skill key -> weight
    jd_keywords: list[str]         # JD skill keys (for repetition limits)
    equivalent: dict[str, str]     # missing JD key -> featured profile key
    missing: list[str]             # JD keys with no equivalent


def plan_for(jd: JdSkills, profile: MasterProfile) -> Plan:
    have = profile.skill_map()
    weights: dict[str, float] = {}
    equivalent: dict[str, str] = {}
    missing: list[str] = []

    def bump(key: str, w: float) -> None:
        weights[key] = max(weights.get(key, 0.0), w)

    for rank, key in enumerate(jd.must):
        base = 3.0 - min(rank, 10) * 0.05
        if key in have:
            bump(key, base)
            continue
        alt = next((e for e in sorted(equivalents(key)) if e in have and not have[e].attested), None)
        if alt:
            equivalent[key] = alt
            bump(alt, 2.0)
        else:
            missing.append(key)
    for key in jd.nice:
        if key in have:
            bump(key, 1.0)
        else:
            alt = next((e for e in sorted(equivalents(key)) if e in have and not have[e].attested),
                       None)
            if alt:
                equivalent[key] = alt
                bump(alt, 0.8)
    featured = sorted(weights, key=lambda k: -weights[k])
    return Plan(featured, weights, list(dict.fromkeys(jd.must + jd.nice)), equivalent, missing)


def cluster_key(title: str, plan: Plan) -> str:
    top = sorted(plan.featured[:6])
    digest = hashlib.sha1(",".join(top).encode()).hexdigest()[:8]
    return f"{family(title)}-{digest}"


def _bullet_ok(profile: MasterProfile, vocab: Vocabulary, text: str) -> bool:
    """A bullet may never mention a skill you rated `familiar` (skills section only)."""
    have = profile.skill_map()
    for key in vocab.mentions(text):
        skill = have.get(key)
        if skill is not None and skill.level == "familiar":
            return False
    return True


def select(profile: MasterProfile, vocab: Vocabulary, jd: JdSkills, title: str,
           settings: TailorSettings, job_id: int | None = None) -> TailoredResume:
    plan = plan_for(jd, profile)
    limit = settings.max_keyword_repeats
    jd_kw = set(plan.jd_keywords) | set(plan.featured)
    counts: dict[str, int] = {}

    def fits(text: str) -> bool:
        found = vocab.find(text)
        return all(counts.get(k, 0) + n <= limit for k, n in found.items() if k in jd_kw)

    def take(text: str) -> None:
        for k, n in vocab.find(text).items():
            if k in jd_kw:
                counts[k] = counts.get(k, 0) + n

    # skills section: counts once per skill
    skill_keys = plan.featured[: settings.max_skills]
    for key in skill_keys:
        counts[key] = counts.get(key, 0) + 1

    def bullet_score(skills: list[str], text: str) -> float:
        score = sum(plan.weights.get(s, 0.0) for s in skills)
        score += sum(plan.weights.get(k, 0.0) * 0.5 for k in vocab.mentions(text) if k not in skills)
        return score + (0.3 if re.search(r"\d", text) else 0.0)

    # experience: every role stays (protected history), best bullets per role
    roles: list[RoleOut] = []
    ranked_per_role = {}
    for work in profile.work_history:
        ranked = sorted(((bullet_score(b.skills, b.text), i, b) for i, b in enumerate(work.bullets)
                         if _bullet_ok(profile, vocab, b.text)), key=lambda x: (-x[0], x[1]))
        ranked_per_role[work.id] = ranked
    # fill in global score order so the strongest evidence gets keyword budget first
    chosen: dict[str, list[tuple[int, BulletOut]]] = {w.id: [] for w in profile.work_history}
    queue = sorted(((s, w_id, i, b) for w_id, items in ranked_per_role.items()
                    for s, i, b in items), key=lambda x: -x[0])
    overflow: list[str] = []
    # first pass: each role's best bullet that fits (a role with no bullets reads badly);
    # second pass: everything else in global score order
    firsts = []
    for w_id, items in ranked_per_role.items():
        for s, i, b in items:
            if fits(b.text):
                firsts.append((s, w_id, i, b))
                break
    for _, w_id, i, b in sorted(firsts, key=lambda x: -x[0]):
        if fits(b.text):
            chosen[w_id].append((i, BulletOut(b.id, b.text)))
            take(b.text)
    taken_ids = {b.id for items in chosen.values() for _, b in items}
    queue = [q for q in queue if q[3].id not in taken_ids]
    for _, w_id, i, b in queue:
        if len(chosen[w_id]) >= settings.max_bullets_per_role:
            continue
        if fits(b.text):
            chosen[w_id].append((i, BulletOut(b.id, b.text)))
            take(b.text)
        else:
            overflow.append(b.id)
    for w_id in work_sorted(profile, [w.id for w in profile.work_history]):
        bullets = [b for _, b in sorted(chosen[w_id], key=lambda x: x[0])]
        roles.append(RoleOut(w_id, bullets))

    # projects: only relevant ones
    scored_projects = []
    for proj in profile.projects:
        good = [b for b in proj.bullets if _bullet_ok(profile, vocab, b.text)]
        score = sum(bullet_score(b.skills, b.text) for b in good)
        if good and score > 0.5:
            scored_projects.append((score, proj, good))
    scored_projects.sort(key=lambda x: -x[0])
    projects: list[ProjectOut] = []
    for _, proj, good in scored_projects[: settings.max_projects]:
        picked = []
        for b in sorted(good, key=lambda b: -bullet_score(b.skills, b.text))[:2]:
            if fits(b.text):
                picked.append(BulletOut(b.id, b.text))
                take(b.text)
        if picked:
            projects.append(ProjectOut(proj.id, picked))

    # summary facts: most relevant first
    facts = sorted(profile.summary_facts,
                   key=lambda f: -sum(plan.weights.get(k, 0) for k in vocab.mentions(f.text)))
    summary_ids: list[str] = []
    for fact in facts:
        if len(summary_ids) >= settings.max_summary_facts:
            break
        if fits(fact.text):
            summary_ids.append(fact.id)
            take(fact.text)
    if not summary_ids and profile.summary_facts:
        # nothing fits the keyword budget: use the fact with the fewest JD keywords
        fallback = min(profile.summary_facts,
                       key=lambda f: sum(1 for k in vocab.mentions(f.text) if k in jd_kw))
        if fits(fallback.text):
            summary_ids.append(fallback.id)
            take(fallback.text)
    summary_text = " ".join(profile.fact_map()[i].text.rstrip(".") + "." for i in summary_ids)

    lines = [SkillLine(label, keys)
             for label, keys in group_skills(skill_keys, vocab, settings.max_skill_lines)]
    return TailoredResume(
        job_id=job_id, cluster=cluster_key(title, plan), summary_text=summary_text,
        summary_fact_ids=summary_ids, experience=roles, projects=projects,
        skills=lines,
        jd_keywords=sorted(jd_kw), allowed_skill_keys=list(plan.featured),
        gaps={"missing": [vocab.name(k) for k in plan.missing], "missing_keys": plan.missing,
              "equivalent": plan.equivalent},
        overflow=overflow,
    )
