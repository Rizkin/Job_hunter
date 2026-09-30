# STATUS

Branch: `cloud-build-1uvhzy`. Built by Claude Code (cloud); self-reviewed
against `rig/agents/reviewer/guidance/role.md`.

## Needs human
1. Create your real files (git-ignored, never read by the builder):
   `profile/master_profile.yaml`, `constraints.yaml`, `answers.yaml`,
   `profile/skill_catalog.yaml` (`uv run jh skills init`), `config/settings.yaml`,
   `.env`, `profile/base_resume.docx`. The templates are pre-filled with what you told me
   (Bangalore, two Ola entries, `p_digest` as a shadow project, notice 0 days, relocation
   yes, leaving reason, dealbreakers none, years 6-20, CFA Level II 2020, FRM Part I 2021).
   Fill in yourself: current / expected CTC, salary floor (`salary.skip_if_stated_max_below_lpa`),
   dates, bullets, and `have:` levels in the skill bank.
2. Set real model ids in `config/settings.yaml` (`REPLACE`), keeping tailor and
   critic on different providers.

## Milestones
| | Status |
|---|---|
| M0 Scaffold | done |
| M1 Discovery | next |
| M2 Fit scoring | - |
| M3 Tailoring | - |
| M4 Verify + critic | - |
| M5 Apply | - |
| M6 Tracker + UI | - |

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

## Known limits
- Stack notes: none changed from CONVENTIONS.md.
- `jh doctor` exits 0 even when files are missing (it is a report).
- Keyword repeat counting (anti-stuffing) uses the skill vocabulary, so a JD
  keyword that is not in any catalog is not counted.
