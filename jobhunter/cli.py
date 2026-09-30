"""`jh` command line. Thin: parses options, sets up logging, calls into modules."""

from __future__ import annotations

import os
import sys
import time

import click
import typer

from jobhunter import db, paths
from jobhunter import logging as jhlog
from jobhunter.config import JHError, load_dotenv, load_settings

app = typer.Typer(
    help="job-hunter: discover, score, tailor, apply and track job applications.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    add_completion=False,
)
logs_app = typer.Typer(help="Read the log files.", no_args_is_help=True)
db_app = typer.Typer(help="Database maintenance.", no_args_is_help=True)
config_app = typer.Typer(help="Validate your profile and config files.", no_args_is_help=True)
app.add_typer(logs_app, name="logs")
app.add_typer(db_app, name="db")
app.add_typer(config_app, name="config")

log = jhlog.get_logger("cli")


def echo(text: str = "") -> None:
    typer.echo(text)


@app.callback()
def main_callback(
    ctx: typer.Context,
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Debug output on the console."),
    quiet: bool = typer.Option(False, "-q", "--quiet", help="Warnings and errors only."),
    fake_llm: bool = typer.Option(False, "--fake-llm", help="Offline mode: canned LLM replies."),
) -> None:
    if fake_llm:
        os.environ["JH_LLM_FAKE"] = "1"
    command = " ".join(a for a in sys.argv[1:] if not a.startswith("-"))[:80] or (
        ctx.invoked_subcommand or "-"
    )
    jhlog.setup_logging(command=command, verbose=verbose, quiet=quiet)
    load_dotenv()
    log.debug("start", extra={"data": {"argv": sys.argv[1:], "home": str(paths.home()),
                                       "fake_llm": os.environ.get("JH_LLM_FAKE") == "1"}})


def open_db():
    return db.connect()


# ---------------------------------------------------------------- M0 commands


@app.command()
def doctor(
    no_browser: bool = typer.Option(False, "--no-browser", help="Skip the Playwright probe."),
) -> None:
    """Check Python, uv, LibreOffice, Playwright, DB, your files, API keys and budget."""
    from jobhunter.doctor import FAIL, OK, WARN, run_checks

    checks = run_checks(probe_browser=not no_browser)
    marks = {OK: "[ok]  ", WARN: "[warn]", FAIL: "[FAIL]"}
    echo(f"job-hunter doctor  (home: {paths.home()})")
    for c in checks:
        echo(f"{marks[c.status]} {c.name:28} {c.detail}")
        if c.hint and c.status != OK:
            echo(f"       fix: {c.hint}")
    fails = sum(c.status == FAIL for c in checks)
    warns = sum(c.status == WARN for c in checks)
    echo(f"\n{fails} problem(s), {warns} warning(s). Log: {jhlog.current_log_file()}")
    log.info("doctor done", extra={"data": {"fails": fails, "warns": warns}})


@app.command()
def budget() -> None:
    """Show LLM spend, cap, remaining and projected days left per provider."""
    from jobhunter.llm import budget_status

    settings = load_settings()
    conn = open_db()
    echo(f"{'provider':11} {'spent':>9} {'cap':>8} {'left':>9} {'calls':>6} {'$/day':>8}"
         f" {'days left':>10}")
    for r in budget_status(conn, settings):
        cap = "-" if r["cap"] is None else f"${r['cap']:.2f}"
        left = "-" if r["remaining"] is None else f"${r['remaining']:.4f}"
        per_day = "-" if not r["per_day"] else f"${r['per_day']:.4f}"
        days = "-" if r["days_left"] is None else f"{r['days_left']:.1f}"
        echo(f"{r['provider']:11} ${r['spent']:>8.4f} {cap:>8} {left:>9} {r['calls']:>6}"
             f" {per_day:>8} {days:>10}")


@db_app.command("migrate")
def db_migrate() -> None:
    """Create the database or apply pending migrations."""
    conn = db.connect(migrate_now=False)
    applied = db.migrate(conn)
    echo(f"database: {paths.rel(paths.db_path())}")
    echo(f"applied: {', '.join(applied)}" if applied else "already up to date")


@db_app.command("status")
def db_status() -> None:
    """List applied and pending migrations."""
    conn = db.connect(migrate_now=False)
    for name in db.applied_migrations(conn):
        echo(f"applied  {name}")
    for name in db.pending_migrations(conn):
        echo(f"pending  {name}")


@config_app.command("check")
def config_check(
    examples: bool = typer.Option(False, "--examples", help="Validate the *.example.yaml files."),
) -> None:
    """Validate profile/ and config/ files (the real ones, or the examples)."""
    from jobhunter.config import FILES, ConfigInvalid, ConfigMissing, load_file
    from jobhunter.models import todo_paths

    problems = 0
    for name, spec in FILES.items():
        label = spec.example_rel if examples else spec.rel
        try:
            model = load_file(name, example=examples)
        except ConfigMissing as exc:
            if spec.required or examples:
                problems += 1
                echo(f"[FAIL] {label}: {exc}")
            else:
                echo(f"[skip] {label}: optional, not present")
            continue
        except ConfigInvalid as exc:
            problems += 1
            echo(f"[FAIL] {exc}")
            continue
        todos = todo_paths(model)
        echo(f"[ok]   {label}" + (f" ({len(todos)} TODO left)" if todos else ""))
    if problems:
        raise typer.Exit(1)


@logs_app.command("tail")
def logs_tail(
    lines: int = typer.Option(30, "-n", help="How many lines to show."),
    follow: bool = typer.Option(False, "-f", "--follow", help="Keep printing new lines."),
) -> None:
    """Show the last lines of today's log (pretty-printed)."""
    import json

    files = sorted(paths.logs_dir().glob("jobhunter-*.jsonl"))
    if not files:
        echo("no log files yet")
        return
    path = files[-1]
    with open(path, encoding="utf-8") as fh:
        content = fh.readlines()
        for raw in content[-lines:]:
            try:
                echo(jhlog.format_entry(json.loads(raw)))
            except json.JSONDecodeError:
                continue
        if not follow:
            return
        try:
            while True:
                raw = fh.readline()
                if not raw:
                    time.sleep(0.5)
                    continue
                try:
                    echo(jhlog.format_entry(json.loads(raw)))
                except json.JSONDecodeError:
                    continue
        except KeyboardInterrupt:
            return


@logs_app.command("show")
def logs_show(
    run: str | None = typer.Option(None, "--run", help="Run id (printed on errors)."),
    job: int | None = typer.Option(None, "--job", help="Job id."),
    level: str | None = typer.Option(None, "--level", help="Only this level and above."),
) -> None:
    """Pretty-print log lines for one run or one job."""
    if run is None and job is None:
        raise JHError("give --run <id> or --job <id>")
    order = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    min_level = order.index(level.upper()) if level else 0
    count = 0
    for entry in jhlog.iter_log_entries():
        if run and entry.get("run_id") != run:
            continue
        if job is not None and entry.get("job_id") != job:
            continue
        if order.index(entry.get("level", "DEBUG")) < min_level:
            continue
        echo(jhlog.format_entry(entry))
        count += 1
    if not count:
        echo("no matching log lines")


skills_app = typer.Typer(help="Skill bank: the catalog the tailor picks from per JD.",
                         no_args_is_help=True)
app.add_typer(skills_app, name="skills")


@skills_app.command("init")
def skills_init(
    merge: bool = typer.Option(False, "--merge", help="Add new default skills to your existing file."),
) -> None:
    """Create profile/skill_catalog.yaml from the built-in skill bank (160+ skills)."""
    import shutil

    import yaml

    from jobhunter.config import load_catalog
    from jobhunter.skills import default_catalog, default_catalog_text

    target = paths.home() / "profile" / "skill_catalog.yaml"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(default_catalog_text(), encoding="utf-8")
        echo(f"wrote {paths.rel(target)}: set `have:` for every skill you really have")
        return
    if not merge:
        raise JHError(f"{paths.rel(target)} already exists; use --merge to add new default skills")
    mine = load_catalog()
    known = {e.key for _, e in mine.entries()}
    data = mine.model_dump(exclude_none=False)
    added = 0
    for category, entry in default_catalog().entries():
        if entry.key not in known:
            data["catalog"].setdefault(category, []).append(entry.model_dump())
            added += 1
    backup = target.with_suffix(".yaml.bak")
    shutil.copy(target, backup)
    target.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    echo(f"added {added} skills; backup of your old file: {paths.rel(backup)}")


@skills_app.command("list")
def skills_list(
    all_: bool = typer.Option(False, "--all", help="Include catalog skills you don't have."),
) -> None:
    """Show the skills the tailor may use, with level and whether a bullet proves them."""
    from jobhunter.config import load_catalog, load_effective_profile

    profile = load_effective_profile()
    echo(f"{'key':24} {'level':9} source")
    for s in sorted(profile.skills, key=lambda s: (s.attested, s.key)):
        source = "self-attested (skills/summary only)" if s.attested else (
            f"proven by {', '.join(s.evidence)}" if s.evidence else "no evidence")
        echo(f"{s.key:24} {s.level:9} {source}")
    if all_:
        have = {s.key for s in profile.skills}
        from jobhunter.skills import default_catalog

        for catalog in (load_catalog(), default_catalog()):
            for _, e in catalog.entries():
                if e.key not in have:
                    have.add(e.key)
                    echo(f"{e.key:24} {'-':9} not claimed (have: {e.have})")


# ---------------------------------------------------------------- later milestones

from jobhunter import cli_pipeline  # noqa: E402,F401  (registers discovery/fit/tailor/... commands)


def _exc_types() -> tuple[tuple[type, ...], tuple[type, ...], tuple[type, ...]]:
    """Exit / Abort / usage-error classes from click and typer's vendored click (if any)."""
    exits: list[type] = [click.exceptions.Exit, typer.Exit]
    aborts: list[type] = [click.exceptions.Abort, typer.Abort]
    usage: list[type] = [click.ClickException]
    try:
        from typer._click import exceptions as tclick  # typer >= 0.20 vendors click

        exits.append(getattr(tclick, "Exit", typer.Exit))
        aborts.append(getattr(tclick, "Abort", typer.Abort))
        usage.append(tclick.ClickException)
    except ImportError:
        pass
    return tuple(exits), tuple(aborts), tuple(usage)


def main() -> None:
    """Entry point: one clear line on errors, full traceback in the log file."""
    jhlog.setup_logging(command=" ".join(a for a in sys.argv[1:] if not a.startswith("-"))[:80])
    exits, aborts, usage = _exc_types()
    try:
        app(standalone_mode=False)
    except exits as exc:
        sys.exit(getattr(exc, "exit_code", 0))
    except aborts:
        echo("aborted")
        sys.exit(130)
    except usage as exc:
        exc.show()
        sys.exit(getattr(exc, "exit_code", 2))
    except JHError as exc:
        log.error("%s", exc, exc_info=True, extra={"console": False})
        typer.echo(f"error: {exc}", err=True)
        typer.echo(f"  (log: {jhlog.current_log_file()}  run_id: {jhlog.run_id()})", err=True)
        sys.exit(2)
    except Exception as exc:  # noqa: BLE001
        log.critical("unexpected error: %s", exc, exc_info=True, extra={"console": False})
        typer.echo(f"error: {type(exc).__name__}: {jhlog.redact(str(exc))}", err=True)
        typer.echo(f"  full traceback in {jhlog.current_log_file()}  (run_id: {jhlog.run_id()});"
                   f" see: uv run jh logs show --run {jhlog.run_id()}", err=True)
        sys.exit(1)
