"""M4: a tampered resume (invented tool, changed date, ...) is rejected every time."""

from __future__ import annotations

import copy
import json
import random

import pytest
from docx import Document
from docx.shared import Pt, RGBColor

from jobhunter.config import JHError
from jobhunter.critic import check_providers
from jobhunter.fit.jd import split_skills
from jobhunter.skills import default_catalog
from jobhunter.tailor.pipeline import tailor_job
from jobhunter.tailor.render import render_docx
from jobhunter.tailor.select import select
from jobhunter.tailor.verify import verify_content, verify_docx, verify_pdf
from tests.pdfhelper import make_pdf
from tests.tailor.conftest import AE_JD, Scripted, add_job


@pytest.fixture
def base(ctx):
    content = select(ctx.profile, ctx.vocab, split_skills(AE_JD, ctx.vocab),
                     "Senior Analytics Engineer", ctx.settings.tailor, job_id=1)
    assert verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor) == []
    return content


def checks(ctx, content):
    return {v.check for v in verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor)}


def first_bullet(content):
    return content.experience[0].bullets[0]


def test_invented_tool_in_bullet(ctx, base):
    c = copy.deepcopy(base)
    first_bullet(c).text += " using Kafka"
    assert "invented tool" in checks(ctx, c)


def test_invented_tools_rejected_every_time(ctx, base):
    have = set(ctx.profile.skill_map())
    in_text = ctx.vocab.mentions("\n".join(b.text for b in ctx.profile.bullet_map().values()))
    tools = [e for _, e in default_catalog().entries()
             if e.key not in have and e.key not in in_text and len(e.name) > 2]
    rng = random.Random(42)
    for _ in range(60):
        c = copy.deepcopy(base)
        bullets = c.all_bullets()
        target = rng.choice(bullets)
        tool = rng.choice(tools)
        target.text = f"{target.text} with {tool.name}"
        assert checks(ctx, c) & {"invented tool", "tool not in source bullet"}, tool.key


def test_invented_number(ctx, base):
    c = copy.deepcopy(base)
    first_bullet(c).text = first_bullet(c).text.replace("120", "450").replace("95", "99")
    assert "invented number" in checks(ctx, c)


def test_invented_number_in_summary(ctx, base):
    c = copy.deepcopy(base)
    c.summary_text = "12 years in analytics engineering."
    assert "invented number" in checks(ctx, c)


def test_tool_from_other_bullet_not_allowed(ctx, base):
    c = copy.deepcopy(base)
    b = next(b for b in c.all_bullets() if b.id == "w_northwind_b4")
    b.text += " in LookML"  # LookML is real, but this bullet doesn't prove it
    assert "tool not in source bullet" in checks(ctx, c)


def test_self_attested_skill_inside_bullet(ctx, base):
    c = copy.deepcopy(base)
    first_bullet(c).text += " and Power BI"
    assert "self-attested skill in bullet" in checks(ctx, c)


def test_familiar_skill_inside_bullet(ctx, base):
    c = copy.deepcopy(base)
    first_bullet(c).text += " on Snowflake"
    assert "familiar skill in bullet" in checks(ctx, c)


def test_unknown_or_moved_bullet(ctx, base):
    c = copy.deepcopy(base)
    first_bullet(c).id = "w_invented_b1"
    assert "unknown id" in checks(ctx, c)
    c = copy.deepcopy(base)
    c.experience[0].bullets.append(copy.deepcopy(c.experience[1].bullets[0]))
    assert "moved bullet" in checks(ctx, c)


def test_skills_limits(ctx, base):
    c = copy.deepcopy(base)
    c.skills[0].keys.append("kafka")
    assert "invented tool" in checks(ctx, c)
    c = copy.deepcopy(base)
    c.skills[0].keys.append("excel")  # real skill, but the JD doesn't ask for it
    assert "skill not asked by JD" in checks(ctx, c)
    c = copy.deepcopy(base)
    c.skills = c.skills * 2
    got = checks(ctx, c)
    assert {"too many skill lines", "duplicate skill"} <= got


def test_keyword_stuffing(ctx, base):
    c = copy.deepcopy(base)
    c.summary_text = "SQL expert. SQL, SQL."
    assert "keyword stuffing" in checks(ctx, c)


def test_claimed_gap(ctx, base):
    c = copy.deepcopy(base)
    c.gaps["missing_keys"] = ["dbt"]
    assert "claimed a gap" in checks(ctx, c)


# ---------------------------------------------------------------- DOCX tampering


@pytest.fixture
def docx_path(ctx, base, persona_home, tmp_path):
    path = render_docx(persona_home / "profile" / "base_resume.docx", tmp_path / "r.docx", base,
                       ctx.raw_profile, ctx.vocab, ctx.settings.tailor)
    assert verify_docx(path, base, ctx.raw_profile, ctx.profile, ctx.vocab,
                       ctx.settings.tailor) == []
    return path


def tamper(path, old, new):
    doc = Document(str(path))
    hit = False
    for p in doc.paragraphs:
        for r in p.runs:
            if old in r.text:
                r.text = r.text.replace(old, new)
                hit = True
    assert hit, f"'{old}' not found"
    doc.save(str(path))


def docx_checks(ctx, base, path):
    return {v.check for v in verify_docx(path, base, ctx.raw_profile, ctx.profile, ctx.vocab,
                                         ctx.settings.tailor)}


@pytest.mark.parametrize("old,new,expected", [
    ("Mar 2021", "Jan 2020", "protected field changed"),
    ("Jun 2017", "Jun 2015", "unknown date"),
    ("Senior Analytics Engineer", "Lead Analytics Engineer", "protected field changed"),
    ("Northwind Analytics", "Google", "protected field changed"),
    ("Example Institute of Technology", "IIT Bombay", "protected field changed"),
    ("asha.testperson@example.com", "someone@example.com", "protected field changed"),
    ("Python data-quality checks", "Python and Kubernetes data-quality checks", "invented tool"),
])
def test_tampered_docx_rejected(ctx, base, docx_path, old, new, expected):
    tamper(docx_path, old, new)
    assert expected in docx_checks(ctx, base, docx_path)


def test_hidden_and_white_text_rejected(ctx, base, docx_path):
    doc = Document(str(docx_path))
    p = doc.add_paragraph()
    r = p.add_run("Kubernetes Spark Kafka")
    r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    p2 = doc.add_paragraph()
    r2 = p2.add_run("Snowflake Dagster")
    r2.font.size = Pt(1)
    p3 = doc.add_paragraph()
    r3 = p3.add_run("hidden words")
    r3.font.hidden = True
    doc.save(str(docx_path))
    problems = [str(v) for v in verify_docx(docx_path, base, ctx.raw_profile, ctx.profile,
                                            ctx.vocab, ctx.settings.tailor)]
    joined = " ".join(problems)
    assert "white text" in joined and "tiny text" in joined and "hidden text" in joined


def test_pdf_checks(ctx, tmp_path):
    ok = make_pdf(tmp_path / "ok.pdf", [["Experience " * 10, "Skills " * 10, "Education " * 10]])
    assert verify_pdf(ok, ctx.settings.tailor) == []
    long = make_pdf(tmp_path / "long.pdf", [["Experience Skills Education " * 10]] * 3)
    assert "too many pages" in {v.check for v in verify_pdf(long, ctx.settings.tailor)}
    empty = make_pdf(tmp_path / "e.pdf", [[""]])
    assert {v.check for v in verify_pdf(empty, ctx.settings.tailor)} >= {"pdf text"}
    junk = tmp_path / "junk.pdf"
    junk.write_bytes(b"not a pdf")
    assert {v.check for v in verify_pdf(junk, ctx.settings.tailor)} == {"pdf unreadable"}


# ---------------------------------------------------------------- critic


def test_critic_must_use_other_provider(ctx):
    settings = ctx.settings.model_copy(deep=True)
    settings.models["critic"] = settings.models["tailor"].model_copy()
    with pytest.raises(JHError, match="different provider"):
        check_providers(settings)


REVISE = json.dumps({"alignment": 0.5, "clarity": 0.6, "stuffing": False,
                     "red_flags": ["vague impact"],
                     "revisions": [{"bullet_id": "w_northwind_b4", "suggestion": "sharper verb"}],
                     "verdict": "revise"})
PASS = json.dumps({"alignment": 0.9, "clarity": 0.9, "stuffing": False, "red_flags": [],
                   "revisions": [], "verdict": "pass"})


def test_critic_revise_then_pass(ctx):
    ctx.client = Scripted(ctx.client, {"critic": [REVISE, PASS]})
    out = tailor_job(ctx, add_job(ctx))
    assert out.status == "ready" and out.critic.verdict == "pass"
    assert ctx.client.calls.count("critic") == 2
    row = ctx.conn.execute("SELECT revisions FROM resume_versions WHERE id=?",
                           (out.resume_version_id,)).fetchone()
    assert row["revisions"] == 1


def test_critic_keeps_failing_goes_to_human_queue(ctx):
    ctx.client = Scripted(ctx.client, {"critic": [REVISE]})
    out = tailor_job(ctx, add_job(ctx))
    assert out.status == "human"
    assert ctx.client.calls.count("critic") == 3  # first review + 2 revision loops
    item = ctx.conn.execute("SELECT * FROM human_queue WHERE reason='critic'").fetchone()
    assert item is not None and "vague impact" in item["detail"]


def test_verify_failure_never_reaches_ready(ctx, monkeypatch):
    import jobhunter.tailor.pipeline as pipeline
    from jobhunter.tailor.verify import Violation

    monkeypatch.setattr(pipeline, "verify_docx",
                        lambda *a, **k: [Violation("protected field changed", "x")])
    out = tailor_job(ctx, add_job(ctx))
    assert out.status == "human" and out.violations
    row = ctx.conn.execute("SELECT verified FROM resume_versions WHERE id=?",
                           (out.resume_version_id,)).fetchone()
    assert row["verified"] == 0
