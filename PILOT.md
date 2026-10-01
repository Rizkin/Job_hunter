# Pilot runbook: 20 real jobs through the seat flow

Goal: see the five seats work on real jobs, measure tokens, cost and quality, and decide on
batch sizes and models. You submit every application yourself during the pilot.
Setup first: `README-OPENRIG.md` sections 1-6 (all in WSL, in `~/code/job-hunter`).

## Before you start
- [ ] `uv run jh doctor` is green except the checks you accept (rig seats, models ok).
- [ ] `profile/*.yaml` TODOs are filled in; `profile/base_resume.docx` is your own resume.
- [ ] OpenRouter key has the $5 limit. Note the spend shown on the OpenRouter activity page: ______
- [ ] `rig ps --nodes --rig job-hunt` shows five running seats.

## Test one seat at a time first (before the full pilot)
Use the full session names. Each test stops after the seat's own `submit`, so the next seat
isn't started; read the capture, then move on. Add a few jobs first (`uv run jh discover companies`
or `jh add --paste`).
```bash
rig send pipeline-scout@job-hunt "Test run: run discovery as in your role file. Then STOP after you have counted new jobs; do not hand over to the screener. Report the count and every command you ran."
rig send pipeline-screener@job-hunt "Test run: your normal loop with --limit 3 only. Stop after jh score submit; do NOT hand over. Report job ids, scores, statuses and every command you ran."
rig send pipeline-tailor@job-hunt "Test run: your normal loop with --limit 2 only. Stop after jh tailor submit; do NOT hand over. Report results and every command you ran."
rig send pipeline-critic@job-hunt "Test run: your normal loop with --limit 2 only. Stop after jh critic submit; do NOT hand over."
rig send pipeline-answers@job-hunt "Test run: your normal loop with --limit 2 only. Stop after jh answers submit."
rig capture pipeline-<seat>@job-hunt --lines 80      # read what it did
```
Done so far: the scout test (passed on 1 Oct 2026). A seat's result files are under
`data/rig-work/<seat>/` (`.result.json` lists `ok` per job).

## Steps
1. **Discover.** `rig send pipeline-scout@job-hunt "run discovery"`. Aim for about 20 new jobs:
   `uv run jh jobs list --status new --limit 100`. Portal jobs need their JD pasted:
   `uv run jh queue`, then `uv run jh jd set <id>`.
2. **Screen, tailor, critique, draft answers.** The seats pass the work along on their own.
   Watch with `rig tui` or `rig queue list`. This can take a while; check
   `uv run jh status` now and then. Jobs end as `ready`, `archived` (not a fit) or `human`
   (`uv run jh queue` says why).
3. **Review in `jh ui`.** `uv run jh ui --no-open`, open http://localhost:8765 in Windows.
   Read the first resumes and the critic's notes. Approve, reject or edit.
4. **Pack.** `uv run jh pack` and open `output\index.html` (via `\\wsl$\Ubuntu\home\<you>\code\job-hunter\output`).
5. **Apply 3 by hand.** Use the apply pages: portal jobs through `jh assist next` or the page's
   links, company forms through `uv run jh apply run --job <id>` (supervised: you type `y`).
   Write down anything you had to fix by hand.

## What to send back
Paste or attach, in one message:
1. `uv run jh status`
2. The OpenRouter activity page: spend per model, tokens in/out per model.
3. `uv run jh --fake-llm eval` is offline only; for the screener's quality run
   `uv run jh eval --live` (uses the direct API key in `.env`; skip it if none) and paste the result.
4. Two resumes (`uv run jh resume <job-id>` shows the files) with notes: what was good, what
   you would not send, anything invented (there should be none; the verifier blocks it).
5. Anything the seats got stuck on: `uv run jh queue --all`, plus `rig queue list`.
6. Time from "run discovery" to the first `ready` job.

## Decisions it feeds
- Batch sizes (screener 20; tailor, critic, answers 5): too slow or too costly per item?
- Models: if a seat's quality is short or the cost is above `OPENRIG-RUNTIME.md` section 8's
  estimate, use the fallbacks of section 2. Any model change is your decision (CLAUDE.md rule 3).
- The critic (`z-ai/glm-5.3`) bills hidden reasoning tokens: check its cost line first.
