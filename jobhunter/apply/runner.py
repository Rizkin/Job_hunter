"""Run one application attempt on a company form, honoring the adapter's trust mode."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from jobhunter import db, paths, seatio
from jobhunter.apply import trust
from jobhunter.apply.adapters import (
    ADAPTERS,
    BLOCK_SUBMIT_JS,
    DryRunViolation,
    FillResult,
    SubmitGuard,
    artifacts_for,
    detect_blockers,
    fill_form,
    snapshot_values,
)
from jobhunter.apply.answers import Resolver
from jobhunter.config import JHError
from jobhunter.context import Ctx
from jobhunter.logging import get_logger, log_context, stage
from jobhunter.models import Answers

log = get_logger("apply")

# approve_fn(summary) -> "submit" | "reject"; the browser stays open while the human looks
ApproveFn = Callable[[dict], str]


@dataclass
class ApplyOutcome:
    job_id: int
    mode: str
    status: str               # filled | submitted | rejected | human | error | skipped
    application_id: int | None = None
    reasons: list[str] = field(default_factory=list)
    artifacts: str | None = None
    fill: FillResult | None = None


def latest_ready_resume(conn: sqlite3.Connection, job_id: int,
                        require_approval: bool = False) -> sqlite3.Row | None:
    review = "review_status='approved'" if require_approval else "review_status!='rejected'"
    return conn.execute(
        f"SELECT * FROM resume_versions WHERE job_id=? AND verified=1 AND {review}"
        " ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()


def _record_application(conn, job, mode, status, resume_id, screenshot, arts, fill, notes="",
                        submitted=False) -> int:
    with conn:
        cur = conn.execute(
            "INSERT INTO applications(job_id, portal, ats, mode, status, submitted_at, screenshot,"
            " resume_version_id, notes, artifacts_dir, fields_json, unknown_fields_json)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (job["id"], job["portal"], job["ats"], mode, status,
             time.strftime("%Y-%m-%d %H:%M:%S") if submitted else None, screenshot, resume_id,
             notes, arts, json.dumps(fill.filled if fill else []),
             json.dumps([{"label": f.label or f.name, "type": f.type, "options": f.options,
                          "required": f.required} for f in (fill.unknown_fields if fill else [])])),
        )
    return int(cur.lastrowid or 0)


def chromium_path() -> str | None:
    """Optional override (JH_CHROMIUM_PATH) when Playwright's own browser isn't installed."""
    import os

    value = os.environ.get("JH_CHROMIUM_PATH")
    return value if value and Path(value).exists() else None


def launch_options(headless: bool) -> dict:
    """How to start Chromium. Headless runs use the full Chromium build (new headless mode,
    channel="chromium") so Playwright's separate "headless shell" download isn't needed."""
    override = chromium_path()
    if override:
        return {"executable_path": override}
    return {"channel": "chromium"} if headless else {}


def _launch(headless: bool, dry_run: bool, profile_dir: Path):
    from playwright.sync_api import sync_playwright

    pw = sync_playwright().start()
    try:
        context = pw.chromium.launch_persistent_context(
            str(profile_dir), headless=headless, **launch_options(headless))
    except Exception as exc:
        pw.stop()
        if "Executable doesn't exist" in str(exc):
            raise JHError("Playwright's Chromium is not installed: uv run playwright install"
                          " chromium   (or set JH_CHROMIUM_PATH to a Chrome/Chromium exe)") from None
        raise
    if dry_run:
        context.add_init_script(BLOCK_SUBMIT_JS)

        def guard_route(route):
            if route.request.method.upper() != "GET":
                log.debug("dry_run: blocked %s %s", route.request.method, route.request.url)
                return route.abort()
            return route.continue_()

        context.route("**/*", guard_route)
    return pw, context


def _wait_success(page, pattern: str, timeout_s: float = 20.0) -> bool:
    import re

    deadline = time.time() + timeout_s
    rx = re.compile(pattern, re.I)
    while time.time() < deadline:
        try:
            if rx.search(page.locator("body").inner_text(timeout=2000)):
                return True
        except Exception:  # noqa: BLE001 - page navigating
            pass
        page.wait_for_timeout(500)
    return False


def apply_job(ctx: Ctx, job: sqlite3.Row, answers: Answers, *, approve_fn: ApproveFn | None = None,
              force_dry_run: bool = False, headless: bool = False,
              profile_dir: Path | None = None, sleep=time.sleep) -> ApplyOutcome:
    conn, settings = ctx.conn, ctx.settings.apply
    job_id = int(job["id"])
    adapter = job["ats"]
    if adapter not in ADAPTERS:
        raise JHError(f"job {job_id} has no supported company form (use: uv run jh assist next)")
    resume = latest_ready_resume(conn, job_id, settings.require_resume_approval)
    if resume is None:
        hint = "approve it in: uv run jh ui" if settings.require_resume_approval else \
            f"run: uv run jh tailor --job {job_id}"
        raise JHError(f"job {job_id} has no usable verified resume ({hint})")
    mode = "dry_run" if force_dry_run else trust.get_mode(conn, adapter, settings)
    forced_note = ""
    seat = seatio.seat_name()
    if seat and mode != "dry_run" and not (mode == "auto" and settings.agent_submit):
        # an OpenRig seat never submits unless the user turned on apply.agent_submit AND the
        # adapter earned auto mode: no human is present for supervised approvals
        forced_note = (f"forced dry run: runtime seat '{seat}', adapter mode {mode},"
                       f" agent_submit={settings.agent_submit}")
        log.warning("job %s: %s", job_id, forced_note)
        db.record_event(conn, kind="agent_submit_blocked", stage="apply", job_id=job_id,
                        outcome=mode, detail={"seat": seat, "adapter": adapter, "mode": mode,
                                              "agent_submit": settings.agent_submit})
        mode = "dry_run"
    spec = ADAPTERS[adapter]
    url = job["apply_url"] or job["canonical_url"]
    resume_file = Path(resume["pdf_path"] or resume["path"])

    with log_context(job_id=job_id, company=job["company"], adapter=adapter), \
            stage("apply", conn=conn, job_id=job_id, mode=mode) as st:
        if mode != "dry_run":
            wait = trust.seconds_until_allowed(conn, url, settings)
            if wait > 0:
                log.info("pacing: waiting %.0fs before the next submission to %s", wait,
                         trust.domain_of(url))
                sleep(wait)
        arts = artifacts_for(paths.artifacts_dir(), job_id)
        guard = SubmitGuard(mode)
        resolver = Resolver(ctx.profile, answers, ctx.vocab, resume_file, ctx.client,
                            job["title"], job["company"], job_id,
                            settings.answer_confidence_threshold, conn=conn)
        pw, context = _launch(headless, mode == "dry_run",
                              profile_dir or paths.data_dir() / "browser-profile")
        context.tracing.start(screenshots=True, snapshots=True)
        outcome = ApplyOutcome(job_id, mode, "error", artifacts=str(arts.root))
        try:
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded")
            fill = fill_form(page, spec, resolver, arts, settings.answer_confidence_threshold)
            outcome.fill = fill
            last_shot = fill.screenshots[-1] if fill.screenshots else None
            if fill.needs_human:
                reason = "captcha" if any("captcha" in b for b in fill.blockers) else \
                    "login" if any("login" in b for b in fill.blockers) else \
                    "verification" if any("verification" in b for b in fill.blockers) else \
                    "unknown_field" if fill.unknown_required else "low_confidence"
                outcome.status, outcome.reasons = "human", fill.reasons()
                db.add_human_item(conn, job_id, reason, "; ".join(fill.reasons())[:500])
                outcome.application_id = _record_application(
                    conn, job, mode, "human", resume["id"], last_shot, str(arts.root), fill,
                    "; ".join(fill.reasons()))
                st.set("human", reason=reason)
                return outcome
            if mode == "dry_run":
                outcome.status = "filled"
                outcome.application_id = _record_application(
                    conn, job, mode, "filled", resume["id"], last_shot, str(arts.root), fill,
                    "dry run: filled, not submitted" + (f" ({forced_note})" if forced_note else ""))
                st.set("filled", fields=len(fill.filled))
                return outcome

            edited = False
            if mode == "supervised":
                if approve_fn is None:
                    raise DryRunViolation("supervised mode needs a human approval function")
                before = snapshot_values(page)
                decision = approve_fn({"job_id": job_id, "company": job["company"],
                                       "title": job["title"], "filled": fill.filled,
                                       "screenshot": last_shot, "resume": str(resume_file)})
                edited = snapshot_values(page) != before
                if decision != "submit":
                    trust.record_supervised(conn, adapter, clean=False, settings=settings)
                    outcome.status = "rejected"
                    outcome.application_id = _record_application(
                        conn, job, mode, "rejected", resume["id"], last_shot, str(arts.root),
                        fill, "human rejected")
                    st.set("rejected")
                    return outcome
                guard.approve()
            # submission: supervised with approval, or auto
            if detect_blockers(page):
                raise JHError("a captcha or login appeared before submit")
            guard.click_submit(page, spec)
            ok = _wait_success(page, spec.success_pattern)
            shot = arts.shot(page, "after-submit")
            if not ok:
                blockers = detect_blockers(page)
                trust.record_error(conn, adapter, settings, "no confirmation after submit")
                db.add_human_item(conn, job_id, "submit_unconfirmed",
                                  "; ".join(blockers) or "no confirmation text; check the form")
                outcome.status, outcome.reasons = "human", blockers or ["no confirmation"]
                outcome.application_id = _record_application(
                    conn, job, mode, "human", resume["id"], shot, str(arts.root), fill,
                    "submitted? no confirmation seen")
                st.set("human", reason="no confirmation after submit")
                return outcome
            trust.mark_submitted(conn, url)
            if mode == "supervised":
                trust.record_supervised(conn, adapter, clean=not edited, settings=settings)
            outcome.status = "submitted"
            outcome.application_id = _record_application(
                conn, job, mode, "submitted", resume["id"], shot, str(arts.root), fill,
                "edited by human before submit" if edited else "", submitted=True)
            db.set_job_status(conn, job_id, "applied")
            st.set("submitted", edited=edited)
            return outcome
        except DryRunViolation:
            raise
        except Exception as exc:
            trust.record_error(conn, adapter, settings, f"{type(exc).__name__}: {exc}")
            log.error("apply failed: %s", exc, exc_info=True)
            outcome.status, outcome.reasons = "error", [str(exc)]
            db.add_human_item(conn, job_id, "apply_error", str(exc)[:300])
            st.set("error", reason=str(exc)[:200])
            return outcome
        finally:
            try:
                context.tracing.stop(path=str(arts.root / "trace.zip"))
                log.info("artifacts: %s", arts.root)
            finally:
                context.close()
                pw.stop()
