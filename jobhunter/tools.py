"""Find external programs (LibreOffice, uv) the same way on Windows and Linux."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _windows_candidates() -> list[Path]:
    """Where Windows installs LibreOffice: Program Files (any 'LibreOffice*' folder, e.g.
    'LibreOffice 24'), per-user installs, and the App Paths registry entry."""
    roots = [os.environ.get("ProgramFiles", "C:/Program Files"),
             os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"),
             os.environ.get("ProgramW6432", ""),
             str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs") if
             os.environ.get("LOCALAPPDATA") else ""]
    out: list[Path] = []
    for root in dict.fromkeys(r for r in roots if r):
        base = Path(root)
        out.append(base / "LibreOffice" / "program" / "soffice.exe")
        if base.exists():
            try:
                out += sorted(base.glob("LibreOffice*/program/soffice.exe"), reverse=True)
            except OSError:
                pass
    out += _registry_soffice()
    return out


def _registry_soffice() -> list[Path]:
    try:
        import winreg  # Windows only
    except ImportError:
        return []
    found = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            key = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
                                       r"\soffice.exe")
            value, _ = winreg.QueryValueEx(key, "")
            winreg.CloseKey(key)
            if value:
                found.append(Path(value.strip('"')))
        except OSError:
            continue
    return found


def find_soffice(override: str | None = None) -> Path | None:
    """LibreOffice binary: settings override, JH_SOFFICE, PATH, then default install folders."""
    for candidate in (override, os.environ.get("JH_SOFFICE")):
        if candidate:
            path = Path(candidate).expanduser()
            return path if path.exists() else None
    for name in ("soffice", "soffice.exe", "libreoffice"):
        found = shutil.which(name)
        if found:
            return Path(found)
    candidates = _windows_candidates() if sys.platform == "win32" else []
    for path in candidates + [Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")]:
        if path.exists():
            return path
    return None


def find_uv() -> Path | None:
    found = shutil.which("uv") or shutil.which("uv.exe")
    return Path(found) if found else None
