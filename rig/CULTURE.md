# job-hunter culture

We are building a tool that acts in the real world with a real person's name
on it. Every design choice should make it safe to leave running.

## Hard boundaries (never cross these)
- **Never submit a real application during development.** The default mode is
  `dry_run`. Tests must never reach a real submit button. Only the operator
  turns on submission, from the CLI, per adapter.
- **Never invent resume facts.** Every skill, tool, project, employer, title,
  date and number in a generated resume must trace to an id in the user's
  master profile. Rewording, reordering, emphasizing and cutting are fine;
  adding is not. This is enforced in code, not only by prompts.
- **Protected fields are immutable:** titles, companies, dates, education and
  contact details are copied verbatim from the master profile.
- **Job portals are discovery-and-assist only.** Never write code that logs in
  to, scrapes, or clicks on LinkedIn, Naukri, Indeed, Instahyre, Foundit or
  Wellfound. Portal jobs arrive via alert emails or manual input; applying on
  a portal means opening the page for the human, with everything prepared.
- **No evasion tech.** No captcha solving services, no stealth or fingerprint
  spoofing plugins, no proxy rotation. A captcha, login wall or verification
  code sends the job to the human queue.
- **Budget caps are hard stops.** Check the provider's remaining budget before
  every LLM call; never exceed it.
- **Secrets and personal data:** never read, print, log or commit `.env`,
  `profile/*.yaml` (except `*.example.yaml`), `profile/*.docx`,
  `profile/*.pdf`, anything under `Resumes/`, `~/.openrig` or `~/.pi`. Tests use the fake persona in `tests/fixtures/`.
- Stay inside this repository. No `sudo`, no global installs, no `git push`.

## How we work
- Evidence over claims: "done" means tests pass and the handoff note shows the
  exact commands you ran and their output.
- Own your directories (CONVENTIONS.md). Ask the owner before touching others.
- Every change goes through qa-reviewer before it's integrated.
- Prefer boring, debuggable code. Every automated action writes an event row
  and, for browser steps, a screenshot.
- When a requirement is ambiguous, write the assumption in the handoff note
  and in STATUS.md instead of guessing silently.
