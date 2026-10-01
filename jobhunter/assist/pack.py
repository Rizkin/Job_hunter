"""`jh pack`: one folder per ready job with everything for applying by hand, and an index.

For each job: `output/<id>-<company>/APPLY.html` (posting link, portal search links, the
tailored resume, your answers to copy, drafted answers, skills not to claim, the JD) next to
the resume files the tailor wrote. `output/index.html` lists every ready job. Nothing is
fetched or automated: the links open in your own browser.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jobhunter import paths
from jobhunter.assist import answer_sheet
from jobhunter.assist.links import city_of, search_links
from jobhunter.config import JHError
from jobhunter.models import Answers, Companies
from jobhunter.tailor.pipeline import slug
from jobhunter.ui.web import CSS, esc


@dataclass
class PackResult:
    index: Path
    packs: list[Path] = field(default_factory=list)


def pack_dir(job: sqlite3.Row) -> Path:
    return paths.output_dir() / f"{job['id']}-{slug(job['company'])}"


def _rel(target: str | None, base: Path) -> str | None:
    """Link from `base` (a folder) to a file; falls back to a file:// URI across drives."""
    if not target:
        return None
    try:
        return Path(os.path.relpath(target, base)).as_posix()
    except ValueError:
        return Path(target).resolve().as_uri()


def _latest_score(conn: sqlite3.Connection, job_id: int) -> float | None:
    row = conn.execute("SELECT score FROM fit_scores WHERE job_id=? AND score IS NOT NULL"
                       " ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
    return None if row is None else float(row[0])


def _fmt(value: Any) -> str:
    """36.0 -> '36' (an answer you paste into a form), everything else as text."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _copy(text: str) -> str:
    return (f'<button type="button" data-t="{esc(text)}"'
            ' onclick="navigator.clipboard.writeText(this.dataset.t)">Copy</button>')


def _careers(companies: Companies | None, job: sqlite3.Row) -> str | None:
    for c in (companies.companies if companies else []):
        if c.careers_url and (c.name.lower() == job["company"].lower()
                              or (job["ats_board"] and c.board == job["ats_board"])):
            return c.careers_url
    return None


def render_job(conn: sqlite3.Connection, job: sqlite3.Row, answers: Answers,
               companies: Companies | None, folder: Path) -> str:
    version = conn.execute("SELECT * FROM resume_versions WHERE job_id=? AND verified=1"
                           " ORDER BY id DESC LIMIT 1", (job["id"],)).fetchone()
    posting = job["apply_url"] or job["canonical_url"]
    links = [("Posting", posting), ("Company careers page", _careers(companies, job))]
    links += list(search_links(job["title"], job["company"], city_of(job["location"])).items())
    link_html = "".join(f'<li><a href="{esc(url)}" target="_blank" rel="noopener">{esc(name)}</a>'
                        "</li>" for name, url in links if url)
    parts = [f"<h1>{esc(job['title'])} <span class=muted>at {esc(job['company'])}</span></h1>",
             f"<p class=muted>{esc(job['location'] or '')} &middot; job {job['id']}"
             f" &middot; status {esc(job['status'])}"
             + (f" &middot; fit score {_latest_score(conn, job['id']):.2f}"
                if _latest_score(conn, job["id"]) is not None else "") + "</p>",
             f"<div class=card><h2>Open</h2><ul>{link_html}</ul>"
             "<p class=muted>Search links open in your own browser; nothing here is fetched"
             " or automated.</p></div>"]
    if version is not None:
        pdf, docx = _rel(version["pdf_path"], folder), _rel(version["path"], folder)
        parts.append(
            "<div class=card><h2>Tailored resume</h2><ul>"
            + (f'<li><a href="{esc(pdf)}">PDF</a></li>' if pdf else "")
            + (f'<li><a href="{esc(docx)}">DOCX</a></li>' if docx else "")
            + f"</ul><p class=muted>version {version['id']}, sha256"
              f" {esc((version['sha256'] or '')[:16])}</p></div>")
    sheet = answer_sheet(answers)
    rows = "".join(f"<tr><td>{esc(k)}</td><td>{esc(_fmt(v))}</td><td>{_copy(_fmt(v))}</td></tr>"
                   for k, v in sheet.items())
    parts.append(f"<div class=card><h2>Your answers</h2><table>{rows}</table></div>")
    drafted = conn.execute("SELECT * FROM drafted_answers WHERE job_id=? ORDER BY id",
                           (job["id"],)).fetchall()
    if drafted:
        rows = "".join(f"<tr><td>{esc(d['label'])}</td><td>{esc(d['answer'])}</td>"
                       f"<td>{d['confidence']:.2f}</td><td>{_copy(d['answer'])}</td></tr>"
                       for d in drafted)
        parts.append("<div class=card><h2>Drafted answers</h2><p class=muted>Written from your"
                     " profile facts and fact-checked; read them before pasting.</p><table>"
                     "<tr><th>question</th><th>answer</th><th>confidence</th><th></th></tr>"
                     f"{rows}</table></div>")
    gaps: dict[str, Any] = json.loads(job["gaps_json"] or "{}")
    if gaps.get("missing") or gaps.get("equivalent"):
        featured = ", ".join(f"{k} -> {v}" for k, v in (gaps.get("equivalent") or {}).items())
        parts.append("<div class=card><h2>Don't claim these</h2><p class=bad>"
                     f"{esc(', '.join(gaps.get('missing') or []) or 'none')}</p>"
                     + (f"<p class=muted>Close equivalents you have instead: {esc(featured)}</p>"
                        if featured else "") + "</div>")
    parts.append(f"<div class=card><h2>Job description</h2><pre>{esc(job['description'] or '')}"
                 "</pre></div>")
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport"
            f" content='width=device-width,initial-scale=1'><title>Apply: {esc(job['title'])} -"
            f" {esc(job['company'])}</title><style>{CSS}</style></head><body><main>"
            f'<p><a href="../index.html">All ready jobs</a></p>{"".join(parts)}</main></body></html>')


def render_index(conn: sqlite3.Connection, jobs: list[sqlite3.Row]) -> str:
    base = paths.output_dir()
    rows = []
    for job in jobs:
        score = _latest_score(conn, job["id"])
        app = conn.execute("SELECT mode, status FROM applications WHERE job_id=? ORDER BY id"
                           " DESC LIMIT 1", (job["id"],)).fetchone()
        pack = _rel(str(pack_dir(job) / "APPLY.html"), base)
        posting = job["apply_url"] or job["canonical_url"]
        rows.append(
            f"<tr><td>{job['id']}</td><td>{esc(job['company'])}</td><td>{esc(job['title'])}</td>"
            f"<td>{esc(job['location'] or '')}</td>"
            f"<td>{'-' if score is None else f'{score:.2f}'}</td><td>{esc(job['status'])}"
            + (f" <span class=muted>({esc(app['mode'])}: {esc(app['status'])})</span>"
               if app else "") + "</td>"
            f'<td><a href="{esc(pack)}">pack</a>'
            + (f' &middot; <a href="{esc(posting)}" target="_blank" rel="noopener">posting</a>'
               if posting else "") + "</td></tr>")
    body = ("<table><tr><th>id</th><th>company</th><th>title</th><th>location</th><th>fit</th>"
            "<th>status</th><th>open</th></tr>"
            + ("".join(rows) or "<tr><td colspan=7 class=muted>no ready jobs yet</td></tr>")
            + "</table>")
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport"
            f" content='width=device-width,initial-scale=1'><title>Ready to apply</title>"
            f"<style>{CSS}</style></head><body><main><h1>Ready to apply ({len(jobs)})</h1>"
            f"{body}</main></body></html>")


def build_pack(conn: sqlite3.Connection, answers: Answers, *, job_id: int | None = None,
               companies: Companies | None = None) -> PackResult:
    """Write the apply pages for every `ready` job (or one job with a verified resume) and the
    index of all ready jobs."""
    if job_id is not None:
        job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if job is None:
            raise JHError(f"no job {job_id}")
        if conn.execute("SELECT 1 FROM resume_versions WHERE job_id=? AND verified=1",
                        (job_id,)).fetchone() is None:
            raise JHError(f"job {job_id} has no verified resume (run: uv run jh tailor --job"
                          f" {job_id})")
        targets = [job]
    else:
        targets = conn.execute("SELECT * FROM jobs WHERE status='ready' ORDER BY id").fetchall()
    result = PackResult(index=paths.output_dir() / "index.html")
    for job in targets:
        folder = pack_dir(job)
        folder.mkdir(parents=True, exist_ok=True)
        page = folder / "APPLY.html"
        page.write_text(render_job(conn, job, answers, companies, folder), encoding="utf-8")
        result.packs.append(page)
    ready = conn.execute("SELECT * FROM jobs WHERE status='ready' ORDER BY id").fetchall()
    result.index.parent.mkdir(parents=True, exist_ok=True)
    result.index.write_text(render_index(conn, ready), encoding="utf-8")
    return result
