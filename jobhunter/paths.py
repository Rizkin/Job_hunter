"""Where things live. Everything is relative to the job-hunter home folder.

The home folder is `JH_HOME` if set, else the nearest parent of the current
directory that looks like this repo (has `config/settings.example.yaml`), else
the current directory. Only `pathlib` is used so Windows and Linux behave the same.
"""

from __future__ import annotations

import os
from pathlib import Path


def home() -> Path:
    env = os.environ.get("JH_HOME")
    if env:
        return Path(env).expanduser().resolve()
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "config" / "settings.example.yaml").exists():
            return candidate
    return cwd


def data_dir() -> Path:
    return home() / "data"


def db_path() -> Path:
    return data_dir() / "jobhunter.sqlite"


def logs_dir() -> Path:
    return data_dir() / "logs"


def artifacts_dir() -> Path:
    return data_dir() / "artifacts"


def output_dir() -> Path:
    return home() / "output"


def reports_dir() -> Path:
    return home() / "reports"


def rel(path: Path) -> str:
    """Path relative to home for display, falling back to the absolute path."""
    try:
        return str(Path(path).resolve().relative_to(home()))
    except ValueError:
        return str(path)
