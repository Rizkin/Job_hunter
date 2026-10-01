from __future__ import annotations

import json

import pytest

from jobhunter import db, paths, seatio
from jobhunter.config import JHError


def test_work_dir_is_under_data_rig_work(persona_home):
    d = seatio.work_dir("screener")
    assert d == paths.data_dir() / "rig-work" / "screener" and d.is_dir()


def test_write_in_envelope_and_round_trip(persona_home):
    path = seatio.write_in("screener", "score", [{"job_id": 1}], "do the thing",
                           extra={"threshold": 0.8})
    assert path.name.endswith("-score.in.json") and path.parent == seatio.work_dir("screener")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["kind"] == "score.in" and data["version"] == 1
    assert data["seat"] == "screener" and data["instructions"] == "do the thing"
    assert data["items"] == [{"job_id": 1}] and data["threshold"] == 0.8
    assert data["created"].endswith("Z")
    # the seat answers next to it
    out = path.with_name(path.name.replace(".in.json", ".out.json"))
    out.write_text(json.dumps({"kind": "score.out", "version": 1, "items": [{"job_id": 1}]}),
                   encoding="utf-8")
    assert seatio.read_out(out, "score.out")["items"] == [{"job_id": 1}]


def test_write_in_explicit_out_path(persona_home, tmp_path):
    target = tmp_path / "x" / "my.in.json"
    assert seatio.write_in("critic", "critic", [], "", out=target) == target and target.exists()


def _write(path, **fields):
    base = {"kind": "score.out", "version": 1, "items": []}
    base.update(fields)
    path.write_text(json.dumps(base), encoding="utf-8")
    return path


def test_wrong_kind_is_contract_error(tmp_path):
    with pytest.raises(seatio.ContractError, match="score.out"):
        seatio.read_out(_write(tmp_path / "a.json", kind="tailor.out"), "score.out")


def test_wrong_version_is_contract_error(tmp_path):
    with pytest.raises(seatio.ContractError, match="version"):
        seatio.read_out(_write(tmp_path / "a.json", version=2), "score.out")


def test_bad_json_and_missing_items(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(seatio.ContractError, match="JSON"):
        seatio.read_out(bad, "score.out")
    with pytest.raises(seatio.ContractError, match="items"):
        seatio.read_out(_write(tmp_path / "b.json", items="x"), "score.out")
    with pytest.raises(seatio.ContractError, match="not found"):
        seatio.read_out(tmp_path / "nope.json", "score.out")


def test_contract_error_is_a_user_fixable_error():
    assert issubclass(seatio.ContractError, JHError)


def test_write_result_next_to_out_file(tmp_path):
    out = tmp_path / "20261001-100000-score.out.json"
    res = seatio.write_result(out, "score", [{"job_id": 1, "ok": True, "status": "fit",
                                               "errors": []}])
    assert res.name == "20261001-100000-score.result.json" and res.parent == tmp_path
    data = json.loads(res.read_text(encoding="utf-8"))
    assert data["kind"] == "score.result" and data["items"][0]["status"] == "fit"


def test_seat_name_from_env(monkeypatch):
    monkeypatch.delenv("JH_SEAT", raising=False)
    assert seatio.seat_name() is None
    monkeypatch.setenv("JH_SEAT", " Tailor ")
    assert seatio.seat_name() == "tailor"
    monkeypatch.setenv("JH_SEAT", "")
    assert seatio.seat_name() is None


def test_migration_004_applied(conn):
    assert "004_seats.sql" in db.applied_migrations(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(drafted_answers)")}
    assert {"id", "job_id", "key", "label", "answer", "confidence", "fact_ids_json", "seat",
            "status", "created_at"} <= cols
    assert "unknown_fields_json" in {r[1] for r in conn.execute("PRAGMA table_info(applications)")}


def test_drafted_answers_unique_per_job_and_key(conn):
    with conn:
        conn.execute("INSERT INTO jobs(dedupe_key, company, title, source) VALUES ('k','C','T','manual')")
        conn.execute("INSERT INTO drafted_answers(job_id, key, label, answer) VALUES (1,'q:a','A','x')")
    with pytest.raises(Exception, match="UNIQUE"):
        with conn:
            conn.execute("INSERT INTO drafted_answers(job_id, key, label, answer)"
                         " VALUES (1,'q:a','A','y')")


def test_finish_submit_summary(tmp_path):
    out = tmp_path / "20261001-100000-score.out.json"
    summary = seatio.finish_submit(out, "score", [
        {"job_id": 1, "ok": True, "status": "fit", "errors": []},
        {"job_id": 2, "ok": True, "status": "fit", "errors": []},
        {"job_id": 3, "ok": False, "status": None, "errors": ["not in screening"]}])
    assert summary.path.exists() and not summary.ok
    assert summary.counts() == {"fit": 2, "failed": 1}
    assert seatio.finish_submit(out, "score", [{"job_id": 1, "ok": True}]).ok


def test_two_prepares_in_the_same_second_never_share_a_file(persona_home, monkeypatch):
    monkeypatch.setattr(seatio, "stamp", lambda: "20261001-100000")
    first = seatio.write_in("tailor", "tailor", [{"job_id": 1}], "")
    second = seatio.write_in("tailor", "tailor", [{"job_id": 2}], "")
    assert first.name == "20261001-100000-tailor.in.json"
    assert second.name == "20261001-100000-tailor-2.in.json"
    assert json.loads(first.read_text(encoding="utf-8"))["items"] == [{"job_id": 1}]
    out = second.with_name(second.name.replace(".in.json", ".out.json"))
    assert seatio.write_result(out, "tailor", []).name == "20261001-100000-tailor-2.result.json"
