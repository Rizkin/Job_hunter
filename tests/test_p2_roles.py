"""Guard tests for the runtime seats' instructions (rig/agents/<seat>/guidance/role.md)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from jobhunter.cli import app

ROOT = Path(__file__).resolve().parents[1]
SEATS = ["scout", "screener", "tailor", "critic", "answers"]
BATCH = {"screener": 20, "tailor": 5, "critic": 5, "answers": 5}
STEP = {"screener": "score", "tailor": "tailor", "critic": "critic", "answers": "answers"}
PORTALS = ["linkedin.com", "naukri.com", "indeed.", "instahyre.com", "foundit.in",
           "wellfound.com"]


def role(seat: str) -> str:
    return (ROOT / "rig/agents" / seat / "guidance" / "role.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("seat", SEATS)
def test_agent_definition_points_at_the_role_file(seat):
    agent = yaml.safe_load((ROOT / "rig/agents" / seat / "agent.yaml").read_text("utf-8"))
    assert agent["resources"]["guidance"][0]["path"] == "guidance/role.md"
    assert agent["startup"]["files"][0]["required"] is True
    assert (ROOT / "rig/agents" / seat / "guidance" / "role.md").exists()


@pytest.mark.parametrize("seat", SEATS)
def test_role_has_the_standard_sections(seat):
    text = role(seat)
    for heading in ("## Who you are", "## First steps", "## The loop", "## Batch size",
                    "## Quality rules", "## Never do"):
        assert heading in text, f"{seat}: missing {heading}"
    assert "rig whoami --json" in text and "rig queue list --mine" in text
    assert "rig queue claim" in text
    assert "rig queue handoff-and-complete" in text or "--closure-reason" in text
    assert "rig queue close" not in text          # no such command in OpenRig 0.6.2
    assert f"JH_SEAT={seat} uv run jh" in text
    assert text.index("## Never do") > text.index("## The loop")


@pytest.mark.parametrize("seat", SEATS)
def test_never_do_list_has_the_hard_rules(seat):
    never = role(seat).split("## Never do")[1].lower()
    for must in ("profile/*.yaml", ".env", "resumes/", "linkedin", "invent a fact",
                 "submit an application", "stop rule", "errors twice", "rig send"):
        assert must in never, f"{seat}: never-do list lacks '{must}'"


@pytest.mark.parametrize("seat", list(BATCH))
def test_role_names_its_prepare_and_submit_commands(seat):
    text, step = role(seat), STEP[seat]
    assert f"JH_SEAT={seat} uv run jh {step} prepare --limit {BATCH[seat]}" in text
    assert f"JH_SEAT={seat} uv run jh {step} submit --file" in text


def test_scout_runs_the_three_discovery_commands():
    text = role("scout")
    for cmd in ("jh discover companies", "jh discover gmail --days 1",
                "jh discover import-mail data/mail-import"):
        assert cmd in text
    assert "--to screener@job-hunt" in text


def test_hand_off_goes_to_the_next_seat():
    nxt = {"scout": "screener", "screener": "tailor", "tailor": "critic", "critic": "answers"}
    for seat, to in nxt.items():
        assert f"handoff-and-complete <id> --to {to}@job-hunt" in " ".join(role(seat).split())
    assert "tailor@job-hunt" in role("critic")        # revisions go back


def test_role_files_name_no_portal_domain_outside_the_never_list():
    for seat in SEATS:
        before_never = role(seat).split("## Never do")[0].lower()
        assert not any(domain in before_never for domain in PORTALS), seat


def test_every_jh_command_in_the_role_files_exists():
    """`uv run jh a b ...` -> `jh a b --help` must work (words only, up to the first option)."""
    runner = CliRunner()
    seen: set[tuple[str, ...]] = set()
    for seat in SEATS:
        for line in role(seat).splitlines():
            for m in re.finditer(r"uv run jh ((?:[a-z][a-z-]*)(?: [a-z][a-z-]*)*)", line):
                words = m.group(1).split()
                # trailing words may be arguments (a folder name, a status): try the shortest
                # path first and stop when --help succeeds with options listing
                seen.add(tuple(words[:2]))
    assert seen
    for words in sorted(seen):
        res = runner.invoke(app, [*words, "--help"])
        if res.exit_code != 0:                        # second word was an argument
            res = runner.invoke(app, [words[0], "--help"])
        assert res.exit_code == 0, f"jh {' '.join(words)}: {res.output}"


def test_runtime_docs_name_the_launch_steps_and_seats():
    readme = (ROOT / "README-OPENRIG.md").read_text("utf-8")
    for must in ("rig daemon start", "rig spec preflight rig.yaml", "rig up rig.yaml",
                 "rig send scout@job-hunt", "OPENROUTER_API_KEY", "JH_SEAT", "rig tui",
                 "localhost:8765", "crontab", "rig down job-hunt", "$5"):
        assert must in readme, must
    for seat in SEATS:
        assert f"{seat}@job-hunt" in readme or seat in readme
    pilot = (ROOT / "PILOT.md").read_text("utf-8")
    for must in ("jh status", "OpenRouter activity", "jh eval --live", "jh pack",
                 "apply 3 by hand"):
        assert must.lower() in pilot.lower(), must
