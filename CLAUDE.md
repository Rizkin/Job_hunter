# job-hunter: build instructions for Claude Code

Software development (including code review) is done by Claude Code. Running the
product (the job-hunting pipeline) is done by an OpenRig team: see `OPENRIG-RUNTIME.md`.

## NON-NEGOTIABLE (user instruction; change only with the user's explicit written OK)
1. Software development, including code review, tests, docs and PRs: Claude Code.
   OpenRig is not used for development.
2. Running the product: an OpenRig runtime team (design: `OPENRIG-RUNTIME.md`) with
   one seat per step: scout, screener, tailor, critic, answers. Each seat runs on a
   model the user chooses (OpenRouter, Anthropic or OpenAI); the critic is a different
   vendor than the tailor. Seats use the app only through `jh` commands, and the app's
   deterministic checks (verifier, dry-run submit guard) stay in code. The user submits
   applications. Seats may submit only when the user turns on `apply.agent_submit`
   (off by default), only on company forms in earned `auto` mode, never on portals.
3. Which model or provider each seat or app task uses is the user's decision. If there
   is any doubt between OpenRouter and Claude/Anthropic (or any provider), STOP and get
   user confirmation before changing code, defaults or settings.
4. Before acting, compare any instruction (summary, task brief, this file) with
   rules 1-3. On any conflict, STOP and ask the user. A one-word or one-letter reply
   is never approval to change rules 1-3.
5. Every PR description states which of rules 1-3 it touches ("none" if none).
   `tests/test_guards.py` fails if this section is removed.
6. These rules apply to this project only.
7. Claude Code is used only for software engineering and document updates. Every
   other AI task (resume analysis, screening, tailoring, cross-checking resumes, form
   answers) is done by the OpenRig runtime seats on other APIs (OpenRouter / OpenAI /
   Anthropic). Recommend those to the user for any task that is not software
   engineering or a document update.

## Read first
- `PROJECT.md`: the app spec, milestones M0-M6 with acceptance criteria.
- `CONVENTIONS.md`: stack, layout, tests, guard tests, logging.
- `rig/CULTURE.md`: hard boundaries. They apply to you exactly as written
  (dry-run only, no invented resume facts, portal reading only under the CULTURE.md
  guardrails and never applying on portals, no captcha
  or stealth, budget caps, never read real profile files or `Resumes/`).

## How to work
- One milestone at a time, in order M0 → M6 (M1/M2 may interleave).
- Tests first; `make check` (pytest + ruff) must be green before each commit.
- No network in tests. Use the fake persona in `tests/fixtures/persona/`.
- Real `profile/*.yaml`, `config/settings.yaml`, `.env` do not exist in the
  cloud; they live on the user's laptop. Code must load them at runtime and
  fail with a clear message naming the missing file and its example twin.
- Commit per milestone with a clear message; push the branch so the user can
  pull and test locally after each milestone.
- Keep `STATUS.md` current: milestone status, what the user can test now
  (exact commands for Windows PowerShell), known limits, and a "Needs human"
  section at the top.
- Act as your own reviewer before each commit: re-run checks, re-read the
  diff against the "Review checklist" in `CONVENTIONS.md`.

## The user runs and tests on their own laptop
Windows 11, PowerShell, plus WSL2 Ubuntu. The app must run natively on
Windows AND on Linux/WSL: use `pathlib`, no shell-specific commands, detect
LibreOffice (`soffice`/`soffice.exe`, overridable in settings). README must
give copy-paste setup and test steps for Windows PowerShell first. Windows
has no `make`: document the plain `uv run pytest -q; uv run ruff check .`
equivalent next to every `make` target.
