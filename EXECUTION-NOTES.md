# Execution notes (decisions the plan did not make)

Recorded while executing IMPLEMENTATION-PLAN.md section B. None blocked a task.

- **Verified on the user's OpenRig 0.6.2 (1 Oct 2026):** `rig queue close` does not exist. Role files now use
  `handoff-and-complete <id> --to <seat>@job-hunt --body ... --summary ...` to pass work on and
  `update <id> --state done --closure-reason no-follow-on --note ...` to finish. Preflight passed and all
  five seats launched and waited for work.
- **Earlier note (superseded for queue commands; `JH_SEAT` still unverified):** The role files use
  `rig queue claim`, `rig queue handoff <id> --to <seat>@job-hunt`, `rig queue create
  --destination ...`, `rig queue close` and `rig send`. `handoff`, `claim`, `show` and `send` come
  from the old reviewer role file (validated against OpenRig 0.6.0); `create` follows the plan;
  `close` is a guess, so the answers seat's role file falls back to `handoff --to human`.
  Left for P2-10 (`rig spec preflight` / `rig up` in WSL). Fix the commands there if they differ.
- **`JH_SEAT` delivery.** Whether the rig launch can pass an env var to a Pi seat is unverified.
  Instead of waiting for that, every `jh` command in every role file is written
  `JH_SEAT=<seat> uv run jh ...` (the plan's own fallback), and a test checks the prefix.
- **Scout counting new jobs.** `jh jobs list --status new --limit 1000` is used for the count;
  there is no dedicated count command. Fine for the pilot; a `jh jobs count` could replace it.
- **Revision hand-back.** The critic creates the tailor's revision item itself
  (`rig queue create --destination tailor@job-hunt`) because the plan names only the
  critic->tailor edge, not who creates the item.
- **P2-02 / P2-04..08 ordering.** `rig.yaml` points at `rig/agents/<seat>` folders that arrive in
  P2-04..08, so commits between P2-02 and P2-08 have a rig.yaml with missing agent folders.
  The final tree is consistent, and `tests/test_p2_roles.py` checks it.
- **P4-02 shipped inside README-OPENRIG.md** (section 9) as the plan says; it was committed after
  P3-01 as its own commit.
- **P1-13 done after the user's OK** (README.md, STATUS.md, and on request every other .md: HOW-IT-WORKS,
  PROJECT, OPENRIG-RUNTIME, CONVENTIONS, IMPLEMENTATION-PLAN status, profile/README).
- **P2-10 done with the user (1 Oct 2026, OpenRig 0.6.2).** Preflight and `rig up` pass. Findings:
  `rig queue close` does not exist (fixed); two rig records with one name break seat launch (see
  README-OPENRIG.md Troubleshooting); `rig send` needs the full `pipeline-<seat>@job-hunt` name;
  a seat receiving `rig send` from a plain shell sees an "unknown sender" notice (harmless).
  `JH_SEAT` reaches the app because the role files prefix every command; the scout test confirmed it.
- **Still unverified with real work:** screener, tailor, critic and answers seats, the queue
  hand-offs between seats (`handoff-and-complete --to <seat>@job-hunt`), and the permission floor.
- **Browser tests:** Chromium is installed in this sandbox, so none were skipped for that reason
  (one test skips for a missing optional tool; see the final test line).
