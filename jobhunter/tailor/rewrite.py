"""LLM passes: per-cluster bullet rewording and per-job summary + skill order.
Every LLM output is checked by the verifier's rules; anything that fails is discarded
and the original master-profile text is used instead."""

from __future__ import annotations

import json
from typing import Any

from jobhunter.llm import LLMClient, LLMError
from jobhunter.logging import get_logger
from jobhunter.models import MasterProfile, Settings
from jobhunter.prompts import load as load_prompt
from jobhunter.skills import Vocabulary
from jobhunter.tailor.content import TailoredResume, numbers_with_units
from jobhunter.tailor.verify import check_bullet_text, profile_mentions, profile_number_units

log = get_logger("tailor")


def _task(settings: Settings, preferred: str, fallback: str) -> str:
    return preferred if preferred in settings.models else fallback


def check_rewrite(text: str, source_text: str, source_skills: list[str], profile: MasterProfile,
                  vocab: Vocabulary) -> list[str]:
    """Why a reworded bullet is unacceptable (empty list = fine): empty, far longer than the
    source, or any fact the verifier rejects (invented tool or number, familiar skill...)."""
    if not text:
        return ["empty text"]
    if len(text) > max(260, int(len(source_text) * 1.6)):
        return ["much longer than the source bullet"]
    return [str(p) for p in check_bullet_text(text, source_text, source_skills, profile, vocab)]


def rewrite_bullets(client: LLMClient, settings: Settings, content: TailoredResume,
                    profile: MasterProfile, vocab: Vocabulary, title: str,
                    bullet_ids: list[str] | None = None, feedback: str = "",
                    job_id: int | None = None, targets: list | None = None) -> dict[str, str]:
    """Returns bullet id -> accepted new text (only rewrites that pass the checks)."""
    bullets = profile.bullet_map()
    if targets is None:
        targets = [b for b in content.all_bullets() if bullet_ids is None or b.id in bullet_ids]
    if not targets:
        return {}
    lines = []
    for b in targets:
        src = bullets[b.id]
        tools = ", ".join(vocab.name(k) for k in src.skills) or "-"
        lines.append(f"{b.id} | {tools} | {b.text}")
    focus = ", ".join(vocab.name(k) for k in content.allowed_skill_keys[:10])
    prompt = (load_prompt("tailor_cluster").replace("{title}", title).replace("{focus}", focus)
              .replace("{feedback}", f"Reviewer feedback to address: {feedback}" if feedback else "")
              .replace("{bullets}", "\n".join(lines)))

    def fake() -> str:
        return json.dumps({"bullets": [{"id": b.id, "text": b.text} for b in targets]})

    try:
        res = client.complete("tailor", [{"role": "user", "content": prompt}], max_tokens=900,
                              json_mode=True, job_id=job_id, fake=fake)
        data = res.json()
    except LLMError as exc:
        log.warning("bullet rewrite failed, keeping original wording: %s", exc)
        return {}
    accepted: dict[str, str] = {}
    wanted = {b.id for b in targets}
    for item in (data.get("bullets") if isinstance(data, dict) else None) or []:
        if not isinstance(item, dict) or item.get("id") not in wanted:
            continue
        text = " ".join(str(item.get("text", "")).split())
        src = bullets[item["id"]]
        problems = check_rewrite(text, src.text, src.skills, profile, vocab)
        if problems:
            log.info("rejected rewrite of %s: %s", item["id"], "; ".join(problems))
            continue
        accepted[item["id"]] = text
    return accepted


def summary_ok(text: str, profile: MasterProfile, vocab: Vocabulary) -> list[str]:
    problems = []
    extra = numbers_with_units(text) - profile_number_units(profile)
    if extra:
        problems.append(f"numbers not in profile: {sorted(extra)}")
    known = profile_mentions(profile, vocab)
    unknown = [vocab.name(k) for k in vocab.mentions(text) if k not in known]
    if unknown:
        problems.append(f"tools not in profile: {unknown}")
    if len(text) > 420:
        problems.append("too long")
    return problems


def job_pass(client: LLMClient, settings: Settings, content: TailoredResume,
             profile: MasterProfile, vocab: Vocabulary, title: str, company: str,
             job_id: int | None = None) -> dict[str, Any]:
    facts = profile.fact_map()
    fact_lines = [facts[i].text for i in content.summary_fact_ids] or \
        [f.text for f in profile.summary_facts[:3]]
    keys = content.skill_keys()
    prompt = (load_prompt("tailor_job").replace("{title}", title).replace("{company}", company)
              .replace("{focus}", ", ".join(vocab.name(k) for k in content.allowed_skill_keys[:8]))
              .replace("{facts}", "\n".join(f"- {t}" for t in fact_lines))
              .replace("{skills}", ", ".join(keys)))

    def fake() -> str:
        return json.dumps({"summary": content.summary_text, "skill_order": keys})

    task = _task(settings, "tailor_job", "screen")
    out: dict[str, Any] = {}
    try:
        data = client.complete(task, [{"role": "user", "content": prompt}], max_tokens=300,
                               json_mode=True, job_id=job_id, fake=fake).json()
    except LLMError as exc:
        log.warning("summary pass failed, keeping deterministic summary: %s", exc)
        return out
    summary = " ".join(str(data.get("summary", "")).split()) if isinstance(data, dict) else ""
    if summary:
        problems = summary_ok(summary, profile, vocab)
        if problems:
            log.info("rejected summary: %s", "; ".join(problems))
        else:
            out["summary"] = summary
    order = data.get("skill_order") if isinstance(data, dict) else None
    if isinstance(order, list) and set(order) <= set(keys):
        out["skill_order"] = [k for k in order if k in keys] + [k for k in keys if k not in order]
    return out
