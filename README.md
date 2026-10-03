# job-hunter

Discover jobs, score fit, tailor an honest resume per job, fill applications
(dry run first), and track everything, inside a small API budget.
Spec: `PROJECT.md`. Code map: `ARCHITECTURE.md`. Rules: `rig/CULTURE.md`. Progress and what to test: `STATUS.md`.

**Who does what.** Claude Code builds and reviews the software. The product can run two ways:
directly (`jh score`, `jh tailor`, ... call the models in `config/settings.yaml`; also the offline
and test path), or through an **OpenRig runtime team** of five seats (scout, screener, tailor,
critic, answers) that use the app only through `jh ... prepare | submit` files. Setup for the
team (WSL): `README-OPENRIG.md`. Design: `OPENRIG-RUNTIME.md`. You submit applications; seats may
submit only if you turn on `apply.agent_submit` (see below).

Runs natively on **Windows PowerShell** and on **Linux / WSL**.

## Setup (Windows PowerShell)

```powershell
# 1. Tools (once)
irm https://astral.sh/uv/install.ps1 | iex          # uv (Python manager)
winget install TheDocumentFoundation.LibreOffice    # for PDF resumes

# 2. Get the code and install
git clone https://github.com/rizkin/job_hunter.git; cd job_hunter
git checkout cloud-build-1uvhzy
uv sync
uv run playwright install chromium                  # browser for company forms (M5)

# 3. Your files (never committed; git-ignored)
Copy-Item profile\master_profile.example.yaml profile\master_profile.yaml
Copy-Item profile\constraints.example.yaml    profile\constraints.yaml
Copy-Item profile\answers.example.yaml        profile\answers.yaml
Copy-Item config\settings.example.yaml        config\settings.yaml
Copy-Item config\companies.example.yaml       config\companies.yaml
Copy-Item .env.example .env                         # paste API keys here
uv run jh skills init                               # your skill bank -> profile\skill_catalog.yaml
# Put your resume at profile\base_resume.docx
# Edit every TODO, then:
uv run jh db migrate
uv run jh doctor
```

## Setup (Linux / WSL)

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo apt install libreoffice-writer          # PDF resumes
uv sync && uv run playwright install chromium
for f in master_profile constraints answers; do cp profile/$f.example.yaml profile/$f.yaml; done
cp config/settings.example.yaml config/settings.yaml; cp config/companies.example.yaml config/companies.yaml
cp .env.example .env; uv run jh skills init
uv run jh db migrate && uv run jh doctor
```

## Tests

| make target | Windows PowerShell (no make) |
|---|---|
| `make check` | `uv run pytest -q; uv run ruff check .` |
| `make test`  | `uv run pytest -q` |
| `make lint`  | `uv run ruff check .` |
| `make eval`  | `uv run jh --fake-llm eval` |

Tests never touch the network or your real files; they use the fake persona
in `tests/fixtures/persona/`.

## Runtime team (OpenRig, WSL)
The seats run in WSL: `README-OPENRIG.md` has install, launch, `rig send scout@job-hunt "run
discovery"`, the daily schedule and stop. The first run is a pilot: `PILOT.md`. In short, the
work moves scout -> screener -> tailor -> critic (revisions go back to the tailor) -> answers ->
you (`jh ui`, `jh pack`, `jh apply run`).

## Offline mode (zero API spend)

Add `--fake-llm` before the command (`uv run jh --fake-llm score`), or set
`$env:JH_LLM_FAKE = "1"` (PowerShell) / `export JH_LLM_FAKE=1` (bash).
Every LLM step returns a deterministic canned answer, so you can run the
whole pipeline locally for free.

## A normal day (PowerShell)

```powershell
uv run jh discover companies                  # company boards
uv run jh discover gmail --days 1             # or: jh discover import-mail <folder>
uv run jh discover apis                       # Adzuna / SerpApi / Apify, within daily caps
uv run jh companies suggest                   # new company boards found in other jobs
uv run jh discover report                     # is discovery hitting 100 relevant jobs/week?
uv run jh queue                               # paste JDs for portal jobs: jh jd set <id>
uv run jh score                               # prefilter + cheap screen
uv run jh tailor --limit 50                   # resumes (+ critic), cached per cluster
uv run jh ui                                  # review, approve / reject / edit
uv run jh apply next --limit 20               # company forms (mode per adapter)
uv run jh assist next                         # portal jobs: you click
uv run jh digest; uv run jh budget
```

## Commands

Global options go before the command: `-v` (debug on console), `-q` (warnings
only), `--fake-llm` (offline).

| Command | What it does |
|---|---|
| `jh doctor [--no-browser]` | Checks Python, uv, LibreOffice, Playwright browser, DB, which profile/config files exist and validate (and TODOs left), API keys present (yes/no, never values), budget left, and the runtime rig in `rig.yaml` (five seats, model ids set, tailor and critic from different vendors). Each problem has a fix hint. |
| `jh config check [--examples]` | Validate your files (or the `*.example.yaml` templates). |
| `jh db migrate` / `jh db status` | Create the SQLite DB (`data/jobhunter.sqlite`) / show migrations. |
| `jh budget` | Spend, cap, remaining, calls, $/day and projected days left per provider. |
| `jh logs tail [-n 30] [-f]` | Pretty-print today's log. |
| `jh logs show --run <id> \| --job <id>` | All log lines of one run or one job. |
| `jh skills init [--merge]` | Write your skill bank `profile/skill_catalog.yaml` from the built-in catalog. |
| `jh skills list [--all]` | Skills the tailor may use: level, proven by which bullet, or self-attested. |
| `jh companies add <careers-url> [--name X]` | Detect the job system (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Workday, or schema.org job data in the page) and the board; add to `config/companies.yaml`. |
| `jh companies list` | Show the watchlist. |
| `jh companies suggest` / `approve <id>...` / `reject <id>...` | Company boards linked from jobs found elsewhere (alert emails, job APIs): you approve, they join the watchlist. `discovery.auto_approve_min_jobs` can add them automatically. |
| `jh companies import <file.csv>` | Many companies at once: `name,careers_url` per line (names without a URL wait for a URL). |
| `jh companies check` | Boards that failed on the last run, were never fetched, or had no postings for 60 days. |
| `jh discover companies [--company X]` | Pull all postings from the watchlist boards (public career endpoints). Workday / SmartRecruiters / careers pages keep only postings matching `discovery.location_keywords`, at most `max_jobs_per_company`, paced. |
| `jh discover apis [--source adzuna\|serpapi\|apify]` | Job-search APIs with free tiers; keys in `.env`; queries = `discovery.queries` or your target titles; stops at `discovery.api_daily_caps`. |
| `jh discover report [--days 7]` | Per channel: new jobs, share with a full JD, share passing the prefilter, overlap; checked against 100 relevant jobs/week and 80% full JD. |
| `jh discover import-mail <file-or-folder>` | Import portal alert emails from `.eml` / `.mbox` files. |
| `jh discover gmail [--auth] [--days 7]` | Same, straight from Gmail (read-only API; see below). |
| `jh add <url>` | Add one job. Board URLs are fetched via the API; portal URLs are never fetched (JD needed). |
| `jh add --paste --company X --title Y [--location Z] [--url U] [--file jd.txt]` | Add a job from pasted JD text. |
| `jh jd set <job-id> [--file jd.txt]` | Give a `needs_jd` job its JD. |
| `jh jobs list [--status S]` / `jh jobs show <id>` | Browse jobs, sources, scores. |
| `jh queue [--all]` / `jh queue done <id>` | Human queue (needs JD, captcha, low-confidence answers...). |
| `jh score [--job ID] [--limit N] [--rescore]` | Prefilter (location/visa, years, dealbreakers, blocked companies, salary), keyword pre-score, then the cheap screen model. Below `fit_threshold` -> archived with reasons. |
| `jh eval [--live]` | Precision/recall of fit scoring on `evals/jds.yaml` (fake persona) -> `evals/REPORT.md`. |
| `jh tailor [--job ID] [--limit N] [--no-critic]` | For 'fit' jobs: pick facts, reword (per cluster, cached), render your DOCX + PDF, verify, critique (different provider, up to 2 revisions). Output in `output\<job>-<company>\`. |
| `jh resume <job-id>` | Resume versions: files, sha256, verifier result, critic result, skill gaps. |
| `jh verify <version-id>` | Re-run the deterministic verifier on a saved resume. |
| `jh apply mode [adapter mode]` | Show modes and clean-approval streaks; set `dry_run` / `supervised` (only you can; `auto` is earned). |
| `jh apply run --job ID [--dry-run]` | Open the company form in a visible browser, fill it, screenshot every step, trace zip. dry_run never submits; supervised asks you; auto submits. |
| `jh apply next [--limit 5] [--dry-run]` | Same for the next ready company-form jobs. |
| `jh apply demote <adapter>` | Report a bad auto submission: back to supervised. |
| `jh assist next [--portal linkedin] [--no-open]` | Portal job: opens it in your own browser, shows resume paths and answers, records what you did. |
| `jh score prepare [--limit 20] [--out F]` / `jh score submit --file F` / `jh score release [--job N \| --all]` | Screener seat: prefilter + keyword pre-score in code, then the JDs, a profile slice and the rubric schema go to the seat; submit checks every cited evidence id and records fit / archived. `release` returns jobs a seat claimed but never answered (`screening` -> `new`). |
| `jh tailor prepare [--limit 5]` / `jh tailor submit --file F` / `jh tailor release` | Tailor seat: code picks bullets, tools and keyword budget; the seat only rewords; submit runs the verifier on every rewrite, renders DOCX + PDF and verifies the files. Critic feedback comes back as `round` + `critic_feedback`. |
| `jh critic prepare [--limit 5]` / `jh critic submit --file F` | Critic seat: resume text + JD in, verdict out. `revise` sends the job back to the tailor (max `tailor.max_critic_revisions` = 2 rounds), then the human queue. |
| `jh answers prepare [--limit 5]` / `jh answers submit --file F` | Answers seat: open form questions + facts in, drafts with a confidence score out (fact-checked in code; low confidence goes to the human queue). Jobs whose form was not read yet say `needs_dry_run` with the command. |
| `jh apply run/next --headless` | Dry run without a window, for the answers seat. It stores the form's unknown questions. |
| `jh pack [--job N] [--open]` | One `output\<id>-<company>\APPLY.html` per ready job (resume, answers, search links per portal) plus `output\index.html`. |
| `jh status` | Jobs by status, applications by channel / mode, human queue, budget, top skill gaps. |
| `jh export [--csv reports\jobs.csv]` | Every job with its latest application and resume version (paths + sha256), Excel-friendly CSV. |
| `jh digest [--date YYYY-MM-DD]` | Daily digest -> `reports\digest-YYYY-MM-DD.md`. |
| `jh ui [--port 8765] [--no-open]` | Local web UI at http://127.0.0.1:8765: review queue (approve / reject / edit), job + JD + resume diff, human queue, budgets, applications by portal and resume version. |


### Seat files and `JH_SEAT`
`prepare` writes `data\rig-work\<seat>\<stamp>-<kind>.in.json`; the seat writes the `.out.json`
next to it; `submit --file` writes `.result.json` (per job `ok`, `status`, `errors`) and exits 1
if any job failed. Seats run with the environment variable `JH_SEAT=<seat>`; with it set,
`jh apply` can never submit unless `apply.agent_submit: true` (default `false`) AND the adapter
earned `auto`; otherwise it is forced to a dry run and logs `agent_submit_blocked`. Statuses on
the seat path: `new -> screening -> fit|archived`, `fit -> tailoring -> critic_pending`,
`critic_pending -> answers_pending | tailoring | human`, `answers_pending -> ready | human`.

### The trust ladder (company forms only)
1. Every adapter starts in **dry_run**: fills everything and screenshots, never submits.
   In dry_run the page also cannot submit by itself and all non-GET requests are blocked.
2. You switch one to **supervised**: `uv run jh apply mode greenhouse supervised`. Each
   form is filled, you look at the browser (and may fix things), then type `y` to submit.
3. After `apply.promote_after_clean_approvals` (25) approvals in a row with no edits, that
   adapter is promoted to **auto**. Any error, edit or rejection drops it back.
Captcha, login walls, verification codes, unknown required fields and low-confidence
answers go to `jh queue` instead. Submissions to the same domain are spaced by
`apply.min_seconds_between_submissions_per_domain`.

Answers come from `profile\answers.yaml` and your profile. Qualification questions
("years with BigQuery?", "experience with dbt?") are answered only from the fact bank
(dates of the roles whose bullets prove the skill); self-attested or familiar skills are
left for you. Set `consent_to_privacy_policies: true` to tick privacy-consent boxes.

If Playwright's own Chromium isn't installed, point `JH_CHROMIUM_PATH` at a Chrome /
Chromium executable.

### How your resume template is used
`profile\base_resume.docx` is your own resume. The tailor finds its section headings
(Summary, Experience, Projects, Skills, Education, Certifications and common variants),
replaces what's under each with tailored content, and copies the formatting of the first
paragraphs it finds there (role line, bullet, plain line). Everything above the first
heading (your name and contact line) stays exactly as you wrote it. Role lines follow
`tailor.role_format` (default `{title}, {company} | {start} - {end}`, dates like `Mar 2021`).

### What the verifier rejects (always, no LLM)
Invented tools or numbers; a tool in a bullet that the source bullet doesn't prove;
`familiar` or self-attested skills inside bullets; bullets moved between roles; unknown
ids; changed titles, companies, dates, education or contact; dates not in your profile;
hidden, white or tiny text; more than `tailor.max_skills` skills or 5 skill lines; skills
the JD doesn't ask for; any JD keyword more than `tailor.max_keyword_repeats` times;
claiming a JD tool you don't have; PDF over `tailor.max_pages` or unreadable.

### Gmail (optional)
1. Google Cloud Console: create a project, enable the Gmail API, create an OAuth client
   of type **Desktop app**, download the JSON to `config\gmail_client_secret.json`.
2. `uv run jh discover gmail --auth` (browser consent, read-only scope). Token: `data\gmail_token.json`.
3. Later runs: `uv run jh discover gmail --days 3`.

Without Gmail: in Outlook/Thunderbird save alert emails as `.eml` (or export `.mbox`
from Google Takeout) into a folder and run `uv run jh discover import-mail <folder>`.

## Logs and debugging

- Console: short lines. File: JSON lines at DEBUG in `data/logs/jobhunter-YYYY-MM-DD.jsonl`
  (kept 30 days). Every line has `run_id`, `command` and, when relevant,
  `job_id`, `company`, `adapter`, `stage`.
- On an error the console shows one line plus the log path and `run_id`:
  run `uv run jh logs show --run <run_id>` for the full traceback.
- `$env:JH_LOG_LLM_BODIES = "1"` saves full prompts/responses to `data/logs/llm/<call_id>.json`.
- API keys, tokens, cookies and passwords are redacted on every sink.

## Honesty and safety (enforced in code)

- The resume can reword, reorder, emphasize or drop facts from your master
  profile, never add. A deterministic verifier rejects anything untraceable.
- Company forms start in `dry_run` (never submits). Runtime seats never submit unless
  `apply.agent_submit` is on and the adapter earned `auto`. Portals (LinkedIn,
  Naukri, Indeed, Instahyre, Foundit, Wellfound) are discovery via alert
  emails plus assist mode only: you click.
- No captcha solving, stealth or proxies. Budget caps are hard stops.
