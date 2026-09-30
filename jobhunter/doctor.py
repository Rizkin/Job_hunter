"""`jh doctor`: check the machine and the user's files, with a fix hint for each problem."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from jobhunter import db, paths
from jobhunter.config import (
    FILES,
    ConfigInvalid,
    ConfigMissing,
    api_key_env,
    api_key_present,
    copy_hint,
    load_dotenv,
    load_file,
    load_settings,
)
from jobhunter.llm import budget_status, fake_mode
from jobhunter.models import PROVIDERS, todo_paths
from jobhunter.tools import find_soffice, find_uv

OK, WARN, FAIL = "ok", "warn", "fail"


@dataclass
class Check:
    name: str
    status: str
    detail: str
    hint: str = ""


def check_python() -> Check:
    v = sys.version_info
    ok = v >= (3, 11)
    return Check("python", OK if ok else FAIL, f"{v.major}.{v.minor}.{v.micro}",
                 "" if ok else "Install Python 3.11+ (uv python install 3.12)")


def check_uv() -> Check:
    uv = find_uv()
    return Check("uv", OK if uv else WARN, str(uv) if uv else "not on PATH",
                 "" if uv else "PowerShell: irm https://astral.sh/uv/install.ps1 | iex")


def check_libreoffice(override: str | None) -> Check:
    path = find_soffice(override)
    if path:
        return Check("libreoffice", OK, str(path))
    return Check("libreoffice", WARN, "soffice not found (needed for PDF resumes)",
                 "Install LibreOffice (winget install TheDocumentFoundation.LibreOffice) or set"
                 " libreoffice_path in config/settings.yaml")


def check_playwright(probe: bool = True) -> Check:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return Check("playwright", FAIL, "python package missing", "uv sync")
    if not probe:
        return Check("playwright", OK, "package installed (browser not probed)")
    try:
        import os

        from playwright.sync_api import sync_playwright

        override = os.environ.get("JH_CHROMIUM_PATH")
        if override:
            ok = Path(override).exists()
            return Check("playwright", OK if ok else WARN, f"JH_CHROMIUM_PATH={override}"
                         + ("" if ok else " (missing)"))
        with sync_playwright() as p:
            exe = Path(p.chromium.executable_path)
        if exe.exists():
            return Check("playwright", OK, f"chromium at {exe}")
        return Check("playwright", WARN, "chromium browser not installed",
                     "uv run playwright install chromium")
    except Exception as exc:  # noqa: BLE001
        return Check("playwright", WARN, f"could not start: {exc}",
                     "uv run playwright install chromium")


def check_db() -> Check:
    path = paths.db_path()
    if not path.exists():
        return Check("database", WARN, f"{paths.rel(path)} not created yet", "uv run jh db migrate")
    conn = db.connect(path, migrate_now=False)
    try:
        pending = db.pending_migrations(conn)
    finally:
        conn.close()
    if pending:
        return Check("database", WARN, f"pending migrations: {', '.join(pending)}",
                     "uv run jh db migrate")
    return Check("database", OK, f"{paths.rel(path)} up to date")


def check_files(home: Path) -> list[Check]:
    out = []
    for name, spec in FILES.items():
        path = home / spec.rel
        if not path.exists():
            status = FAIL if spec.required else WARN
            out.append(Check(spec.rel, status, "missing" + ("" if spec.required else " (optional)"),
                             copy_hint(spec)))
            continue
        try:
            model = load_file(name, home)
        except (ConfigInvalid, ConfigMissing) as exc:
            out.append(Check(spec.rel, FAIL, "invalid", str(exc)))
            continue
        todos = todo_paths(model)
        if todos:
            shown = ", ".join(todos[:5]) + (" ..." if len(todos) > 5 else "")
            out.append(Check(spec.rel, WARN, f"{len(todos)} TODO left: {shown}",
                             f"edit {spec.rel}"))
        else:
            out.append(Check(spec.rel, OK, "valid"))
    resume = home / "profile" / "base_resume.docx"
    out.append(Check("profile/base_resume.docx", OK if resume.exists() else WARN,
                     "present" if resume.exists() else "missing (needed for tailoring)",
                     "" if resume.exists() else "save your resume as profile/base_resume.docx"))
    return out


def check_keys_and_budget(home: Path) -> list[Check]:
    out = []
    load_dotenv(home)
    env_exists = (home / ".env").exists()
    if not env_exists:
        out.append(Check(".env", WARN, "missing",
                         "PowerShell: Copy-Item .env.example .env   (then paste your keys)"))
    try:
        settings = load_settings(home)
    except (ConfigMissing, ConfigInvalid):
        settings = None
    used = {m.provider for m in settings.models.values()} if settings else set(PROVIDERS)
    for provider in PROVIDERS:
        present = api_key_present(provider)
        needed = provider in used
        status = OK if present or not needed else WARN
        out.append(Check(f"key {provider}", status,
                         f"key present: {'yes' if present else 'no'}"
                         + ("" if needed else " (not used by settings)"),
                         "" if present or not needed else f"add {api_key_env(provider)}=... to .env"))
    if settings:
        for task, choice in settings.models.items():
            if choice.model.strip().upper() == "REPLACE":
                out.append(Check(f"model {task}", WARN, "placeholder model id",
                                 f"set models.{task}.model in config/settings.yaml"))
        tailor, critic = settings.models.get("tailor"), settings.models.get("critic")
        if tailor and critic and tailor.provider == critic.provider:
            out.append(Check("critic provider", FAIL, "tailor and critic use the same provider",
                             "set models.critic.provider to a different provider"))
        if paths.db_path().exists():
            conn = db.connect()
            try:
                for row in budget_status(conn, settings):
                    if row["cap"] is None:
                        continue
                    status = OK if row["remaining"] > 0.05 else WARN
                    out.append(Check(f"budget {row['provider']}", status,
                                     f"${row['spent']:.4f} of ${row['cap']:.2f} used,"
                                     f" ${row['remaining']:.4f} left"))
            finally:
                conn.close()
    out.append(Check("offline mode", OK, "JH_LLM_FAKE=1 (no API spend)" if fake_mode()
                     else "off (real API calls)"))
    return out


def run_checks(probe_browser: bool = True) -> list[Check]:
    home = paths.home()
    settings_override = None
    try:
        settings_override = load_settings(home).libreoffice_path
    except (ConfigMissing, ConfigInvalid):
        pass
    checks = [check_python(), check_uv(), check_libreoffice(settings_override),
              check_playwright(probe_browser), check_db()]
    checks += check_files(home)
    checks += check_keys_and_budget(home)
    return checks
