"""Find external programs (LibreOffice, uv) the same way on Windows and Linux."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

WINDOWS_SOFFICE = [
    Path("C:/Program Files/LibreOffice/program/soffice.exe"),
    Path("C:/Program Files (x86)/LibreOffice/program/soffice.exe"),
]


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
    for path in WINDOWS_SOFFICE + [Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")]:
        if path.exists():
            return path
    return None


def find_uv() -> Path | None:
    found = shutil.which("uv") or shutil.which("uv.exe")
    return Path(found) if found else None
