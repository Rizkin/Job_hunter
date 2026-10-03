# STATUS

Branch: `cloud-build-1uvhzy` (PR #4: OpenRig runtime, Phase 1 + 2). Built by Claude Code
(cloud); self-reviewed against the "Review checklist" in `CONVENTIONS.md`. Running the product
is done by the OpenRig runtime team (`OPENRIG-RUNTIME.md`); Claude Code only develops.

## Needs human
- **Discovery v2 built; your real-week test is next** (`DISCOVERY-PLAN.md`; target 100 relevant
  jobs/week, ≥ 80% with a full JD). In WSL, `~/code/job-hunter`, after `git pull`:
  1. free keys into `.env`: `JH_ADZUNA_APP_ID` + `JH_ADZUNA_APP_KEY` (developer.adzuna.com),
     `JH_SERPAPI_KEY` (serpapi.com); Apify (`JH_APIFY_TOKEN`) later, once an actor is chosen;
  2. companies: `uv run jh companies add <careers-url>` for Bangalore fintech / SaaS companies, or a
     CSV with `uv run jh companies import list.csv`; delete `Example Co` from `config/companies.yaml`;
  3. daily for a week: `uv run jh discover companies; uv run jh discover apis;
     uv run jh companies suggest` (approve good ones), then `uv run jh discover report`;
  4. paste the report. Seat tests and the pilot wait for discovery sign-off.
  The new adapters (Workday, SmartRecruiters, Workable, Recruitee, JSON-LD) and APIs were tested
  with saved sample responses only; the first real runs may need small fixes. Seat tests and the pilot wait until discovery is signed off.
0. **Runtime team: launched, first scout test passed; next is the screener test.** Done on your
   machine (WSL, OpenRig 0.6.2): `rig spec preflight` and `rig up` pass, five seats run and wait for
   work, the queue commands in the role files are now the real ones (`handoff-and-complete`,
   `update --state done --closure-reason ...`), and the scout ran discovery with the
   `JH_SEAT=scout` prefix and stopped on instruction. To continue:
   - add 2-3 real companies (`uv run jh companies add <careers-url>`, delete the `Example Co`
     entry in `config/companies.yaml`) or paste a job (`jh add --paste`), then
     `uv run jh discover companies`;
   - screener test with `--limit 3`, then tailor, critic, answers one seat at a time (commands in
     `PILOT.md`, "Test one seat at a time"); then the full pilot (`PILOT.md`);
   - Gmail discovery needs `uv run jh discover gmail --auth` first (optional);
   - if the rig misbehaves: `README-OPENRIG.md`, "Troubleshooting".
   Also: one OpenRouter key with a $5 limit (`README-OPENRIG.md`
   section 3). Then run the pilot (`PILOT.md`). Seat models are in `rig.yaml`; changing one is
   your decision (`scripts/set-models.sh`).
1. Create your real files (git-ignored, never read by the builder):
   `profile/master_profile.yaml`, `constraints.yaml`, `answers.yaml`,
   `profile/skill_catalog.yaml` (`uv run jh skills init`), `config/settings.yaml`,
   `.env`, `profile/base_resume.docx`. The templates are pre-filled with what you told me
   (Bangalore, two Ola entries, `p_digest` as a shadow project, notice 0 days, relocation
   yes, leaving reason, dealbreakers none, years 4-20, CFA Level II 2020, FRM Part I 2021).
   Fill in yourself: current / expected CTC, salary floor (`salary.skip_if_stated_max_below_lpa`),
   dates, bullets, and `have:` levels in the skill bank.
2. Years filter is now **4-20**: set `experience.skip_if_required_years_below: 4` in your
   `profile\constraints.yaml` (the template has it). Passes "4+ years", "5+ years",
   "3-5 years"; skips "3+ years" and "2-4 years" (ranges that top out at 4).
3. Run the live eval once real model ids and keys are set:
   `uv run jh eval --live` (about 20 screen calls, well under $0.05) and check
   `evals\REPORT.md`. Offline numbers are optimistic (same author wrote labels and scorer).
4. Direct path only (offline/test path and per-seat fallback): set real model ids in
   `config/settings.yaml` (`REPLACE`), keeping tailor and critic on different providers. The
   runtime seats take their models from `rig.yaml` instead.
5. Install LibreOffice **with Writer** (PDF resumes) and `uv run playwright install
   chromium`; `uv run jh doctor` checks both. The cloud container had no Writer, so the
   real PDF round-trip test was skipped here; it runs in your `uv run pytest -q`.
6. First real applications: keep every adapter in `dry_run`, run `uv run jh apply run
   --job <id>` on a few real Greenhouse / Lever / Ashby jobs and look at the screenshots
   before you ever switch one to `supervised`. The adapters were only tested on local
   replicas. Set `consent_to_privacy_policies: true` in answers.yaml if you want consent
   boxes ticked.

## Milestones
| | Status |
|---|---|
| M0 Scaffold | done |
| M1 Discovery | done |
| M2 Fit scoring | done (offline eval: precision 1.00 / recall 1.00 on 32 JDs; live eval pending, see Needs human) |
| M3 Tailoring | done |
| M4 Verify + critic | done |
| M5 Apply | done (dry_run default; tested only against local HTML replicas) |
| M6 Tracker + UI | done (stdlib web UI instead of Datasette, see Known limits) |
| Phase 1 Seat commands | done: `jh score/tailor/critic/answers prepare \| submit`, headless dry run + stored form questions, agent-submission gate, `jh pack`, doctor rig check, offline end-to-end test |
| Phase 2 Runtime team | done and **launched** (5 seats run on WSL; first scout test passed; screener/tailor/critic/answers not yet exercised with real work): `rig.yaml` (5 seats), `rig/agents/<seat>/`, `rig/CULTURE.md`, `scripts/set-models.sh`, `README-OPENRIG.md` |
| Phase 3 Pilot | runbook ready (`PILOT.md`); waits for your launch |
| Phase 4 Tune | daily scout schedule documented (`README-OPENRIG.md` section 9); batch/model tuning and the agent-submission experiment wait for the pilot |

## Test it now (Windows PowerShell, in the repo folder)
```powershell
git pull; uv sync
uv run pytest -q; uv run ruff check .        # = make check
uv run jh --help
uv run jh doctor                             # works with no config; explains what's missing
uv run jh config check --examples            # templates validate
uv run jh db migrate; uv run jh budget
uv run jh skills init; uv run jh skills list --all
uv run jh logs tail -n 20
```

### M1 discovery (PowerShell)
```powershell
uv run jh companies add https://boards.greenhouse.io/<token>   # or any company careers page
uv run jh companies list
uv run jh discover companies                  # real network: public board APIs
uv run jh discover import-mail tests\fixtures\mail              # sample alerts (fake)
uv run jh discover import-mail tests\fixtures\mail              # again: "0 new"
uv run jh queue                               # portal jobs waiting for a JD
uv run jh jobs list
Get-Clipboard | uv run jh add --paste --company "Acme" --title "Analytics Engineer" --location Bangalore
uv run jh jd set 1 --file jd.txt
```
Tests: `uv run pytest -q tests\test_m1_discover.py`

### M2 fit scoring (PowerShell)
```powershell
uv run jh --fake-llm eval                     # offline eval -> evals\REPORT.md
uv run jh --fake-llm score                    # scores all 'new' jobs, zero spend
uv run jh jobs show 1                         # prefilter + rubric reasons, gaps
uv run jh score --job 1                       # real screen model (needs key + model id)
uv run jh budget
```
Tests: `uv run pytest -q tests\fit`

### M3 + M4 tailoring and verification (PowerShell)
Needs `profile\base_resume.docx` and LibreOffice for the PDF.
```powershell
uv run jh --fake-llm score                    # get some 'fit' jobs first
uv run jh --fake-llm tailor --limit 3         # offline: original wording, verified, PDF
uv run jh resume 1                            # files, sha256, verifier + critic, gaps
uv run jh verify 1                            # re-check a saved version
uv run jh tailor --job 1                      # real tailor + critic models
ii output                                     # open the output folder in Explorer
```
Tests: `uv run pytest -q tests\tailor tests\critic` (the real-LibreOffice PDF round-trip
test runs on your laptop; the cloud container has no LibreOffice Writer, so it is skipped
there and a hand-built PDF is used instead).

### M5 apply + assist (PowerShell)
```powershell
uv run playwright install chromium
uv run jh apply mode                          # all adapters start in dry_run
uv run jh apply run --job 1                   # fills a real form, never submits
dir data\artifacts\1                          # screenshots + trace.zip
uv run playwright show-trace data\artifacts\1\<timestamp>\trace.zip
uv run jh apply mode greenhouse supervised    # only when you are ready to approve submits
uv run jh assist next                         # portal jobs: opens your browser, you click
```
Tests: `uv run pytest -q tests\test_m5_apply.py tests\test_m5_assist.py` (headless
Chromium on local replicas in `tests\fixtures\forms`, no network).

### M6 tracker and UI (PowerShell)
```powershell
uv run jh status
uv run jh export --csv reports\jobs.csv; ii reports\jobs.csv
uv run jh digest; ii reports
uv run jh ui                                  # http://127.0.0.1:8765
```
Tests: `uv run pytest -q tests\test_m6_tracker.py`

### Seat flow commands (PowerShell, offline files; no model is called by these)
```powershell
uv run jh --fake-llm discover import-mail tests\fixtures\mail
uv run jh score prepare --limit 20            # prints data\rig-work\screener\<stamp>-score.in.json
# a seat (or you) writes the .out.json next to it, then:
uv run jh score submit --file data\rig-work\screener\<stamp>-score.out.json
uv run jh tailor prepare; uv run jh critic prepare; uv run jh answers prepare   # same pattern
uv run jh score release --all                 # give back jobs a seat never answered
uv run jh pack; ii output\index.html          # apply pages
uv run jh doctor                              # also checks rig.yaml
```
Tests: `uv run pytest -q tests\test_p1_seat_flow.py tests\test_p2_roles.py tests\test_p2_rig.py`
(the first drives the whole flow with scripted seats and asserts zero `llm_calls`).

### Whole pipeline offline, zero spend (PowerShell)
```powershell
uv run jh --fake-llm discover import-mail tests\fixtures\mail
Get-Content jd.txt | uv run jh --fake-llm add --paste --company Acme --title "Analytics Engineer" --location Bangalore
uv run jh --fake-llm score; uv run jh --fake-llm tailor; uv run jh ui
```

## Known limits
- Runtime team: only the scout has done real work so far (discovery, with Gmail unauthorized and
  no real companies yet). The other four seats have only been tested with scripted seats; quality, token use and cost per seat are
  estimates until the pilot. The critic model bills hidden reasoning tokens.
- Seat resumes are verified in code, but a seat that is weak at rewording just produces
  fewer accepted rewrites (the original wording is kept), not a worse resume.
- OpenRig seats start with the default permission floor (`permission_policy absent` warning in
  preflight). Nothing blocked the scout; a policy may be needed if a seat starts asking for approvals.
- Seat runs of `jh apply` are always dry runs unless `apply.agent_submit: true` and the
  adapter is in `auto`; no adapter is in `auto` until you earn it.
- Stack notes: as CONVENTIONS.md, except the review UI is a small stdlib HTTP server
  (`jobhunter/ui/web.py`, 127.0.0.1 only) instead of Datasette: Datasette is read-only
  by default and the review queue needs approve / reject / edit with re-verification.
  No new dependency.
- Tests use the machine's Chromium via `JH_CHROMIUM_PATH` when Playwright's pinned build
  isn't installed (the cloud container had an older one). On your laptop,
  `uv run playwright install chromium` is enough.
- `apply.require_resume_approval: false` by default: verified + critic-passed resumes are
  used without a UI approval; rejected ones never. Set it to true to require approval.
- `jh doctor` exits 0 even when files are missing (it is a report).
- Alert-email parsing is heuristic (title = link text, then company / location from the
  next text lines). Real alert layouts change; if a portal's emails parse badly, save one
  as `.eml` (remove personal bits) and the parser can be adjusted against it.
- Links wrapped in click-tracking redirects are unwrapped only when the target URL is a
  query parameter; otherwise the job is skipped (we never follow portal redirects).
- Portal jobs never have a JD automatically (we never fetch portal pages): paste it with
  `jh jd set`, or the same job arriving from a company board fills it in.
- Fit scoring runs a deterministic keyword pre-score first; JDs below
  `fit.min_keyword_score` (0.25) are archived without an LLM call (cheap by design). If
  a JD uses words outside the skill bank, it can be under-scored; add aliases to
  `profile/skill_catalog.yaml`.
- Anti-stuffing is strict: with the skills section counting once, each JD tool can be
  named in only one more place (summary or one bullet). Strong bullets cut only by this
  limit are sent to the tailor model to be reworded without naming the tool, then
  re-verified. Offline (`--fake-llm`) they stay cut, so offline resumes are shorter.
- Rewording checks are about facts (tools, numbers, ids). A reworded claim like "led"
  vs "helped" is judged by the critic, not by code.
- M3 and M4 were built and committed together (the verifier gates the tailor output).
- Form adapters were built against local replicas of Greenhouse / Lever / Ashby forms,
  not the live sites (tests must never reach a real submit button). Real forms vary
  (custom questions, React widgets, multi-page Ashby flows). Run in dry_run first and
  look at the screenshots; unknown fields go to the human queue rather than guessing.
- A visible captcha stops the attempt. Invisible reCAPTCHA scripts don't block filling;
  if a challenge appears on submit, the job goes to the human queue.
- Keyword repeat counting (anti-stuffing) uses the skill vocabulary, so a JD
  keyword that is not in any catalog is not counted.
