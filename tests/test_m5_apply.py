from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobhunter.apply import trust
from jobhunter.apply.adapters import DryRunViolation, FieldInfo, SubmitGuard
from jobhunter.apply.answers import Resolver, years_with_skill
from jobhunter.apply.runner import apply_job
from jobhunter.config import JHError, load_answers
from jobhunter.context import load_ctx
from jobhunter.models import ApplySettings

FORMS = Path(__file__).parent / "fixtures" / "forms"


# ---------------------------------------------------------------- trust ladder


@pytest.fixture
def aset():
    return ApplySettings(promote_after_clean_approvals=3)


def test_default_mode_is_dry_run(conn, aset):
    assert trust.get_mode(conn, "greenhouse", aset) == "dry_run"


def test_operator_cannot_jump_to_auto(conn, aset):
    with pytest.raises(JHError, match="clean supervised approvals"):
        trust.set_mode_by_operator(conn, "greenhouse", "auto", aset)
    assert trust.set_mode_by_operator(conn, "greenhouse", "supervised", aset) == "supervised"


def test_promotion_after_n_clean_approvals(conn, aset):
    trust.set_mode_by_operator(conn, "lever", "supervised", aset)
    assert trust.record_supervised(conn, "lever", True, aset) == "supervised"
    assert trust.record_supervised(conn, "lever", True, aset) == "supervised"
    assert trust.record_supervised(conn, "lever", True, aset) == "auto"


def test_edit_resets_streak(conn, aset):
    trust.set_mode_by_operator(conn, "lever", "supervised", aset)
    trust.record_supervised(conn, "lever", True, aset)
    trust.record_supervised(conn, "lever", True, aset)
    trust.record_supervised(conn, "lever", False, aset)
    assert trust.get_state(conn, "lever", aset) == ("supervised", 0)
    trust.record_supervised(conn, "lever", True, aset)
    trust.record_supervised(conn, "lever", True, aset)
    assert trust.get_mode(conn, "lever", aset) == "supervised"


def test_error_or_correction_demotes_auto(conn, aset):
    trust.set_mode_by_operator(conn, "ashby", "supervised", aset)
    for _ in range(3):
        trust.record_supervised(conn, "ashby", True, aset)
    assert trust.get_mode(conn, "ashby", aset) == "auto"
    assert trust.record_error(conn, "ashby", aset, "boom") == "supervised"
    assert trust.get_state(conn, "ashby", aset) == ("supervised", 0)


def test_no_demotion_when_disabled(conn):
    s = ApplySettings(promote_after_clean_approvals=1, demote_on_any_error_or_edit=False)
    trust.set_mode_by_operator(conn, "ashby", "supervised", s)
    trust.record_supervised(conn, "ashby", True, s)
    assert trust.record_error(conn, "ashby", s, "boom") == "auto"


def test_pacing(conn, aset):
    url = "https://boards.greenhouse.io/acme/jobs/1"
    assert trust.seconds_until_allowed(conn, url, aset, now=1000) == 0
    trust.mark_submitted(conn, url, now=1000)
    assert trust.seconds_until_allowed(conn, url, aset, now=1030) == 30
    assert trust.seconds_until_allowed(conn, "https://jobs.lever.co/x", aset, now=1030) == 0


# ---------------------------------------------------------------- guard


def test_guard_never_submits_in_dry_run():
    guard = SubmitGuard("dry_run")
    with pytest.raises(DryRunViolation):
        guard.approve()
    with pytest.raises(DryRunViolation):
        guard.click_submit(page=None, spec=None)
    assert guard.clicked == 0


def test_guard_supervised_needs_approval():
    with pytest.raises(DryRunViolation):
        SubmitGuard("supervised").click_submit(page=None, spec=None)


def test_only_the_guard_clicks_submit():
    src = (Path(__file__).resolve().parents[1] / "jobhunter" / "apply")
    for path in src.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "submit_selector).first.click" not in text.replace("button.click", "") or \
            path.name == "adapters.py"
        if path.name != "adapters.py":
            assert "submit_selector" not in text or "click_submit" in text


# ---------------------------------------------------------------- answers


@pytest.fixture
def resolver(persona_home, tmp_path):
    ctx = load_ctx()
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")
    return Resolver(ctx.profile, load_answers(), ctx.vocab, resume, ctx.client, "AE", "Acme")


def f(label, tag="input", type_="text", options=None, required=True):
    return FieldInfo(0, tag, type_, "", label, required, options or [])


def test_years_with_skill_from_role_dates(persona_home):
    profile = load_ctx().profile
    years = years_with_skill(profile, "bigquery")
    assert 5 <= years <= 6          # Northwind 2021-03 .. present
    assert years_with_skill(profile, "power-bi") is None  # self-attested: no dates


def test_identity_and_logistics(resolver):
    assert resolver.resolve(f("First Name *")).value == "Asha"
    assert resolver.resolve(f("Last Name *")).value == "Testperson"
    assert resolver.resolve(f("Email *", type_="email")).value == "asha.testperson@example.com"
    assert resolver.resolve(f("What is your notice period?")).value == "Immediate"
    assert resolver.resolve(f("Expected CTC (LPA)")).value == "36"
    yn = ["Please select", "Yes", "No"]
    assert resolver.resolve(f("Are you legally authorized to work in India?", "select",
                              "select-one", yn)).value == "Yes"
    assert resolver.resolve(f("Will you require visa sponsorship?", "select", "select-one",
                              yn)).value == "No"
    assert resolver.resolve(f("Current company")).value == "Northwind Analytics"


def test_qualification_from_fact_bank_only(resolver):
    yn = ["Select", "Yes", "No"]
    assert resolver.resolve(f("Do you have experience with dbt?", "select", "select-one",
                              yn)).value == "Yes"
    assert resolver.resolve(f("Do you have experience with Kafka?", "select", "select-one",
                              yn)).value == "No"
    # self-attested / familiar skills need a human's judgment
    assert resolver.resolve(f("Do you have experience with Power BI?", "select", "select-one",
                              yn)) is None
    assert resolver.resolve(f("How many years of experience do you have with Power BI?")) is None
    assert resolver.resolve(f("How many years of experience do you have with BigQuery?")).value \
        == "5"


def test_demographics_decline(resolver):
    ans = resolver.resolve(f("Gender", "select", "select-one",
                             ["Please select", "Male", "Female", "Decline to self-identify"]))
    assert ans.value == "Decline to self-identify"


def test_referral_pattern_does_not_match_preferred_or_resource(resolver):
    """'Preferred team' and 'Resource group' are not the 'how did you hear' question."""
    assert resolver.resolve(f("Preferred team")) is None
    assert resolver.resolve(f("Resource group")) is None
    assert resolver.resolve(f("How did you hear about us?")).value == "Company careers page"
    assert resolver.resolve(f("Source")).value == "Company careers page"
    assert resolver.resolve(f("Referred by")).value == "Company careers page"


def test_unknown_and_open_questions(resolver):
    assert resolver.resolve(f("Security clearance level")) is None
    std = resolver.resolve(f("Why are you leaving your current role?", "textarea", "textarea"))
    assert std.source == "standard_answer"
    drafted = resolver.resolve(f("Describe a conflict", "textarea", "textarea"))
    assert drafted is None or drafted.confidence < 0.7


def test_consent_only_when_allowed(resolver):
    box = f("I agree to the privacy policy", type_="checkbox")
    assert resolver.resolve(box) is None
    resolver.answers.consent_to_privacy_policies = True
    assert resolver.resolve(box).value is True


# ---------------------------------------------------------------- browser (local replicas)


def _setup_job(ctx, form: str, ats: str = "greenhouse") -> dict:
    url = (FORMS / form).resolve().as_uri()
    with ctx.conn:
        cur = ctx.conn.execute(
            "INSERT INTO jobs(canonical_url, dedupe_key, company, title, location, description,"
            " source, ats, apply_url, status) VALUES (?,?,?,?,?,?,?,?,?, 'ready')",
            (url, f"k-{form}-{ats}", "Acme Data", "Senior Analytics Engineer", "Bangalore",
             "jd", ats, ats, url))
        job_id = cur.lastrowid
    from jobhunter import paths

    rpath = paths.output_dir() / f"{job_id}" / "resume.pdf"
    rpath.parent.mkdir(parents=True, exist_ok=True)
    rpath.write_bytes(b"%PDF-1.4 test resume")
    with ctx.conn:
        ctx.conn.execute(
            "INSERT INTO resume_versions(job_id, path, pdf_path, sha256, content_json, verified)"
            " VALUES (?,?,?,?,?,1)", (job_id, str(rpath), str(rpath), "x", "{}"))
    return ctx.conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()


@pytest.fixture
def actx(persona_home):
    c = load_ctx()
    yield c
    c.conn.close()


def run(actx, job, tmp_path, **kw):
    answers = kw.pop("answers", None) or load_answers()
    return apply_job(actx, job, answers, headless=True, profile_dir=tmp_path / "bp",
                     sleep=lambda s: None, **kw)


def submitted_flag(outcome) -> bool:
    return outcome.status == "submitted"


@pytest.mark.browser
def test_dry_run_fills_everything_and_never_submits(actx, tmp_path):
    job = _setup_job(actx, "greenhouse.html")
    out = run(actx, job, tmp_path)
    assert out.mode == "dry_run" and out.status == "filled", out.reasons
    labels = {f["label"] for f in out.fill.filled}
    assert {"First Name *", "Email *", "Resume/CV *", "Expected CTC (LPA) *"} <= labels
    assert not out.fill.unknown_required
    arts = Path(out.artifacts)
    assert (arts / "trace.zip").exists() and len(list(arts.glob("step-*.png"))) >= 2
    app = actx.conn.execute("SELECT * FROM applications WHERE id=?", (out.application_id,)).fetchone()
    assert app["mode"] == "dry_run" and app["status"] == "filled" and app["submitted_at"] is None
    assert actx.conn.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()[0] \
        == "ready"


@pytest.mark.browser
def test_dry_run_blocks_even_a_manual_click(actx, tmp_path):
    """Belt and braces: in dry_run the page itself cannot submit."""
    from playwright.sync_api import sync_playwright

    from jobhunter.apply.adapters import BLOCK_SUBMIT_JS

    with sync_playwright() as p:
        from jobhunter.apply.runner import launch_options

        browser = p.chromium.launch(headless=True, **launch_options(True))
        context = browser.new_context()
        context.add_init_script(BLOCK_SUBMIT_JS)
        page = context.new_page()
        page.goto((FORMS / "greenhouse.html").resolve().as_uri())
        page.locator("#submit_app").click()
        page.evaluate("document.querySelector('form').requestSubmit()")
        assert page.evaluate("window.__submitted") is False
        assert page.evaluate("window.__jhBlocked") >= 1
        browser.close()


@pytest.mark.browser
def test_supervised_approve_submits_and_counts(actx, tmp_path):
    trust.set_mode_by_operator(actx.conn, "greenhouse", "supervised", actx.settings.apply)
    job = _setup_job(actx, "greenhouse.html")
    seen = {}

    def approve(summary):
        seen.update(summary)
        return "submit"

    out = run(actx, job, tmp_path, approve_fn=approve)
    assert out.status == "submitted", out.reasons
    assert seen["company"] == "Acme Data" and seen["filled"]
    assert trust.get_state(actx.conn, "greenhouse", actx.settings.apply) == ("supervised", 1)
    app = actx.conn.execute("SELECT * FROM applications WHERE id=?", (out.application_id,)).fetchone()
    assert app["submitted_at"] and app["resume_version_id"]
    assert actx.conn.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()[0] \
        == "applied"


@pytest.mark.browser
def test_supervised_reject_resets_streak(actx, tmp_path):
    trust.set_mode_by_operator(actx.conn, "greenhouse", "supervised", actx.settings.apply)
    trust.record_supervised(actx.conn, "greenhouse", True, actx.settings.apply)
    job = _setup_job(actx, "greenhouse.html")
    out = run(actx, job, tmp_path, approve_fn=lambda s: "reject")
    assert out.status == "rejected"
    assert trust.get_state(actx.conn, "greenhouse", actx.settings.apply) == ("supervised", 0)


@pytest.mark.browser
def test_promotion_to_auto_then_auto_submits(actx, tmp_path):
    s = actx.settings.apply  # persona: promote after 3
    trust.set_mode_by_operator(actx.conn, "greenhouse", "supervised", s)
    for i in range(3):
        job = _setup_job(actx, "greenhouse.html") if i == 0 else _clone(actx, i)
        out = run(actx, job, tmp_path, approve_fn=lambda summary: "submit")
        assert out.status == "submitted"
    assert trust.get_mode(actx.conn, "greenhouse", s) == "auto"
    out = run(actx, _clone(actx, 9), tmp_path)
    assert out.mode == "auto" and out.status == "submitted"


def _clone(actx, n):
    row = actx.conn.execute("SELECT * FROM jobs ORDER BY id LIMIT 1").fetchone()
    with actx.conn:
        cur = actx.conn.execute(
            "INSERT INTO jobs(canonical_url, dedupe_key, company, title, description, source, ats,"
            " apply_url, status) VALUES (?,?,?,?,?,?,?,?, 'ready')",
            (row["canonical_url"] + f"?n={n}", f"clone-{n}", row["company"], row["title"], "jd",
             "greenhouse", "greenhouse", row["apply_url"]))
        rv = actx.conn.execute("SELECT * FROM resume_versions ORDER BY id LIMIT 1").fetchone()
        actx.conn.execute("INSERT INTO resume_versions(job_id, path, pdf_path, content_json,"
                          " verified) VALUES (?,?,?,?,1)", (cur.lastrowid, rv["path"],
                                                            rv["pdf_path"], "{}"))
    return actx.conn.execute("SELECT * FROM jobs WHERE id=?", (cur.lastrowid,)).fetchone()


@pytest.mark.browser
@pytest.mark.parametrize("form,reason", [("captcha.html", "captcha"), ("login.html", "login")])
def test_captcha_and_login_go_to_human_queue(actx, tmp_path, form, reason):
    trust.set_mode_by_operator(actx.conn, "greenhouse", "supervised", actx.settings.apply)
    job = _setup_job(actx, form)
    out = run(actx, job, tmp_path, approve_fn=lambda s: pytest.fail("must not ask to submit"))
    assert out.status == "human"
    item = actx.conn.execute("SELECT * FROM human_queue WHERE job_id=?", (job["id"],)).fetchone()
    assert item["reason"] == reason


@pytest.mark.browser
def test_unknown_and_low_confidence_fields_go_to_human(actx, tmp_path):
    job = _setup_job(actx, "open_question.html")
    out = run(actx, job, tmp_path)
    assert out.status == "human"
    assert any("Security clearance" in u for u in out.fill.unknown_required)


@pytest.mark.browser
def test_lever_radio_and_consent(actx, tmp_path):
    job = _setup_job(actx, "lever.html", ats="lever")
    answers = load_answers()
    answers.consent_to_privacy_policies = True
    out = run(actx, job, tmp_path, answers=answers)
    assert out.status == "filled", out.reasons
    values = {f["label"]: f["value"] for f in out.fill.filled}
    assert values["Are you willing to relocate?"] == "Yes"
    assert values["Full name ✱"] == "Asha Testperson"


@pytest.mark.browser
def test_ashby_standard_answer(actx, tmp_path):
    job = _setup_job(actx, "ashby.html", ats="ashby")
    out = run(actx, job, tmp_path)
    assert out.status == "filled", out.reasons
    sources = {f["label"]: f["source"] for f in out.fill.filled}
    assert sources["Why are you leaving your current role?"] == "standard_answer"


def test_portal_job_is_not_applied(actx):
    with actx.conn:
        cur = actx.conn.execute(
            "INSERT INTO jobs(dedupe_key, company, title, source, portal, status)"
            " VALUES ('p','X','Y','email:linkedin','linkedin','ready')")
    job = actx.conn.execute("SELECT * FROM jobs WHERE id=?", (cur.lastrowid,)).fetchone()
    with pytest.raises(JHError, match="assist"):
        apply_job(actx, job, load_answers(), headless=True)


# ---------------------------------------------------------------- P1-07: questions from dry runs


def test_record_application_stores_unknown_fields(actx):
    from jobhunter.apply.adapters import FillResult
    from jobhunter.apply.answers import FieldInfo
    from jobhunter.apply.runner import _record_application

    job = _setup_job(actx, "open_question.html")
    fill = FillResult(unknown_fields=[
        FieldInfo(0, "textarea", "textarea", "why", "Why us?", True),
        FieldInfo(1, "select", "select-one", "pick", "Team", False, ["A", "B"])])
    app_id = _record_application(actx.conn, job, "dry_run", "human", None, None, "x", fill)
    stored = json.loads(actx.conn.execute("SELECT unknown_fields_json FROM applications WHERE id=?",
                                          (app_id,)).fetchone()[0])
    assert stored == [{"label": "Why us?", "type": "textarea", "options": [], "required": True},
                      {"label": "Team", "type": "select-one", "options": ["A", "B"],
                       "required": False}]
    none_id = _record_application(actx.conn, job, "dry_run", "filled", None, None, "x", None)
    assert actx.conn.execute("SELECT unknown_fields_json FROM applications WHERE id=?",
                             (none_id,)).fetchone()[0] == "[]"


def test_apply_commands_have_a_headless_flag():
    from typer.testing import CliRunner

    from jobhunter.cli import app

    for cmd in (["apply", "run", "--help"], ["apply", "next", "--help"]):
        assert "--headless" in CliRunner().invoke(app, cmd).output


@pytest.mark.browser
def test_dry_run_stores_the_open_questions_of_the_form(actx, tmp_path):
    job = _setup_job(actx, "open_question.html")
    out = run(actx, job, tmp_path)
    assert out.status == "human"
    stored = json.loads(actx.conn.execute("SELECT unknown_fields_json FROM applications WHERE id=?",
                                          (out.application_id,)).fetchone()[0])
    labels = {f["label"]: f for f in stored}
    stakeholder = next(v for k, v in labels.items() if k.startswith("Describe a time you disagreed"))
    clearance = next(v for k, v in labels.items() if k.startswith("Security clearance"))
    assert stakeholder["required"] is True and stakeholder["type"] == "textarea"
    assert clearance["required"] is True
    assert not any("name" in k.lower() or "email" in k.lower() for k in labels)  # answered fields


@pytest.mark.browser
def test_a_fully_answered_form_stores_no_questions(actx, tmp_path):
    job = _setup_job(actx, "greenhouse.html")
    out = run(actx, job, tmp_path)
    assert out.status == "filled"
    assert actx.conn.execute("SELECT unknown_fields_json FROM applications WHERE id=?",
                             (out.application_id,)).fetchone()[0] == "[]"


@pytest.mark.browser
def test_drafted_answers_let_a_dry_run_fill_the_open_questions(actx, tmp_path):
    """P1-09: answers a seat drafted are used by the form filler (no human queue)."""
    from jobhunter.apply.answers import answer_key

    job = _setup_job(actx, "open_question.html")
    with actx.conn:
        for label, text in (("Describe a time you disagreed with a stakeholder. *",
                             "We aligned on the data and shipped on time."),
                            ("Security clearance level *", "None")):
            actx.conn.execute("INSERT INTO drafted_answers(job_id, key, label, answer, confidence)"
                              " VALUES (?,?,?,?,0.9)", (job["id"], answer_key(label), label, text))
    out = run(actx, job, tmp_path)
    assert out.status == "filled", out.reasons
    sources = {f["label"]: f["source"] for f in out.fill.filled}
    assert sources["Security clearance level *"] == "drafted_answers"
