# Engineering conventions

## Stack (flexible; change only with a note in STATUS.md explaining why)
- Python 3.11+, managed with `uv` (`uv sync`, `uv run pytest`).
- CLI: `typer`, entry point `jh`.
- Storage: SQLite at `data/jobhunter.sqlite` (WAL mode), plain SQL migrations.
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
| Seat | Owns |
|---|---|
| build-owner | `pyproject.toml`, `README.md`, `Makefile`, `jobhunter/cli.py`, `jobhunter/db/`, `jobhunter/config.py`, `jobhunter/llm/`, `jobhunter/discover/`, `jobhunter/apply/`, `jobhunter/assist/`, `jobhunter/ui/`, `tasks/`, `STATUS.md`, `tests/` except the folders below |
| build-resume | `jobhunter/fit/`, `jobhunter/tailor/`, `jobhunter/critic/`, `jobhunter/prompts/`, `evals/`, `tests/fit/`, `tests/tailor/`, `tests/critic/` |
| qa-reviewer | `reviews/`, `tests/review/` (never production code) |

Shared types live in `jobhunter/models.py` (owned by build-owner).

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
- `tests/test_guards.py` (owner writes it in M0; nobody weakens it) fails if:
  - any file under `jobhunter/` imports a captcha-solving or stealth package
    (e.g. `twocaptcha`, `anticaptchaofficial`, `capsolver`,
    `playwright_stealth`, `undetected_chromedriver`);
  - any portal domain (`linkedin.com`, `naukri.com`, `indeed.`,
    `instahyre.com`, `foundit.in`, `wellfound.com`) appears outside
    `jobhunter/discover/email_alerts/` and `jobhunter/assist/`;
  - any test performs a real network request.

## Handoff notes
Write `handoffs/<qitem-id>.md`: what changed, files touched, assumptions,
exact verification commands and their output (trimmed).
