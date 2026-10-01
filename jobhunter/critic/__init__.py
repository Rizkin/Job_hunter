"""Critic: an LLM on a DIFFERENT provider than the tailor reviews JD alignment, clarity,
keyword stuffing and red flags. Its suggestions only drive rewording (re-verified)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

from jobhunter.config import JHError
from jobhunter.llm import LLMClient, LLMError
from jobhunter.models import Settings
from jobhunter.prompts import load as load_prompt


@dataclass
class CriticResult:
    verdict: str                      # pass | revise
    alignment: float = 0.0
    clarity: float = 0.0
    stuffing: bool = False
    red_flags: list[str] = field(default_factory=list)
    revisions: list[dict[str, str]] = field(default_factory=list)
    model: str = ""

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def check_providers(settings: Settings) -> None:
    tailor, critic = settings.models.get("tailor"), settings.models.get("critic")
    if tailor is None or critic is None:
        raise JHError("config/settings.yaml needs models.tailor and models.critic")
    if tailor.provider == critic.provider:
        raise JHError(f"critic must use a different provider than the tailor (both are"
                      f" '{tailor.provider}'); change models.critic.provider")


def _num(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return 0.0


def parse_verdict(data: Any, bullet_ids: set[str], model: str = "") -> CriticResult:
    """Turn a critic's JSON into a CriticResult. Per-bullet suggestions for ids that aren't in
    the resume are dropped; anything other than verdict 'pass' counts as 'revise'."""
    if not isinstance(data, dict):
        return CriticResult(verdict="revise", red_flags=["critic returned no JSON object"])
    revisions = [
        {"bullet_id": str(r.get("bullet_id")), "suggestion": str(r.get("suggestion", ""))[:300]}
        for r in data.get("revisions") or [] if isinstance(r, dict)
        and str(r.get("bullet_id")) in bullet_ids
    ]
    verdict = "pass" if str(data.get("verdict", "")).lower() == "pass" else "revise"
    return CriticResult(verdict=verdict, alignment=_num(data.get("alignment")),
                        clarity=_num(data.get("clarity")), stuffing=bool(data.get("stuffing")),
                        red_flags=[str(x)[:200] for x in data.get("red_flags") or []][:10],
                        revisions=revisions, model=model)


def critique(client: LLMClient, settings: Settings, *, title: str, company: str, jd: str,
             resume: str, bullet_ids: set[str], fake_verdict: dict[str, Any] | None = None,
             job_id: int | None = None) -> CriticResult:
    check_providers(settings)
    prompt = (load_prompt("critic").replace("{title}", title).replace("{company}", company)
              .replace("{jd}", jd[:5000]).replace("{resume}", resume[:6000]))

    def fake() -> str:
        return json.dumps(fake_verdict or {"alignment": 0.8, "clarity": 0.8, "stuffing": False,
                                           "red_flags": [], "revisions": [], "verdict": "pass"})

    try:
        res = client.complete("critic", [{"role": "user", "content": prompt}], max_tokens=700,
                              json_mode=True, job_id=job_id, fake=fake)
        data = res.json()
    except LLMError as exc:
        return CriticResult(verdict="revise", red_flags=[f"critic failed: {exc}"])
    return parse_verdict(data, bullet_ids, f"{res.provider}/{res.model}")
