from __future__ import annotations

import os
import subprocess
import sys

from typer.testing import CliRunner

from jobhunter.cli import app

runner = CliRunner()


def test_help():
    res = runner.invoke(app, ["--help"])
    assert res.exit_code == 0 and "doctor" in res.output


def test_doctor_without_config_explains(tmp_path, monkeypatch):
    monkeypatch.setenv("JH_HOME", str(tmp_path))
    res = runner.invoke(app, ["doctor", "--no-browser"])
    assert res.exit_code == 0, res.output
    assert "profile/master_profile.yaml" in res.output and "missing" in res.output
    assert "Copy-Item" in res.output
    assert "key present: no" in res.output


def test_doctor_with_persona(persona_home):
    res = runner.invoke(app, ["doctor", "--no-browser"])
    assert res.exit_code == 0, res.output
    assert "[ok]   profile/master_profile.yaml" in res.output


def test_config_check_examples(monkeypatch):
    from pathlib import Path

    monkeypatch.setenv("JH_HOME", str(Path(__file__).resolve().parents[1]))
    res = runner.invoke(app, ["config", "check", "--examples"])
    assert res.exit_code == 0, res.output


def test_budget_and_logs(persona_home):
    assert runner.invoke(app, ["db", "migrate"]).exit_code == 0
    res = runner.invoke(app, ["budget"])
    assert res.exit_code == 0 and "openrouter" in res.output
    res = runner.invoke(app, ["logs", "tail", "-n", "5"])
    assert res.exit_code == 0


def test_main_prints_one_line_error(tmp_path):
    # missing settings -> clear one-line error, non-zero exit, run id shown
    code = ("import sys; sys.argv=['jh','budget']; from jobhunter.cli import main; main()")
    env = {**os.environ, "JH_HOME": str(tmp_path)}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                          timeout=60)
    assert proc.returncode == 2
    assert "Missing config/settings.yaml" in proc.stderr
    assert "run_id" in proc.stderr


def test_main_usage_error_is_short(tmp_path):
    code = "import sys; sys.argv=['jh','budget','--nope']; from jobhunter.cli import main; main()"
    env = {**os.environ, "JH_HOME": str(tmp_path)}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                          timeout=60)
    assert proc.returncode == 2
    assert "No such option" in proc.stderr and "Traceback" not in proc.stderr
    assert proc.stderr.count("Missing") == 0


def test_main_error_printed_once(tmp_path):
    code = "import sys; sys.argv=['jh','budget']; from jobhunter.cli import main; main()"
    env = {**os.environ, "JH_HOME": str(tmp_path)}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                          timeout=60)
    assert proc.stderr.count("Missing config/settings.yaml") == 1
