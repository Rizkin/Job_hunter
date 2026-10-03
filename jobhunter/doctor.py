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
    from jobhunter.discover.apis import key_present

    found = [api for api in ("adzuna", "serpapi", "jsearch", "apify") if key_present(api)]
    out.append(Check("discovery APIs", OK if found else WARN,
                     f"keys present: {', '.join(found) if found else 'none'}",
                     "" if found else "optional: add JH_ADZUNA_APP_ID/JH_ADZUNA_APP_KEY,"
                     " JH_SERPAPI_KEY, JH_JSEARCH_API_KEY or JH_APIFY_TOKEN to .env"
                     " (DISCOVERY-PLAN.md section 4)"))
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


RUNTIME_SEATS = ("scout", "screener", "tailor", "critic", "answers")
BUILD_SEATS = ("owner", "resume", "reviewer")


def vendor_of(model: str) -> str:
    """Model vendor from a Pi model id: 'openrouter/deepseek/deepseek-v4-pro' -> 'deepseek',
    'anthropic/claude-x' -> 'anthropic', 'openai/gpt-x' -> 'openai'."""
    parts = model.strip().lower().split("/")
    if parts[0] == "openrouter" and len(parts) > 1:
        parts = parts[1:]
    return parts[0]


def check_rig(home: Path) -> list[Check]:
    """The OpenRig team in rig.yaml: all five runtime seats, real model ids, and the tailor
    and critic on models from different vendors. No rig.yaml: nothing to check."""
    import yaml

    path = home / "rig.yaml"
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return [Check("rig.yaml", FAIL, f"not valid YAML: {exc}", "fix the YAML syntax")]
    seats: dict[str, str] = {}
    for pod in data.get("pods") or [] if isinstance(data, dict) else []:
        for member in (pod.get("members") or []) if isinstance(pod, dict) else []:
            if isinstance(member, dict) and member.get("id"):
                seats[str(member["id"])] = str(member.get("model") or "")
    present = [s for s in RUNTIME_SEATS if s in seats]
    if not present:
        if any(s in seats for s in BUILD_SEATS):
            return [Check("rig.yaml", WARN, "is the old build team (Phase 2 replaces it)",
                          "see OPENRIG-RUNTIME.md")]
        return [Check("rig.yaml", WARN, "has no runtime seats", "see OPENRIG-RUNTIME.md")]
    out: list[Check] = []
    missing = [s for s in RUNTIME_SEATS if s not in seats]
    out.append(Check("rig seats", FAIL if missing else OK,
                     f"missing: {', '.join(missing)}" if missing else ", ".join(RUNTIME_SEATS),
                     "add the missing seats to rig.yaml (see OPENRIG-RUNTIME.md)" if missing
                     else ""))
    placeholders = [s for s in present if not seats[s] or "REPLACE" in seats[s].upper()]
    out.append(Check("rig models", WARN if placeholders else OK,
                     f"model not set for: {', '.join(placeholders)}" if placeholders
                     else "all set",
                     "scripts/set-models.sh <scout> <screener> <tailor> <critic> <answers>"
                     if placeholders else ""))
    if "tailor" in seats and "critic" in seats and seats["tailor"] and seats["critic"] \
            and "REPLACE" not in (seats["tailor"] + seats["critic"]).upper():
        t, c = vendor_of(seats["tailor"]), vendor_of(seats["critic"])
        out.append(Check("rig critic vendor", FAIL if t == c else OK,
                         f"tailor and critic are both '{t}'" if t == c
                         else f"tailor '{t}', critic '{c}'",
                         "give the critic a model from another vendor than the tailor"
                         if t == c else ""))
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
    checks += check_rig(home)
    return checks
