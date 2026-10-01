# OpenRig runtime design

Status: decisions approved by the user on 1 Oct 2026 (section 10). Phases 1 and 2 are built
(PR #4, see `STATUS.md`) and tested offline with scripted seats; the first real launch (preflight
in WSL) and the pilot are next. The step-by-step build plan was `IMPLEMENTATION-PLAN.md`;
decisions it left open are in `EXECUTION-NOTES.md`.

## 1. Who does what

| Layer | Who | What |
|---|---|---|
| Building the software | Claude Code | code, tests, code review, docs, PRs |
| Running the product | OpenRig runtime team | discover, screen, tailor, cross-check, draft answers |
| Final decisions | You | approve resumes; submit applications (agents may submit later, see section 6) |

## 2. Seats (one OpenRig agent per step)

Models were chosen by Claude Code at the user's request: cost-sensitive, non-US vendors for the
expensive seats, tool-calling support (OpenRig's Pi agents need it), tailor and critic from
different vendors. Prices are OpenRouter list prices per 1M input / output tokens, read from
`openrouter.ai/api/v1/models` on 1 Oct 2026. They change often.

| Seat | Job | Model (OpenRouter id) | Vendor | Price in / out | Fallback if quality is short |
|---|---|---|---|---|---|
| scout | run discovery, start screening batches | `deepseek/deepseek-v4.1-flash` | DeepSeek (CN) | $0.03 / $0.50 | `qwen/qwen3.8-flash` |
| screener | fit-score JDs that passed the rule filters | `deepseek/deepseek-v4.1-flash` | DeepSeek (CN) | $0.03 / $0.50 | `qwen/qwen3.8-flash` |
| tailor | reword bullets and the summary for a JD | `deepseek/deepseek-v4-pro` | DeepSeek (CN) | $0.209 / $0.418 | `deepseek/deepseek-v4-pro-0813` ($0.66 / $1.98) |
| critic | cross-check the tailored resume against the JD | `z-ai/glm-5.3` | Z.ai (CN) | $0.222 / $3.39 | `qwen/qwen3.7-plus` ($0.32 / $1.28) or `mistralai/mistral-medium-3-5` (FR, $1.5 / $7.5) |
| answers | draft answers to application questions | `qwen/qwen3.8-flash` | Alibaba Qwen (CN) | $0.15 / $0.47 | `minimax/minimax-m3` ($0.30 / $1.20) |

For comparison, US models at similar strength: `anthropic/claude-sonnet-5.5` $2 / $10,
`openai/gpt-6-sol` $2 / $10.

Notes:
- Pi model ids are `openrouter/<OpenRouter id>`. Confirm each with `pi --list-models openrouter`;
  Pi's list can lag OpenRouter's.
- Quality is not proven by price. The pilot (Phase 3) checks it: `jh eval --live` for the
  screener, and you read the first resumes and critiques.
- `z-ai/glm-5.3` is a reasoning model. Its hidden reasoning tokens bill as output, so the
  critic can cost 2-3x the estimate below. Switch to the fallback if it does.
- Your profile slices and JDs are sent to these vendors' models through OpenRouter. OpenRouter's
  provider routing can restrict which hosts serve them, if you want that.

## 3. Flow

```
you (or a daily schedule) -> scout
  scout:    jh discover companies / gmail / import-mail          -> new jobs in the DB
scout -> screener        (queue item: "screen up to 20 jobs")
  code first:  rule prefilter (location/visa, years 4-20, salary, dealbreakers, blocked)
               + keyword pre-score; obvious no-fits never reach a model
  screener:    jh score prepare -> writes the rubric JSON -> jh score submit
  code after:  every claimed match must cite a real profile id, else it is dropped
screener -> tailor       (queue item: up to 5 fit jobs)
  code first:  deterministic selection (which bullets, skills, keyword budget)
  tailor:      jh tailor prepare -> writes rewrites JSON -> jh tailor submit
  code after:  verifier on every rewrite, DOCX + PDF render, verifier on the files
tailor -> critic         (queue item: up to 5 resumes)
  critic:      jh critic prepare -> writes the verdict JSON -> jh critic submit
               "revise" goes back to the tailor (max 2 rounds), else the human queue
critic (pass) -> answers (queue item: up to 5 jobs)
  answers:     company forms: jh apply run --dry-run --headless (reads the questions,
               never submits); then jh answers prepare -> drafts JSON -> jh answers submit
               low-confidence answers go to the human queue
-> you:  jh ui (approve / reject / edit) · jh pack or jh assist next (portal jobs)
         · jh apply run (company forms, supervised: you type y)
```

## 4. What stays in code (agents cannot bypass it)

- Discovery, dedupe, and the parse-only rule for portal alert emails.
- The rule prefilter and the keyword pre-score.
- Evidence-id validation of fit scores.
- The resume verifier: no invented tools, numbers or dates, protected fields copied
  verbatim, no stuffing, page limit. Drafted answers get the same fact check.
- DOCX/PDF rendering and sha256 fingerprints.
- The dry-run submit guard and the agent-submission gate (section 6).
- The SQLite DB is the single source of truth. Seats change it only through `jh` commands.

## 5. New `jh` commands (Phase 1, built)

| Command | Does |
|---|---|
| `jh score prepare --limit N --out F` | runs the prefilter and pre-score, writes JD + profile slice + JSON schema for the survivors |
| `jh score submit --file F` | validates each rubric, records fit / archived |
| `jh tailor prepare --limit N --out F` | selection plan per job: bullets to reword, allowed tools per bullet, keyword budget, critic feedback; says "cached" when the cluster is already done |
| `jh tailor submit --file F` | checks every rewrite, renders, verifies, records the resume version |
| `jh critic prepare` / `submit` | resume text + JD in, verdict out |
| `jh answers prepare` / `submit` | open questions + facts in, drafts with a confidence score out |
| `jh apply run --dry-run --headless` | dry run without a window, for the answers seat |
| `jh pack` | per-job apply folders (resume, answers, search links per portal) + an index page for you |
| `jh score release` / `jh tailor release` | returns jobs a seat claimed but never answered (`--job N` or `--all`) |
| `jh doctor` | also checks the runtime rig: seats present, model ids set, tailor and critic from different vendors |

The existing direct-API commands (`jh score`, `jh tailor` with the models in
`config/settings.yaml`) stay as the offline/test path and the per-seat fallback (decision 6).

## 6. Rules for runtime seats (`rig/CULTURE.md`, rewritten in Phase 2)

- Data in only through `jh … prepare` files. Seats never open `profile/*.yaml`,
  `.env` or `Resumes/` themselves.
- Data out only through `jh … submit` files. Seats never edit code, the DB or other files.
- Seats never open a portal site (LinkedIn, Naukri, Indeed, Instahyre, Foundit, Wellfound).
- Submissions: at first you submit everything. Agents may submit later, as an
  experiment, only when all of these hold:
  - you set `apply.agent_submit: true` in `config/settings.yaml` (default `false`);
  - the form type (Greenhouse, Lever or Ashby) has earned `auto` mode through your clean
    supervised approvals;
  - it is a company form, never a portal.
  Otherwise `jh apply` run by a seat (detected via `JH_SEAT`) is forced to a dry run.
- Budgets: $5 credit limit per provider key, set on the provider's site. A seat stops when its
  key runs out. All seats share one OpenRouter key.

## 7. Where it runs

OpenRig needs WSL2 (tmux + the rig daemon). The runtime home is `~/code/job-hunter` in WSL, on
the Linux filesystem, because SQLite is unreliable on `/mnt/d`. Your profile files are copied
there. From Windows you browse the output at `\\wsl$\Ubuntu\home\<you>\code\job-hunter\output`
and open the review UI at http://localhost:8765 (`jh ui` running in WSL). Development stays in
`D:\Job_hunter` (Claude Code + tests).

## 8. Cost estimate per 100 discovered jobs (chosen models)

Assumptions, to be replaced by the pilot's real numbers:
- 50 of 100 jobs reach the screener; 12 are tailored; 20% need one revision.
- Each queue item carries about 10k input tokens of agent overhead. The real figure is unknown
  until the pilot.

| Seat | Batch per queue item | Tokens (in / out) | Cost |
|---|---|---|---|
| scout | per run | ~20k / 2k | ~$0.002 |
| screener | 20 JDs | ~135k / 20k | ~$0.014 |
| tailor | 5 jobs | ~55k / 18k | ~$0.019 |
| critic | 5 resumes | ~85k / 7k (+ reasoning) | ~$0.04 (up to ~$0.09) |
| answers | 5 jobs | ~55k / 12k | ~$0.014 |
| **Total** | | | **~$0.09-0.14 per 100 jobs, about $0.01 per tailored application** |

- One $5 OpenRouter key covers roughly 3,500-5,500 discovered jobs, or 400-650 tailored
  applications.
- With the US models above for tailor and critic, the same 100 jobs cost about $0.57,
  roughly 5x more.

## 9. Build phases

The task-by-task breakdown is in `IMPLEMENTATION-PLAN.md`.

| Phase | What | Who | Status |
|---|---|---|---|
| 0 | This document, the plan, corrected rule text | Claude Code | done (PR #3) |
| 1 | prepare/submit commands, headless dry run, stored answers, agent-submit gate, `jh pack`, doctor checks, tests with fake seat outputs | Claude Code | **done** (PR #4) |
| 2 | `rig.yaml` for the 5 seats, a `role.md` per seat, runtime `CULTURE.md`, launch steps in `README-OPENRIG.md`, model-setting script | Claude Code | **written** (PR #4); not yet launched: needs your WSL preflight |
| 3 | Pilot: 20 real jobs end to end; measure tokens, cost and quality | you run it, Claude Code fixes | runbook `PILOT.md` ready; after launch |
| 4 | Tune batch sizes and models; daily schedule for the scout; agent-submission experiment | Claude Code + you | the pilot |

Retired in Phase 2: the build-team seats (owner, resume, reviewer). The reviewer checklist that
Claude Code uses is now in `CONVENTIONS.md` ("Review checklist").

Still to verify against your installed OpenRig version (`rig spec preflight`, task P2-10):
the queue commands used between seats (`claim`, `handoff`, `create`, `close`), and passing
`JH_SEAT` to seats (the role files prefix every command with `JH_SEAT=<seat>` meanwhile).
The critic -> tailor edge is in `rig.yaml`.

## 10. Decisions (approved by the user, 1 Oct 2026)

1. Seats: scout, screener, tailor, critic, answers. Approved.
2. Models: chosen by Claude Code (section 2): cost-sensitive, non-US vendors for the
   expensive seats. Any change goes back to the user (CLAUDE.md rule 3).
3. Batch sizes: screener 20; tailor, critic and answers 5 per queue item. Approved.
4. Submissions: both, as an experiment. You submit first; agents later, only through the
   gate in section 6.
5. Run location: WSL, Windows for viewing. Approved.
6. Fallback to the direct API per seat if the pilot shows it is too expensive: approved, with
   your OK per seat.
7. Budgets: $5 credit limit per key for now.
