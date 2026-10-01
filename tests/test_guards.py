"""Hard-boundary guards (rig/CULTURE.md). Nobody weakens these tests."""

from __future__ import annotations

import ast
import re
import socket
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[1] / "jobhunter"

BANNED_PACKAGES = {
    "twocaptcha", "anticaptchaofficial", "capsolver", "playwright_stealth",
    "undetected_chromedriver", "selenium_stealth", "python_anticaptcha", "deathbycaptcha",
    "capmonster_python", "fake_useragent", "puppeteer_stealth",
}
PORTAL_DOMAINS = ["linkedin.com", "naukri.com", "indeed.", "instahyre.com", "foundit.in",
                  "wellfound.com"]
PORTAL_ALLOWED = [PKG / "discover" / "email_alerts", PKG / "assist"]


def _py_files() -> list[Path]:
    return sorted(PKG.rglob("*.py"))


def test_package_exists():
    assert _py_files(), "jobhunter/ has no python files"


@pytest.mark.parametrize("path", _py_files(), ids=lambda p: str(p.relative_to(PKG)))
def test_no_captcha_or_stealth_imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        elif isinstance(node, ast.Call) and getattr(node.func, "id", "") == "__import__":
            names = [a.value for a in node.args if isinstance(a, ast.Constant)
                     and isinstance(a.value, str)]
        for name in names:
            root = name.split(".")[0].lower()
            assert root not in BANNED_PACKAGES, f"{path}: imports banned package {name}"
    text = path.read_text(encoding="utf-8").lower()
    for pkg in BANNED_PACKAGES:
        assert f"import {pkg}" not in text and f"importlib.import_module(\"{pkg}" not in text


@pytest.mark.parametrize("path", _py_files(), ids=lambda p: str(p.relative_to(PKG)))
def test_portal_domains_only_in_allowed_dirs(path: Path):
    if any(allowed in path.parents for allowed in PORTAL_ALLOWED):
        return
    text = path.read_text(encoding="utf-8").lower()
    for domain in PORTAL_DOMAINS:
        assert domain not in text, (
            f"{path.relative_to(PKG)} mentions portal domain '{domain}'. Portal code lives only in"
            " jobhunter/discover/email_alerts/ and jobhunter/assist/"
        )


def test_no_proxy_rotation_code():
    for path in _py_files():
        text = path.read_text(encoding="utf-8").lower()
        assert not re.search(r"proxy[_ ]?rotat|rotate[_ ]?prox", text), path


def test_network_is_blocked_in_tests():
    with pytest.raises(RuntimeError, match="network"):
        socket.create_connection(("93.184.216.34", 80), timeout=1)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match="network"):
            s.connect(("1.1.1.1", 443))
    finally:
        s.close()


def test_httpx_real_request_is_blocked():
    import httpx

    with pytest.raises(Exception):  # noqa: B017 - any failure is fine, success is not
        httpx.get("https://example.com", timeout=2)
    with pytest.raises(Exception):  # noqa: B017 - even through a proxy on localhost
        httpx.get("https://example.com", timeout=2, proxy="http://127.0.0.1:3128")


def test_loopback_blocked_unless_opted_in():
    with pytest.raises(RuntimeError, match="network"):
        socket.create_connection(("127.0.0.1", 9), timeout=1)


def test_conftest_blocks_network_for_every_test():
    conftest = (Path(__file__).parent / "conftest.py").read_text(encoding="utf-8")
    assert "autouse=True" in conftest and "def no_network" in conftest


def test_default_apply_mode_is_dry_run():
    from jobhunter.models import ApplySettings

    assert ApplySettings().default_mode == "dry_run"


def test_windows_style_socketpair_allowed_but_not_other_loopback():
    """Simulate Windows: socketpair() via a loopback TCP connect must work (asyncio needs
    it); a plain loopback connect outside socketpair must still be blocked."""
    a, b = socket.socketpair()
    a.close()
    b.close()
    from tests import conftest

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        conftest._in_socketpair.active = True
        c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        c.connect(("127.0.0.1", port))
        c.close()
    finally:
        conftest._in_socketpair.active = False
    c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(RuntimeError, match="network"):
            c.connect(("127.0.0.1", port))
    finally:
        c.close()
        srv.close()



# ---------------------------------------------------------------- project rules (CLAUDE.md)

REPO = PKG.parent


def test_claude_md_keeps_the_non_negotiable_rules():
    text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    assert "## NON-NEGOTIABLE" in text
    assert "Software development, including code review, tests, docs and PRs: Claude Code." in text
    assert "OpenRig is not used for development." in text
    assert "Running the product: an OpenRig runtime team" in text
    assert "`apply.agent_submit`" in text and "(off by default)" in text
    assert "never on portals" in text
    assert "STOP and get" in text and "user confirmation" in text
    assert "kept for reference only" not in text
    assert "only for software engineering and document updates" in text


def test_readme_openrig_is_not_marked_reference_only():
    text = (REPO / "README-OPENRIG.md").read_text(encoding="utf-8")
    assert "kept for reference" not in text


def test_project_md_definition_of_done_is_claude_code_review():
    text = (REPO / "PROJECT.md").read_text(encoding="utf-8")
    assert "All milestones pass review in Claude Code" in text


def test_runtime_design_names_the_five_seats():
    text = (REPO / "OPENRIG-RUNTIME.md").read_text(encoding="utf-8")
    for seat in ("scout", "screener", "tailor", "critic", "answers"):
        assert f"| {seat} |" in text
