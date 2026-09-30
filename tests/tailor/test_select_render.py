from __future__ import annotations

import json
from pathlib import Path

import pytest
from docx import Document

from jobhunter.fit.jd import split_skills
from jobhunter.tailor.content import TailoredResume, resume_text
from jobhunter.tailor.pipeline import tailor_job
from jobhunter.tailor.render import render_docx, to_pdf
from jobhunter.tailor.select import family, select
from jobhunter.tailor.verify import pdf_info, verify_content
from tests.tailor.conftest import AE_JD, Scripted, add_job

GOLDEN = Path(__file__).parent / "golden"


def _select(ctx, jd=AE_JD, title="Senior Analytics Engineer"):
    return select(ctx.profile, ctx.vocab, split_skills(f"{title}\n{jd}", ctx.vocab), title,
                  ctx.settings.tailor, job_id=1)


def test_family():
    assert family("Senior Analytics Engineer") == "analytics_engineer"
    assert family("Looker Developer") == "bi_developer"
    assert family("Manager, Business Intelligence") == "analytics_lead"
    assert family("Data Engineer (GCP)") == "data_engineer"


def test_selection_is_honest_and_within_limits(ctx):
    content = _select(ctx)
    assert verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor) == []
    keys = content.skill_keys()
    assert len(keys) <= 14 and len(content.skills) <= 5
    assert set(keys) <= set(content.allowed_skill_keys)
    counts = ctx.vocab.find(resume_text(content, ctx.profile, ctx.vocab.name))
    assert all(counts.get(k, 0) <= 2 for k in content.jd_keywords)


def test_gap_based_matching(ctx):
    content = _select(ctx)
    assert content.gaps["equivalent"] == {"dagster": "airflow"}
    assert "airflow" in content.skill_keys()
    text = resume_text(content, ctx.profile, ctx.vocab.name, include_protected=True)
    assert "Dagster" not in text, "a missing JD tool must never be claimed"


def test_skills_only_what_jd_asks(ctx):
    content = _select(ctx, jd="Requirements\n- SQL and Excel reporting\n" * 3,
                      title="Data Analyst")
    assert set(content.skill_keys()) <= {"sql", "excel", "dashboards"}
    assert "looker" not in content.skill_keys()


def test_all_roles_kept_in_date_order(ctx):
    content = _select(ctx)
    assert [r.work_id for r in content.experience] == ["w_northwind", "w_contoso", "w_contoso_sr"]


def test_familiar_bullets_excluded(ctx):
    profile = ctx.profile
    bullet = profile.bullet_map()["w_contoso_sr_b1"]
    familiar = profile.model_copy(update={"skills": [
        s.model_copy(update={"level": "familiar"}) if s.key == "tableau" else s
        for s in profile.skills]})
    jd = "Requirements\n- Tableau dashboards\n- SQL\n"
    content = select(familiar, ctx.vocab, split_skills(jd, ctx.vocab), "BI Developer",
                     ctx.settings.tailor)
    assert bullet.id not in {b.id for b in content.all_bullets()}
    assert "tableau" in content.skill_keys()  # familiar: skills section is fine


def test_golden_selection(ctx):
    content = _select(ctx)
    got = {
        "cluster": content.cluster,
        "summary_fact_ids": content.summary_fact_ids,
        "experience": {r.work_id: [b.id for b in r.bullets] for r in content.experience},
        "projects": [p.project_id for p in content.projects],
        "skills": [[s.label, s.keys] for s in content.skills],
        "gaps": content.gaps,
    }
    path = GOLDEN / "senior_analytics_engineer.json"
    if not path.exists():  # first run writes the golden file; review it, then commit
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(got, indent=2) + "\n", encoding="utf-8")
    assert got == json.loads(path.read_text(encoding="utf-8"))


def test_render_preserves_styles(ctx, persona_home, tmp_path):
    content = _select(ctx)
    out = render_docx(persona_home / "profile" / "base_resume.docx", tmp_path / "r.docx", content,
                      ctx.raw_profile, ctx.vocab, ctx.settings.tailor)
    doc = Document(str(out))
    paras = [p for p in doc.paragraphs if p.text.strip()]
    assert paras[0].text == "Asha Testperson" and paras[0].runs[0].bold  # header untouched
    headings = [p.text for p in paras if p.style.name == "Heading 1"]
    assert headings == ["Summary", "Experience", "Projects", "Skills", "Education", "Certifications"]
    assert doc.styles["Normal"].font.name == "Georgia"
    role = next(p for p in paras if p.text.startswith("Senior Analytics Engineer, Northwind"))
    assert role.runs[0].bold and role.text.endswith("Mar 2021 - Present")
    bullets = [p for p in paras if p.style.name == "List Bullet"]
    assert bullets and all(not p.text.startswith("Old") for p in paras)
    assert len(bullets) == len(content.all_bullets())
    assert any(p.text.startswith("Data Engineering: ") or ":" in p.text for p in paras)


def test_pipeline_ready_with_files_and_sha(ctx):
    job = add_job(ctx)
    out = tailor_job(ctx, job)
    assert out.status == "ready", out.violations
    row = ctx.conn.execute("SELECT * FROM resume_versions WHERE id=?",
                           (out.resume_version_id,)).fetchone()
    assert row["verified"] == 1 and len(row["sha256"]) == 64 and len(row["pdf_sha256"]) == 64
    assert Path(row["path"]).exists() and Path(row["pdf_path"]).exists()
    content = TailoredResume.from_json(row["content_json"])
    assert content.gaps["equivalent"] == {"dagster": "airflow"}
    job_row = ctx.conn.execute("SELECT * FROM jobs WHERE id=?", (job["id"],)).fetchone()
    assert job_row["status"] == "ready" and "dagster" in job_row["gaps_json"]
    pages, text = pdf_info(Path(row["pdf_path"]))
    for heading in ("Summary", "Experience", "Skills", "Education"):
        assert heading in text


def test_cluster_variant_reused(ctx):
    tailor_job(ctx, add_job(ctx, company="Acme"))
    n1 = ctx.conn.execute("SELECT COUNT(*) FROM llm_calls WHERE task='tailor'").fetchone()[0]
    tailor_job(ctx, add_job(ctx, company="Globex"))
    n2 = ctx.conn.execute("SELECT COUNT(*) FROM llm_calls WHERE task='tailor'").fetchone()[0]
    assert n2 == n1, "second job in the same cluster must reuse the cached rewording"
    assert ctx.conn.execute("SELECT COUNT(*) FROM tailor_variants").fetchone()[0] == 1


def test_llm_rewrite_with_invented_tool_is_discarded(ctx):
    bad = json.dumps({"bullets": [
        {"id": "w_northwind_b2", "text": "Built dbt models and Dagster jobs loading 120 GB/day"
                                          " from Postgres into BigQuery and Snowflake"},
        {"id": "w_northwind_b4", "text": "Wrote Python checks catching 99% of broken loads"},
        {"id": "w_contoso_b1", "text": "Automated weekly SQL and Excel sales reporting, saving"
                                        " 10 hours a week"},
    ]})
    ctx.client = Scripted(ctx.client, {"tailor": [bad]})
    out = tailor_job(ctx, add_job(ctx), skip_critic=True)
    content = TailoredResume.from_json(ctx.conn.execute(
        "SELECT content_json FROM resume_versions WHERE id=?", (out.resume_version_id,)
    ).fetchone()[0])
    texts = {b.id: b.text for b in content.all_bullets()}
    original = ctx.profile.bullet_map()
    assert texts["w_northwind_b2"] == original["w_northwind_b2"].text  # Dagster/Snowflake rejected
    assert texts["w_northwind_b4"] == original["w_northwind_b4"].text  # 99% rejected
    assert texts["w_contoso_b1"].startswith("Automated weekly SQL")      # honest rewording kept
    assert out.status == "ready"


def _real_soffice_works(tmp_path) -> bool:
    from jobhunter.tools import find_soffice

    if find_soffice() is None:
        return False
    from docx import Document as D

    d = D()
    d.add_paragraph("probe")
    p = tmp_path / "probe.docx"
    d.save(str(p))
    try:
        to_pdf(p, timeout=90)
        return True
    except Exception:  # noqa: BLE001
        return False


def test_real_libreoffice_pdf_round_trip(ctx, persona_home, tmp_path):
    if not _real_soffice_works(tmp_path):
        pytest.skip("LibreOffice Writer not available here (runs on your laptop)")
    content = _select(ctx)
    docx = render_docx(persona_home / "profile" / "base_resume.docx", tmp_path / "r.docx", content,
                       ctx.raw_profile, ctx.vocab, ctx.settings.tailor)
    pages, text = pdf_info(to_pdf(docx))
    assert pages <= 2
    for heading in ("Summary", "Experience", "Projects", "Skills", "Education"):
        assert heading in text


def test_cli_tailor_resume_verify(ctx, persona_home):
    from typer.testing import CliRunner

    from jobhunter.cli import app

    job = add_job(ctx)
    runner = CliRunner()
    res = runner.invoke(app, ["tailor"])
    assert res.exit_code == 0 and f"job {job['id']}: ready" in res.output, res.output
    res = runner.invoke(app, ["resume", str(job["id"])])
    assert "verified=True" in res.output and "featured-instead={'dagster': 'airflow'}" in res.output
    vid = ctx.conn.execute("SELECT id FROM resume_versions").fetchone()[0]
    res = runner.invoke(app, ["verify", str(vid)])
    assert res.exit_code == 0 and "PASS" in res.output, res.output
