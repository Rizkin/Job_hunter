# job-hunter

Discover jobs, score fit, tailor an honest resume per job, fill applications
(dry run first), and track everything, inside a small API budget.
Spec: `PROJECT.md`. Rules: `rig/CULTURE.md`. Progress and what to test: `STATUS.md`.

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

## Offline mode (zero API spend)

Add `--fake-llm` before the command (`uv run jh --fake-llm score`), or set
`$env:JH_LLM_FAKE = "1"` (PowerShell) / `export JH_LLM_FAKE=1` (bash).
Every LLM step returns a deterministic canned answer, so you can run the
whole pipeline locally for free.

## Commands

Global options go before the command: `-v` (debug on console), `-q` (warnings
only), `--fake-llm` (offline).

| Command | What it does |
|---|---|
| `jh doctor [--no-browser]` | Checks Python, uv, LibreOffice, Playwright browser, DB, which profile/config files exist and validate (and TODOs left), API keys present (yes/no, never values), budget left. Each problem has a fix hint. |
| `jh config check [--examples]` | Validate your files (or the `*.example.yaml` templates). |
| `jh db migrate` / `jh db status` | Create the SQLite DB (`data/jobhunter.sqlite`) / show migrations. |
| `jh budget` | Spend, cap, remaining, calls, $/day and projected days left per provider. |
| `jh logs tail [-n 30] [-f]` | Pretty-print today's log. |
| `jh logs show --run <id> \| --job <id>` | All log lines of one run or one job. |
| `jh skills init [--merge]` | Write your skill bank `profile/skill_catalog.yaml` from the built-in catalog. |
| `jh skills list [--all]` | Skills the tailor may use: level, proven by which bullet, or self-attested. |

More commands arrive with each milestone; see `STATUS.md`.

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
- Company forms start in `dry_run` (never submits). Portals (LinkedIn,
  Naukri, Indeed, Instahyre, Foundit, Wellfound) are discovery via alert
  emails plus assist mode only: you click.
- No captcha solving, stealth or proxies. Budget caps are hard stops.
