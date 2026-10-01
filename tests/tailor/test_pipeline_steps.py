"""The tailor pipeline's single steps (used by the tailor seat) behave like the direct path."""

from __future__ import annotations

import json

from jobhunter.tailor import pipeline as tp
from tests.tailor.conftest import add_job


def test_plan_content_makes_no_llm_call_and_records_the_plan(ctx):
    job = add_job(ctx)
    content = tp.plan_content(ctx, job)
    assert ctx.conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 0
    assert content.cluster.startswith("analytics_engineer-")
    tp.record_plan(ctx, int(job["id"]), content)
    row = ctx.conn.execute("SELECT cluster, gaps_json FROM jobs WHERE id=?", (job["id"],)).fetchone()
    assert row["cluster"] == content.cluster and "dagster" in row["gaps_json"]


def test_missing_rewrites_then_accept_rewrites_caches_for_the_cluster(ctx):
    job = add_job(ctx)
    content = tp.plan_content(ctx, job)
    missing = tp.missing_rewrites(ctx, content)
    assert missing and set(missing) == {b.id for b in content.all_bullets()}
    original = ctx.profile.bullet_map()["w_northwind_b2"].text
    texts = {"w_northwind_b2": original.replace("Built", "Created"),
             "w_northwind_b4": "Wrote Python checks with Kubernetes",      # invented tool
             "w_contoso_b2": "Ran A/B tests on 99 promotions",              # invented number
             "not_in_resume": "x"}
    accepted, rejected = tp.accept_rewrites(ctx, content, texts)
    assert accepted == {"w_northwind_b2": texts["w_northwind_b2"]}
    assert set(rejected) == {"w_northwind_b4", "w_contoso_b2", "not_in_resume"}
    assert "invented tool" in " ".join(rejected["w_northwind_b4"])
    assert "invented number" in " ".join(rejected["w_contoso_b2"])
    cached = json.loads(ctx.conn.execute("SELECT content_json FROM tailor_variants WHERE cluster=?",
                                         (content.cluster,)).fetchone()[0])
    assert cached["w_northwind_b2"] == texts["w_northwind_b2"]
    assert cached["w_northwind_b4"] == ctx.profile.bullet_map()["w_northwind_b4"].text
    assert tp.missing_rewrites(ctx, content) == []
    # a second job in the same cluster starts from the cache
    again = tp.plan_content(ctx, add_job(ctx, company="Globex"))
    assert {b.id: b.text for b in again.all_bullets()}["w_northwind_b2"] == texts["w_northwind_b2"]


def test_accept_rewrites_without_cache_only_changes_the_resume(ctx):
    content = tp.plan_content(ctx, add_job(ctx))
    text = ctx.profile.bullet_map()["w_northwind_b2"].text.replace("Built", "Delivered")
    accepted, _ = tp.accept_rewrites(ctx, content, {"w_northwind_b2": text}, cache=False)
    assert accepted and ctx.conn.execute("SELECT COUNT(*) FROM tailor_variants").fetchone()[0] == 0


def test_accept_summary_and_skill_order(ctx):
    content = tp.plan_content(ctx, add_job(ctx))
    assert tp.accept_summary(ctx, content, "Analytics engineer with 20 years of Kafka") != []
    assert tp.accept_summary(ctx, content, "") == ["empty summary"]
    assert tp.accept_summary(ctx, content, "Analytics engineer building governed BI.") == []
    assert content.summary_text == "Analytics engineer building governed BI."
    keys = content.skill_keys()
    ignored = tp.apply_skill_order(ctx, content, ["not-a-skill", *reversed(keys[:2])])
    assert ignored == ["not-a-skill"]
    new_keys = content.skill_keys()
    assert sorted(new_keys) == sorted(keys) and len(new_keys) == len(keys)


def test_finalize_writes_a_version_but_leaves_the_status_alone(ctx):
    job = add_job(ctx)
    content = tp.plan_content(ctx, job)
    outcome = tp.finalize(ctx, job, content)
    assert outcome.status == "verified" and outcome.resume_version_id
    row = ctx.conn.execute("SELECT * FROM resume_versions WHERE id=?",
                           (outcome.resume_version_id,)).fetchone()
    assert row["verified"] == 1 and len(row["sha256"]) == 64 and len(row["pdf_sha256"]) == 64
    assert ctx.conn.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()[0] \
        == "fit"
    assert tp.finalize(ctx, job, content).resume_version_id != outcome.resume_version_id
