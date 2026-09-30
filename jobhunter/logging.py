"""Logging setup: one call from the CLI configures everything.

Two sinks:
- console: short human lines (INFO by default, `-v` DEBUG, `-q` WARNING, or `JH_LOG_LEVEL`);
- file: JSON lines at DEBUG in `data/logs/jobhunter-YYYY-MM-DD.jsonl`, one file per day,
  files older than 30 days are deleted. The date is in the file name, so nothing is ever
  renamed (renaming open files fails on Windows).

Every record carries `run_id`, `command` and whatever context is active via `log_context`
(`job_id`, `company`, `adapter`, `stage`). A redaction filter scrubs secrets on all sinks.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import json
import logging
import os
import re
import time
import traceback
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jobhunter import paths

LOGGER_NAME = "jobhunter"
KEEP_DAYS = 30
CONTEXT_KEYS = ("job_id", "company", "adapter", "stage")

_context: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("jh_ctx", default=None)
_run: dict[str, str] = {"run_id": "-", "command": "-"}


def get_logger(name: str = "") -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.{name}" if name else LOGGER_NAME)


def run_id() -> str:
    return _run["run_id"]


def new_run_id() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


# ---------------------------------------------------------------- redaction

_SECRET_PATTERNS = [
    # provider-style keys
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bsk-or-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    # Authorization headers
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/]{8,}=*"),
    # key=value / key: value for sensitive names
    re.compile(
        r"(?i)((?:api[_-]?key|token|secret|password|passwd|pwd|cookie|set-cookie|session[_-]?id"
        r"|authorization)[\"']?\s*[:=]\s*[\"']?)([^\s\"',;}{]+)"
    ),
]


def _env_secret_values() -> list[str]:
    out = []
    for key, value in os.environ.items():
        if value and len(value) >= 8 and re.search(r"KEY|TOKEN|SECRET|PASSWORD|COOKIE", key):
            out.append(value)
    return out


def redact(text: str) -> str:
    if not text:
        return text
    for value in _env_secret_values():
        text = text.replace(value, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: m.group(1) + "[REDACTED]", text)
        else:
            text = pattern.sub("[REDACTED]", text)
    return text


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if re.search(r"(?i)api[_-]?key|token|secret|password|cookie|authorization", str(k)):
                out[k] = "[REDACTED]" if v not in (None, "", False, True) else v
            else:
                out[k] = _redact_obj(v)
        return out
    if isinstance(obj, list | tuple):
        return [_redact_obj(v) for v in obj]
    return obj


class RedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001 - never break logging
            msg = str(record.msg)
        record.msg = redact(msg)
        record.args = ()
        if hasattr(record, "data"):
            record.data = _redact_obj(record.data)
        return True


class FileOnlyFilter(logging.Filter):
    """Records logged with extra={"console": False} go to the file sink only."""

    def filter(self, record: logging.LogRecord) -> bool:
        return getattr(record, "console", True)


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = _run["run_id"]
        record.command = _run["command"]
        ctx = _context.get() or {}
        for key in CONTEXT_KEYS:
            if not hasattr(record, key):
                setattr(record, key, ctx.get(key))
        return True


# ---------------------------------------------------------------- formatters


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": dt.datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "run_id": getattr(record, "run_id", None),
            "command": getattr(record, "command", None),
        }
        for key in CONTEXT_KEYS:
            value = getattr(record, key, None)
            if value is not None:
                entry[key] = value
        data = getattr(record, "data", None)
        if data:
            entry["data"] = data
        if record.exc_info:
            entry["traceback"] = redact("".join(traceback.format_exception(*record.exc_info)))
        return json.dumps(entry, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        prefix = "" if record.levelno == logging.INFO else f"{record.levelname.lower()}: "
        ctx = [f"{k}={getattr(record, k)}" for k in ("job_id", "stage") if getattr(record, k, None)]
        tail = f"  [{' '.join(ctx)}]" if ctx and record.levelno != logging.INFO else ""
        return f"{prefix}{record.getMessage()}{tail}"


class DailyJsonlHandler(logging.Handler):
    """Writes to data/logs/jobhunter-YYYY-MM-DD.jsonl; switches file when the day changes."""

    def __init__(self, directory: Path, keep_days: int = KEEP_DAYS) -> None:
        super().__init__(level=logging.DEBUG)
        self.directory = Path(directory)
        self.keep_days = keep_days
        self._day: str | None = None
        self._fh = None

    def current_path(self) -> Path:
        return self.directory / f"jobhunter-{dt.date.today().isoformat()}.jsonl"

    def _ensure(self) -> None:
        day = dt.date.today().isoformat()
        if day != self._day or self._fh is None:
            if self._fh:
                self._fh.close()
            self.directory.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.current_path(), "a", encoding="utf-8")  # noqa: SIM115
            self._day = day
            prune_old_logs(self.directory, self.keep_days)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._ensure()
            assert self._fh is not None
            self._fh.write(self.format(record) + "\n")
            self._fh.flush()
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None
        super().close()


def prune_old_logs(directory: Path, keep_days: int = KEEP_DAYS) -> list[Path]:
    cutoff = dt.date.today() - dt.timedelta(days=keep_days)
    removed = []
    for path in Path(directory).glob("jobhunter-*.jsonl"):
        try:
            day = dt.date.fromisoformat(path.stem.removeprefix("jobhunter-"))
        except ValueError:
            continue
        if day < cutoff:
            path.unlink(missing_ok=True)
            removed.append(path)
    return removed


# ---------------------------------------------------------------- setup


def resolve_level(verbose: bool = False, quiet: bool = False) -> int:
    if verbose:
        return logging.DEBUG
    if quiet:
        return logging.WARNING
    env = os.environ.get("JH_LOG_LEVEL", "").upper()
    if env in ("DEBUG", "INFO", "WARNING", "ERROR"):
        return getattr(logging, env)
    return logging.INFO


def setup_logging(
    command: str = "-",
    verbose: bool = False,
    quiet: bool = False,
    log_dir: Path | None = None,
    console: bool = True,
) -> str:
    """Configure the `jobhunter` logger. Safe to call more than once (tests do)."""
    _run["run_id"] = new_run_id()
    _run["command"] = command
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    file_handler = DailyJsonlHandler(log_dir or paths.logs_dir())
    file_handler.setFormatter(JsonFormatter())
    file_handler.addFilter(ContextFilter())
    file_handler.addFilter(RedactionFilter())
    logger.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(resolve_level(verbose, quiet))
        console_handler.setFormatter(ConsoleFormatter())
        console_handler.addFilter(FileOnlyFilter())
        console_handler.addFilter(ContextFilter())
        console_handler.addFilter(RedactionFilter())
        logger.addHandler(console_handler)
    return _run["run_id"]


def current_log_file() -> Path | None:
    for handler in logging.getLogger(LOGGER_NAME).handlers:
        if isinstance(handler, DailyJsonlHandler):
            return handler.current_path()
    return None


@contextlib.contextmanager
def log_context(**kwargs: Any) -> Iterator[None]:
    """Attach job_id / company / adapter / stage to every log line inside the block."""
    merged = {**(_context.get() or {}), **{k: v for k, v in kwargs.items() if v is not None}}
    token = _context.set(merged)
    try:
        yield
    finally:
        _context.reset(token)


class StageOutcome:
    """Mutable holder so the body of `stage()` can set outcome and details."""

    def __init__(self) -> None:
        self.outcome = "ok"
        self.detail: dict[str, Any] = {}

    def set(self, outcome: str, **detail: Any) -> None:
        self.outcome = outcome
        self.detail.update(detail)


@contextlib.contextmanager
def stage(name: str, conn: Any = None, job_id: int | None = None, **ctx: Any) -> Iterator[StageOutcome]:
    """Log start/end/duration/outcome of a pipeline stage and write an `events` row."""
    log = get_logger(name)
    result = StageOutcome()
    start = time.perf_counter()
    with log_context(stage=name, job_id=job_id, **ctx):
        log.debug("%s start", name)
        try:
            yield result
        except Exception as exc:
            result.outcome = "error"
            result.detail["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000)
            data = {"duration_ms": duration_ms, "outcome": result.outcome, **result.detail}
            log.info(
                "%s %s (%d ms)%s",
                name,
                result.outcome,
                duration_ms,
                f": {result.detail.get('reason')}" if result.detail.get("reason") else "",
                extra={"data": data},
            )
            if conn is not None:
                from jobhunter.db import record_event

                record_event(conn, stage=name, job_id=job_id, kind="stage", outcome=result.outcome,
                             detail=data)


# ---------------------------------------------------------------- reading logs


def iter_log_entries(log_dir: Path | None = None) -> Iterator[dict[str, Any]]:
    directory = log_dir or paths.logs_dir()
    for path in sorted(Path(directory).glob("jobhunter-*.jsonl")):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def format_entry(entry: dict[str, Any]) -> str:
    ctx = " ".join(f"{k}={entry[k]}" for k in CONTEXT_KEYS if entry.get(k) is not None)
    line = f"{entry.get('ts', '')} {entry.get('level', ''):7} [{entry.get('run_id', '')}] "
    line += f"{entry.get('command', '')}: {entry.get('msg', '')}"
    if ctx:
        line += f"  ({ctx})"
    if entry.get("data"):
        line += "\n    " + json.dumps(entry["data"], default=str, ensure_ascii=False)
    if entry.get("traceback"):
        line += "\n" + "\n".join("    " + t for t in entry["traceback"].rstrip().splitlines())
    return line
