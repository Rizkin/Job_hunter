from __future__ import annotations

from types import SimpleNamespace

import pytest

from jobhunter import db
from jobhunter.config import load_settings
from jobhunter.llm import BudgetExceeded, LLMClient, LLMError, budget_status, parse_json, spent

TABLES = {"jobs", "job_sources", "fit_scores", "resume_versions", "applications", "llm_calls",
          "events", "human_queue"}


def test_schema_created_and_idempotent(tmp_path):
    c = db.connect(tmp_path / "x.sqlite")
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names
    assert db.migrate(c) == []
    assert db.pending_migrations(c) == []
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_human_queue_dedupes(conn):
    a = db.add_human_item(conn, None, "needs_jd", "x")
    b = db.add_human_item(conn, None, "needs_jd", "x")
    assert a == b


def _fake_resp(text="{\"ok\": true}", pin=100, pout=20):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
        usage=SimpleNamespace(prompt_tokens=pin, completion_tokens=pout),
    )


def test_fake_mode_records_zero_cost(conn):
    client = LLMClient(load_settings(), conn)
    res = client.complete("screen", [{"role": "user", "content": "hi"}], fake=lambda: '{"a":1}')
    assert res.fake and res.cost_usd == 0 and res.json() == {"a": 1}
    row = conn.execute("SELECT * FROM llm_calls").fetchone()
    assert row["outcome"] == "fake" and row["provider"] == "openrouter"


def test_real_path_uses_injected_completion_and_ledger(conn, monkeypatch):
    monkeypatch.delenv("JH_LLM_FAKE")
    monkeypatch.setenv("JH_OPENROUTER_API_KEY", "sk-or-test-000000000")
    calls = []

    def completion(**kw):
        calls.append(kw)
        return _fake_resp()

    client = LLMClient(load_settings(), conn, completion_fn=completion)
    res = client.complete("screen", [{"role": "user", "content": "hello"}], max_tokens=50)
    assert calls[0]["model"] == "openrouter/test/cheap-model"
    assert res.cost_usd > 0  # unknown model -> pessimistic fallback price
    assert spent(conn, "openrouter") == pytest.approx(res.cost_usd)


def test_budget_hard_stop_before_call(conn, monkeypatch):
    monkeypatch.delenv("JH_LLM_FAKE")
    monkeypatch.setenv("JH_OPENROUTER_API_KEY", "sk-or-test-000000000")
    with conn:
        conn.execute("INSERT INTO llm_calls(call_id, provider, model, task, cost_usd, outcome)"
                     " VALUES ('x','openrouter','m','screen',0.9999,'ok')")
    called = []
    client = LLMClient(load_settings(), conn, completion_fn=lambda **kw: called.append(1))
    with pytest.raises(BudgetExceeded):
        client.complete("screen", [{"role": "user", "content": "x" * 3000}], max_tokens=800)
    assert not called, "the provider must never be called once the budget would be exceeded"
    assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE outcome='budget_stop'").fetchone()[0]


def test_missing_key_is_clear(conn, monkeypatch):
    monkeypatch.delenv("JH_LLM_FAKE")
    client = LLMClient(load_settings(), conn, completion_fn=lambda **kw: _fake_resp())
    with pytest.raises(LLMError, match="JH_OPENROUTER_API_KEY"):
        client.complete("screen", [{"role": "user", "content": "x"}])


def test_budget_status(conn):
    with conn:
        conn.execute("INSERT INTO llm_calls(call_id, provider, model, task, cost_usd, outcome)"
                     " VALUES ('x','anthropic','m','tailor',0.25,'ok')")
    rows = {r["provider"]: r for r in budget_status(conn, load_settings())}
    assert rows["anthropic"]["remaining"] == pytest.approx(0.75)
    assert rows["anthropic"]["days_left"] == pytest.approx(3.0)


def test_parse_json_fenced():
    assert parse_json("```json\n{\"a\": 2}\n```") == {"a": 2}
    assert parse_json("Sure! {\"a\": 3} done") == {"a": 3}
    with pytest.raises(LLMError):
        parse_json("nope")
