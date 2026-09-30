from __future__ import annotations

import pytest

from jobhunter.context import load_ctx
from jobhunter.discover import JobPosting
from jobhunter.discover.store import upsert_job
from jobhunter.llm import LLMResult
from tests.pdfhelper import fake_to_pdf

AE_JD = """Senior Analytics Engineer
Requirements
- 6+ years of experience
- SQL, dbt, BigQuery, Looker and LookML
- Dagster orchestration
- Power BI dashboards
Nice to have
- Python, Snowflake
"""


@pytest.fixture
def ctx(persona_home, monkeypatch):
    import jobhunter.tailor.pipeline as pipeline

    monkeypatch.setattr(pipeline, "to_pdf", fake_to_pdf)
    c = load_ctx()
    yield c
    c.conn.close()


def add_job(ctx, title="Senior Analytics Engineer", company="Acme", jd=AE_JD * 2):
    job_id, _ = upsert_job(ctx.conn, JobPosting(company=company, title=title, source="manual",
                                                location="Bangalore", description=jd))
    with ctx.conn:
        ctx.conn.execute("UPDATE jobs SET status='fit' WHERE id=?", (job_id,))
    return ctx.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


class Scripted:
    """Stand-in LLM client: task -> list of responses (last one repeats)."""

    def __init__(self, real, script: dict[str, list[str]]):
        self.real = real
        self.script = script
        self.calls: list[str] = []
        self.settings = real.settings
        self.conn = real.conn

    def complete(self, task, messages, **kw):
        self.calls.append(task)
        replies = self.script.get(task)
        if not replies:
            return self.real.complete(task, messages, **kw)
        text = replies.pop(0) if len(replies) > 1 else replies[0]
        return LLMResult(text, "x", "scripted", task, 1, 1, 0.0, "c", True)
