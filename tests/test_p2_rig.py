"""The runtime team config: rig.yaml, set-models.sh and the doctor check agree."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from jobhunter.doctor import FAIL, OK, WARN, check_rig

ROOT = Path(__file__).resolve().parents[1]
SEATS = ["scout", "screener", "tailor", "critic", "answers"]


def load() -> dict:
    return yaml.safe_load((ROOT / "rig.yaml").read_text(encoding="utf-8"))


def test_rig_yaml_has_the_five_runtime_seats_in_one_pod():
    data = load()
    assert data["name"] == "job-hunt"
    assert [p["id"] for p in data["pods"]] == ["pipeline"]
    members = data["pods"][0]["members"]
    assert [m["id"] for m in members] == SEATS
    for m in members:
        assert m["runtime"] == "pi" and m["cwd"] == "."
        assert m["agent_ref"] == f"local:rig/agents/{m['id']}"
        assert m["model"].startswith("openrouter/") and "REPLACE" not in m["model"]


def test_rig_edges_are_the_pipeline_plus_the_revision_loop():
    edges = {(e["kind"], e["from"], e["to"]) for e in load()["pods"][0]["edges"]}
    assert edges == {("delegates_to", "scout", "screener"), ("delegates_to", "screener", "tailor"),
                     ("delegates_to", "tailor", "critic"), ("delegates_to", "critic", "answers"),
                     ("collaborates_with", "critic", "tailor")}


def test_doctor_is_happy_with_the_shipped_rig():
    statuses = {c.name: c.status for c in check_rig(ROOT)}
    assert statuses == {"rig seats": OK, "rig models": OK, "rig critic vendor": OK}


@pytest.fixture
def workdir(tmp_path):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/set-models.sh", tmp_path / "scripts/set-models.sh")
    shutil.copy(ROOT / "rig.yaml", tmp_path / "rig.yaml")
    return tmp_path


def run_script(cwd: Path, *models: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "scripts/set-models.sh", *models], cwd=cwd,
                          capture_output=True, text=True)


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_set_models_rewrites_each_seat(workdir):
    done = run_script(workdir, "openrouter/a/one", "openrouter/b/two", "openrouter/c/three",
                      "openrouter/d/four", "openrouter/e/five")
    assert done.returncode == 0, done.stderr
    members = yaml.safe_load((workdir / "rig.yaml").read_text("utf-8"))["pods"][0]["members"]
    assert [m["model"] for m in members] == [
        "openrouter/a/one", "openrouter/b/two", "openrouter/c/three", "openrouter/d/four",
        "openrouter/e/five"]
    assert {c.name: c.status for c in check_rig(workdir)}["rig critic vendor"] == OK


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_set_models_refuses_tailor_and_critic_from_one_vendor(workdir):
    before = (workdir / "rig.yaml").read_text("utf-8")
    done = run_script(workdir, "openrouter/a/one", "openrouter/b/two", "openrouter/c/three",
                      "openrouter/c/four", "openrouter/e/five")
    assert done.returncode == 1 and "both from 'c'" in done.stdout
    assert (workdir / "rig.yaml").read_text("utf-8") == before


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_set_models_needs_five_models_with_a_provider(workdir):
    assert run_script(workdir, "openrouter/a/one").returncode == 1
    bad = run_script(workdir, "a/one", "b/two", "c/three", "d/four", "e/five")
    assert bad.returncode == 1 and "unknown provider" in bad.stdout


def test_doctor_flags_a_placeholder_and_a_shared_vendor(tmp_path):
    text = (ROOT / "rig.yaml").read_text("utf-8")
    (tmp_path / "rig.yaml").write_text(
        text.replace("openrouter/z-ai/glm-5.3", "openrouter/deepseek/other"), encoding="utf-8")
    assert {c.name: c.status for c in check_rig(tmp_path)}["rig critic vendor"] == FAIL
    (tmp_path / "rig.yaml").write_text(
        text.replace("openrouter/qwen/qwen3.8-flash", "REPLACE_ANSWERS"), encoding="utf-8")
    assert {c.name: c.status for c in check_rig(tmp_path)}["rig models"] == WARN


def test_culture_has_a_section_for_each_kind_of_worker():
    text = (ROOT / "rig/CULTURE.md").read_text("utf-8")
    for heading in ("## Both", "## For Claude Code (development)",
                    "## For runtime seats"):
        assert heading in text
    seats = text.split("## For runtime seats")[1]
    for must in ("apply.agent_submit", "Never open a portal site", "if a command errors twice",
                 "rig send", "`.env`", "Resumes/"):
        assert must.lower() in seats.lower(), must
