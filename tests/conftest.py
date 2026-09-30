from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest

from jobhunter import logging as jhlog

PERSONA = Path(__file__).parent / "fixtures" / "persona"
REPO = Path(__file__).resolve().parents[1]

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_create_connection = socket.create_connection


class NetworkBlocked(RuntimeError):
    pass


def _is_local(address) -> bool:
    if isinstance(address, str):  # AF_UNIX
        return True
    host = address[0] if isinstance(address, tuple) else address
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def _guard_connect(self, address):
    if not _is_local(address):
        raise NetworkBlocked(f"tests may not open network connections (tried {address!r})")
    return _real_connect(self, address)


def _guard_connect_ex(self, address):
    if not _is_local(address):
        raise NetworkBlocked(f"tests may not open network connections (tried {address!r})")
    return _real_connect_ex(self, address)


def _guard_create_connection(address, *args, **kwargs):
    if not _is_local(address):
        raise NetworkBlocked(f"tests may not open network connections (tried {address!r})")
    return _real_create_connection(address, *args, **kwargs)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _guard_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guard_connect_ex)
    monkeypatch.setattr(socket, "create_connection", _guard_create_connection)
    yield


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for key in ("JH_HOME", "JH_LLM_FAKE", "JH_LOG_LEVEL", "JH_LOG_LLM_BODIES", "JH_SOFFICE",
                "JH_OPENROUTER_API_KEY", "JH_ANTHROPIC_API_KEY", "JH_OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    empty = tmp_path / "empty-home"
    empty.mkdir()
    monkeypatch.setenv("JH_HOME", str(empty))
    yield


@pytest.fixture
def persona_home(tmp_path, monkeypatch) -> Path:
    """A job-hunter home folder populated with the fake persona. Offline LLM mode on."""
    from tests.fixtures.persona.make_resume import build_base_resume

    home = tmp_path / "home"
    (home / "profile").mkdir(parents=True)
    (home / "config").mkdir(parents=True)
    for name in ("master_profile", "constraints", "answers", "skill_catalog"):
        shutil.copy(PERSONA / f"{name}.yaml", home / "profile" / f"{name}.yaml")
    for name in ("settings", "companies"):
        shutil.copy(PERSONA / f"{name}.yaml", home / "config" / f"{name}.yaml")
    build_base_resume(home / "profile" / "base_resume.docx")
    monkeypatch.setenv("JH_HOME", str(home))
    monkeypatch.setenv("JH_LLM_FAKE", "1")
    jhlog.setup_logging("test", console=False)
    return home


@pytest.fixture
def conn(persona_home):
    from jobhunter import db

    c = db.connect()
    yield c
    c.close()
