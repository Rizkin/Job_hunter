# OpenRig runtime design (DRAFT: needs the user's approval)

Status: proposal only. Nothing in this file is built yet. Section 10 lists the
decisions to approve or change before any code is written.

## 1. Who does what

| Layer | Who | What |
|---|---|---|
| Building the software | Claude Code | code, tests, code review, docs, PRs |
| Running the product | OpenRig runtime team | discover, screen, tailor, cross-check, draft answers |
| Final decisions | You | approve resumes, approve every submission, apply on portals |

## 2. Seats (one OpenRig agent per step)

| Seat | Job | Model need | Model (you choose) |
|---|---|---|---|
| scout | run discovery, start screening batches | cheapest | REPLACE |
| screener | fit-score JDs that passed the rule filters | cheap, good at JSON | REPLACE |
| tailor | reword bullets and the summary for a JD | strong writer | REPLACE |
| critic | cross-check the tailored resume against the JD | strong, a different vendor than the tailor | REPLACE |
| answers | draft answers to application questions | cheap or mid | REPLACE |

Model ids are Pi ids: `openrouter/<vendor>/<model>`, `anthropic/<model>` or
`openai/<model>` (list them with `pi --list-models openrouter`).

## 3. Flow

```
you (or a daily schedule) -> scout
  scout:    jh discover companies / gmail / import-mail          -> new jobs in the DB
scout -> screener        (queue item: "screen up to 20 jobs")
  code first:  rule prefilter (location/visa, years 4-20, salary, dealbreakers, blocked)
               + keyword pre-score; obvious no-fits never reach a model
  screener:    jh score prepare -> writes the rubric JSON -> jh score submit
  code after:  every claimed match must cite a real profile id, else it is dropped
screener -> tailor       (queue item: a batch of fit jobs)
  code first:  deterministic selection (which bullets, skills, keyword budget)
  tailor:      jh tailor prepare -> writes rewrites JSON -> jh tailor submit
  code after:  verifier on every rewrite, DOCX + PDF render, verifier on the files
tailor -> critic
  critic:      jh critic prepare -> writes the verdict JSON -> jh critic submit
               "revise" goes back to the tailor (max 2 rounds), else the human queue
critic (pass) -> answers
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
  verbatim, no stuffing, page limit.
- DOCX/PDF rendering and sha256 fingerprints.
- The dry-run submit guard. Supervised submissions stay human-approved.
- The SQLite DB is the single source of truth. Seats change it only through `jh` commands.

## 5. New `jh` commands (Phase 1)

| Command | Does |
|---|---|
| `jh score prepare --limit N --out F` | runs the prefilter and pre-score, writes JD + profile slice + JSON schema for the survivors |
| `jh score submit --file F` | validates each rubric, records fit / archived |
| `jh tailor prepare --job N --out F` | selection plan: bullets to reword, allowed tools per bullet, keyword budget; says "cached" when the cluster is already done |
| `jh tailor submit --job N --file F` | checks every rewrite, renders, verifies, records the resume version |
| `jh critic prepare` / `submit` | resume text + JD in, verdict out |
| `jh answers prepare` / `submit` | open questions + facts in, drafts with a confidence score out |
| `jh apply run --dry-run --headless` | dry run without a window, for the answers seat |
| `jh pack` | per-job apply folders (resume, answers, search links per portal) + an index page for you |
| `jh doctor` | also checks the runtime rig: seats present, model ids set, tailor and critic from different vendors |

The existing direct-API commands (`jh score`, `jh tailor` with the models in
`config/settings.yaml`) stay as the offline/test path.

## 6. Rules for runtime seats (`rig/CULTURE.md`, rewritten in Phase 2)

- Data in only through `jh … prepare` files. Seats never open `profile/*.yaml`,
  `.env` or `Resumes/` themselves.
- Data out only through `jh … submit` files. Seats never edit code, the DB or other files.
- Seats never submit an application and never open a portal site.
- Budgets: each provider key has a credit limit (OpenRouter key limit, Anthropic and
  OpenAI console limits). A seat stops when its key runs out.
- `jh apply` refuses anything but a dry run when `JH_SEAT` is set in the seat's
  environment. To verify in Phase 2: how OpenRig passes environment variables to seats.

## 7. Where it runs

OpenRig needs WSL2 (tmux + the rig daemon). The runtime home is `~/code/job-hunter` in
WSL, on the Linux filesystem, because SQLite is unreliable on `/mnt/d`. Your profile
files are copied there. From Windows you browse the output at
`\\wsl$\Ubuntu\home\<you>\code\job-hunter\output` and open the review UI at
http://localhost:8765 (`jh ui` running in WSL). Development stays in `D:\Job_hunter`
(Claude Code + tests).

## 8. Cost estimate per 100 discovered jobs

Assumptions, to be replaced by the pilot's real numbers:
- 50 of 100 jobs reach the screener; 12 are tailored; 20% need one revision.
- Each queue item carries about 10k input tokens of agent overhead (the agent's own
  instructions, the role file, command output). The real figure is unknown until the pilot.
- Example prices, not quotes: cheap model $0.30 / $1.20 and strong model $3 / $15 per
  1M input / output tokens.

| Seat | Batch per queue item | Tokens (in / out) | Cost |
|---|---|---|---|
| screener (cheap) | 20 JDs | ~135k / 20k | ~$0.07 |
| tailor (strong) | 5 jobs | ~55k / 18k | ~$0.43 |
| critic (strong) | 5 resumes | ~85k / 7k | ~$0.36 |
| answers (cheap) | 5 jobs | ~55k / 12k | ~$0.03 |
| scout (cheap) | per run | ~20k / 2k | ~$0.01 |
| **Total** | | | **~$0.90 per 100 jobs, about $0.075 per tailored application** |

For comparison:
- One queue item per job (no batching): about $1.70 per 100 jobs.
- Today's direct-API path: about $0.40 per 100 jobs (~$0.035 per application). Agents
  cost more because every queue item also carries the agent's own instructions.
- At 500 tailored applications per week: roughly $37/week with batched agents vs
  $17/week direct. Tailor and critic dominate, so a mid-priced model there halves it.

## 9. Build phases

| Phase | What | Who | Starts after |
|---|---|---|---|
| 0 | This document + corrected rule text (`CLAUDE.md`, `PROJECT.md`) | Claude Code | now |
| 1 | prepare/submit commands, headless dry run, stored answers, `jh pack`, doctor checks, tests with fake seat outputs | Claude Code | your approval of this document |
| 2 | `rig.yaml` for the 5 seats, a `role.md` per seat, runtime `CULTURE.md`, launch steps in `README-OPENRIG.md`, model-setting script | Claude Code | Phase 1 merged |
| 3 | Pilot: 20 real jobs end to end; measure tokens, cost and quality | you run it, Claude Code fixes | Phase 2 merged |
| 4 | Tune batch sizes and models; daily schedule for the scout | Claude Code + you | the pilot |

Retired in Phase 2: the build-team seats in the current `rig.yaml` (owner, resume,
reviewer). The reviewer checklist that Claude Code uses moves into `CONVENTIONS.md`.

Details to verify against your installed OpenRig version in Phase 2 (`rig spec
preflight`): queue commands used between seats, a critic -> tailor edge for revisions,
and passing `JH_SEAT` to seats.

## 10. Decisions for you

1. Seats: scout, screener, tailor, critic, answers. OK? (The scout's work is mostly
   deterministic, so it can run on the cheapest model.)
2. Models per seat: you choose. Send the Pi ids, or tell me "cheap" / "strong" per seat.
3. Batch sizes: screener 20, tailor 5, critic 5, answers 5 per queue item, tuned after
   the pilot. OK?
4. Agents never submit: every submission is yours (`jh ui`, supervised `jh apply run`,
   `jh assist`, `jh pack`). OK?
5. Run location: WSL (`~/code/job-hunter`), Windows for viewing. OK?
6. Fallback: if the pilot shows a seat costs too much, may that seat call the app's
   direct API instead (same model, set in `config/settings.yaml`)? Only with your OK
   per seat.
7. Budgets: the credit limit you want on each provider key.
