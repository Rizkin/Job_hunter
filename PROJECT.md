# job-hunter: discover, score, tailor, apply, track

> Built and reviewed by Claude Code. The finished product is run by the OpenRig runtime team
> (scout, screener, tailor, critic, answers) through the `jh ... prepare | submit` commands:
> see "Runtime" below, `OPENRIG-RUNTIME.md` and `CLAUDE.md`.

## Goal
Apply to a high volume of well-matched jobs (target 500 to 1,000 per week)
with a resume tailored to each posting, while staying honest, inside a small
API budget, and with the risk to the user's portal accounts kept low and under the user's
control (portal reading is opt-in per portal).

## Principles
1. **Honest tailoring.** Tools and projects are flexible in *selection and
   framing*: any skill or project in the master profile (work, personal or
   coursework) can be featured, reworded or dropped for a given JD. Nothing
   outside the master profile can ever appear.
2. **Right channel per job.** Company application forms (Greenhouse, Lever,
   Ashby, later others) can be filled and, once trusted, submitted
   automatically. Portal jobs (LinkedIn, Naukri, Indeed, Instahyre, Foundit,
   Wellfound) are discovered via alert emails, job-search APIs, and (opt-in per portal)
   reading the portal with the user's own login; they are applied to by the human in
   assist mode, with everything pre-prepared. Scraping and logging in are allowed for
   discovery under the guardrails in `rig/CULTURE.md`; applying on portals is never automated.
3. **Earned autonomy.** Submission starts at `dry_run`, moves to `supervised`,
   and is promoted to `auto` per adapter only after a run of clean approvals.
4. **Cheap by design.** Deterministic filters before LLMs, cheap models for
   screening, and resume variants reused across similar JDs.

## User inputs (templates in `profile/` and `config/`)
- `master_profile.yaml`: the fact bank (work history, bullets with ids,
  projects, skills with level and evidence, education).
- `skill_catalog.yaml`: industry skill vocabulary with aliases and a `have`
  field. Used for JD keyword normalization and gap reports. Only entries with
  `have: expert|working|familiar` are merged into the profile, as
  self-attested skills (skills section, summary, fit scoring; never inside a
  bullet without a proving bullet id). `have: null|no` never reaches a resume.
- `constraints.yaml`: protected fields, years of experience range, locations,
  dealbreakers, blocked companies, fit threshold (0.80).
- `answers.yaml`: notice period, CTC, work authorization, relocation, links,
  standard answers for application forms.
- `base_resume.docx`: the user's resume, used as the visual template.
- `settings.yaml`: model per task, budgets per provider, apply modes.
- `companies.yaml`: company watchlist for career-page discovery.

## Milestones

### M0 — Scaffold
- `uv` project, package layout per CONVENTIONS.md, `jh --help`.
- SQLite schema and migrations: `jobs`, `job_sources`, `fit_scores`,
  `resume_versions` (path, sha256, cluster, job id), `applications` (portal,
  ats, mode, status, submitted_at, screenshot, resume_version_id),
  `llm_calls` (provider, model, task, tokens, cost_usd), `events`,
  `human_queue`.
- Config and profile loaders with pydantic validation against the example
  schemas. Fake persona fixtures in `tests/fixtures/persona/`.
- `jobhunter/llm/`: provider-agnostic client with a cost ledger and hard
  per-provider budget stop; `jh budget` shows spend and remaining.
- `tests/test_guards.py`. `make check`.
- Logging per CONVENTIONS.md ("Logging and debugging"): `jobhunter/logging.py`,
  `jh logs`, `jh doctor`, `JH_LLM_FAKE=1` offline mode, redaction test.
- Runs natively on Windows PowerShell and on Linux/WSL.
- Acceptance: `make check` green; loading the example files validates;
  `jh doctor` runs on a machine with no config and explains what's missing.

### M1 — Discovery
- Company career pages via public job-board APIs: Greenhouse, Lever, Ashby
  (JSON, no login). `jh companies add <careers-url>` detects the ATS and
  board token and writes `companies.yaml`.
- Alert emails: parse LinkedIn, Naukri, Indeed, Instahyre, Foundit and
  Wellfound job-alert emails. Start with `.eml`/`.mbox` import
  (`jh discover import-mail <path>`), then Gmail API read-only.
- Manual: `jh add <url>` and `jh add --paste` for a JD.
- Normalize and dedupe (canonical URL, company + title + location).
- Jobs without full JD text are marked `needs_jd` and go to the human queue.
- Acceptance: fixture-based tests per source; re-import creates no duplicates.

### M2 — Fit scoring
- Deterministic prefilter first: location and remote eligibility, years of
  experience range, dealbreakers, blocked companies, stated salary.
- Then a cheap-model rubric returning JSON: must-haves matched (each with the
  master-profile ids that prove it), must-haves missing, nice-to-haves, score.
- Score >= threshold continues; below is archived with reasons.
- `evals/`: 30+ synthetic JDs across clusters (data engineer, analytics
  engineer, BI/Looker developer, analytics lead, etc.) labeled fit/no-fit;
  report precision and recall at the threshold in `evals/REPORT.md`.
- Acceptance: deterministic filters fully unit-tested; eval report exists.

### M3 — Tailoring
- Cluster JDs by required skills; build one resume variant per cluster, then
  a cheap per-job pass for the summary line and skill ordering.
- JD-optimized, never stuffed: the skills section shows only skills the JD
  asks for or clearly implies (max `tailor.max_skills`, default 14, grouped
  in at most 5 lines); each JD keyword appears at most twice in the whole
  resume; no hidden text or white-font keywords. Missing JD skills with a
  close real equivalent (Dagster -> Airflow, Power BI -> Tableau) are handled
  by gap-based matching: the equivalent is featured, the gap is recorded on
  the job, and the missing tool is never claimed.
- Output is structured JSON referencing master-profile ids; rendered into the
  user's DOCX template with python-docx (keep fonts and styles), then PDF via
  LibreOffice. Save both, record sha256 in `resume_versions`.
- Acceptance: golden tests with the fake persona; rendering preserves styles;
  PDF text extraction round-trips section headings.

### M4 — Verify and critique
- Deterministic verifier (must pass, no LLM): protected fields identical to
  the master profile; every skill, tool, project and number traceable to a
  master-profile id; "familiar" skills never appear inside bullets; page
  count within limit; PDF text parseable; self-attested skills (evidence
  empty) never inside a bullet; skills count and per-keyword repetition
  within the anti-stuffing limits.
- Critic LLM on a different provider than the tailor: JD alignment, clarity,
  keyword stuffing, red flags. Up to two revision loops, else human queue.
- Acceptance: tests where a tampered resume (invented tool, changed date)
  is rejected every time.

### M5 — Apply
- Playwright adapters for Greenhouse, Lever and Ashby forms; answers from
  `answers.yaml`; qualification questions answered strictly from the fact
  bank; open questions drafted by LLM with a confidence score. Low
  confidence, captcha, login, email/phone verification or an unknown field
  sends the job to the human queue.
- Modes per adapter: `dry_run` (fill everything, screenshot, never submit) →
  `supervised` (human approves, then submit) → `auto`. Promotion after N
  consecutive clean supervised approvals (default 25, in settings);
  automatic demotion to `supervised` on any error or human correction.
- Polite pacing per domain (settings), identical to a careful human, not an
  evasion mechanism.
- Assist mode for portal jobs: `jh assist next` opens the job page in the
  browser, puts the tailored resume path and answers on screen, and records
  the outcome the human reports.
- Acceptance: tests against local HTML replicas of each form; dry-run can
  never click submit; promotion and demotion rules unit-tested.

### M6 — Tracker and review UI
- `jh status`, `jh export --csv`, daily digest in `reports/`.
- A small local web UI (Datasette to start, Streamlit or similar later):
  review queue (approve/reject/edit), job + JD + resume diff view, human
  queue, budgets, applications by portal and resume version.

## M7 — Discovery v2 (plan: `DISCOVERY-PLAN.md`, needs user sign-off before code)
- A: more company job systems (Workday, SmartRecruiters, Workable, Recruitee, SuccessFactors,
  Oracle, and India-common ones where a public feed exists).
- B: the company watchlist builds itself: companies found through any channel are matched to
  their job system and proposed for the watchlist; the user approves.
- C: free / free-tier job-search APIs (Adzuna, JSearch, SerpApi Google Jobs, Apify actors).
- LinkedIn (user has Premium) and Naukri: reading allowed, opt-in, read-only, rate-capped.
- Acceptance: the user's sign-off numbers (jobs per week, share with a full JD), measured per
  channel by a discovery report.

## Runtime (Phases 1-4, after M6)
- **Seat commands** (Phase 1): `jh score|tailor|critic|answers prepare | submit`, with versioned
  JSON files in `data/rig-work/<seat>/`. Code prepares (rules, selection, evidence) and
  re-checks (verifier, evidence ids, fact check); the seat only judges or rewords. Job statuses
  on this path: `new -> screening -> fit|archived`, `fit -> tailoring -> critic_pending`,
  `-> answers_pending -> ready`, with `human` as the exit on any failure.
- **Form questions**: `jh apply run --dry-run --headless` stores the questions it cannot answer;
  drafted answers are kept per job and used by the form filler.
- **Submission gate**: seats (env `JH_SEAT`) never submit unless `apply.agent_submit` is on
  (default off) and the adapter is in earned `auto`; never on portals.
- **`jh pack`**: apply folder per ready job and an index page for the human.
- **Team** (Phase 2): `rig.yaml`, `rig/agents/<seat>/`, `rig/CULTURE.md`, `README-OPENRIG.md`.
- **Pilot and tuning** (Phases 3-4): `PILOT.md`, then batch sizes, models (the user decides) and
  the daily scout schedule.
- Acceptance: the offline end-to-end test (`tests/test_p1_seat_flow.py`) passes with zero
  model calls.

## Cost targets
Screening at most ~$0.002 per JD; tailoring + critique at most ~$0.02 per
application on average through cluster reuse. With the runtime team's models the estimate is
about $0.09-0.14 per 100 discovered jobs (`OPENRIG-RUNTIME.md` section 8). `jh budget` must show projected
days remaining at the current rate.

## Definition of done
All milestones pass review in Claude Code (tests + the reviewer checklist); `make check` green; README explains
setup and every command; STATUS.md lists known limits.
