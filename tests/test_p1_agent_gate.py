"""P1-08: an OpenRig seat (env JH_SEAT) never submits unless apply.agent_submit is on AND
the adapter earned `auto` mode. Everything else is forced to a dry run."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from jobhunter.apply import trust
from jobhunter.context import load_ctx
from jobhunter.models import ApplySettings
from tests.test_m5_apply import _clone, _setup_job, run

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def actx(persona_home):
    c = load_ctx()
    yield c
    c.conn.close()


def test_agent_submit_is_off_by_default_everywhere():
    assert ApplySettings().agent_submit is False
    example = yaml.safe_load((REPO / "config" / "settings.example.yaml").read_text(encoding="utf-8"))
    assert example["apply"]["agent_submit"] is False


def set_mode(actx, mode):
    s = actx.settings.apply
    trust.set_mode_by_operator(actx.conn, "greenhouse", "supervised", s)
    if mode == "auto":
        for _ in range(s.promote_after_clean_approvals):
            trust.record_supervised(actx.conn, "greenhouse", True, s)
    assert trust.get_mode(actx.conn, "greenhouse", s) == mode


def blocked_events(actx):
    return actx.conn.execute("SELECT * FROM events WHERE kind='agent_submit_blocked'").fetchall()


def never_called(summary):
    pytest.fail("no human is present: approve_fn must not be called")


@pytest.mark.browser
def test_seat_in_supervised_mode_is_forced_to_a_dry_run(actx, tmp_path, monkeypatch):
    monkeypatch.setenv("JH_SEAT", "answers")
    set_mode(actx, "supervised")
    job = _setup_job(actx, "greenhouse.html")
    out = run(actx, job, tmp_path, approve_fn=never_called)
    assert out.status == "filled" and out.mode == "dry_run"
    row = actx.conn.execute("SELECT * FROM applications WHERE id=?", (out.application_id,)).fetchone()
    assert row["mode"] == "dry_run" and row["submitted_at"] is None
    assert "forced dry run" in row["notes"]
    assert len(blocked_events(actx)) == 1
    assert trust.get_state(actx.conn, "greenhouse", actx.settings.apply) == ("supervised", 0)
    assert actx.conn.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()[0] \
        == "ready"


@pytest.mark.browser
def test_seat_in_auto_mode_with_the_gate_off_is_forced_to_a_dry_run(actx, tmp_path, monkeypatch):
    monkeypatch.setenv("JH_SEAT", "answers")
    set_mode(actx, "auto")
    before = trust.get_state(actx.conn, "greenhouse", actx.settings.apply)
    job = _setup_job(actx, "greenhouse.html")
    out = run(actx, job, tmp_path)
    assert out.status == "filled" and out.mode == "dry_run"
    assert len(blocked_events(actx)) == 1
    assert trust.get_state(actx.conn, "greenhouse", actx.settings.apply) == before


@pytest.mark.browser
def test_seat_in_auto_mode_with_the_gate_on_submits(actx, tmp_path, monkeypatch):
    monkeypatch.setenv("JH_SEAT", "answers")
    set_mode(actx, "auto")
    actx.settings.apply.agent_submit = True
    job = _setup_job(actx, "greenhouse.html")
    out = run(actx, job, tmp_path)
    assert out.status == "submitted" and out.mode == "auto"
    assert blocked_events(actx) == []


@pytest.mark.browser
def test_gate_on_does_not_unlock_supervised_mode(actx, tmp_path, monkeypatch):
    monkeypatch.setenv("JH_SEAT", "answers")
    set_mode(actx, "supervised")
    actx.settings.apply.agent_submit = True
    out = run(actx, _setup_job(actx, "greenhouse.html"), tmp_path, approve_fn=never_called)
    assert out.status == "filled" and out.mode == "dry_run"


@pytest.mark.browser
def test_without_a_seat_nothing_changes(actx, tmp_path):
    set_mode(actx, "supervised")
    out = run(actx, _setup_job(actx, "greenhouse.html"), tmp_path,
              approve_fn=lambda summary: "submit")
    assert out.status == "submitted" and out.mode == "supervised"
    assert blocked_events(actx) == []
    set_mode(actx, "auto")
    out = run(actx, _clone_job(actx), tmp_path)
    assert out.status == "submitted" and out.mode == "auto"


@pytest.mark.browser
def test_a_seat_in_dry_run_mode_is_unaffected(actx, tmp_path, monkeypatch):
    monkeypatch.setenv("JH_SEAT", "answers")
    out = run(actx, _setup_job(actx, "greenhouse.html"), tmp_path)
    assert out.status == "filled" and out.mode == "dry_run"
    assert blocked_events(actx) == []


def _clone_job(actx):
    return _clone(actx, 7)
