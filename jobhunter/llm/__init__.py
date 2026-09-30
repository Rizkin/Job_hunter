"""Provider-agnostic LLM client with a cost ledger and hard per-provider budget stops.

Every call:
1. resolves the (provider, model) for the task from settings;
2. estimates the worst-case cost (input estimate + max output tokens) and refuses the
   call if spent + estimate would exceed that provider's budget (`BudgetExceeded`);
3. calls litellm (or, in offline mode, a canned fake response);
4. writes an `llm_calls` row and logs provider, model, task, tokens, cost, latency,
   budget remaining and outcome. Prompt/response bodies go to `data/logs/llm/<call_id>.json`
   only when `JH_LOG_LLM_BODIES=1`.

Offline mode: `JH_LLM_FAKE=1` (CLI: `--fake-llm`). Callers pass `fake=` (a function that
returns the canned text) so the whole pipeline runs locally with zero spend.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jobhunter import paths
from jobhunter.config import JHError, api_key_env
from jobhunter.logging import get_logger, redact, run_id
from jobhunter.models import PROVIDERS, Settings

log = get_logger("llm")

# Never fetch litellm's price list from the internet at import time.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

# Used when litellm has no price for a model: deliberately pessimistic (USD per 1M tokens).
FALLBACK_PRICE_PER_MTOK = {"input": 15.0, "output": 75.0}

LITELLM_PREFIX = {"openrouter": "openrouter/", "anthropic": "anthropic/", "openai": "openai/"}


class BudgetExceeded(JHError):
    pass


class LLMError(JHError):
    pass


def fake_mode() -> bool:
    return os.environ.get("JH_LLM_FAKE", "").strip().lower() in ("1", "true", "yes", "on")


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    task: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    call_id: str
    fake: bool

    def json(self) -> Any:
        return parse_json(self.text)


def parse_json(text: str) -> Any:
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.S)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = min((i for i in (cleaned.find("{"), cleaned.find("[")) if i >= 0), default=-1)
        if start >= 0:
            end = max(cleaned.rfind("}"), cleaned.rfind("]"))
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                pass
    raise LLMError(f"model did not return valid JSON: {redact(text[:200])!r}")


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 3)  # pessimistic: ~3 chars/token


def spent(conn: sqlite3.Connection, provider: str) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(cost_usd),0) FROM llm_calls WHERE provider=?", (provider,)
    ).fetchone()
    return float(row[0])


def budget_status(conn: sqlite3.Connection, settings: Settings) -> list[dict[str, Any]]:
    """Spend, cap, remaining and projected days left per provider."""
    out = []
    for provider in PROVIDERS:
        cap = settings.budgets_usd.get(provider)  # type: ignore[call-overload]
        used = spent(conn, provider)
        week = conn.execute(
            "SELECT COALESCE(SUM(cost_usd),0), MIN(created_at) FROM llm_calls"
            " WHERE provider=? AND created_at >= datetime('now','-7 days')",
            (provider,),
        ).fetchone()
        calls = conn.execute(
            "SELECT COUNT(*) FROM llm_calls WHERE provider=? AND outcome IN ('ok','fake')",
            (provider,),
        ).fetchone()[0]
        per_day = None
        if week[0] and week[1]:
            first = conn.execute("SELECT julianday('now') - julianday(?)", (week[1],)).fetchone()[0]
            days = max(1.0, float(first))
            per_day = float(week[0]) / days
        remaining = None if cap is None else max(0.0, cap - used)
        days_left = None
        if remaining is not None and per_day:
            days_left = remaining / per_day
        out.append({"provider": provider, "cap": cap, "spent": used, "remaining": remaining,
                    "calls": calls, "per_day": per_day, "days_left": days_left})
    return out


def _price(model_id: str, input_tokens: int, output_tokens: int) -> float:
    try:
        import litellm

        cin, cout = litellm.cost_per_token(
            model=model_id, prompt_tokens=input_tokens, completion_tokens=output_tokens
        )
        return float(cin + cout)
    except Exception:  # noqa: BLE001 - unknown model: be pessimistic
        return (input_tokens * FALLBACK_PRICE_PER_MTOK["input"]
                + output_tokens * FALLBACK_PRICE_PER_MTOK["output"]) / 1_000_000


class LLMClient:
    def __init__(self, settings: Settings, conn: sqlite3.Connection,
                 completion_fn: Callable[..., Any] | None = None) -> None:
        self.settings = settings
        self.conn = conn
        self._completion_fn = completion_fn  # injectable for tests

    def remaining(self, provider: str) -> float:
        cap = self.settings.budgets_usd.get(provider)  # type: ignore[call-overload]
        if cap is None:
            return 0.0
        return cap - spent(self.conn, provider)

    def complete(
        self,
        task: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 800,
        json_mode: bool = False,
        job_id: int | None = None,
        fake: Callable[[], str] | None = None,
        temperature: float = 0.2,
    ) -> LLMResult:
        choice = self.settings.model_for(task)
        provider, model = choice.provider, choice.model
        call_id = uuid.uuid4().hex[:12]
        prompt_text = "\n".join(m.get("content", "") for m in messages)
        est_in = estimate_tokens(prompt_text)
        is_fake = fake_mode()

        if not is_fake:
            if provider not in self.settings.budgets_usd:
                raise BudgetExceeded(
                    f"no budget set for provider '{provider}' in config/settings.yaml budgets_usd;"
                    " refusing to call"
                )
            if model.strip().upper() == "REPLACE" or not model.strip():
                raise LLMError(f"settings.models.{task}.model is a placeholder; set a real model id")
            estimate = _price(LITELLM_PREFIX[provider] + model, est_in, max_tokens)
            remaining = self.remaining(provider)
            if estimate > remaining:
                self._ledger(call_id, provider, model, task, 0, 0, 0.0, 0, "budget_stop", False,
                             job_id)
                log.warning(
                    "budget stop: %s has $%.4f left, call needs up to $%.4f",
                    provider, remaining, estimate,
                    extra={"data": {"provider": provider, "task": task, "remaining": remaining,
                                    "estimate": estimate}},
                )
                raise BudgetExceeded(
                    f"{provider} budget exhausted: ${remaining:.4f} left, next {task} call may cost"
                    f" up to ${estimate:.4f}. Raise budgets_usd.{provider} in config/settings.yaml"
                    " or use --fake-llm."
                )

        start = time.perf_counter()
        try:
            if is_fake:
                text = fake() if fake else "{}"
                in_tok, out_tok, cost = est_in, estimate_tokens(text), 0.0
            else:
                text, in_tok, out_tok, cost = self._real_call(
                    provider, model, messages, max_tokens, json_mode, temperature
                )
        except BudgetExceeded:
            raise
        except Exception as exc:
            latency = round((time.perf_counter() - start) * 1000)
            self._ledger(call_id, provider, model, task, est_in, 0, 0.0, latency, "error", is_fake,
                         job_id)
            log.error("llm call failed: %s %s %s: %s", provider, model, task, redact(str(exc)),
                      exc_info=True)
            raise LLMError(f"{provider}/{model} call for {task} failed: {redact(str(exc))}") from exc

        latency = round((time.perf_counter() - start) * 1000)
        outcome = "fake" if is_fake else "ok"
        self._ledger(call_id, provider, model, task, in_tok, out_tok, cost, latency, outcome,
                     is_fake, job_id)
        remaining_after = self.remaining(provider)
        log.info(
            "llm %s %s/%s in=%d out=%d $%.5f %dms left=$%.4f%s",
            task, provider, model, in_tok, out_tok, cost, latency, remaining_after,
            " (fake)" if is_fake else "",
            extra={"data": {"call_id": call_id, "provider": provider, "model": model,
                            "task": task, "input_tokens": in_tok, "output_tokens": out_tok,
                            "cost_usd": cost, "latency_ms": latency,
                            "budget_remaining": remaining_after, "outcome": outcome}},
        )
        if os.environ.get("JH_LOG_LLM_BODIES") == "1":
            body_dir = paths.logs_dir() / "llm"
            body_dir.mkdir(parents=True, exist_ok=True)
            (body_dir / f"{call_id}.json").write_text(
                redact(json.dumps({"task": task, "provider": provider, "model": model,
                                   "messages": messages, "response": text}, indent=2)),
                encoding="utf-8",
            )
        return LLMResult(text, provider, model, task, in_tok, out_tok, cost, call_id, is_fake)

    def _real_call(self, provider: str, model: str, messages: list[dict[str, str]],
                   max_tokens: int, json_mode: bool, temperature: float
                   ) -> tuple[str, int, int, float]:
        key = os.environ.get(api_key_env(provider))
        if not key:
            raise LLMError(f"{api_key_env(provider)} is not set (put it in .env)")
        model_id = LITELLM_PREFIX[provider] + model
        kwargs: dict[str, Any] = {"model": model_id, "messages": messages, "api_key": key,
                                  "max_tokens": max_tokens, "temperature": temperature}
        if json_mode and provider in ("openai", "openrouter"):
            kwargs["response_format"] = {"type": "json_object"}
        fn = self._completion_fn
        if fn is None:
            import litellm

            litellm.telemetry = False
            fn = litellm.completion
        resp = fn(**kwargs)
        text = resp.choices[0].message.content or ""
        usage = getattr(resp, "usage", None)
        in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
        out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
        cost = None
        try:
            import litellm

            cost = float(litellm.completion_cost(completion_response=resp))
        except Exception:  # noqa: BLE001
            cost = None
        if not cost:
            cost = _price(model_id, in_tok, out_tok)
        return text, in_tok, out_tok, cost

    def _ledger(self, call_id: str, provider: str, model: str, task: str, in_tok: int,
                out_tok: int, cost: float, latency: int, outcome: str, fake: bool,
                job_id: int | None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO llm_calls(call_id, run_id, provider, model, task, input_tokens,"
                " output_tokens, cost_usd, latency_ms, outcome, fake, job_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (call_id, run_id(), provider, model, task, in_tok, out_tok, cost, latency,
                 outcome, int(fake), job_id),
            )
