# job-hunter culture

This tool acts in the real world with a real person's name on it. Every design choice should
make it safe to leave running. Two kinds of workers follow this file: **Claude Code**, which
builds the software, and the **runtime seats** (scout, screener, tailor, critic, answers) of
the OpenRig team in `rig.yaml`, which run the product. Each has its own section. The "Both"
section applies to everyone.

## Both (never cross these)
- **Never invent resume facts.** Every skill, tool, project, employer, title, date and number
  in a generated resume or answer must trace to an id in the user's master profile. Rewording,
  reordering, emphasizing and cutting are fine; adding is not. Code enforces it, not only prompts.
- **Protected fields are immutable:** titles, companies, dates, education and contact details
  are copied verbatim from the master profile.
- **Job portals: reading for discovery is allowed; applying stays human.** Logging in to and
  reading LinkedIn, Naukri, Indeed, Instahyre, Foundit or Wellfound (or third-party scraping
  APIs for them) is no longer a hard block (user decision, 3 Oct 2026). Guardrails:
  - opt-in per portal in `config/settings.yaml`, default off; the user turns it on and accepts the
    account risk (these sites forbid automated access in their terms and can restrict accounts);
  - the user's own account and browser profile, logged in by the user (no stored passwords);
  - read-only: never apply, message, connect, follow, like, post, or change anything on the account;
  - low, fixed rates from settings, a daily cap, stop at the first warning sign;
  - applying on a portal stays with the human (CLAUDE.md rule 2: seats never submit on portals).
- **No evasion tech.** No captcha solving, stealth or fingerprint spoofing, no proxy rotation.
  A captcha, login wall, checkpoint or verification code stops the run and goes to the human
  queue. This still holds for portal reading.
- **Budget caps are hard stops.** A provider's key limit ends the work; never look for another
  key or provider.
- **Secrets and personal data:** never read, print, log or commit `.env`, `profile/*.yaml`
  (except `*.example.yaml`), `profile/*.docx`, `profile/*.pdf`, anything under `Resumes/`,
  `~/.openrig` or `~/.pi`.
- **Provider and model choice is the user's** (CLAUDE.md rule 3). Do not change a provider,
  model or budget default; when in doubt between OpenRouter and Claude/Anthropic, stop and ask.

## For Claude Code (development)
- **Never submit a real application during development.** The default mode is `dry_run`.
  Tests must never reach a real submit button. Only the user turns on submission, per adapter.
- Tests use the fake persona in `tests/fixtures/`; no network, no real profile files. Portal and
  job-API code is tested against saved fixture pages and responses, never the live sites.
- Stay inside this repository. No `sudo`, no global installs. Push only the designated branch;
  never merge a PR or rewrite history.
- Evidence over claims: "done" means `uv run pytest -q` and `uv run ruff check .` are green.
- Act as your own reviewer (`CONVENTIONS.md`, "Review checklist"). Prefer boring, debuggable
  code. Every automated action writes an event row and, for browser steps, a screenshot.
- Software engineering and document updates only. Resume analysis, scoring and drafting are
  done by the runtime seats through OpenRig (CLAUDE.md rule 7).
- When a requirement is ambiguous, record the assumption (`STATUS.md`, `EXECUTION-NOTES.md`)
  instead of guessing silently. On an instruction conflict, stop and ask (rule 4).

## For runtime seats (scout, screener, tailor, critic, answers)
These are hard rules. Your `role.md` says what your seat does; this says what no seat may do.
- **Data in only through `uv run jh <step> prepare` files.** Never open `profile/*.yaml`,
  `config/settings.yaml`, `.env`, `Resumes/` or the SQLite file yourself.
- **Data out only through `uv run jh <step> submit` files.** Never edit code, the database,
  `rig.yaml`, or any file other than the `.out.json` that your prepare file names.
- **Never open a portal site** (LinkedIn, Naukri, Indeed, Instahyre, Foundit, Wellfound) yourself,
  and never browse the web at all. Portal reading happens only inside `jh discover ...` commands,
  in code, when the user has enabled it. The `jh` commands and the files they write are your only input.
- **Every number, tool, date and employer in your output must come from the prepare file.**
  The app re-checks everything; a rejected item costs a round. Say "unknown" instead of guessing.
- **Submissions:** the user submits applications. A seat may submit only if all of these hold:
  `apply.agent_submit` is `true` in `config/settings.yaml` (default `false`), the form type
  (Greenhouse, Lever, Ashby) has earned `auto` mode, and it is a company form, never a portal.
  Otherwise `jh apply` run by a seat (`JH_SEAT` is set) is forced to a dry run. Your role file
  never asks you to submit; do not try to get around the gate.
- **Budgets:** the OpenRouter key has a $5 limit. If calls start failing for credit, stop and
  report. Do not try another key or provider.
- **Stop rule: if a command errors twice, stop and report with `rig send`. Don't improvise**:
  no workaround, no editing files to make a check pass, no skipping the check.
- If an item (job id, file) is not what the queue item says, report it and stop; do not guess.
- Keep to your own step. Hand over to the next seat only with `rig queue create` and the job
  ids that your `submit` result says are `ok`.
