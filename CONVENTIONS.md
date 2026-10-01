# Engineering conventions

## Stack (flexible; change only with a note in STATUS.md explaining why)
- Python 3.11+, managed with `uv` (`uv sync`, `uv run pytest`).
- CLI: `typer`, entry point `jh`.
- Storage: SQLite at `data/jobhunter.sqlite` (WAL mode), plain SQL migrations.
- Runtime seats: the product can be run by an OpenRig team through `jh <step> prepare | submit`
  files (`jobhunter/seatio.py`, `jobhunter/*/seat.py`, work files in `data/rig-work/`). The
  direct-API commands remain the offline/test path and per-seat fallback. Seats are told
  nothing but what `prepare` writes; everything they return is re-checked in code.
- LLM access: `litellm` (one interface for OpenRouter, Anthropic, OpenAI, plus
  cost calculation), wrapped by our own `jobhunter/llm/` client that enforces
  budgets and logs every call.
- Documents: `python-docx` to edit the user's DOCX template; LibreOffice
  headless (`soffice --headless --convert-to pdf`) for PDF; `pypdf` to read
  back and check the PDF text.
- Browser: Playwright (Python), headed, persistent profile in
  `data/browser-profile/`. No stealth plugins.
- Tests: `pytest`, `ruff`. No network in tests: record fixtures and replay.

## Directory ownership
Claude Code builds and reviews all of it: `jobhunter/`, `tests/`, `evals/`, `scripts/`,
`config/*.example.yaml`, `profile/*.example.yaml`, the docs and `rig/` + `rig.yaml`
(the runtime team's config). The OpenRig runtime seats own no files: they use the app only
through `jh` commands (see `rig/CULTURE.md`, "For runtime seats").

Shared types live in `jobhunter/models.py`.

## Data the user owns (read at runtime only, never in tests)
- `profile/master_profile.yaml`, `profile/constraints.yaml`,
  `profile/answers.yaml`, `profile/skill_catalog.yaml`,
  `profile/base_resume.docx`
- `config/settings.yaml`, `config/companies.yaml`, `.env`
Each has an `*.example.yaml` twin that documents the schema. Code must load
the real file if present and fail with a clear message if missing.

## Tests and guards
- `make check` = `uv run pytest -q` + `uv run ruff check .` and must pass
  before any handoff.
- `tests/test_guards.py` (nobody weakens it, tests only get added) fails if:
  - any file under `jobhunter/` imports a captcha-solving or stealth package
    (e.g. `twocaptcha`, `anticaptchaofficial`, `capsolver`,
    `playwright_stealth`, `undetected_chromedriver`);
  - any portal domain (`linkedin.com`, `naukri.com`, `indeed.`,
    `instahyre.com`, `foundit.in`, `wellfound.com`) appears outside
    `jobhunter/discover/email_alerts/` and `jobhunter/assist/`;
  - any test performs a real network request;
  - `CLAUDE.md` loses its NON-NEGOTIABLE section.
  Role-file guard tests (`tests/test_p2_roles.py`) check each seat's instructions name their
  commands and carry the never-do list.

## Logging and debugging (the user debugs on their own laptop)
- One setup in `jobhunter/logging.py` (stdlib `logging`), configured once by
  the CLI. Two sinks:
  - console: short human lines, level INFO by default;
  - file: JSON lines at DEBUG, `data/logs/jobhunter-YYYY-MM-DD.jsonl`,
    daily rotation, keep 30 days.
- Levels: `jh -v` (DEBUG to console), `jh -q` (warnings only), or env
  `JH_LOG_LEVEL`. File always gets DEBUG.
- Every line carries context: `run_id` (one per CLI invocation), `command`,
  and when relevant `job_id`, `company`, `adapter`, `stage`
  (discover/filter/score/tailor/verify/critic/apply/assist).
- Every pipeline stage logs start, end, duration and outcome (and the reason
  for any skip, archive or human-queue decision) and writes an `events` row.
- LLM calls log provider, model, task, input/output tokens, cost_usd,
  latency, budget remaining, and outcome. Full prompt and response go to
  `data/logs/llm/<call_id>.json` only when `JH_LOG_LLM_BODIES=1`.
- Browser steps: screenshot per step and a Playwright trace zip per apply
  attempt in `data/artifacts/<job_id>/<timestamp>/`, paths logged.
- Errors: full traceback in the file log; console shows one clear line plus
  the log path and `run_id`. Non-zero exit codes.
- Redaction filter on all sinks: API keys, tokens, cookies and passwords are
  never logged (test this). Log `key present: yes/no`, never values.
- Commands: `jh logs tail [-f]`, `jh logs show --run <id> | --job <id>`
  (pretty-print JSON lines), `jh doctor` (Python, uv, LibreOffice, Playwright
  browser, DB migrations, which config/profile files and API keys are
  present, budget left; each with a fix hint).
- Offline mode: `JH_LLM_FAKE=1` (or `--fake-llm`) returns canned responses so
  the whole pipeline can be tested locally with zero API spend.

## Review checklist (Claude Code reviews its own diff before every commit)
Claude Code is the developer and the reviewer. Re-run the checks yourself, then read the diff
and check at least:
- the acceptance criteria of the task or milestone are actually met;
- dry-run can never click a submit button; submission requires the explicit mode and the
  trust-ladder rules; a runtime seat never submits unless `apply.agent_submit` is on and the
  adapter earned `auto`;
- no code logs in to, scrapes or clicks on LinkedIn, Naukri, Indeed, Instahyre, Foundit or
  Wellfound; no captcha solving, stealth or proxy code;
- tailoring and drafted answers cannot introduce facts outside the master profile, enforced by
  deterministic code with tests, not only by a prompt;
- protected fields are copied verbatim;
- budget checks happen before every LLM call; costs are logged;
- no network in tests, no real personal data in fixtures, no secrets logged;
- provider and model defaults did not change (that choice is the user's).
For a real bug found in review, add a regression test next to the code it covers.

## Handoff notes
Progress goes in `STATUS.md` (milestone status, what the user can test, known limits, "Needs
human" at the top). Each commit body says what changed and which of CLAUDE.md's rules 1-3 it
touches; the PR description lists the exact verification commands and their trimmed output.
