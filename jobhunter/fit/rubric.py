"""Keyword pre-score (deterministic) and the cheap-model rubric (JSON), with evidence
validation: every matched must-have must cite ids that exist in the master profile."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

from jobhunter.fit.jd import JdSkills, split_skills
from jobhunter.llm import LLMClient, LLMError
from jobhunter.models import MasterProfile
from jobhunter.prompts import load as load_prompt
from jobhunter.skills import Vocabulary, equivalents


@dataclass
class KeywordScore:
    score: float
    matched: dict[str, list[str]] = field(default_factory=dict)   # jd key -> evidence ids
    equivalent: dict[str, str] = field(default_factory=dict)      # jd key -> profile key
    missing: list[str] = field(default_factory=list)
    nice_matched: list[str] = field(default_factory=list)
    jd: JdSkills = field(default_factory=JdSkills)


def evidence_for(profile: MasterProfile, key: str) -> list[str]:
    skill = profile.skill_map().get(key)
    if skill is None:
        return []
    return list(skill.evidence) or [f"skill:{key}"]


def keyword_score(title: str, description: str, profile: MasterProfile, vocab: Vocabulary,
                  target_titles: list[str] | None = None) -> KeywordScore:
    jd = split_skills(f"{title}\n{description}", vocab)
    have = profile.skill_map()
    ks = KeywordScore(score=0.0, jd=jd)
    credit = 0.0
    for key in jd.must:
        if key in have:
            ks.matched[key] = evidence_for(profile, key)
            credit += 0.8 if have[key].attested else 1.0
            continue
        alt = next((e for e in sorted(equivalents(key)) if e in have and not have[e].attested), None)
        if alt:
            ks.equivalent[key] = alt
            credit += 0.5
        else:
            ks.missing.append(key)
    ks.nice_matched = [k for k in jd.nice if k in have]
    if jd.must:
        score = credit / len(jd.must)
    else:
        score = 0.5 if not jd.nice else 0.3 + 0.4 * len(ks.nice_matched) / len(jd.nice)
    if jd.nice:
        score += 0.1 * len(ks.nice_matched) / len(jd.nice)
    titles = [t.lower() for t in (target_titles or [])]
    if titles and any(t in title.lower() for t in titles):
        score += 0.05
    ks.score = round(max(0.0, min(1.0, score)), 3)
    return ks


@dataclass
class RubricResult:
    score: float
    matched: list[dict[str, Any]] = field(default_factory=list)
    missing: list[dict[str, Any]] = field(default_factory=list)
    nice: list[str] = field(default_factory=list)
    summary: str = ""
    notes: list[str] = field(default_factory=list)
    model: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def profile_slice(profile: MasterProfile, jd_keys: list[str], max_bullets: int = 14) -> str:
    """Only what the screener needs: all skills (short) + bullets touching JD skills."""
    lines = ["SKILLS (key | name | level | evidence)"]
    for s in profile.skills:
        ev = "self-attested" if s.attested else (",".join(s.evidence) or "-")
        lines.append(f"{s.key} | {s.name} | {s.level} | {ev}")
    wanted = set(jd_keys)
    bullets = []
    for bid, bullet in profile.bullet_map().items():
        overlap = len(wanted & set(bullet.skills))
        bullets.append((overlap, bid, bullet.text))
    bullets.sort(key=lambda b: -b[0])
    lines.append("BULLETS (id: text)")
    for _, bid, text in bullets[:max_bullets]:
        lines.append(f"{bid}: {text[:220]}")
    roles = "; ".join(f"{w.title} at {w.company} ({w.start} to {w.end})" for w in profile.work_history)
    lines.append(f"ROLES: {roles}")
    return "\n".join(lines)


def validate_rubric(data: Any, profile: MasterProfile, model: str = "") -> RubricResult:
    """Drop evidence that isn't in the profile; a match with no valid evidence is a miss."""
    if not isinstance(data, dict):
        raise LLMError("rubric response is not a JSON object")
    ids = profile.all_ids()
    skills = profile.skill_map()
    res = RubricResult(score=0.0, model=model, summary=str(data.get("summary", ""))[:300])
    raw_score = data.get("score", 0)
    try:
        res.score = max(0.0, min(1.0, float(raw_score)))
    except (TypeError, ValueError):
        res.notes.append(f"invalid score {raw_score!r}; treated as 0")
    demoted = 0
    matched_in = data.get("must_haves_matched") or []
    for item in matched_in:
        if not isinstance(item, dict):
            continue
        req = str(item.get("requirement", ""))[:200]
        valid, invalid = [], []
        for ev in item.get("evidence") or []:
            ev = str(ev)
            ok = ev in ids or (ev.startswith("skill:") and ev[6:] in skills)
            (valid if ok else invalid).append(ev)
        if invalid:
            res.notes.append(f"dropped unknown evidence for '{req}': {invalid}")
        if valid:
            res.matched.append({"requirement": req, "evidence": valid})
        else:
            demoted += 1
            res.missing.append({"requirement": req, "equivalent": None, "note": "no valid evidence"})
    for item in data.get("must_haves_missing") or []:
        if isinstance(item, dict):
            res.missing.append({"requirement": str(item.get("requirement", ""))[:200],
                                "equivalent": item.get("equivalent")})
        else:
            res.missing.append({"requirement": str(item)[:200], "equivalent": None})
    res.nice = [str(x)[:120] for x in data.get("nice_to_haves") or []][:20]
    if demoted and matched_in:
        factor = len(res.matched) / len(matched_in)
        res.notes.append(f"score scaled by {factor:.2f}: {demoted} match(es) had no valid evidence")
        res.score = round(res.score * factor, 3)
    return res


def fake_rubric_json(ks: KeywordScore, vocab: Vocabulary) -> str:
    """Offline mode: the rubric the LLM would return, derived from the keyword score."""
    return json.dumps({
        "must_haves_matched": [{"requirement": vocab.name(k), "evidence": ev}
                               for k, ev in ks.matched.items()],
        "must_haves_missing": [{"requirement": vocab.name(k), "equivalent": ks.equivalent.get(k)}
                               for k in [*ks.equivalent, *ks.missing]],
        "nice_to_haves": [vocab.name(k) for k in ks.nice_matched],
        "score": ks.score,
        "summary": f"offline keyword score {ks.score:.2f}",
    })


def llm_rubric(client: LLMClient, *, company: str, title: str, location: str | None,
               description: str, profile: MasterProfile, vocab: Vocabulary, ks: KeywordScore,
               job_id: int | None = None, max_jd_chars: int = 6000) -> RubricResult:
    prompt = (load_prompt("screen")
              .replace("{profile}", profile_slice(profile, ks.jd.must + ks.jd.nice))
              .replace("{company}", company).replace("{title}", title)
              .replace("{location}", location or "not stated")
              .replace("{jd}", description[:max_jd_chars]))
    result = client.complete("screen", [{"role": "user", "content": prompt}], max_tokens=700,
                             json_mode=True, job_id=job_id, fake=lambda: fake_rubric_json(ks, vocab))
    return validate_rubric(result.json(), profile, model=f"{result.provider}/{result.model}")
