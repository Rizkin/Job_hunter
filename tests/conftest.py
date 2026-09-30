from __future__ import annotations

import shutil
import socket
import threading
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


_ALLOWED_LOCAL_PORTS: set[int] = set()
_real_socketpair = socket.socketpair
_in_socketpair = threading.local()


def _guard_socketpair(*args, **kwargs):
    """Windows builds socketpair() from a loopback TCP connect (asyncio's self-pipe, used
    by Playwright). It never leaves the machine, so it is allowed."""
    _in_socketpair.active = True
    try:
        return _real_socketpair(*args, **kwargs)
    finally:
        _in_socketpair.active = False


def _is_local(address) -> bool:
    """Only AF_UNIX sockets and loopback ports a test explicitly opened are allowed."""
    if isinstance(address, str):  # AF_UNIX
        return True
    if isinstance(address, tuple) and address[0] in ("127.0.0.1", "localhost", "::1"):
        return address[1] in _ALLOWED_LOCAL_PORTS or getattr(_in_socketpair, "active", False)
    return False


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


@pytest.fixture
def allow_local_port():
    """Opt in to connecting to one loopback port (e.g. a local test server)."""
    added: list[int] = []

    def allow(port: int) -> None:
        _ALLOWED_LOCAL_PORTS.add(port)
        added.append(port)

    yield allow
    for port in added:
        _ALLOWED_LOCAL_PORTS.discard(port)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
                "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(socket.socket, "connect", _guard_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _guard_connect_ex)
    monkeypatch.setattr(socket, "create_connection", _guard_create_connection)
    monkeypatch.setattr(socket, "socketpair", _guard_socketpair)
    yield


def _chromium_override() -> str | None:
    """Use the machine's Chromium when Playwright's pinned build isn't installed."""
    import os

    if os.environ.get("JH_CHROMIUM_PATH"):
        return os.environ["JH_CHROMIUM_PATH"]
    candidate = Path("/opt/pw-browsers/chromium")
    return str(candidate) if candidate.exists() else None


CHROMIUM = _chromium_override()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for key in ("JH_HOME", "JH_LLM_FAKE", "JH_LOG_LEVEL", "JH_LOG_LLM_BODIES", "JH_SOFFICE",
                "JH_OPENROUTER_API_KEY", "JH_ANTHROPIC_API_KEY", "JH_OPENAI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    if CHROMIUM:
        monkeypatch.setenv("JH_CHROMIUM_PATH", CHROMIUM)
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


@pytest.fixture
def ctx(persona_home, monkeypatch):
    """Pipeline context for the fake persona; PDF conversion replaced by a text PDF."""
    import jobhunter.tailor.pipeline as pipeline
    from jobhunter.context import load_ctx
    from tests.pdfhelper import fake_to_pdf

    monkeypatch.setattr(pipeline, "to_pdf", fake_to_pdf)
    c = load_ctx()
    yield c
    c.conn.close()


_BROWSER_OK: bool | None = None


def _browser_available() -> bool:
    global _BROWSER_OK
    if _BROWSER_OK is None:
        import os

        override = os.environ.get("JH_CHROMIUM_PATH") or CHROMIUM
        if override:
            _BROWSER_OK = Path(override).exists()
        else:
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as p:
                    _BROWSER_OK = Path(p.chromium.executable_path).exists()
            except Exception:  # noqa: BLE001
                _BROWSER_OK = False
    return _BROWSER_OK


@pytest.fixture(autouse=True)
def _skip_browser_tests_without_chromium(request, no_network):
    if request.node.get_closest_marker("browser") and not _browser_available():
        pytest.skip("Chromium for Playwright not installed: uv run playwright install chromium")
