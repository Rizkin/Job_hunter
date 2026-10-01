from __future__ import annotations

from pathlib import Path

import pytest

from jobhunter import config
from jobhunter.config import ConfigInvalid, ConfigMissing
from jobhunter.models import MasterProfile, todo_paths

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", list(config.FILES))
def test_example_files_validate(name):
    model = config.load_file(name, home=REPO, example=True)
    assert model is not None


def test_examples_report_todos():
    profile = config.load_file("master_profile", home=REPO, example=True)
    assert todo_paths(profile)


def test_missing_file_names_file_and_example(tmp_path):
    with pytest.raises(ConfigMissing) as exc:
        config.load_master_profile(tmp_path)
    msg = str(exc.value)
    assert "profile/master_profile.yaml" in msg
    assert "master_profile.example.yaml" in msg
    assert "Copy-Item" in msg


def test_optional_file_missing_returns_empty(tmp_path):
    assert config.load_catalog(tmp_path).catalog == {}


def test_persona_loads(persona_home):
    profile = config.load_effective_profile()
    assert profile.contact.name == "Asha Testperson"
    skills = profile.skill_map()
    # self-attested from the catalog
    assert skills["power-bi"].attested and skills["power-bi"].evidence == []
    assert skills["snowflake"].level == "familiar"
    # have: null / no / in_profile never add anything
    assert "dagster" not in skills and "scala" not in skills
    # profile skill wins over catalog entry
    assert not skills["looker"].attested


def test_invalid_profile_is_clear(tmp_path):
    (tmp_path / "profile").mkdir()
    (tmp_path / "profile" / "master_profile.yaml").write_text(
        "contact: {name: a, email: b, phone: c, location: d}\n"
        "skills:\n  - {key: x, name: X, level: guru}\n", encoding="utf-8")
    with pytest.raises(ConfigInvalid) as exc:
        config.load_master_profile(tmp_path)
    assert "skills.0.level" in str(exc.value)


def _profile(**over):
    base = {
        "contact": {"name": "a", "email": "b", "phone": "c", "location": "d"},
        "work_history": [{"id": "w1", "company": "C", "title": "T", "start": "2020-01",
                          "bullets": [{"id": "b1", "text": "t", "skills": ["sql"]}]}],
        "skills": [{"key": "sql", "name": "SQL", "level": "expert", "evidence": ["b1"]}],
    }
    base.update(over)
    return base


def test_profile_rejects_unknown_evidence():
    data = _profile(skills=[{"key": "sql", "name": "SQL", "level": "expert", "evidence": ["zz"]}])
    with pytest.raises(ValueError, match="unknown bullet"):
        MasterProfile.model_validate(data)


def test_profile_rejects_expert_without_evidence():
    data = _profile(skills=[{"key": "sql", "name": "SQL", "level": "expert", "evidence": ["b1"]},
                            {"key": "go", "name": "Go", "level": "working"}])
    with pytest.raises(ValueError, match="no evidence"):
        MasterProfile.model_validate(data)


def test_profile_rejects_bullet_skill_not_defined():
    data = _profile(skills=[])
    with pytest.raises(ValueError, match="not defined"):
        MasterProfile.model_validate(data)


def test_profile_rejects_duplicate_ids():
    data = _profile()
    data["work_history"].append(dict(data["work_history"][0]))
    with pytest.raises(ValueError, match="duplicate"):
        MasterProfile.model_validate(data)


def test_bad_date_rejected():
    data = _profile()
    data["work_history"][0]["start"] = "March 2020"
    with pytest.raises(ValueError, match="YYYY-MM"):
        MasterProfile.model_validate(data)


def test_dotenv_reports_presence_only(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("JH_OPENAI_API_KEY=sk-test-123456789\nJH_ANTHROPIC_API_KEY=\n",
                                   encoding="utf-8")
    monkeypatch.delenv("JH_OPENAI_API_KEY", raising=False)
    present = config.load_dotenv(tmp_path)
    assert present == {"JH_OPENAI_API_KEY": True, "JH_ANTHROPIC_API_KEY": False}
    assert config.api_key_present("openai")
    monkeypatch.delenv("JH_OPENAI_API_KEY")


def test_find_soffice_in_versioned_program_files(tmp_path, monkeypatch):
    from jobhunter import tools

    exe = tmp_path / "LibreOffice 24" / "program" / "soffice.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    monkeypatch.setattr(tools.shutil, "which", lambda name: None)
    monkeypatch.setattr(tools.sys, "platform", "win32")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.delenv("ProgramFiles(x86)", raising=False)
    monkeypatch.delenv("ProgramW6432", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(tools, "_registry_soffice", lambda: [])
    assert tools.find_soffice() == exe


def test_find_soffice_override_and_env(tmp_path, monkeypatch):
    from jobhunter import tools

    exe = tmp_path / "soffice.exe"
    exe.write_text("", encoding="utf-8")
    assert tools.find_soffice(str(exe)) == exe
    monkeypatch.setenv("JH_SOFFICE", str(exe))
    assert tools.find_soffice() == exe
