from __future__ import annotations

import datetime as dt
import json
import logging

from jobhunter import logging as jhlog


def _entries(log_dir):
    return list(jhlog.iter_log_entries(log_dir))


def test_file_log_is_json_with_context(tmp_path):
    run = jhlog.setup_logging("score", log_dir=tmp_path, console=False)
    log = jhlog.get_logger("t")
    with jhlog.log_context(job_id=7, company="Acme", stage="score"):
        log.debug("hello %s", "world", extra={"data": {"n": 1}})
    entries = _entries(tmp_path)
    assert entries[-1]["msg"] == "hello world"
    assert entries[-1]["run_id"] == run and entries[-1]["command"] == "score"
    assert entries[-1]["job_id"] == 7 and entries[-1]["stage"] == "score"
    assert entries[-1]["data"] == {"n": 1}
    assert (tmp_path / f"jobhunter-{dt.date.today().isoformat()}.jsonl").exists()


def test_redaction_on_all_sinks(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("JH_OPENAI_API_KEY", "abcdefgh12345678secret")
    jhlog.setup_logging("t", log_dir=tmp_path, console=True)
    log = jhlog.get_logger("t")
    secrets = [
        "sk-or-v1-0123456789abcdefABCDEF",
        "sk-ant-api03-zzzzzzzzzzzzzzzz",
        "abcdefgh12345678secret",
        "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
    ]
    log.info("key=%s", secrets[0])
    log.info("using %s and %s", secrets[1], secrets[2])
    log.info("Authorization: %s", secrets[3])
    log.info("password: hunter2hunter2 cookie=sessionid123456", extra={
        "data": {"api_key": "sk-live-9999999999", "nested": {"token": "tok-abcdef"},
                 "note": "has sk-proj-ABCDEFGH12345 inside"}})
    try:
        raise ValueError("failed with api_key=sk-err-1234567890")
    except ValueError:
        log.error("boom", exc_info=True)
    for h in logging.getLogger("jobhunter").handlers:
        h.flush()
    file_text = "".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("*.jsonl"))
    console = capsys.readouterr().err
    for text in (file_text, console):
        for s in secrets + ["hunter2hunter2", "sessionid123456", "sk-live-9999999999",
                            "tok-abcdef", "sk-proj-ABCDEFGH12345", "sk-err-1234567890"]:
            assert s not in text, f"secret {s!r} leaked"
    assert "[REDACTED]" in file_text and "[REDACTED]" in console


def test_log_levels(monkeypatch):
    assert jhlog.resolve_level(verbose=True) == logging.DEBUG
    assert jhlog.resolve_level(quiet=True) == logging.WARNING
    monkeypatch.setenv("JH_LOG_LEVEL", "warning")
    assert jhlog.resolve_level() == logging.WARNING


def test_prune_old_logs(tmp_path):
    old = tmp_path / "jobhunter-2000-01-01.jsonl"
    old.write_text("{}\n", encoding="utf-8")
    today = tmp_path / f"jobhunter-{dt.date.today().isoformat()}.jsonl"
    today.write_text("{}\n", encoding="utf-8")
    removed = jhlog.prune_old_logs(tmp_path, 30)
    assert old in removed and not old.exists() and today.exists()


def test_stage_writes_event(conn):
    with jhlog.stage("score", conn=conn, job_id=None) as st:
        st.set("archived", reason="too junior")
    row = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 1").fetchone()
    assert row["stage"] == "score" and row["outcome"] == "archived"
    assert json.loads(row["detail_json"])["reason"] == "too junior"
    assert "duration_ms" in json.loads(row["detail_json"])


def test_format_entry():
    line = jhlog.format_entry({"ts": "t", "level": "INFO", "run_id": "r", "command": "c",
                               "msg": "m", "job_id": 3, "data": {"a": 1}})
    assert "job_id=3" in line and '"a": 1' in line
