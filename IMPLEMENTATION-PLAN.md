# Implementation plan: OpenRig runtime

Design: `OPENRIG-RUNTIME.md` (approved 1 Oct 2026). This file breaks it into small tasks.

**Status (1 Oct 2026):** section B was executed: P1-01…P1-12, P2-01…P2-09, P3-01 and P4-02 are
done (PR #4); P1-13 (docs) is done too after the user's OK; P2-10 (WSL preflight) and the
Phase 3 pilot wait for the user. Open decisions are in `EXECUTION-NOTES.md`. The rest of this
file is kept as the record of what was asked.

## How to use this plan

**Executing session: start with section B (execution protocol).** Nothing here may be
executed without the user's explicit go message (B5).

- One task = one session = one commit = one PR (or a stack on one branch). Do tasks in order;
  "Depends on" lists hard prerequisites.
- Brief a session like this: *"Implement task P1-03 from IMPLEMENTATION-PLAN.md. Read
  CLAUDE.md, section A of IMPLEMENTATION-PLAN.md and the task's 'Read first' files. Nothing
  else unless a test fails."*
- Every task:
  - Tests first; done = `uv run pytest -q; uv run ruff check .` green.
  - No network in tests. Use the fake persona and the shared `ctx` fixture in
    `tests/conftest.py`; the DOCX-to-PDF step is replaced by `tests/pdfhelper.fake_to_pdf`.
  - Do not edit `README.md` or `STATUS.md` without the user's OK in the conversation (task
    P1-13 asks for it).
  - The PR description states "Rules touched: …" (CLAUDE.md rule 5).
  - Keep each task under ~400 changed lines. If a task needs a decision this plan doesn't
    make, stop and ask the user. Don't guess.

---

## A. Contracts (read by every Phase 1 task)

### A1. Job statuses for the seat flow

```
new ──(score prepare)──> screening ──(score submit)──> fit | archived
fit ──(tailor prepare)──> tailoring ──(tailor submit)──> critic_pending | human
critic_pending ──(critic submit)──> answers_pending | tailoring (revise, round < 2) | human
answers_pending ──(answers submit)──> ready | human
ready ──(you / jh assist / jh apply)──> applied | skipped
needs_jd ──(jh jd set)──> new          (unchanged)
```

The direct path (`jh score`, `jh tailor`) keeps today's statuses (`new` → `fit`/`archived` →
`ready`/`human`). `jh score release` / `jh tailor release` reset a stuck claim:
`screening` → `new`, `tailoring` → `fit`.

### A2. Work files

All under `data/rig-work/<seat>/` (git-ignored, because `/data/` is ignored):
- `prepare` writes `<stamp>-<kind>.in.json`. The stamp is UTC `YYYYMMDD-HHMMSS`; `--out`
  overrides the path.
- The seat writes `<stamp>-<kind>.out.json` next to it.
- `submit --file X.out.json` writes `X.result.json` (per-item outcome) and prints a summary.
- Tailor state between prepare and submit: `data/rig-work/tailor/state/<job_id>.json`
  (a `TailoredResume.to_json()`).

### A3. Envelope (every in/out/result file)

```json
{"kind": "score.in", "version": 1, "created": "2026-10-01T10:00:00Z",
 "seat": "screener", "instructions": "short text for the seat", "items": []}
```

- Kinds: `score.in|out|result`, `tailor.in|out|result`, `critic.in|out|result`,
  `answers.in|out|result`.
- `submit` rejects the wrong kind or version with exit code 2 and a clear message.
- Result item: `{"job_id": 1, "ok": true, "status": "fit", "errors": []}`. Submit exits 1 if
  any item has `ok: false`, else 0.

### A4. Item schemas

- **score.in item**: `job_id, company, title, location, jd` (≤ `fit.max_jd_chars`),
  `keyword_hint {matched[], equivalent{}, missing[]}`.
  Top level: `profile_slice` (text, from `fit.rubric.profile_slice` over the batch's JD
  skills), `threshold`, `rubric_schema` (the JSON shape in `jobhunter/prompts/screen.md`).
- **score.out item**: `job_id, must_haves_matched[{requirement, evidence[ids]}],
  must_haves_missing[{requirement, equivalent}], nice_to_haves[], score, summary`.
- **tailor.in item**:
  - `job_id, title, company, cached` (bool), `focus[]` (skill names in JD order),
    `keyword_limit, round, critic_feedback` (`null` or `{red_flags[], revisions[{bullet_id,
    suggestion}]}`);
  - `bullets[{id, text, allowed_tools[], numbers[]}]` (empty when `cached` and no feedback);
  - `overflow[{id, text, avoid_tools[]}]`, `summary_facts[{id, text}]`, `skill_keys[]`.
- **tailor.out item**: `job_id, bullets[{id, text}], overflow[{id, text}], summary,
  skill_order[]`. Every field is optional: whatever is missing keeps the deterministic
  choice.
- **critic.in item**: `resume_version_id, job_id, title, company, jd` (≤ 5000 chars),
  `resume_text, bullet_ids[], round, max_rounds`.
- **critic.out item**: `resume_version_id, alignment, clarity, stuffing, red_flags[],
  revisions[{bullet_id, suggestion}], verdict` (`pass|revise`).
- **answers.in item**: `job_id, channel` (`form|portal`), `needs_dry_run` (bool + `command`),
  `questions[{key, label, type, options[], required}]`,
  `facts[{id, text}]`, `logistics{notice_period_days, relocate, work_authorization_india}`.
- **answers.out item**: `job_id, answers[{key, answer, confidence, fact_ids[]}]`.

### A5. Seat identity

Env var `JH_SEAT=<scout|screener|tailor|critic|answers>`, set by the rig launch (task P2-09).
Helper: `jobhunter.seatio.seat_name() -> str | None`. Recorded in `fit_scores.model`,
`resume_versions.critic_json.model`, etc., as `seat:<name>`.

### A6. Implementation notes (read before any Phase 1 task)

- **Typer subcommands on an existing command.** `jh score` and `jh tailor` are plain
  commands today (`@app.command(...)` in `jobhunter/cli_pipeline.py`). To add
  `prepare | submit | release` without breaking `jh score --job 1`:
  - replace the plain command with `score_app = typer.Typer(invoke_without_command=True)`
    and `app.add_typer(score_app, name="score")`;
  - move the old options onto `@score_app.callback()`; the callback starts with
    `if ctx.invoked_subcommand: return`;
  - the existing tests calling `["score"]` and `["tailor"]` must still pass.
- **DB writes:** wrap them in `with conn:`. Use `db.set_job_status`, `db.add_human_item`
  (it dedupes open items) and `db.record_event`. Log stage boundaries with
  `jobhunter.logging.stage(name, conn=..., job_id=...)` as the existing pipelines do.
- **Tests:**
  - the `persona_home`, `conn` and `ctx` fixtures live in `tests/conftest.py`; `ctx` already
    replaces LibreOffice with `tests.pdfhelper.fake_to_pdf`;
  - add jobs with `tests.tailor.conftest.add_job(ctx, ...)`, or `upsert_job` +
    `UPDATE jobs SET status=...` inside `with ctx.conn:`;
  - CLI tests use `typer.testing.CliRunner().invoke(app, [...])` from `jobhunter.cli`.
- **Guard tests** (`tests/test_guards.py`) fail if a portal domain (linkedin.com, naukri.com,
  indeed., instahyre.com, foundit.in, wellfound.com) appears in `jobhunter/` outside
  `jobhunter/discover/email_alerts/` and `jobhunter/assist/`.
- **Revision rounds** (P1-05, P1-06):
  - the round of a job = `revisions` of its latest `resume_versions` row whose
    `critic_json.verdict == "revise"`, plus 1; 0 if there is none;
  - `tailor submit` calls `finalize(..., revisions=round)`;
  - `critic submit` on "revise": if the version's `revisions < tailor.max_critic_revisions`,
    the job goes back to `tailoring`; else it goes to the human queue `critic` and status
    `human`. With the default of 2 this gives at most 3 versions.
- **Overflow add-back** (P1-04): split `_add_overflow` into the LLM part and a pure
  `accept_overflow(ctx, content, texts: dict[str, str]) -> int`. It holds the add-back loop:
  keyword-limit check, max bullets per role, original bullet order. Both paths use it.
- **Answer keys** (P1-09): form questions use `key = "q:" + _norm(label)[:80]` (`_norm` from
  `jobhunter/apply/answers.py`); standard questions use `key = "std:" + <standard_answers
  key>`. The Resolver looks up `drafted_answers` by `(job_id, "q:" + _norm(field.label)[:80])`.

## B. Execution protocol (for the session that runs this plan)

Written for Claude Sonnet 5.5 (high thinking) continuing in the same session. Start only after
the user's explicit go message (B5). The user may be away, so work through the whole list and
report at the end.

### B1. Once, before the first task
1. `cd /home/user/Job_hunter && git status -sb`. You must be on `cloud-build-1uvhzy` with a
   clean tree. If not clean, stop and report.
2. `git pull origin cloud-build-1uvhzy` (also `git fetch origin main`). If `main` has commits
   the branch lacks, `git merge origin/main`.
3. `uv sync`, then baseline `uv run pytest -q` and `uv run ruff check .`. The baseline must be
   green (309 passed, 1 skipped on 1 Oct 2026). Write down the count.
4. Create one TaskCreate entry per task, in this order: P1-01 … P1-12, P2-01 … P2-09, P3-01,
   P4-02. Not P1-13 or P2-10.

### B2. For every task, in order
1. Mark the task `in_progress`.
2. Read `CLAUDE.md` (once per session), section A of this file, the task text and its "Read
   first" files. Read more only when a test or import needs it.
3. Write the task's tests first, in the file the task names.
4. Make the smallest change that meets "Change" and "Done when".
5. Run the new test file until green (`uv run pytest -q tests/<file>`). Then run the full
   `uv run pytest -q` and `uv run ruff check .`. Use `uv run ruff check . --fix` only for
   import order or other auto-fixes. The full test count must not drop, except for tests the
   task deliberately removes.
6. Self-review: `git diff --stat` shows only files the task names, plus new test files. Then
   check:
   - (a) none of the protected files (B3) changed;
   - (b) no provider, model or budget default changed;
   - (c) no portal domain outside `jobhunter/assist/` or `jobhunter/discover/email_alerts/`;
   - (d) no network in tests;
   - (e) no code reads `profile/*.yaml`, `.env` or `Resumes/` except through the existing
     loaders;
   - (f) every "Done when" item is met.
7. Commit:
   - subject `<ID>: <short title>`;
   - a 2-4 line body;
   - a line `Rules touched: <none | rule numbers>`;
   - then the attribution lines given in the system reminder.
8. `git push -u origin cloud-build-1uvhzy` (retry network failures up to 4 times: 2s, 4s,
   8s, 16s).
9. Mark the task `completed`. Print one progress line: `P1-0x done: <what>, tests N passed`.
10. Next task.

### B3. Hard limits
- **Protected files:** never edit `CLAUDE.md`, `PROJECT.md`, `OPENRIG-RUNTIME.md`,
  `IMPLEMENTATION-PLAN.md`, `README.md` or `STATUS.md`, except where a task names the file:
  - P2-01 may change the one "How to work" line in `CLAUDE.md` that points to the reviewer
    checklist;
  - P2-01 edits `CONVENTIONS.md`;
  - P2-03 edits `rig/CULTURE.md`;
  - P2-09 edits `README-OPENRIG.md`.
- **Guard tests:** `tests/test_guards.py` may only gain tests, never lose or weaken one.
- **Settings:** no provider, model or budget default changes in `config/*.example.yaml` or
  `jobhunter/models.py`. The only new setting allowed is `apply.agent_submit: false` (P1-08).
- **Git:** never merge a PR, never force-push, never rewrite history.
- **User files:** never touch `profile/*.yaml` (non-example), `.env` or `Resumes/`.

### B4. When something goes wrong
- **The plan doesn't decide something:** don't guess. Implement the rest of the task. Add an
  entry to `EXECUTION-NOTES.md` (create it at the repo root): task id, the question, what
  you left out and why. Continue.
- **A test you can't make pass after 3 focused attempts:** set that task's uncommitted
  work aside with `git stash push -u -m "<ID> abandoned"`. This keeps it and leaves a clean
  tree. Record it in `EXECUTION-NOTES.md` and continue with the next task that doesn't depend
  on it (see each task's "Depends on").
- **An existing test breaks because of your change:** fix your change, not the test. Change
  an existing test only if the task says its behavior changes, and say so in the commit body.
- **Browser tests skipped** because Chromium is missing: that's fine. Note it in the final
  report.

### B5. Start and finish
- **Start:** the user switches the model (`/model claude-sonnet-5-5`) and sends a go message,
  for example: *"Go: execute IMPLEMENTATION-PLAN.md section B."* Don't start without it.
- **Finish:**
  1. Run the full `uv run pytest -q` and `uv run ruff check .`.
  2. Push.
  3. Open ONE PR from `cloud-build-1uvhzy` to `main` with the GitHub tools. Title: *"OpenRig
     runtime: Phase 1 + Phase 2"*. Body:
     - tasks done, with commit ids;
     - tasks skipped and why;
     - the full content of `EXECUTION-NOTES.md`;
     - `Rules touched:` (expected: 2 for P1-08, P2-02, P2-03);
     - the final test lines.
  4. Do NOT merge it.
  5. Final message to the user:
     - what was built;
     - what was skipped;
     - the PR link;
     - what they need to do next: OK for P1-13 (README/STATUS), and P2-10 (`rig spec
       preflight` / `rig up` in WSL).

### A7. Existing API cheat sheet (exact signatures, so you don't have to open every file)

**Context and DB**
- `jobhunter.context.load_ctx(home=None, conn=None, profile_home=None) -> Ctx`. `Ctx` fields:
  `conn, profile` (master + self-attested skills), `raw_profile, constraints, settings,
  catalog, vocab, client` (`LLMClient`).
- `jobhunter.db`:
  - `connect(path=None, migrate_now=True)`, `migrate(conn)`;
  - `get_job(conn, job_id)`, `set_job_status(conn, job_id, status)`;
  - `add_human_item(conn, job_id, reason, detail="") -> id` (dedupes open items);
  - `resolve_human_items(conn, job_id, reason)`;
  - `record_event(conn, kind, stage=None, job_id=None, outcome=None, detail=None)`.
- `jobhunter.logging`: `get_logger(name)`, `log_context(**ctx)`, and
  `stage(name, conn=None, job_id=None, **ctx)` (a context manager yielding `st`; call
  `st.set(outcome, **detail)`).
- `jobhunter.config.JHError`: a user-fixable error, printed as one line by the CLI.

**Fit**
- `jobhunter.fit.prefilter.prefilter(company, title, location, description, remote,
  constraints) -> PrefilterResult(passed, reasons, notes, facts)`.
- `jobhunter.fit.rubric`:
  - `keyword_score(title, description, profile, vocab, target_titles=None) ->
    KeywordScore(score, matched{key: ids}, equivalent{key: key}, missing[], nice_matched[],
    jd: JdSkills(must, nice, counts))`;
  - `profile_slice(profile, jd_keys, max_bullets=14) -> str`;
  - `validate_rubric(data, profile, model="") -> RubricResult(score, matched, missing, nice,
    summary, notes, model)`.
- `jobhunter.fit.pipeline`: `_record(conn, job_id, stage_name, passed, score, reasons,
  matched=None, missing=None, nice=None, model=None)` writes a `fit_scores` row;
  `score_job(...)` is the direct path.

**Tailor**
- `jobhunter.fit.jd.split_skills(text, vocab) -> JdSkills`.
- `jobhunter.tailor.select.select(profile, vocab, jd, title, settings.tailor, job_id=None) ->
  TailoredResume`.
- `jobhunter.tailor.content`:
  - `TailoredResume` fields: `job_id, cluster, summary_text, summary_fact_ids,
    experience[RoleOut(work_id, bullets[BulletOut(id, text)])], projects[ProjectOut],
    skills[SkillLine(label, keys)], jd_keywords, allowed_skill_keys, gaps, overflow`;
  - methods `to_json()`, `from_json(text)`, `all_bullets()`, `skill_keys()`;
  - `resume_text(content, profile, vocab.name, include_protected=False)`;
  - `numbers_in(text)`.
- `jobhunter.tailor.verify`:
  - `check_bullet_text(new_text, source_text, source_skills, profile, vocab) ->
    list[Violation]`;
  - `verify_content(content, profile, vocab, settings.tailor)`;
  - `Violation(check, detail)`, `str(v)` for messages.
- `jobhunter.tailor.rewrite.summary_ok(text, profile, vocab) -> list[str]` (problems).
- `jobhunter.tailor.pipeline`:
  - `render_and_verify(ctx, job, content, version) -> (docx, pdf | None, problems)`;
  - `_enforce_limits(ctx, content)`, `_add_overflow(...)`, `_cluster_variant(...)`;
  - `TailorOutcome(job_id, status, resume_version_id, docx, pdf, violations, critic)`.
- `jobhunter.skills.group_skills(keys, vocab, max_lines) -> list[(label, keys)]`.

**Critic**
- `jobhunter.critic`:
  - `CriticResult(verdict, alignment, clarity, stuffing, red_flags, revisions, model)`,
    `.to_json()`;
  - `critique(client, settings, *, title, company, jd, resume, bullet_ids, ...)`;
  - `check_providers(settings)`.

**Apply and assist**
- `jobhunter.apply.answers`:
  - `FieldInfo(idx, tag, type, name, label, required, options, value)`;
  - `Answer(value, source, confidence=1.0, note="")`;
  - `Resolver(profile, answers, vocab, resume_path, client=None, job_title="", company="",
    job_id=None, confidence_threshold=0.7)` with `.resolve(field)`;
  - `_norm(text)`.
- `jobhunter.apply.adapters`:
  - `FillResult(filled, unknown_required, unknown_optional, low_confidence, blockers,
    screenshots)` with `.needs_human` and `.reasons()`;
  - `fill_form(page, spec, resolver, arts, confidence_threshold)`.
- `jobhunter.apply.runner`:
  - `apply_job(ctx, job, answers, *, approve_fn=None, force_dry_run=False, headless=False,
    profile_dir=None, sleep=time.sleep) -> ApplyOutcome(job_id, mode, status,
    application_id, reasons, artifacts, fill)`;
  - `_record_application(conn, job, mode, status, resume_id, screenshot, arts, fill, notes="",
    submitted=False)`.
- `jobhunter.apply.trust`: `get_mode(conn, adapter, settings.apply)`, `get_state(...) ->
  (mode, streak)`, `set_mode_by_operator`, `record_supervised`, `record_error`.
- `jobhunter.assist.answer_sheet(answers) -> dict`.

**CLI and tests**
- CLI: `jobhunter/cli_pipeline.py` registers commands on `app` from `jobhunter/cli.py`; it
  uses `open_db()` and `echo()`.
- Tests:
  - fixtures `persona_home`, `conn`, `ctx`, `allow_local_port` in `tests/conftest.py`;
  - `tests.tailor.conftest.add_job(ctx, title=..., company=..., jd=...)` creates a `fit` job;
  - `tests.tailor.conftest.Scripted` (scripted LLM client);
  - `tests.pdfhelper.make_pdf` / `fake_to_pdf`;
  - browser tests use `@pytest.mark.browser` and helpers in `tests/test_m5_apply.py`
    (`_setup_job`, `run`).

---

## Phase 1: app commands for the seats (Claude Code)

### P1-01 Seat I/O module + migration 004
- **Depends on:** none.
- **Read first:** `jobhunter/db/__init__.py`, `jobhunter/db/migrations/003_apply.sql`,
  `jobhunter/paths.py`.
- **Change:**
  - New `jobhunter/seatio.py`:
    - `work_dir(seat) -> Path` (creates it);
    - `stamp()`;
    - `write_in(seat, kind, items, instructions, extra={}) -> Path`;
    - `read_out(path, expect_kind) -> dict` (raises `ContractError(JHError)` on wrong kind or
      version, or bad JSON);
    - `write_result(path, items) -> Path`;
    - `seat_name()`.
  - New `jobhunter/db/migrations/004_seats.sql`:
    - table `drafted_answers(id, job_id, key, label, answer, confidence, fact_ids_json, seat,
      status default 'draft', created_at)` with a unique `(job_id, key)` constraint;
    - column `applications.unknown_fields_json TEXT`.
- **Tests (`tests/test_p1_seatio.py`):** write/read round trip; wrong kind → `ContractError`;
  wrong version → `ContractError`; result file next to the out file; migration 004 applied
  (table and column exist).
- **Done when:** checks green. Rules touched: none.

### P1-02 Split the fit pipeline into steps (no behavior change)
- **Depends on:** none.
- **Read first:** `jobhunter/fit/pipeline.py`, `jobhunter/fit/rubric.py`.
- **Change:** in `fit/pipeline.py`, extract:
  - `run_rules(conn, job, *, profile, constraints, settings, vocab) -> RuleOutcome`
    (`passed, ks, reasons`). It covers prefilter + keyword pre-score + `gaps_json`, records
    the `prefilter`/`keywords` rows and archives on failure.
  - `record_rubric(conn, job_id, rubric, threshold) -> ScoreOutcome`. It writes the `rubric`
    row and sets `fit`/`archived`.
  - `score_job` = `run_rules` + `llm_rubric` + `record_rubric`.
- **Tests:** none new; all of `tests/fit/` must still pass unchanged.
- **Done when:** checks green, diff limited to `fit/pipeline.py`. Rules touched: none.

### P1-03 `jh score prepare | submit | release`
- **Depends on:** P1-01, P1-02.
- **Read first:** section A, `jobhunter/fit/pipeline.py`, `jobhunter/fit/rubric.py`
  (`validate_rubric`, `profile_slice`), `jobhunter/cli_pipeline.py` (`score_cmd`).
- **Change:**
  - New `jobhunter/fit/seat.py`: `prepare(ctx, limit=20, out=None) -> Path`,
    `submit(ctx, path) -> Path`, `release(conn, job_id=None)`.
  - **prepare:** takes `status='new'` jobs that have a JD, oldest first. It runs `run_rules`,
    sets survivors to `screening`, and writes `score.in`. Jobs archived by the rules never
    appear in the file.
  - **submit:** each item must be a job in `screening`, else `ok: false`. It runs
    `validate_rubric(item, ctx.profile, model=f"seat:{seat or 'manual'}")`, then
    `record_rubric`.
  - CLI: `jh score prepare [--limit 20] [--out F]`, `jh score submit --file F`,
    `jh score release [--job N | --all]`. `jh score` (direct) is unchanged. Use typer
    subcommands; keep `jh score` without a subcommand working (callback with
    `invoke_without_command=True`).
- **Tests (`tests/fit/test_seat_score.py`):**
  - prepare skips rule-archived and low-keyword jobs and sets `screening`;
  - a second prepare doesn't repeat jobs;
  - submit with invented evidence demotes the match and scales the score;
  - threshold → `fit` / `archived`;
  - a job not in `screening` → `ok: false`, exit 1;
  - release resets the status;
  - the direct `jh score` still works.
- **Done when:** checks green. Rules touched: none.

### P1-04 Split the tailor pipeline into steps (no behavior change)
- **Depends on:** none.
- **Read first:** `jobhunter/tailor/pipeline.py`, `jobhunter/tailor/rewrite.py`.
- **Change:** in `tailor/pipeline.py`, extract:
  - `plan_content(ctx, job) -> TailoredResume`: `select` + cached cluster texts applied, no
    LLM.
  - `missing_rewrites(ctx, content) -> list[str]`: bullet ids with no cached text.
  - `accept_rewrites(ctx, content, texts: dict[str, str]) -> tuple[dict, dict[str, list[str]]]`:
    runs `check_bullet_text` per bullet, applies the passing ones, caches them in
    `tailor_variants`, and returns `(accepted, rejected_with_reasons)`.
  - `accept_summary(ctx, content, text) -> list[str]` (problems; applies the text if none).
  - `apply_skill_order(ctx, content, keys)`.
  - `finalize(ctx, job, content, *, critic=None, revisions=0) -> TailorOutcome`: limits +
    render + verify + `resume_versions` row. The caller sets the job status.
  - `tailor_job` is rebuilt from these. Behavior identical.
- **Tests:** none new; all of `tests/tailor/` and `tests/critic/` must still pass unchanged.
- **Done when:** checks green. Rules touched: none.

### P1-05 `jh tailor prepare | submit | release`
- **Depends on:** P1-01, P1-04.
- **Read first:** section A, `jobhunter/tailor/pipeline.py` (after P1-04),
  `jobhunter/tailor/select.py`, `jobhunter/tailor/content.py`.
- **Change:**
  - New `jobhunter/tailor/seat.py`.
  - **prepare(limit=5):**
    - takes jobs in `fit`, plus `tailoring` jobs flagged for revision by P1-06;
    - runs `plan_content`;
    - writes the state file, sets `tailoring`, and builds a `tailor.in` item;
    - `allowed_tools` = names of the bullet's skills plus tools in its source text;
    - `numbers` = numbers in the source text;
    - `cached` = no missing rewrites;
    - `critic_feedback` comes from the latest version's `critic_json` when `round > 0`.
  - **submit:**
    - loads the state, then calls `accept_rewrites`, `accept_summary` and
      `apply_skill_order`;
    - overflow rewrites are added only if they fit the keyword limit (reuse the logic in
      `_add_overflow`);
    - then `finalize`;
    - verified → `critic_pending`; not verified → human queue `verify_failed` and status
      `human`;
    - the result item lists rejected rewrites with reasons.
  - CLI: `jh tailor prepare [--limit 5]`, `jh tailor submit --file F`,
    `jh tailor release [--job N | --all]`. `jh tailor` (direct) is unchanged.
- **Tests (`tests/tailor/test_seat_tailor.py`):**
  - prepare → item with bullets and allowed tools;
  - same cluster twice → second item `cached: true` with no bullets;
  - submit with an invented tool → that bullet keeps the original text, rejection reported;
  - summary with an invented number → rejected;
  - verified → `critic_pending` with PDF and sha256;
  - forced verify failure → `human`.
- **Done when:** checks green. Rules touched: none.

### P1-06 `jh critic prepare | submit`
- **Depends on:** P1-01, P1-05.
- **Read first:** section A, `jobhunter/critic/__init__.py`, `jobhunter/tailor/content.py`
  (`resume_text`).
- **Change:**
  - Extract `parse_verdict(data, bullet_ids, model) -> CriticResult` from `critique`;
    `critique` uses it.
  - New `jobhunter/critic/seat.py`.
  - **prepare(limit=5):** jobs in `critic_pending`, using their latest `resume_versions` row.
  - **submit:**
    - `parse_verdict`, then store `critic_json` and `revisions` on the version;
    - pass → `answers_pending`;
    - revise and `revisions < tailor.max_critic_revisions` → `revisions + 1`, job back to
      `tailoring` (picked up by `tailor prepare` with feedback);
    - otherwise → human queue `critic`, status `human`.
  - CLI: `jh critic prepare`, `jh critic submit --file F`.
- **Tests (`tests/critic/test_seat_critic.py`):** pass → `answers_pending`; revise → back to
  `tailoring` and the next `tailor prepare` carries the feedback; third revise → `human`;
  revision ids that aren't in the resume are dropped.
- **Done when:** checks green. Rules touched: none.

### P1-07 Store form questions from dry runs; `--headless`
- **Depends on:** P1-01.
- **Read first:** `jobhunter/apply/adapters.py` (`fill_form`, `FillResult`),
  `jobhunter/apply/runner.py` (`_record_application`).
- **Change:**
  - `FillResult` keeps `unknown_fields: list[FieldInfo]`: unknown required + optional +
    low-confidence fields.
  - `_record_application` writes them to `applications.unknown_fields_json` (label, type,
    options, required).
  - `jh apply run --headless` passes `headless=True`.
- **Tests (extend `tests/test_m5_apply.py`, browser-marked):** a dry run on
  `open_question.html` stores both open questions with `required: true`.
- **Done when:** checks green (the browser tests run where Chromium exists). Rules touched:
  none.

### P1-08 Agent-submission gate
- **Depends on:** P1-01.
- **Read first:** `jobhunter/apply/runner.py`, `jobhunter/apply/trust.py`,
  `jobhunter/models.py` (`ApplySettings`), `OPENRIG-RUNTIME.md` section 6.
- **Change:**
  - New setting `ApplySettings.agent_submit: bool = False`, plus
    `config/settings.example.yaml`.
  - In `apply_job`, when `seat_name()` is set:
    - `supervised` → forced `dry_run` (no human present);
    - `auto` with `agent_submit` false → forced `dry_run`;
    - `auto` with `agent_submit` true → allowed;
    - a forced dry run logs and writes an event `agent_submit_blocked` and never changes
      the trust state.
- **Tests (`tests/test_p1_agent_gate.py`, browser-marked; reuse the helpers from
  `tests/test_m5_apply.py`):**
  - seat + supervised → `filled`, nothing submitted;
  - seat + auto + gate off → `filled`;
  - seat + auto + gate on → `submitted`;
  - no seat → behavior unchanged.
- **Done when:** checks green. Rules touched: 2 (implements the gate the rule describes).

### P1-09 `jh answers prepare | submit`; the Resolver uses drafted answers
- **Depends on:** P1-01, P1-07.
- **Read first:** section A, `jobhunter/apply/answers.py` (`Resolver`, `_open_question`),
  `jobhunter/tailor/rewrite.py` (`summary_ok`), `jobhunter/assist/__init__.py`.
- **Change:**
  - New `jobhunter/apply/seat.py`.
  - **prepare(limit=5):**
    - jobs in `answers_pending`;
    - company-form jobs with no dry-run row → item `needs_dry_run: true` with
      `command: "uv run jh apply run --job N --dry-run --headless"` and no questions;
    - otherwise questions = stored unknown fields + `standard_answers` keys whose value is
      null;
    - portal jobs → standard questions only;
    - facts = summary facts + the top 8 bullets by JD skill overlap.
  - **submit:**
    - each answer passes the fact check (numbers and tools traceable to the profile, as in
      `summary_ok`), else it is rejected;
    - stored in `drafted_answers`;
    - a required question with confidence < `apply.answer_confidence_threshold`, or no
      answer → human queue `low_confidence`, status `human`;
    - else `ready`.
  - `Resolver._open_question` first looks up `drafted_answers` by `(job_id, normalized
    label)` and returns it with the stored confidence.
- **Tests (`tests/test_p1_answers.py`):** `needs_dry_run` path; question list from stored
  unknown fields; an invented number is rejected; low confidence → `human`; all answered →
  `ready`; the Resolver returns the drafted answer.
- **Done when:** checks green. Rules touched: none.

### P1-10 `jh pack`
- **Depends on:** P1-09.
- **Read first:** `jobhunter/assist/__init__.py` (`answer_sheet`), `jobhunter/ui/web.py`
  (`esc` / `CSS` style to reuse).
- **Change:**
  - New `jobhunter/assist/links.py`: `search_links(title, company, city) -> dict[str, str]`
    with URL-encoded search URLs for LinkedIn, Indeed (in), Naukri, Instahyre, Foundit,
    Wellfound and Google Jobs. Portal domains are allowed only under `jobhunter/assist/`
    (guard test). Each format goes in a comment with "verify by opening once".
  - New `jobhunter/assist/pack.py`:
    - for jobs in `ready` (or `--job N`), writes `output/<id>-<slug>/APPLY.html`: posting
      link, search links, resume PDF/DOCX links (relative), answer sheet + drafted answers,
      gaps "don't claim", the JD;
    - writes `output/index.html` (all ready jobs: score, status, links).
  - CLI: `jh pack [--job N] [--open]`.
- **Tests (`tests/test_p1_pack.py`):** links URL-encode spaces and `&`; the JD is
  HTML-escaped; the index lists every ready job; the guard test still passes.
- **Done when:** checks green. Rules touched: none.

### P1-11 `jh doctor` checks the runtime rig
- **Depends on:** none (works on today's `rig.yaml`; active once P2-02 lands).
- **Read first:** `jobhunter/doctor.py`, `rig.yaml`.
- **Change:** if `rig.yaml` has the runtime seats:
  - all five present;
  - no `REPLACE` model;
  - tailor vendor ≠ critic vendor, where vendor = the segment after `openrouter/`, or the
    first segment for `anthropic/…` and `openai/…`.
  - If the build-team seats are still there, print one `warn` line: "rig.yaml is the old
    build team (Phase 2 replaces it)".
- **Tests:** build-team rig → warn; good runtime rig → ok; same vendor → fail; `REPLACE` →
  warn.
- **Done when:** checks green. Rules touched: none.

### P1-12 Offline end-to-end seat flow (Phase 1 acceptance)
- **Depends on:** P1-03, P1-05, P1-06, P1-09, P1-10.
- **Change:** `tests/test_p1_seat_flow.py` with three jobs: a scripted "seat" turns each
  `.in.json` into an `.out.json`:
  - screener = keyword scores;
  - tailor = original text;
  - critic = revise once, then pass;
  - answers = confidence 0.9.
  It drives `jh score|tailor|critic|answers prepare/submit` through `CliRunner`. Asserts:
  fit jobs end `ready`, the no-fit job is `archived`, `output/index.html` exists, zero
  `llm_calls` rows (the seats did the AI work).
- **Done when:** checks green. Rules touched: none.

### P1-13 Phase 1 docs (needs the user's OK)
- Ask the user first: "May I add the new commands to README.md and update STATUS.md?"
  Only then add the command rows and a "seat flow" note.

---

## Phase 2: OpenRig runtime team (Claude Code writes config and instructions)

### P2-01 Retire the build team; keep the review checklist
- Move the checklist from `rig/agents/reviewer/guidance/role.md` into `CONVENTIONS.md`
  ("Review checklist" section), point `CLAUDE.md` "How to work" at it, and delete
  `rig/agents/{owner,resume,reviewer}`. Update `CONVENTIONS.md` "Directory ownership" (seats
  → Claude Code) and "Handoff notes".
- **Tests:** guard tests still pass. Rules touched: 1 (documentation only).

### P2-02 `rig.yaml` for the runtime team + model script
- `rig.yaml` (`name: job-hunt`): one pod `pipeline` with members scout, screener, tailor,
  critic, answers (`runtime: pi`, `agent_ref: local:rig/agents/<seat>`, `cwd: "."`). Models
  are the Pi ids of `OPENRIG-RUNTIME.md` section 2 (`openrouter/<id>`).
- Edges, `delegates_to`: scout→screener, screener→tailor, tailor→critic, critic→answers;
  `collaborates_with`: critic→tailor (revisions).
- `scripts/set-models.sh <scout> <screener> <tailor> <critic> <answers>`: replaces the model
  lines. It refuses if the tailor and critic vendor are the same.
- **Tests:** P1-11's doctor check passes on the new file. Rules touched: 2.

### P2-03 `rig/CULTURE.md` for runtime seats
- Two sections:
  - "For Claude Code (development)": today's boundaries, unchanged.
  - "For runtime seats": `OPENRIG-RUNTIME.md` section 6 as hard rules, and the stop rule
    "if a command errors twice, stop and report with `rig send`, don't improvise".
- Rules touched: 2.

### P2-04 … P2-08 One `role.md` per seat
Write `rig/agents/<seat>/guidance/role.md`, one task each: scout, screener, tailor, critic,
answers. Each file has the same sections:
1. Who you are and the one job you do.
2. First steps (`rig whoami --json`, `rig queue list --mine`).
3. The loop, with exact commands:
   - claim the item;
   - `uv run jh <step> prepare --limit <batch>`;
   - read the `.in.json`;
   - write the `.out.json` to the schema (copy of section A4);
   - `uv run jh <step> submit --file …`;
   - read the result;
   - hand off to the next seat (`rig queue create --destination <next>@job-hunt …` with
     the job ids);
   - close the item.
4. Batch size (screener 20; tailor, critic, answers 5).
5. Quality rules for this seat:
   - tailor: reword only, keep every number, use only `allowed_tools`, name each tool once;
   - critic: judge alignment, clarity, stuffing; never ask for skills the resume doesn't
     have;
   - answers: answer only from facts, confidence honest.
6. Never-do list (section 6) and the stop rule.
- The scout runs `uv run jh discover companies`, `uv run jh discover gmail --days 1` (if
  authorized) and `uv run jh discover import-mail data/mail-import`, then creates one
  screener item per 20 new jobs.
- **Tests:** a guard test checks each role file names its prepare/submit commands and
  contains the never-do list. Rules touched: none.

### P2-09 `README-OPENRIG.md`: launch steps for the runtime team
- Rewrite it for running the product in WSL:
  - install;
  - copy the project + your profile files to `~/code/job-hunter`;
  - `uv sync`;
  - one OpenRouter key with a $5 limit in `~/.bashrc` as `OPENROUTER_API_KEY`;
  - `rig config set recovery.provider_auth_env_allowlist …`;
  - how `JH_SEAT` reaches each seat (verify against OpenRig docs; if seats can't get env
    vars, each role.md prefixes commands with `JH_SEAT=<seat>`);
  - `rig daemon start`, `rig spec preflight rig.yaml`, `rig up rig.yaml`;
  - start: `rig send scout@job-hunt "run discovery"`;
  - watch: `rig tui`, `jh ui` → http://localhost:8765 from Windows;
  - stop.
- Rules touched: none.

### P2-10 Preflight with the user
- The user runs `rig spec preflight rig.yaml` and `rig up rig.yaml` in WSL and pastes the
  output; Claude Code fixes the YAML or role files until all five seats launch.

---

## Phase 3: pilot (the user runs it)

### P3-01 Pilot runbook
- Write `PILOT.md`:
  - discover → 20 jobs → full seat flow → review in `jh ui` → `jh pack` → apply 3 by hand;
  - what to send back: `jh status`, the OpenRouter activity page (spend per model),
    `jh eval --live` result, two resumes with notes.
- Rules touched: none.

### P3-02 Fixes from the pilot
- One small task per finding, written down from the user's report. Model swaps follow
  CLAUDE.md rule 3 (the user confirms).

---

## Phase 4: tune and extend

### P4-01 Tune batch sizes and models
- From pilot numbers: update the role files' batch sizes and, with the user's OK, models.

### P4-02 Daily scout schedule
- A cron line in WSL (`rig send scout@job-hunt "run discovery"` each morning), documented
  in `README-OPENRIG.md`.

### P4-03 Agent-submission experiment
- After one adapter earns `auto` through your supervised approvals: you set
  `apply.agent_submit: true`; the answers seat (or a new `applier` seat, user decides) runs
  `jh apply next`; review the results daily; turn it off on any problem.
