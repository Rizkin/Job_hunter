# How job-hunter works

This folder contains three things:

1. **A spec for the job-hunter app** (`PROJECT.md`): software that finds jobs,
   checks your fit, tailors your resume, fills applications and tracks it all.
2. **The app itself**, built and reviewed by **Claude Code** (software engineering and
   documents only).
3. **An OpenRig runtime team** (`rig.yaml`, `rig/`) of five seats that RUNS the app: scout,
   screener, tailor, critic, answers. Each is a Pi agent on an OpenRouter model you chose.
   They use the app only through `jh` commands.

Running costs a few cents per 100 discovered jobs on OpenRouter (about $0.09-0.14 with the
chosen models; `OPENRIG-RUNTIME.md` section 8). Each key has a $5 limit.

---

## What the app does, step by step

| Step | What happens | Who |
|---|---|---|
| Discover | Pulls jobs from company career pages (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Workday, schema.org job data), job-search APIs (Adzuna, SerpApi Google Jobs, Apify actors for LinkedIn / Naukri), portal alert emails, and links you paste. The company watchlist grows from the companies found (you approve). `jh discover report` checks the target of 100 relevant jobs a week | App (scout seat runs it) |
| Filter | Skips jobs that break your constraints: location, visa, years of experience, dealbreakers, blocked companies | App, no AI |
| Score | The screener seat scores fit against your master profile; below 80% is archived with reasons | Screener seat; code checks the evidence |
| Tailor | Code picks the facts; the tailor seat rewords them for the JD; the app renders your own DOCX design, plus a PDF | Tailor seat + app |
| Verify | Code checks that titles, companies, dates and education are untouched and every skill or number comes from your profile; then the critic seat (a different vendor than the tailor) critiques the result and can send it back twice | App + critic seat |
| Answers | The answers seat drafts replies to open form questions from your facts only; low confidence goes to you | Answers seat + app |
| Apply | Company forms: fills everything, then dry run → you approve → automatic, per form type, once it has earned your trust. Portal jobs: `jh pack` / `jh assist` open the page with everything ready; you click. You submit; seats may only if you turn on `apply.agent_submit` and the form type is in `auto` | App + you |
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

## The runtime team

| Seat | Job | Model (default) |
|---|---|---|
| `scout@job-hunt` | Runs discovery, tells the screener how many new jobs wait | deepseek-v4.1-flash |
| `screener@job-hunt` | Fit-scores the JDs that passed the rule filters (batches of 20) | deepseek-v4.1-flash |
| `tailor@job-hunt` | Rewords chosen bullets and the summary (batches of 5) | deepseek-v4-pro |
| `critic@job-hunt` | Cross-checks each resume against the JD: pass or revise (batches of 5) | glm-5.3 |
| `answers@job-hunt` | Drafts answers to application questions from facts (batches of 5) | qwen3.8-flash |

Work moves through the OpenRig queue, one `jh ... prepare` / `submit` file pair per batch
(`data/rig-work/<seat>/`). The app re-checks every output in code. You review in `jh ui` and
`jh pack`. Which model each seat uses is your decision; change it with `scripts/set-models.sh`.

---

## What each file does

| File | Purpose |
|---|---|
| `rig.yaml` | The runtime team: 5 seats, their models, who hands work to whom |
| `rig/agents/<seat>/guidance/role.md` | Each seat's job, exact commands, quality rules and never-do list |
| `rig/CULTURE.md` | Hard rules, in sections for Claude Code and for the runtime seats (no invented facts, no portal bots, no captcha solving, budget caps, privacy, the submission gate) |
| `CLAUDE.md` | The non-negotiable operating model: who builds, who runs, who decides models |
| `OPENRIG-RUNTIME.md`, `IMPLEMENTATION-PLAN.md`, `EXECUTION-NOTES.md` | Runtime design, the task plan that was executed, and the decisions it left open |
| `PILOT.md` | Runbook for the first 20-job run |
| `STATUS.md` | Current status, what to test, known limits |
| `ARCHITECTURE.md` | Code map: status machine, the two run modes, where each step lives |
| `PROJECT.md` | The app spec: milestones M0-M6 with acceptance criteria |
| `CONVENTIONS.md` | Tech stack, ownership, tests, the review checklist, and the guard tests that enforce the rules |
| `profile/*.example.yaml` | Templates for YOUR inputs: master profile, constraints, form answers |
| `config/*.example.yaml` | App settings (models, budgets, apply modes) and company watchlist |
| `.env.example` | Where the app's API keys go |
| `scripts/set-models.sh` | Sets the five seat models in `rig.yaml` (refuses tailor and critic from one vendor) |
| `windows/wslconfig.txt` | WSL memory/CPU caps for your laptop |
| `README-OPENRIG.md` | Install, launch, schedule and stop steps for the runtime team in WSL |
