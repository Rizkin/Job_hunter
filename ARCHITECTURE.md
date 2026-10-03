# job-hunter, the map

A technical picture of this repo. Short on purpose.

Product story: `HOW-IT-WORKS.md`. Spec and milestones: `PROJECT.md`. What you can run today: `STATUS.md`. This file is the code.

## Read this in 90 seconds

**The app is a state machine for one job row.** Python does the safe parts. A model only judges or rewords. Code checks the result before it is saved. You submit.

```mermaid
flowchart LR
  subgraph inputs [Your files]
    YAML[profile and config YAML]
    DOCX[base_resume.docx]
  end
  subgraph app [Python package jobhunter]
    CLI[jh CLI]
    CODE[rules, verifier, renderer]
    DB[(SQLite)]
  end
  subgraph brains [Models, optional]
    DIRECT[direct commands]
    SEATS[five OpenRig seats]
  end
  YAML --> CLI
  DOCX --> CLI
  CLI --> CODE
  CODE --> DB
  DIRECT --> CODE
  SEATS -->|JSON files| CODE
  CODE --> OUT[DOCX, PDF, screenshots]
  YOU[You] --> CLI
  OUT --> YOU
```

Five facts that explain the rest:

1. **SQLite is the source of truth.** `data/jobhunter.sqlite`. A job is a row. Its `status` is where it is in the pipeline.
2. **Code runs before and after every model.** Filters, bullet selection, fact checks, PDF rendering, the submit button. Models do not write the database.
3. **Two ways to call a model.** Direct: `jh score` talks to the API inside the process. Seats: `jh score prepare` writes a JSON file, an OpenRig agent answers it, `jh score submit` checks the answer. Same checks either way.
4. **Two doors out.** Company forms (Greenhouse, Lever, Ashby) can be filled in a browser. Portal jobs (LinkedIn, Naukri, and the rest) are applied to by you (assist). Discovery may read them through job-search APIs, and later with your own login (opt-in, read-only; `rig/CULTURE.md`).
5. **Nothing new may appear on a resume.** Every skill, number, title, company, and date has to trace to `profile/master_profile.yaml`.

## Two run modes, one pipeline

This is the split that makes the repo look bigger than it is.

| | Direct | Seats |
|---|---|---|
| Who calls the model | `jobhunter/llm/` via LiteLLM | An OpenRig agent in `rig/agents/<seat>/` |
| Which model | `config/settings.yaml` | `rig.yaml` |
| Command | `jh score`, `jh tailor` | `jh score prepare` then `jh score submit` |
| Offline | `--fake-llm` returns canned JSON | Tests script the `.out.json` themselves |
| When | Your laptop, tests, fallback | The product, once the team is up |

Seat models are yours to pick. Tailor and critic must be different vendors. `scripts/set-models.sh` refuses a same-vendor pair. `jh doctor` checks it.

```mermaid
flowchart TB
  subgraph direct [Direct]
    D1[jh tailor] --> D2[select in code]
    D2 --> D3[LiteLLM reword]
    D3 --> D4[verifier and render]
  end
  subgraph seats [Seats]
    S1[jh tailor prepare] --> S2[select in code]
    S2 --> S3[tailor.in.json]
    S3 --> S4[tailor seat rewords]
    S4 --> S5[tailor.out.json]
    S5 --> S6[jh tailor submit]
    S6 --> S7[verifier and render]
  end
```

`prepare` hands the seat a slice, not your files. The seat's role file forbids opening `profile/*.yaml`, `config/settings.yaml`, `.env`, or the SQLite file. The app then checks the answer. That rule lives in `rig/CULTURE.md`; it is not a separate sandbox inside `jh`.

## Where a job sits

`jobs.status` in `jobhunter/db/migrations/001_init.sql`.

```mermaid
stateDiagram-v2
  [*] --> new: board, email, or paste, JD present
  [*] --> needs_jd: portal alert, no JD text
  needs_jd --> new: jh jd set
  new --> archived: prefilter or keyword score fails
  new --> fit: direct jh score
  new --> screening: jh score prepare
  screening --> fit: rubric passes
  screening --> archived: rubric fails
  screening --> new: jh score release
  fit --> ready: direct jh tailor, critic passed
  fit --> human: direct tailor, verify or critic failed
  fit --> tailoring: jh tailor prepare
  tailoring --> critic_pending: reword accepted
  tailoring --> human: verifier rejected the rewrite
  tailoring --> fit: jh tailor release
  critic_pending --> answers_pending: critic says pass
  critic_pending --> tailoring: critic says revise, max 2
  critic_pending --> human: still failing after 2 revises
  answers_pending --> ready: drafts accepted, or no open questions
  answers_pending --> human: low confidence or fact check failed
  ready --> applied: you submit a form, or you report a portal click
  ready --> skipped: you skip a portal job
```

`human` is the exit for anything code will not guess: missing JD, captcha, login, unknown form field, low-confidence answer, failed verify. List: `jh queue`.

## One job, left to right

```mermaid
flowchart LR
  DISC[Discover] --> FILT[Filter]
  FILT --> SCORE[Score]
  SCORE --> SEL[Select facts]
  SEL --> WORD[Reword]
  WORD --> VER[Verify]
  VER --> CRIT[Critic]
  CRIT --> ANS[Answers]
  ANS --> APPLY[Apply or assist]
  APPLY --> TRACK[Track]
```

| Step | Code does | Model does | Look here |
|---|---|---|---|
| Discover | Company job systems, job-search APIs, alert emails; dedupe; watchlist suggestions | Nothing | `jobhunter/discover/` (`ats.py`, `boards.py`, `apis.py`, `watchlist.py`, `report.py`) |
| Filter | Location, years, salary, dealbreakers, blocked companies | Nothing | `jobhunter/fit/prefilter.py` |
| Score | Keyword pre-score. Drop obvious misses with no API call | Rubric JSON with evidence ids | `jobhunter/fit/` |
| Select | Pick bullets, skills, keyword budget. Cluster similar JDs | Nothing | `jobhunter/tailor/select.py` |
| Reword | Cache one variant per cluster | Rewrite chosen lines only | `jobhunter/tailor/rewrite.py` |
| Verify | Titles, dates, numbers, tools, stuffing, pages | Nothing | `jobhunter/tailor/verify.py` |
| Critic | Cap at 2 revise loops | Pass or revise | `jobhunter/critic/` |
| Answers | Fact-check drafts. Standard fields come from YAML | Open questions, with a confidence | `jobhunter/apply/answers.py`, `jobhunter/apply/seat.py` |
| Apply | Fill the form. Screenshot. Block submit unless the mode says so | Nothing | `jobhunter/apply/` |
| Assist | Open the page in your browser. Show the resume path | Nothing | `jobhunter/assist/` |
| Track | Status, CSV, digest, local UI | Nothing | `jobhunter/ui/` |

Discovery details worth knowing:

- Board APIs only: Greenhouse, Lever, Ashby. `jh companies add <url>` detects which and stores the board token in `config/companies.yaml`.
- JD text shorter than 200 characters counts as missing. The job is `needs_jd`. Alert emails and Adzuna give no full JD (Adzuna snippets are stored as partial). You paste the JD, or the same job arriving from a company board or SerpApi/Apify fills it in.
- Dedupe key is canonical URL, else company + title + location. Re-import updates the row. It does not insert a second one. `jobhunter/discover/store.py`.

Scoring details:

- Order is fixed: prefilter, then keyword score, then the model. `jobhunter/fit/pipeline.py`.
- Keyword score under `fit.min_keyword_score` (default 0.25) archives the job. No model call.
- A claimed match with a fake evidence id is dropped on submit. `jobhunter/fit/seat.py`.
- Threshold default is 0.80, in `profile/constraints.yaml`.

Tailoring details:

- The model receives bullet ids and the words it is allowed to use. It returns text. Code swaps that text onto the structured resume.
- Similar JDs share one cached rewrite in `tailor_variants`. A later job in the same cluster only adjusts the summary and skill order.
- Render keeps your DOCX styles (`python-docx`), then LibreOffice writes the PDF. Both hashes land in `resume_versions`.
- A failed verify never becomes an application. The job goes to `human`.

## The seat handshake

Work files live in `data/rig-work/<seat>/`. Contract is `jobhunter/seatio.py`, version 1.

```mermaid
sequenceDiagram
  participant Q as OpenRig queue
  participant S as Seat
  participant J as jh
  participant DB as SQLite
  Q->>S: screen up to 20
  S->>J: jh score prepare
  J->>DB: rules, set status screening
  J-->>S: stamp-score.in.json
  S->>S: write stamp-score.out.json
  S->>J: jh score submit --file that out file
  J->>DB: check evidence ids, set fit or archived
  J-->>S: stamp-score.result.json
  S->>Q: hand off to the next seat
```

| File | Who writes it | What it is |
|---|---|---|
| `*.in.json` | `prepare` | The slice, the JSON shape, the exact command to run next |
| `*.out.json` | The seat | Its answer. Wrong `kind` or `version` is a contract error |
| `*.result.json` | `submit` | Per job: `ok`, `status`, `errors`. Exit code 1 if any job failed |

Seats, in order. Edges are in `rig.yaml`.

| Seat | Batch | Reads status | Writes status |
|---|---|---|---|
| `scout` | discovery run | — | `new` or `needs_jd` |
| `screener` | 20 | `new` | `fit` or `archived` |
| `tailor` | 5 | `fit` | `critic_pending` or `human` |
| `critic` | 5 | `critic_pending` | `answers_pending`, back to `tailoring`, or `human` |
| `answers` | 5 | `answers_pending` | `ready` or `human` |

Scout's job is `jh discover ...`, then a queue message to the screener. It does not score.

`JH_SEAT=<name>` is set on seat processes. With that env var, `jh apply` cannot click submit unless `apply.agent_submit` is true (default false) and that form type has earned `auto`. Otherwise the run is forced to dry-run and logs `agent_submit_blocked`.

A seat that claims jobs and dies: `jh score release` or `jh tailor release` puts them back.

## Three piles of data

```mermaid
flowchart TB
  subgraph you [You edit these. Git-ignored]
    P[profile/*.yaml]
    C[config/settings.yaml and companies.yaml]
    E[.env]
    R[profile/base_resume.docx]
  end
  subgraph db [SQLite]
    J[jobs and fit_scores]
    V[resume_versions]
    A[applications and adapter_trust]
    L[llm_calls and events]
    H[human_queue and drafted_answers]
  end
  subgraph disk [Generated files]
    O[output/ resumes and APPLY.html]
    AR[data/artifacts/ screenshots]
    LOG[data/logs/]
    REP[reports/]
  end
  you --> db
  db --> disk
```

Real `profile/*.yaml`, `config/settings.yaml`, and `.env` are not in git. They live on your laptop. Each has an `*.example.yaml` twin. Missing file: the error names the missing path and the example to copy.

Templates validate even with `TODO` placeholders. `jh doctor` and `jh config check` list what is still TODO.

| Table | Holds |
|---|---|
| `jobs` | One row per posting. Status, source, portal, ATS, cluster, skill gaps |
| `job_sources` | Every time that job was seen, so re-import can merge |
| `fit_scores` | One row per stage: `prefilter`, `keywords`, `rubric` |
| `resume_versions` | DOCX path, PDF path, sha256, structured content, verifier, critic |
| `tailor_variants` | Cached rewording for one skill cluster |
| `applications` | Channel, mode, filled or submitted, screenshot path |
| `adapter_trust` | Per form type: mode and clean-approval streak |
| `drafted_answers` | Seat drafts, keyed per job |
| `llm_calls` | Provider, model, tokens, dollars. Fake calls are marked |
| `events` | Stage start, end, skip, archive |
| `human_queue` | Open items only you can clear |

Migrations are plain SQL in `jobhunter/db/migrations/`. `jh db migrate` applies them.

## Folder map

```mermaid
flowchart TB
  CLI[cli.py and cli_pipeline.py]
  CLI --> CTX[context.py loads Ctx once]
  CTX --> DISC[discover]
  CTX --> FIT[fit]
  CTX --> TAI[tailor]
  CTX --> CRI[critic]
  CTX --> APP[apply]
  CTX --> ASS[assist]
  CTX --> UI[ui]
  FIT --> LLM[llm]
  TAI --> LLM
  CRI --> LLM
  APP --> LLM
  SEAT[seatio.py] --> FIT
  SEAT --> TAI
  SEAT --> CRI
  SEAT --> APP
  DB[db] --> CTX
  MOD[models.py] --> CTX
```

`jh` is a Typer app. `jobhunter/cli.py` is setup, doctor, budget, logs, skills. `jobhunter/cli_pipeline.py` is every pipeline command. Both are thin: they parse flags and call a module.

`Ctx` (`jobhunter/context.py`) is the bag those modules receive: DB connection, profile, constraints, settings, skill vocabulary, LLM client.

| Path | One job |
|---|---|
| `jobhunter/models.py` | Pydantic shapes for your YAML. Duplicate ids and dangling skill evidence fail at load |
| `jobhunter/config.py` | Find the real file or name the example and stop |
| `jobhunter/paths.py` | Home is `JH_HOME`, else the repo root. `pathlib` only |
| `jobhunter/llm/` | One client, hard stop when a provider hits its cap |
| `jobhunter/skills.py` | Catalog, aliases, the vocabulary the JD is matched against |
| `jobhunter/logging.py` | Console line plus JSON log. Keys are redacted |
| `jobhunter/doctor.py` | What is missing, with a fix hint |
| `rig.yaml` | Five seats, models, who hands work to whom |
| `rig/agents/<seat>/guidance/role.md` | That seat's commands and never-do list |
| `rig/CULTURE.md` | Hard rules for the builder and for the seats |
| `tests/fixtures/persona/` | The only profile tests are allowed to read |
| `tests/test_guards.py` | Fails the build if portal automation, captcha, or stealth shows up |

## Apply: two doors

```mermaid
flowchart TB
  JOB[ready job]
  JOB --> Q{portal or company form?}
  Q -->|portal| ASSIST[jh assist or jh pack]
  ASSIST --> YOU1[You click submit on the portal]
  Q -->|Greenhouse Lever Ashby| MODE{adapter mode}
  MODE -->|dry_run| FILL1[Fill, screenshot, never submit]
  MODE -->|supervised| FILL2[Fill, you type yes]
  MODE -->|auto| FILL3[Fill and submit]
  FILL2 --> STREAK{25 clean approvals?}
  STREAK -->|yes| AUTO[that adapter becomes auto]
  STREAK -->|you edited or it errored| BACK[back to supervised, streak 0]
```

- `dry_run` is the start for every adapter. The operator can set `supervised`. `auto` is earned, not typed. Rule: `jobhunter/apply/trust.py`. Default streak is 25.
- Playwright uses a normal persistent profile in `data/browser-profile/`. The default run is headed. `--headless` is the windowless dry run the answers seat uses. No stealth plugin. A visible captcha stops the attempt and queues the job.
- Tests hit local HTML copies in `tests/fixtures/forms`. They never touch a live submit button.
- Portal domains may appear only in `jobhunter/discover/email_alerts/` and `jobhunter/assist/`. `tests/test_guards.py` enforces that.

`jh pack` writes `output/<id>-<company>/APPLY.html` plus `output/index.html`: resume, answers, and a search link per portal. `jh ui` is a stdlib server on `127.0.0.1:8765`. Approving or editing a resume re-runs the verifier. A bad edit is refused.

## Checks a model cannot skip

The verifier in `jobhunter/tailor/verify.py` is deterministic. No LLM.

- Every id exists, and a bullet stays under the role or project it belongs to.
- Numbers and tools in a rewrite come from that source bullet.
- `familiar` skills and self-attested skills never appear inside a bullet.
- The skills section lists only skills the JD asks for or clearly implies, up to `tailor.max_skills` (default 14) and `tailor.max_skill_lines` (default 5).
- Each JD keyword appears at most twice in the whole resume.
- Contact, titles, companies, dates, and education are copied verbatim.
- No hidden text, no white text.
- The PDF parses, headings are there, page count is inside the limit.

A close tool you do not have (the JD says Dagster, you have Airflow) is a gap on the job row. The resume features Airflow. It does not claim Dagster.

Budgets: `jobhunter/llm/` checks the cap before the call and writes `llm_calls` after. `jh budget` shows spend and projected days left. `--fake-llm` records the call with `fake=1` and spends $0.

## If you are about to edit something

| You want to | Open |
|---|---|
| Add a CLI command | `jobhunter/cli_pipeline.py` |
| Change what "fit" means | `jobhunter/fit/prefilter.py`, `jobhunter/fit/rubric.py`, `profile/constraints.example.yaml` |
| Change which bullets get picked | `jobhunter/tailor/select.py` |
| Tighten honesty checks | `jobhunter/tailor/verify.py` and add a test under `tests/tailor/` or `tests/critic/` |
| Change the critic loop | `jobhunter/tailor/pipeline.py` for direct, `jobhunter/critic/seat.py` for seats |
| Add a form field or a new ATS | `jobhunter/apply/adapters.py`, `jobhunter/apply/trust.py` (`ADAPTERS`) |
| Change seat JSON | `jobhunter/seatio.py` and the matching `*/seat.py`. Bump `VERSION` if the shape changes |
| Change seat instructions | `rig/agents/<seat>/guidance/role.md`. `tests/test_p2_roles.py` checks the never-do list is still there |
| See why a job died | `jh jobs show <id>`, `jh logs show --job <id>`, table `events` |

Tests do not use the network and do not read your real profile. `uv run pytest -q` then `uv run ruff check .` is `make check`. Windows has no `make`; that pair is the same command.

## Words

| Word | Means |
|---|---|
| Seat | One OpenRig agent with one job. Scout, screener, tailor, critic, answers |
| Prepare / submit | Code writes the question file. The seat writes the answer file. Code grades it |
| Cluster | Role family plus a short hash of the top featured skills (`jobhunter/tailor/select.py`). Same cluster, same cached bullet wording |
| Adapter | The filler for one form family: `greenhouse`, `lever`, `ashby` |
| Evidence id | A bullet id or `skill:<key>` from the master profile. Scores and answers must cite one |
| Human queue | Jobs the app stopped on, waiting for you |
| Direct path | `jh score` / `jh tailor` call the model themselves. Same checks as the seats |
| `JH_HOME` | Folder the app treats as the repo. Defaults to the directory that contains `config/settings.example.yaml` |
