import json

from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.config import load_effective_profile
from jobhunter.context import load_ctx
from jobhunter.discover import JobPosting
from jobhunter.discover.store import upsert_job
from jobhunter.fit.pipeline import score_job
from jobhunter.fit.rubric import keyword_score, profile_slice, validate_rubric
from jobhunter.skills import build_vocabulary


def test_keyword_score_equivalents(persona_home):
    profile = load_effective_profile()
    vocab = build_vocabulary(profile)
    ks = keyword_score("Analytics Engineer", "Requirements\n- Dagster\n- SQL\n- Kafka", profile,
                       vocab)
    assert ks.equivalent == {"dagster": "airflow"}
    assert ks.missing == ["kafka"] and "sql" in ks.matched
    assert 0.4 < ks.score < 0.6


def test_validate_rejects_invented_evidence(persona_home):
    profile = load_effective_profile()
    data = {"must_haves_matched": [
        {"requirement": "SQL", "evidence": ["w_northwind_b2"]},
        {"requirement": "Kafka", "evidence": ["w_fake_b9"]},
        {"requirement": "Power BI", "evidence": ["skill:power-bi"]},
        {"requirement": "Spark", "evidence": ["skill:spark"]},
    ], "must_haves_missing": ["Dagster"], "score": 0.9}
    res = validate_rubric(data, profile)
    assert [m["requirement"] for m in res.matched] == ["SQL", "Power BI"]
    assert {m["requirement"] for m in res.missing} == {"Kafka", "Spark", "Dagster"}
    assert res.score == 0.45  # scaled by 2/4 valid matches
    assert any("w_fake_b9" in n for n in res.notes)


def test_validate_clamps_score(persona_home):
    profile = load_effective_profile()
    assert validate_rubric({"score": 7}, profile).score == 1.0
    assert validate_rubric({"score": "high"}, profile).score == 0.0


def test_profile_slice_is_compact(persona_home):
    profile = load_effective_profile()
    text = profile_slice(profile, ["looker"], max_bullets=3)
    assert "power-bi | Power BI | working | self-attested" in text
    assert text.count("\nw_") + text.count("\np_") <= 3


def _job(conn, **kw):
    base = dict(company="Acme", title="Analytics Engineer", source="manual",
                location="Bangalore", description=("Requirements: 6+ years. SQL, dbt, BigQuery, "
                                                   "Looker, Airflow. ") * 5)
    base.update(kw)
    job_id, _ = upsert_job(conn, JobPosting(**base))
    return conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


def _score(conn, job):
    ctx = load_ctx(conn=conn)
    return score_job(conn, job, profile=ctx.profile, constraints=ctx.constraints,
                     settings=ctx.settings, vocab=ctx.vocab, client=ctx.client)


def test_pipeline_fit_records_everything(conn):
    job = _job(conn)
    out = _score(conn, job)
    assert out.status == "fit" and out.score >= 0.6
    stages = [r["stage"] for r in conn.execute("SELECT stage FROM fit_scores WHERE job_id=?",
                                               (job["id"],))]
    assert stages == ["prefilter", "rubric"]
    assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE task='screen'").fetchone()[0] == 1
    events = [r["stage"] for r in conn.execute("SELECT stage FROM events WHERE job_id=?",
                                               (job["id"],))]
    assert "filter" in events and "score" in events


def test_pipeline_prefilter_archives_without_llm(conn):
    job = _job(conn, company="Blocked Corp")
    out = _score(conn, job)
    assert out.status == "archived" and "blocked" in out.reasons[0]
    assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0


def test_pipeline_low_keywords_skip_llm(conn):
    job = _job(conn, title="ML Engineer",
               description="Requirements: 6+ years PyTorch, TensorFlow, Kubernetes, MLflow. " * 5)
    out = _score(conn, job)
    assert out.status == "archived" and "no LLM call" in out.reasons[0]
    assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0
    gaps = json.loads(conn.execute("SELECT gaps_json FROM jobs WHERE id=?", (job["id"],))
                      .fetchone()[0])
    assert "PyTorch" in gaps["missing"]


def test_cli_score_and_eval(persona_home):
    from tests.fixtures.persona import __file__ as _  # noqa: F401

    runner = CliRunner()
    jd = persona_home / "jd.txt"
    jd.write_text(("Requirements: 6+ years. SQL, dbt, BigQuery, Looker. ") * 5, encoding="utf-8")
    res = runner.invoke(app, ["add", "--paste", "--company", "Acme", "--title", "Analytics Engineer",
                              "--location", "Bangalore", "--file", str(jd)])
    assert res.exit_code == 0, res.output
    res = runner.invoke(app, ["score"])
    assert res.exit_code == 0 and "fit: 1" in res.output, res.output


def test_eval_offline_report(tmp_path, monkeypatch):
    import shutil
    from pathlib import Path

    from jobhunter.fit.evaluate import main

    repo = Path(__file__).resolve().parents[2]
    home = tmp_path / "evalhome"
    shutil.copytree(repo / "evals", home / "evals")
    shutil.copytree(repo / "tests" / "fixtures" / "persona", home / "tests" / "fixtures" / "persona")
    monkeypatch.setenv("JH_HOME", str(home))
    monkeypatch.setenv("JH_LLM_FAKE", "1")
    m, path = main()
    assert path.exists() and "Precision" in path.read_text(encoding="utf-8")
    assert m["tp"] + m["fp"] + m["fn"] + m["tn"] >= 30
    assert m["precision"] >= 0.8 and m["recall"] >= 0.8
