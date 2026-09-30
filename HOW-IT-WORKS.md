# How job-hunter works

This folder contains two things:

1. **A spec for the job-hunter app** (`PROJECT.md`): software that finds jobs,
   checks your fit, tailors your resume, fills applications and tracks it all.
2. **A three-agent OpenRig team that builds it** (`rig.yaml`, `rig/`).

Building costs API credit for the three agents (OpenRouter, Anthropic or OpenAI, per seat). Running the finished app
costs a few cents per application across OpenRouter, Claude and OpenAI.

---

## What the app does, step by step

| Step | What happens | Who |
|---|---|---|
| Discover | Pulls jobs from company career pages (Greenhouse, Lever, Ashby public job feeds), from portal alert emails (LinkedIn, Naukri, Indeed, Instahyre, Foundit, Wellfound), and from links you paste | App |
| Filter | Skips jobs that break your constraints: location, visa, years of experience, dealbreakers, blocked companies | App, no AI |
| Score | A cheap AI model scores fit against your master profile; below 80% is archived with reasons | App |
| Tailor | Picks, rewords and reorders facts from your master profile to match the JD; renders your own DOCX design, plus a PDF | App |
| Verify | Code checks that titles, companies, dates and education are untouched and every skill or number comes from your profile; then a second AI from a different company critiques the result | App |
| Apply | Company forms: fills everything, then dry run → you approve → automatic, per form type, once it has earned your trust. Portal jobs: opens the page with everything ready; you click | App + you |
| Track | Every job, portal, resume version (with a fingerprint of the exact file), status and AI cost in SQLite, with CSV export and a local UI | App |

### Why portals are "assist" and company forms are "auto"
LinkedIn, Naukri and the other portals prohibit bots in their terms and
actively detect them; a restriction would hit the account you're job hunting
with. Company application forms are ordinary web forms, so the app can fill
and submit them. Portal jobs still get the full treatment (scored, tailored,
answers prepared); you just press the button.

### How auto-submit is earned
Each form type (Greenhouse, Lever, Ashby...) starts in **dry run**: filled
and screenshotted, never submitted. Then **supervised**: you approve each one.
After 25 approvals in a row where you didn't change anything, that form type
is promoted to **auto**. Any error or correction drops it back to supervised.

### Why the resume stays honest but flexible
Your master profile holds everything true about you: all jobs, all projects
(work and personal), all skills with an honest level. The tailor chooses what
to feature for each JD and rewrites the wording, but can't add anything that
isn't in the profile. Skills marked `familiar` can be listed but never
described as work you delivered.

### Keeping cost down at 500-1000 applications a week
Rules run before any AI call. Screening uses a cheap model. Similar JDs share
one tailored resume variant, with only a small per-job adjustment. Each
provider has a hard spending cap; `jh budget` shows spend and days remaining.

---

## The build team

| Seat | Job |
|---|---|
| `build-owner@job-hunter` | Plans, builds most of the code (database, discovery, form filling, CLI, UI), integrates reviewed work, keeps STATUS.md |
| `build-resume@job-hunter` | The "resume brain": fit rubric, tailoring, the critic, prompts, and an evaluation set that measures whether scoring and tailoring actually work |
| `qa-reviewer@job-hunter` | Re-runs every test, checks honesty and safety rules, sends work back with specific fixes |

Work moves through the OpenRig queue: tasks in `tasks/`, builder claims in
`handoffs/`, verdicts in `reviews/`, and the running summary in `STATUS.md`.

---

## What each file does

| File | Purpose |
|---|---|
| `rig.yaml` | The team: 3 seats, their models (any of OpenRouter / Anthropic / OpenAI), who delegates to and reviews whom |
| `rig/agents/*/guidance/role.md` | Each agent's job description, typed in at startup |
| `rig/CULTURE.md` | Hard rules for all agents (no real submissions while building, no invented facts, no portal bots, no captcha solving, budget caps, privacy) |
| `PROJECT.md` | The app spec: milestones M0-M6 with acceptance criteria |
| `CONVENTIONS.md` | Tech stack, folder ownership, tests, and the guard test that enforces the rules |
| `profile/*.example.yaml` | Templates for YOUR inputs: master profile, constraints, form answers |
| `config/*.example.yaml` | App settings (models, budgets, apply modes) and company watchlist |
| `.env.example` | Where the app's API keys go |
| `scripts/set-models.sh` | Fills in the build models in `rig.yaml` |
| `windows/wslconfig.txt` | WSL memory/CPU caps for your laptop |
| `README-OPENRIG.md` | Install and launch steps |
