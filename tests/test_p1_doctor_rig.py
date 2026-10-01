from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from jobhunter.cli import app
from jobhunter.doctor import FAIL, OK, WARN, check_rig, vendor_of


GOOD = {"scout": "openrouter/deepseek/deepseek-v4.1-flash",
        "screener": "openrouter/deepseek/deepseek-v4.1-flash",
        "tailor": "openrouter/deepseek/deepseek-v4-pro",
        "critic": "openrouter/z-ai/glm-5.3",
        "answers": "openrouter/qwen/qwen3.8-flash"}


def write_rig(tmp_path, models: dict[str, str], pod="pipeline"):
    members = "".join(f"      - {{id: {seat}, agent_ref: \"local:rig/agents/{seat}\", runtime: pi,"
                      f" model: {model}}}\n" for seat, model in models.items())
    (tmp_path / "rig.yaml").write_text(
        f"version: \"0.2\"\nname: job-hunt\npods:\n  - id: {pod}\n    members:\n{members}",
        encoding="utf-8")
    return tmp_path


def by_name(checks):
    return {c.name: c for c in checks}


def test_no_rig_yaml_means_nothing_to_check(tmp_path):
    assert check_rig(tmp_path) == []


def test_an_old_build_team_rig_is_a_warning(tmp_path):
    # the repo's own rig.yaml became the runtime team in P2-02, so use a copy of the old shape
    old = {"pods": [{"id": "build", "members": [{"id": "owner", "model": "REPLACE_OWNER_MODEL"},
                                                {"id": "resume", "model": "x"}]},
                    {"id": "qa", "members": [{"id": "reviewer", "model": "y"}]}]}
    (tmp_path / "rig.yaml").write_text(yaml.safe_dump(old), encoding="utf-8")
    (check,) = check_rig(tmp_path)
    assert check.name == "rig.yaml" and check.status == WARN
    assert "old build team" in check.detail


def test_a_good_runtime_rig_is_ok(tmp_path):
    checks = by_name(check_rig(write_rig(tmp_path, GOOD)))
    assert [c.status for c in checks.values()] == [OK, OK, OK]
    assert checks["rig seats"].detail == "scout, screener, tailor, critic, answers"
    assert "tailor 'deepseek', critic 'z-ai'" in checks["rig critic vendor"].detail


def test_same_vendor_for_tailor_and_critic_fails(tmp_path):
    models = {**GOOD, "critic": "openrouter/deepseek/deepseek-v4-pro-0813"}
    checks = by_name(check_rig(write_rig(tmp_path, models)))
    assert checks["rig critic vendor"].status == FAIL
    assert "both 'deepseek'" in checks["rig critic vendor"].detail


def test_replace_placeholders_are_a_warning_and_skip_the_vendor_check(tmp_path):
    models = {**GOOD, "answers": "REPLACE_ANSWERS_MODEL", "critic": "REPLACE_CRITIC_MODEL"}
    checks = by_name(check_rig(write_rig(tmp_path, models)))
    assert checks["rig models"].status == WARN
    assert "answers" in checks["rig models"].detail and "critic" in checks["rig models"].detail
    assert "rig critic vendor" not in checks


def test_missing_seat_fails(tmp_path):
    models = {k: v for k, v in GOOD.items() if k != "answers"}
    checks = by_name(check_rig(write_rig(tmp_path, models)))
    assert checks["rig seats"].status == FAIL and "answers" in checks["rig seats"].detail


def test_invalid_yaml_and_empty_rig(tmp_path):
    (tmp_path / "rig.yaml").write_text("pods: [unclosed", encoding="utf-8")
    (check,) = check_rig(tmp_path)
    assert check.status == FAIL and "not valid YAML" in check.detail
    (tmp_path / "rig.yaml").write_text("name: x\n", encoding="utf-8")
    (check,) = check_rig(tmp_path)
    assert check.status == WARN and "no runtime seats" in check.detail


@pytest.mark.parametrize("model,vendor", [
    ("openrouter/deepseek/deepseek-v4-pro", "deepseek"),
    ("openrouter/z-ai/glm-5.3", "z-ai"),
    ("anthropic/claude-sonnet-5.5", "anthropic"),
    ("openai/gpt-6-sol", "openai"),
    ("OpenRouter/Qwen/Qwen3.8-Flash", "qwen"),
    ("sometool", "sometool"),
])
def test_vendor_of(model, vendor):
    assert vendor_of(model) == vendor


def test_doctor_command_prints_the_rig_lines(tmp_path, monkeypatch):
    write_rig(tmp_path, {**GOOD, "critic": GOOD["tailor"]})
    monkeypatch.setenv("JH_HOME", str(tmp_path))
    res = CliRunner().invoke(app, ["doctor", "--no-browser"])
    assert res.exit_code == 0, res.output
    assert "[FAIL] rig critic vendor" in res.output and "[ok]   rig seats" in res.output
