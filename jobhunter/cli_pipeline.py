"""Pipeline commands (discover, jobs, queue, score, tailor, verify, apply, assist, status, ui)."""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from jobhunter import db
from jobhunter.cli import app, echo, open_db
from jobhunter.config import JHError, load_companies
from jobhunter.logging import get_logger

log = get_logger("cli")

discover_app = typer.Typer(help="Find jobs (company boards, alert emails).", no_args_is_help=True)
companies_app = typer.Typer(help="Company watchlist (config/companies.yaml).", no_args_is_help=True)
jobs_app = typer.Typer(help="Browse jobs in the database.", no_args_is_help=True)
jd_app = typer.Typer(help="Provide the JD text for a job.", no_args_is_help=True)
queue_app = typer.Typer(help="Human queue: things only you can do.", invoke_without_command=True)
app.add_typer(discover_app, name="discover")
app.add_typer(companies_app, name="companies")
app.add_typer(jobs_app, name="jobs")
app.add_typer(jd_app, name="jd")
app.add_typer(queue_app, name="queue")


def http_client():
    from jobhunter.discover.ats import make_client

    return make_client()


def board_options():
    """Per-job fetch limits for Workday, SmartRecruiters and JSON-LD pages (settings.discovery)."""
    from jobhunter.config import ConfigMissing, load_settings
    from jobhunter.discover.boards import BoardOptions

    try:
        disc = load_settings().discovery
    except ConfigMissing:
        return BoardOptions()
    return BoardOptions(location_keywords=tuple(disc.location_keywords),
                        max_jobs=disc.max_jobs_per_company, delay=disc.request_delay_seconds)


def read_text_input(file: Path | None) -> str:
    if file is not None:
        return Path(file).read_text(encoding="utf-8")
    if sys.stdin is None or sys.stdin.isatty():
        echo("Paste the JD, then press Ctrl+Z and Enter (Windows) or Ctrl+D (Linux):")
    return sys.stdin.read()


# ---------------------------------------------------------------- M1 discovery


@discover_app.command("companies")
def discover_companies_cmd(
    company: str | None = typer.Option(None, "--company", help="Only this company (by name)."),
) -> None:
    """Fetch every company board in config/companies.yaml (public JSON APIs)."""
    from jobhunter.discover.runner import discover_companies

    companies = load_companies()
    if not companies.companies:
        raise JHError("config/companies.yaml has no companies; add one: uv run jh companies add <url>")
    conn = open_db()
    with http_client() as client:
        stats = discover_companies(conn, companies, client, only=company, opts=board_options())
    echo(stats.summary())
    for err in stats.errors:
        echo(f"  error: {err}")


@discover_app.command("apis")
def discover_apis_cmd(
    source: list[str] = typer.Option(None, "--source",
                                     help="adzuna, serpapi, jsearch or apify (repeatable). Default: every"
                                          " source whose key is in .env."),
) -> None:
    """Search the job APIs (Adzuna, SerpApi Google Jobs, Apify actors) within daily caps."""
    from jobhunter.config import ConfigMissing, load_constraints, load_settings
    from jobhunter.discover import apis
    from jobhunter.discover.runner import discover_apis

    disc = load_settings().discovery
    queries = list(disc.queries)
    if not queries:
        try:
            queries = list(load_constraints().target_titles)
        except ConfigMissing:
            pass
    if not queries:
        raise JHError("no search queries: set discovery.queries in config/settings.yaml or"
                      " target_titles in profile/constraints.yaml")
    sources = list(source or [])
    if not sources:
        sources = [s for s in ("adzuna", "serpapi", "jsearch") if apis.key_present(s)]
        if apis.key_present("apify") and disc.apify_runs:
            sources.append("apify")
    if not sources:
        raise JHError("no job API configured: add JH_ADZUNA_APP_ID/JH_ADZUNA_APP_KEY,"
                      " JH_SERPAPI_KEY, JH_JSEARCH_API_KEY or JH_APIFY_TOKEN to .env")
    conn = open_db()
    with http_client() as client:
        stats, notes = discover_apis(conn, client, disc, queries, sources)
    for note in notes:
        echo(note)
    echo(stats.summary())
    for err in stats.errors:
        echo(f"  error: {err}")


@discover_app.command("report")
def discover_report_cmd(
    days: int = typer.Option(7, "--days", help="Window: jobs first seen in the last N days."),
) -> None:
    """Per channel: new jobs, share with a full JD, share passing the prefilter, overlap."""
    from jobhunter.config import ConfigMissing, load_constraints, load_settings
    from jobhunter.discover.report import build_report

    try:
        constraints = load_constraints()
    except ConfigMissing:
        constraints = None
    try:
        disc = load_settings().discovery
        targets = (disc.target_relevant_per_week, disc.target_full_jd_share)
    except ConfigMissing:
        targets = (100, 0.8)
    report = build_report(open_db(), constraints, days=days, target_per_week=targets[0],
                          target_jd_share=targets[1])
    echo(report.render())


@discover_app.command("import-mail")
def discover_import_mail(path: Path = typer.Argument(..., help=".eml, .mbox, or a folder")) -> None:
    """Import portal job-alert emails (LinkedIn, Naukri, Indeed, Instahyre, Foundit, Wellfound)."""
    from jobhunter.discover.runner import import_mail

    conn = open_db()
    stats = import_mail(conn, path)
    echo(stats.summary())


@discover_app.command("gmail")
def discover_gmail(
    auth: bool = typer.Option(False, "--auth", help="Authorize read-only Gmail access first."),
    days: int = typer.Option(7, "--days", help="Look back this many days."),
    max_messages: int = typer.Option(200, "--max"),
) -> None:
    """Import portal alert emails straight from Gmail (read-only API)."""
    from jobhunter.discover.email_alerts import gmail
    from jobhunter.discover.runner import import_messages

    with http_client() as client:
        if auth:
            gmail.authorize(client)
            echo("Gmail authorized (read-only).")
        conn = open_db()
        stats = import_messages(conn, gmail.fetch_alert_messages(client, days, max_messages),
                                source="gmail")
    echo(stats.summary())


@app.command("add")
def add_cmd(
    url: str | None = typer.Argument(None, help="Job URL (company board or portal)."),
    paste: bool = typer.Option(False, "--paste", help="Read the JD text from stdin / --file."),
    file: Path | None = typer.Option(None, "--file", help="JD text file (with --paste)."),
    company: str | None = typer.Option(None, "--company"),
    title: str | None = typer.Option(None, "--title"),
    location: str | None = typer.Option(None, "--location"),
) -> None:
    """Add a job by URL, or paste a JD: jh add --paste --company X --title Y [--file jd.txt]."""
    from jobhunter.discover.runner import add_paste, add_url

    conn = open_db()
    if paste or file:
        if not company or not title:
            raise JHError("--paste needs --company and --title")
        job_id, created = add_paste(conn, read_text_input(file), company, title, location, url)
        echo(f"{'added' if created else 'updated'} job {job_id}: {title} at {company}")
        return
    if not url:
        raise JHError("give a URL, or --paste with --company and --title")
    try:
        companies = load_companies()
    except JHError:
        from jobhunter.models import Companies

        companies = Companies()
    with http_client() as client:
        _, message = add_url(conn, url, client, companies, company, title, location)
    echo(message)


@jd_app.command("set")
def jd_set(
    job_id: int = typer.Argument(...),
    file: Path | None = typer.Option(None, "--file", help="JD text file (else stdin)."),
) -> None:
    """Give a job its JD text (for portal / needs_jd jobs)."""
    from jobhunter.discover.store import set_description

    conn = open_db()
    if db.get_job(conn, job_id) is None:
        raise JHError(f"no job {job_id}")
    text = read_text_input(file)
    if not text.strip():
        raise JHError("JD text is empty")
    set_description(conn, job_id, text)
    echo(f"job {job_id}: JD saved ({len(text)} chars)")


@companies_app.command("add")
def companies_add(
    careers_url: str = typer.Argument(..., help="Careers page or any job URL of the company."),
    name: str | None = typer.Option(None, "--name", help="Company name to show."),
) -> None:
    """Detect the ATS (Greenhouse / Lever / Ashby) and board, and add it to companies.yaml."""
    from jobhunter.discover.runner import add_company

    with http_client() as client:
        company, added = add_company(client, careers_url, name)
    state = "added" if added else "already in companies.yaml:"
    echo(f"{state} {company.name} ({company.ats}, board '{company.board}')")


@companies_app.command("list")
def companies_list() -> None:
    """Show the company watchlist."""
    for c in load_companies().companies:
        echo(f"{c.name:30} {c.ats:15} {c.board}")


def _auto_approve() -> int:
    from jobhunter.config import ConfigMissing, load_settings

    try:
        return load_settings().discovery.auto_approve_min_jobs
    except ConfigMissing:
        return 0


@companies_app.command("suggest")
def companies_suggest() -> None:
    """Find company boards linked from jobs of other channels; list what waits for you."""
    from jobhunter.discover.watchlist import harvest, pending

    conn = open_db()
    counts = harvest(conn, load_companies(), auto_approve_min_jobs=_auto_approve())
    echo(f"scan: {counts['added']} new suggestion(s), {counts['updated']} updated,"
         f" {counts['auto_approved']} auto-approved")
    items = pending(conn)
    if not items:
        echo("nothing waiting")
        return
    for s in items:
        where = f"{s.ats}:{s.board}" if s.ats else "needs a careers URL"
        echo(f"{s.id:4} {s.name[:30]:30} {where[:45]:45} {s.jobs_seen:3} job(s)")
    echo("approve: uv run jh companies approve <id> [<id>...]   reject: uv run jh companies"
         " reject <id>")


@companies_app.command("approve")
def companies_approve(ids: list[int] = typer.Argument(..., help="Suggestion ids.")) -> None:
    """Add suggested boards to config/companies.yaml."""
    from jobhunter.discover.watchlist import approve

    conn = open_db()
    for sid in ids:
        company = approve(conn, sid)
        echo(f"added {company.name} ({company.ats}, board '{company.board}')")


@companies_app.command("reject")
def companies_reject(ids: list[int] = typer.Argument(..., help="Suggestion ids.")) -> None:
    """Never suggest these boards again."""
    from jobhunter.discover.watchlist import reject

    conn = open_db()
    for sid in ids:
        reject(conn, sid)
    echo(f"rejected {len(ids)} suggestion(s)")


@companies_app.command("import")
def companies_import(
    file: Path = typer.Argument(..., help="CSV: name, careers_url (URL optional)."),
) -> None:
    """Add many companies at once from a CSV list."""
    from jobhunter.discover.watchlist import import_csv

    with http_client() as client:
        result = import_csv(open_db(), client, file)
    echo(f"{len(result['added'])} added, {len(result['known'])} already there,"
         f" {len(result['needs_url'])} need a careers URL, {len(result['failed'])} failed")
    for line in result["failed"]:
        echo(f"  failed: {line}")


@companies_app.command("check")
def companies_check() -> None:
    """Boards that failed on the last run, were never fetched, or have had no jobs for 60 days."""
    from jobhunter.discover.watchlist import health_issues

    issues = health_issues(open_db(), load_companies())
    if not issues:
        echo("all boards healthy")
        return
    for i in issues:
        echo(f"{i.company[:30]:30} {i.ats}:{i.board[:40]:40} {i.problem[:80]}")
    echo("fix the board in config/companies.yaml or remove the company")


@jobs_app.command("list")
def jobs_list(
    status: str | None = typer.Option(None, "--status"),
    limit: int = typer.Option(50, "--limit"),
) -> None:
    """List jobs (newest first)."""
    conn = open_db()
    sql = "SELECT * FROM jobs" + (" WHERE status=?" if status else "") + " ORDER BY id DESC LIMIT ?"
    args = (status, limit) if status else (limit,)
    for r in conn.execute(sql, args):
        where = r["location"] or ("remote" if r["remote"] else "-")
        echo(f"{r['id']:5} {r['status']:12} {r['company'][:22]:22} {r['title'][:40]:40} {where[:22]}")


@jobs_app.command("show")
def jobs_show(job_id: int = typer.Argument(...)) -> None:
    """Show one job with its sources, scores and events."""
    import json

    conn = open_db()
    r = db.get_job(conn, job_id)
    if r is None:
        raise JHError(f"no job {job_id}")
    for key in ("id", "status", "company", "title", "location", "remote", "source", "portal",
                "ats", "ats_board", "apply_url", "canonical_url", "cluster"):
        echo(f"{key:14} {r[key]}")
    if r["gaps_json"]:
        echo(f"{'gaps':14} {r['gaps_json']}")
    for s in conn.execute("SELECT * FROM job_sources WHERE job_id=?", (job_id,)):
        echo(f"{'seen via':14} {s['source']} ({s['source_ref']}) {s['seen_at']}")
    for f in conn.execute("SELECT * FROM fit_scores WHERE job_id=? ORDER BY id", (job_id,)):
        reasons = json.loads(f["reasons_json"] or "[]")
        echo(f"{'fit':14} {f['stage']} passed={bool(f['passed'])} score={f['score']} {reasons}")
    desc = r["description"] or "(no JD yet)"
    echo("\n" + desc[:3000] + ("..." if len(desc) > 3000 else ""))


@queue_app.callback()
def queue_list(
    ctx: typer.Context,
    all_: bool = typer.Option(False, "--all", help="Include resolved items."),
) -> None:
    """List open human-queue items."""
    if ctx.invoked_subcommand:
        return
    conn = open_db()
    sql = "SELECT h.*, j.company, j.title FROM human_queue h LEFT JOIN jobs j ON j.id=h.job_id"
    sql += "" if all_ else " WHERE h.status='open'"
    rows = conn.execute(sql + " ORDER BY h.id").fetchall()
    if not rows:
        echo("human queue is empty")
    for r in rows:
        echo(f"{r['id']:4} {r['status']:5} {r['reason']:16} job {r['job_id']}: {r['detail']}")


@queue_app.command("done")
def queue_done(item_id: int = typer.Argument(...)) -> None:
    """Mark a human-queue item as done."""
    conn = open_db()
    with conn:
        n = conn.execute("UPDATE human_queue SET status='done', resolved_at=datetime('now')"
                         " WHERE id=?", (item_id,)).rowcount
    echo("done" if n else f"no queue item {item_id}")


# ---------------------------------------------------------------- M2 fit scoring


score_app = typer.Typer(help="Prefilter + score jobs (direct), or work with the screener seat.",
                        invoke_without_command=True)
app.add_typer(score_app, name="score")


@score_app.callback()
def score_cmd(
    ctx: typer.Context,
    job: int | None = typer.Option(None, "--job", help="Only this job id."),
    limit: int = typer.Option(200, "--limit", help="Max jobs this run."),
    rescore: bool = typer.Option(False, "--rescore", help="Also re-score fit/archived jobs."),
) -> None:
    """Prefilter + score new jobs. Below threshold -> archived with reasons."""
    if ctx.invoked_subcommand:
        return
    from jobhunter.context import load_ctx
    from jobhunter.fit.pipeline import pending_jobs, score_job

    ctx_ = load_ctx()
    jobs = pending_jobs(ctx_.conn, job, rescore, limit)
    if not jobs:
        echo("nothing to score (jobs with status 'new')")
        return
    counts: dict[str, int] = {}
    for row in jobs:
        out = score_job(ctx_.conn, row, profile=ctx_.profile, constraints=ctx_.constraints,
                        settings=ctx_.settings, vocab=ctx_.vocab, client=ctx_.client)
        counts[out.status] = counts.get(out.status, 0) + 1
        score = "-" if out.score is None else f"{out.score:.2f}"
        echo(f"{out.job_id:5} {out.status:9} {score:>5}  {row['company'][:20]:20} "
             f"{row['title'][:34]:34} {(out.reasons or [''])[0][:60]}")
    echo("  ".join(f"{k}: {v}" for k, v in sorted(counts.items())))


@score_app.command("prepare")
def score_prepare(
    limit: int = typer.Option(20, "--limit", help="Max jobs for the screener."),
    out: Path | None = typer.Option(None, "--out", help="Where to write score.in.json."),
) -> None:
    """Run the rules in code; write the survivors for the screener seat (status 'screening')."""
    import json

    from jobhunter.context import load_ctx
    from jobhunter.fit import seat

    path = seat.prepare(load_ctx(), limit, out)
    n = len(json.loads(path.read_text(encoding="utf-8"))["items"])
    echo(f"{n} job(s) for the screener: {path}" if n else f"no jobs to screen: {path}")


@score_app.command("submit")
def score_submit(file: Path = typer.Option(..., "--file", help="The seat's score.out.json.")
                 ) -> None:
    """Validate the screener's rubrics and record fit / archived."""
    from jobhunter.context import load_ctx
    from jobhunter.fit import seat

    summary = seat.submit(load_ctx(), file)
    for item in summary.items:
        if item["ok"]:
            echo(f"job {item['job_id']}: {item['status']} (score {item['score']:.2f})")
        else:
            echo(f"job {item['job_id']}: FAILED {'; '.join(item['errors'])}")
    echo(f"result: {summary.path}")
    if not summary.ok:
        raise typer.Exit(1)


@score_app.command("release")
def score_release(
    job: int | None = typer.Option(None, "--job", help="One job id."),
    all_: bool = typer.Option(False, "--all", help="Every 'screening' job."),
) -> None:
    """Put 'screening' jobs back to 'new' (a seat died or lost its file)."""
    from jobhunter.fit import seat

    if job is None and not all_:
        raise JHError("give --job N or --all")
    echo(f"released {seat.release(open_db(), job)} job(s)")


@app.command("eval")
def eval_cmd(
    live: bool = typer.Option(False, "--live", help="Use the real screen model (costs money)."),
) -> None:
    """Score evals/jds.yaml for the fake persona; write precision/recall to evals/REPORT.md."""
    from jobhunter.fit.evaluate import main as run

    m, path = run(live=live)
    echo(f"precision {m['precision']:.2f}  recall {m['recall']:.2f}  "
         f"(TP {m['tp']} FP {m['fp']} FN {m['fn']} TN {m['tn']})  -> {path}")


# ---------------------------------------------------------------- M3/M4 tailoring + verify


tailor_app = typer.Typer(help="Tailor resumes (direct), or work with the tailor seat.",
                         invoke_without_command=True)
app.add_typer(tailor_app, name="tailor")


@tailor_app.callback()
def tailor_cmd(
    ctx: typer.Context,
    job: int | None = typer.Option(None, "--job", help="Only this job id (any status)."),
    limit: int = typer.Option(20, "--limit", help="Max 'fit' jobs this run."),
    no_critic: bool = typer.Option(False, "--no-critic", help="Skip the critic LLM."),
) -> None:
    """Tailor resumes for 'fit' jobs: select, reword, render DOCX + PDF, verify, critique."""
    if ctx.invoked_subcommand:
        return
    from jobhunter.context import load_ctx
    from jobhunter.tailor.pipeline import tailor_pending

    ctx_ = load_ctx()
    outcomes = tailor_pending(ctx_, job, limit, skip_critic=no_critic)
    if not outcomes:
        echo("nothing to tailor (jobs with status 'fit'); run: uv run jh score")
    for o in outcomes:
        echo(f"job {o.job_id}: {o.status}  resume v{o.resume_version_id}")
        if o.docx:
            echo(f"  docx: {o.docx}")
        if o.pdf:
            echo(f"  pdf:  {o.pdf}")
        for v in o.violations[:5]:
            echo(f"  ! {v}")
        if o.critic and o.critic.red_flags:
            echo(f"  critic: {o.critic.verdict}; " + "; ".join(o.critic.red_flags[:3]))


@tailor_app.command("prepare")
def tailor_prepare(
    limit: int = typer.Option(5, "--limit", help="Max jobs for the tailor seat."),
    out: Path | None = typer.Option(None, "--out", help="Where to write tailor.in.json."),
) -> None:
    """Select the content in code; write the wording work for the tailor seat (status
    'tailoring'). Takes 'fit' jobs and jobs the critic sent back."""
    import json

    from jobhunter.context import load_ctx
    from jobhunter.tailor import seat

    path = seat.prepare(load_ctx(), limit, out)
    n = len(json.loads(path.read_text(encoding="utf-8"))["items"])
    echo(f"{n} job(s) for the tailor: {path}" if n else f"no jobs to tailor: {path}")


@tailor_app.command("submit")
def tailor_submit(file: Path = typer.Option(..., "--file", help="The seat's tailor.out.json.")
                  ) -> None:
    """Check the seat's wording, render DOCX + PDF, verify, record the resume version."""
    from jobhunter.context import load_ctx
    from jobhunter.tailor import seat

    summary = seat.submit(load_ctx(), file)
    for item in summary.items:
        if item.get("status") == "critic_pending":
            echo(f"job {item['job_id']}: critic_pending  resume v{item['resume_version_id']}")
            echo(f"  pdf: {item['pdf']}")
        else:
            echo(f"job {item['job_id']}: FAILED {'; '.join(item['errors'][:3])}")
        for bid, why in (item.get("rejected") or {}).items():
            echo(f"  rejected rewrite {bid}: {'; '.join(why)}")
        for why in item.get("rejected_summary") or []:
            echo(f"  rejected summary: {why}")
    echo(f"result: {summary.path}")
    if not summary.ok:
        raise typer.Exit(1)


@tailor_app.command("release")
def tailor_release(
    job: int | None = typer.Option(None, "--job", help="One job id."),
    all_: bool = typer.Option(False, "--all", help="Every 'tailoring' job."),
) -> None:
    """Put 'tailoring' jobs back to 'fit' (a seat died or lost its file)."""
    from jobhunter.tailor import seat

    if job is None and not all_:
        raise JHError("give --job N or --all")
    echo(f"released {seat.release(open_db(), job)} job(s)")


critic_app = typer.Typer(help="Work with the critic seat.", no_args_is_help=True)
app.add_typer(critic_app, name="critic")


@critic_app.command("prepare")
def critic_prepare(
    limit: int = typer.Option(5, "--limit", help="Max resumes for the critic seat."),
    out: Path | None = typer.Option(None, "--out", help="Where to write critic.in.json."),
) -> None:
    """Write the latest verified resume of every 'critic_pending' job for the critic seat."""
    import json

    from jobhunter.context import load_ctx
    from jobhunter.critic import seat

    path = seat.prepare(load_ctx(), limit, out)
    n = len(json.loads(path.read_text(encoding="utf-8"))["items"])
    echo(f"{n} resume(s) for the critic: {path}" if n else f"nothing to critique: {path}")


@critic_app.command("submit")
def critic_submit(file: Path = typer.Option(..., "--file", help="The seat's critic.out.json.")
                  ) -> None:
    """Record the critic's verdicts: pass -> answers_pending; revise -> tailor again or human."""
    from jobhunter.context import load_ctx
    from jobhunter.critic import seat

    summary = seat.submit(load_ctx(), file)
    for item in summary.items:
        if item["ok"]:
            echo(f"job {item['job_id']}: {item['verdict']} -> {item['status']}")
        else:
            echo(f"resume {item['resume_version_id']}: FAILED {'; '.join(item['errors'])}")
    echo(f"result: {summary.path}")
    if not summary.ok:
        raise typer.Exit(1)


answers_app = typer.Typer(help="Work with the answers seat (drafted application answers).",
                          no_args_is_help=True)
app.add_typer(answers_app, name="answers")


@answers_app.command("prepare")
def answers_prepare(
    limit: int = typer.Option(5, "--limit", help="Max jobs for the answers seat."),
    out: Path | None = typer.Option(None, "--out", help="Where to write answers.in.json."),
) -> None:
    """Write the open questions of 'answers_pending' jobs for the answers seat. Jobs with
    nothing to draft go straight to 'ready'; company forms without a dry run get the command."""
    import json

    from jobhunter.apply import seat
    from jobhunter.context import load_ctx

    path = seat.prepare(load_ctx(), limit, out)
    data = json.loads(path.read_text(encoding="utf-8"))
    dry = sum(1 for i in data["items"] if i.get("needs_dry_run"))
    echo(f"{len(data['items'])} job(s) for the answers seat ({dry} need a dry run first),"
         f" {len(data.get('auto_ready', []))} went straight to ready: {path}")


@answers_app.command("submit")
def answers_submit(file: Path = typer.Option(..., "--file", help="The seat's answers.out.json.")
                   ) -> None:
    """Fact-check and store the drafted answers; jobs go to 'ready' (or the human queue)."""
    from jobhunter.apply import seat
    from jobhunter.context import load_ctx

    summary = seat.submit(load_ctx(), file)
    for item in summary.items:
        if item["ok"]:
            echo(f"job {item['job_id']}: {item['status']} ({len(item['stored'])} answer(s) stored)")
            for key, why in item["rejected"].items():
                echo(f"  rejected {key}: {'; '.join(why)}")
            if item["unanswered"]:
                echo(f"  no confident answer for: {'; '.join(item['unanswered'])}")
        else:
            echo(f"job {item['job_id']}: FAILED {'; '.join(item['errors'])}")
    echo(f"result: {summary.path}")
    if not summary.ok:
        raise typer.Exit(1)


@app.command("verify")
def verify_cmd(version_id: int = typer.Argument(..., help="resume_versions id")) -> None:
    """Re-run the deterministic verifier on a saved resume version (DOCX + PDF)."""
    from pathlib import Path as _P

    from jobhunter.context import load_ctx
    from jobhunter.tailor.content import TailoredResume
    from jobhunter.tailor.verify import verify_content, verify_docx, verify_pdf

    ctx = load_ctx()
    row = ctx.conn.execute("SELECT * FROM resume_versions WHERE id=?", (version_id,)).fetchone()
    if row is None:
        raise JHError(f"no resume version {version_id}")
    content = TailoredResume.from_json(row["content_json"])
    problems = verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor)
    if row["path"] and _P(row["path"]).exists():
        problems += verify_docx(_P(row["path"]), content, ctx.raw_profile, ctx.profile, ctx.vocab,
                                ctx.settings.tailor)
    if row["pdf_path"] and _P(row["pdf_path"]).exists():
        problems += verify_pdf(_P(row["pdf_path"]), ctx.settings.tailor)
    if not problems:
        echo(f"resume v{version_id}: PASS")
        return
    for p in problems:
        echo(f"FAIL {p}")
    raise typer.Exit(1)


@app.command("resume")
def resume_show(job_id: int = typer.Argument(...)) -> None:
    """Show resume versions for a job: files, sha256, verifier and critic results, gaps."""
    import json

    conn = open_db()
    rows = conn.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY id", (job_id,))
    found = False
    for r in rows:
        found = True
        echo(f"v{r['id']}  cluster={r['cluster']}  verified={bool(r['verified'])}"
             f"  review={r['review_status']}  revisions={r['revisions']}")
        echo(f"  docx {r['path']}\n       sha256 {r['sha256']}")
        echo(f"  pdf  {r['pdf_path']}\n       sha256 {r['pdf_sha256']}")
        for v in json.loads(r["violations_json"] or "[]"):
            echo(f"  ! {v}")
        if r["critic_json"]:
            c = json.loads(r["critic_json"])
            echo(f"  critic {c['verdict']} alignment={c['alignment']} clarity={c['clarity']}"
                 f" flags={c['red_flags']}")
        gaps = json.loads(r["content_json"]).get("gaps", {})
        if gaps.get("missing") or gaps.get("equivalent"):
            echo(f"  gaps: missing={gaps.get('missing')} featured-instead={gaps.get('equivalent')}")
    if not found:
        echo(f"no resume versions for job {job_id}")


# ---------------------------------------------------------------- M5 apply + assist

apply_app = typer.Typer(help="Company forms (Greenhouse, Lever, Ashby): dry_run -> supervised"
                        " -> auto.", no_args_is_help=True)
assist_app = typer.Typer(help="Portal jobs: you apply, the app prepares everything.",
                         no_args_is_help=True)
app.add_typer(apply_app, name="apply")
app.add_typer(assist_app, name="assist")


def _console_approve(summary: dict) -> str:
    echo(f"\n{summary['title']} at {summary['company']} (job {summary['job_id']})")
    echo(f"resume: {summary['resume']}")
    for f in summary["filled"]:
        echo(f"  {f['label'][:48]:48} = {f['value'][:50]}  [{f['source']}]")
    echo(f"screenshot: {summary['screenshot']}")
    echo("The browser window is open: check the form, fix anything by hand if needed.")
    choice = typer.prompt("Submit this application? [y = submit / n = don't]", default="n")
    return "submit" if choice.strip().lower() in ("y", "yes") else "reject"


def _apply_one(ctx, job, dry_run: bool, headless: bool = False) -> None:
    from jobhunter.apply.runner import apply_job
    from jobhunter.config import load_answers

    out = apply_job(ctx, job, load_answers(), approve_fn=_console_approve, force_dry_run=dry_run,
                    headless=headless)
    echo(f"job {out.job_id} [{out.mode}]: {out.status}" +
         (f" - {'; '.join(out.reasons)}" if out.reasons else ""))
    if out.artifacts:
        echo(f"  artifacts: {out.artifacts}")


@apply_app.command("run")
def apply_run(
    job: int = typer.Option(..., "--job", help="Job id with a verified resume."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Force dry_run for this attempt."),
    headless: bool = typer.Option(False, "--headless", help="No browser window (for seats)."),
) -> None:
    """Fill one company form in a browser (mode per adapter; dry_run never submits)."""
    from jobhunter.context import load_ctx

    ctx = load_ctx()
    row = db.get_job(ctx.conn, job)
    if row is None:
        raise JHError(f"no job {job}")
    _apply_one(ctx, row, dry_run, headless)


@apply_app.command("next")
def apply_next(
    limit: int = typer.Option(5, "--limit"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    headless: bool = typer.Option(False, "--headless", help="No browser window (for seats)."),
) -> None:
    """Work through ready jobs that have a company form."""
    from jobhunter.context import load_ctx

    ctx = load_ctx()
    rows = ctx.conn.execute(
        "SELECT * FROM jobs j WHERE status='ready' AND ats IN ('greenhouse','lever','ashby')"
        " AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id=j.id AND a.mode!='dry_run')"
        " ORDER BY id LIMIT ?", (limit,)).fetchall()
    if not rows:
        echo("no ready company-form jobs (run: uv run jh tailor)")
    for row in rows:
        _apply_one(ctx, row, dry_run, headless)


@apply_app.command("mode")
def apply_mode(
    adapter: str | None = typer.Argument(None, help="greenhouse | lever | ashby"),
    mode: str | None = typer.Argument(None, help="dry_run | supervised (auto is earned)"),
) -> None:
    """Show adapter modes, or set one (operator only; auto comes from clean approvals)."""
    from jobhunter.apply import trust
    from jobhunter.config import load_settings

    settings = load_settings().apply
    conn = open_db()
    if adapter and mode:
        trust.set_mode_by_operator(conn, adapter, mode, settings)
    for name in trust.ADAPTERS:
        m, streak = trust.get_state(conn, name, settings)
        echo(f"{name:11} {m:10} clean streak {streak}/{settings.promote_after_clean_approvals}")


@apply_app.command("demote")
def apply_demote(adapter: str = typer.Argument(...),
                 reason: str = typer.Option("human correction after an auto submit", "--reason")
                 ) -> None:
    """Report a problem with an auto submission: drops the adapter back to supervised."""
    from jobhunter.apply import trust
    from jobhunter.config import load_settings

    settings = load_settings().apply
    conn = open_db()
    mode = trust.record_error(conn, adapter, settings, reason)
    echo(f"{adapter}: {mode}")


@app.command("pack")
def pack_cmd(
    job: int | None = typer.Option(None, "--job", help="Only this job (needs a verified resume)."),
    open_: bool = typer.Option(False, "--open", help="Open the result in your browser."),
) -> None:
    """Write an apply page per ready job (resume, answers, links) and output/index.html."""
    import webbrowser

    from jobhunter.assist.pack import build_pack
    from jobhunter.config import ConfigInvalid, ConfigMissing, load_answers

    try:
        companies = load_companies()
    except (ConfigMissing, ConfigInvalid):
        companies = None
    result = build_pack(open_db(), load_answers(), job_id=job, companies=companies)
    for page in result.packs:
        echo(f"pack: {page}")
    echo(f"index: {result.index}  ({len(result.packs)} pack(s))")
    if open_:
        webbrowser.open((result.packs[0] if job is not None and result.packs
                         else result.index).as_uri())


@assist_app.command("next")
def assist_next(
    portal: str | None = typer.Option(None, "--portal", help="linkedin, naukri, indeed, ..."),
    no_open: bool = typer.Option(False, "--no-open", help="Don't open the browser."),
) -> None:
    """Open the next portal job in your browser with resume + answers ready; record outcome."""
    from jobhunter import assist
    from jobhunter.config import load_answers

    conn = open_db()
    item = assist.next_item(conn, load_answers(), portal)
    if item is None:
        echo("no portal jobs ready (they need a JD, a fit score and a tailored resume)")
        return
    job = item.job
    echo(f"\n{job['title']} at {job['company']}  ({job['portal'] or 'company site'}, job {job['id']})")
    echo(f"url: {job['canonical_url'] or job['apply_url']}")
    if item.resume:
        echo(f"resume PDF:  {item.resume['pdf_path']}")
        echo(f"resume DOCX: {item.resume['path']}")
    for key, value in item.answers.items():
        echo(f"  {key:32} {value}")
    if job["gaps_json"]:
        echo(f"  gaps (don't claim these): {job['gaps_json']}")
    if not no_open and (job["canonical_url"] or job["apply_url"]):
        assist.open_job(job["canonical_url"] or job["apply_url"])
    choice = typer.prompt("Outcome? applied / skipped / later / failed", default="later")
    note = typer.prompt("Note (optional)", default="")
    assist.record_outcome(conn, item, choice.strip().lower(), note)
    echo(f"recorded: {choice}")


# ---------------------------------------------------------------- M6 tracker + UI


def _settings_or_none():
    from jobhunter.config import ConfigInvalid, ConfigMissing, load_settings

    try:
        return load_settings()
    except (ConfigMissing, ConfigInvalid):
        return None


@app.command("status")
def status_cmd() -> None:
    """Jobs by status, applications by channel/mode, human queue, budget, top skill gaps."""
    from jobhunter.ui.report import status_text

    echo(status_text(open_db(), _settings_or_none()))


@app.command("export")
def export_cmd(
    csv_path: Path = typer.Option(Path("reports/jobs.csv"), "--csv", help="Output CSV path."),
) -> None:
    """Export every job with its latest application and resume version (sha256) to CSV."""
    from jobhunter.ui.report import export_csv

    n = export_csv(open_db(), csv_path)
    echo(f"wrote {n} rows to {csv_path}")


@app.command("digest")
def digest_cmd(day: str | None = typer.Option(None, "--date", help="YYYY-MM-DD (default today)")
               ) -> None:
    """Write the daily digest to reports/digest-YYYY-MM-DD.md."""
    import datetime as _dt

    from jobhunter.ui.report import digest

    when = _dt.date.fromisoformat(day) if day else None
    path = digest(open_db(), _settings_or_none(), when)
    echo(f"digest: {path}")


@app.command("ui")
def ui_cmd(
    port: int = typer.Option(8765, "--port"),
    no_open: bool = typer.Option(False, "--no-open", help="Don't open the browser."),
) -> None:
    """Local review UI at http://127.0.0.1:8765 (Ctrl+C to stop)."""
    import webbrowser

    from jobhunter.ui.web import serve

    open_db().close()  # create / migrate first
    server = serve(port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    echo(f"job-hunter UI: {url}  (Ctrl+C to stop)")
    if not no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        echo("stopped")
    finally:
        server.server_close()
