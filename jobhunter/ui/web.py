"""Small local review UI (stdlib only, bound to 127.0.0.1).

Pages: dashboard (jobs, applications by channel and resume version, budgets), review queue
(approve / reject / edit tailored resumes), job detail (JD, fit reasons, gaps, resume diff
against the master profile), human queue, applications.

Edits are re-checked by the deterministic verifier and re-rendered as a new resume version;
an edit that fails verification is refused. POSTs need a per-server token.
"""

from __future__ import annotations

import difflib
import html
import json
import re
import secrets
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from jobhunter import db
from jobhunter.llm import budget_status
from jobhunter.logging import get_logger
from jobhunter.ui.report import counts, top_gaps

log = get_logger("ui")
esc = html.escape

CSS = """
:root{--bg:#fafaf9;--fg:#1c1917;--muted:#78716c;--line:#e7e5e4;--card:#fff;--accent:#1d4ed8;
--ok:#15803d;--bad:#b91c1c;--ins:#dcfce7;--del:#fee2e2}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--muted:#a8a29e;--line:#44403c;
--card:#292524;--accent:#93c5fd;--ok:#86efac;--bad:#fca5a5;--ins:#14532d;--del:#7f1d1d}}
body{font:14px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg);margin:0}
header{display:flex;gap:16px;align-items:center;padding:12px 20px;border-bottom:1px solid var(--line)}
header a{color:var(--fg);text-decoration:none;font-weight:500}header b{margin-right:12px}
main{max-width:1100px;margin:0 auto;padding:16px 20px}
table{border-collapse:collapse;width:100%;margin:8px 0 20px}th,td{text-align:left;padding:6px 8px;
border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--muted);font-weight:500}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin:12px 0}
.muted{color:var(--muted)}.ok{color:var(--ok)}.bad{color:var(--bad)}a{color:var(--accent)}
ins{background:var(--ins);text-decoration:none}del{background:var(--del)}
pre{white-space:pre-wrap;background:var(--card);border:1px solid var(--line);padding:12px;border-radius:6px;
max-height:420px;overflow:auto}button{font:inherit;padding:4px 12px;border-radius:6px;border:1px solid
var(--line);background:var(--card);color:var(--fg);cursor:pointer}textarea{width:100%;font:inherit}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.stat{font-size:22px;font-weight:600}
"""


def word_diff(old: str, new: str) -> str:
    a, b = old.split(), new.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes():
        if op == "equal":
            out.append(esc(" ".join(a[i1:i2])))
        if op in ("delete", "replace"):
            out.append(f"<del>{esc(' '.join(a[i1:i2]))}</del>")
        if op in ("insert", "replace"):
            out.append(f"<ins>{esc(' '.join(b[j1:j2]))}</ins>")
    return " ".join(out)


class App:
    def __init__(self, db_path: str | None = None, ctx_loader=None) -> None:
        self.token = secrets.token_urlsafe(24)
        self.db_path = db_path
        self._ctx_loader = ctx_loader

    def conn(self) -> sqlite3.Connection:
        return db.connect(self.db_path)

    def ctx(self, conn):
        from jobhunter.context import load_ctx

        return (self._ctx_loader or load_ctx)(conn=conn)

    # ------------------------------------------------------------ layout
    def page(self, title: str, body: str) -> str:
        nav = "".join(f'<a href="{h}">{t}</a>' for h, t in (
            ("/", "Dashboard"), ("/review", "Review"), ("/queue", "Human queue"),
            ("/applications", "Applications"), ("/jobs", "Jobs")))
        return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport "
                f"content='width=device-width,initial-scale=1'><title>{esc(title)} - job-hunter"
                f"</title><style>{CSS}</style></head><body><header><b>job-hunter</b>{nav}</header>"
                f"<main><h2>{esc(title)}</h2>{body}</main></body></html>")

    def form(self, action: str, label: str, extra: str = "") -> str:
        return (f'<form method=post action="{esc(action)}" style="display:inline">'
                f'<input type=hidden name=token value="{self.token}">{extra}'
                f"<button>{esc(label)}</button></form>")

    # ------------------------------------------------------------ pages
    def dashboard(self) -> str:
        conn = self.conn()
        try:
            c = counts(conn)
            stats = "".join(f'<div class=card><div class=muted>{esc(k)}</div><div class=stat>{v}'
                            f"</div></div>" for k, v in sorted(c["jobs_by_status"].items()))
            stats += (f'<div class=card><div class=muted>human queue</div><div class=stat>'
                      f'{c["human_open"]}</div></div>')
            apps = "".join(f"<tr><td>{esc(r['channel'])}</td><td>{esc(r['mode'])}</td><td>"
                           f"{esc(r['status'])}</td><td>{r['n']}</td></tr>" for r in c["applications"])
            rv = "".join(f"<tr><td>{esc(str(r['cluster']))}</td><td>{r['versions']}</td><td>"
                         f"{r['applications']}</td></tr>" for r in c["by_resume_version"])
            budget = ""
            try:
                from jobhunter.config import load_settings

                for b in budget_status(conn, load_settings()):
                    if b["cap"] is None:
                        continue
                    days = "-" if b["days_left"] is None else f"{b['days_left']:.1f}"
                    budget += (f"<tr><td>{b['provider']}</td><td>${b['spent']:.4f}</td><td>"
                               f"${b['cap']:.2f}</td><td>${b['remaining']:.4f}</td><td>{days}</td></tr>")
            except Exception as exc:  # noqa: BLE001 - settings missing
                budget = f"<tr><td colspan=5 class=muted>{esc(str(exc))}</td></tr>"
            gaps = "".join(f"<li>{esc(g)} ({n})</li>" for g, n in top_gaps(conn))
        finally:
            conn.close()
        return self.page("Dashboard", f"""<div class=grid>{stats}</div>
<h3>Applications by channel</h3><table><tr><th>portal / ats</th><th>mode</th><th>status</th>
<th>count</th></tr>{apps or '<tr><td colspan=4 class=muted>none yet</td></tr>'}</table>
<h3>Resume variants (clusters)</h3><table><tr><th>cluster</th><th>versions</th>
<th>applications</th></tr>{rv or '<tr><td colspan=3 class=muted>none yet</td></tr>'}</table>
<h3>Budgets</h3><table><tr><th>provider</th><th>spent</th><th>cap</th><th>left</th>
<th>days left</th></tr>{budget}</table>
<h3>Most requested skills you don't have</h3><ul>{gaps or '<li class=muted>none</li>'}</ul>""")

    def review(self) -> str:
        conn = self.conn()
        try:
            rows = conn.execute(
                "SELECT r.*, j.company, j.title, j.status AS job_status FROM resume_versions r"
                " JOIN jobs j ON j.id=r.job_id WHERE r.review_status='pending'"
                " AND r.id=(SELECT MAX(id) FROM resume_versions WHERE job_id=r.job_id)"
                " ORDER BY r.id").fetchall()
        finally:
            conn.close()
        body = "".join(
            f"<tr><td><a href='/job/{r['job_id']}'>{esc(r['company'])} - {esc(r['title'])}</a></td>"
            f"<td>v{r['id']}</td><td class={'ok' if r['verified'] else 'bad'}>"
            f"{'verified' if r['verified'] else 'FAILED'}</td><td>{esc(r['job_status'])}</td><td>"
            + (self.form(f"/resume/{r['id']}/approve", "Approve") + " " if r["verified"] else "")
            + self.form(f"/resume/{r['id']}/reject", "Reject")
            + f" <a href='/edit/{r['id']}'>Edit</a></td></tr>" for r in rows)
        return self.page("Review queue", "<table><tr><th>job</th><th>version</th><th>verifier"
                         "</th><th>job status</th><th></th></tr>" +
                         (body or "<tr><td colspan=5 class=muted>nothing to review</td></tr>") +
                         "</table>")

    def job(self, job_id: int) -> str:
        conn = self.conn()
        try:
            j = db.get_job(conn, job_id)
            if j is None:
                return self.page("Not found", "<p>No such job.</p>")
            fits = conn.execute("SELECT * FROM fit_scores WHERE job_id=? ORDER BY id",
                                (job_id,)).fetchall()
            versions = conn.execute("SELECT * FROM resume_versions WHERE job_id=? ORDER BY id DESC",
                                    (job_id,)).fetchall()
            apps = conn.execute("SELECT * FROM applications WHERE job_id=? ORDER BY id",
                                (job_id,)).fetchall()
            ctx = None
            try:
                ctx = self.ctx(conn)
            except Exception as exc:  # noqa: BLE001
                log.debug("profile not loadable for diff: %s", exc)
            fit_rows = "".join(f"<tr><td>{esc(f['stage'])}</td><td>{'yes' if f['passed'] else 'no'}"
                               f"</td><td>{f['score'] if f['score'] is not None else '-'}</td><td>"
                               f"{esc('; '.join(json.loads(f['reasons_json'] or '[]')))}</td></tr>"
                               for f in fits)
            gaps = json.loads(j["gaps_json"] or "{}")
            parts = [f"<p><b>{esc(j['company'])}</b> - {esc(j['title'])} - "
                     f"{esc(j['location'] or '')} <span class=muted>({esc(j['status'])}, "
                     f"{esc(j['source'])})</span></p>",
                     f"<p><a href='{esc(j['apply_url'] or j['canonical_url'] or '#')}'>posting</a></p>",
                     f"<h3>Fit</h3><table><tr><th>stage</th><th>passed</th><th>score</th>"
                     f"<th>reasons</th></tr>{fit_rows}</table>",
                     f"<p>Gaps: missing {esc(', '.join(gaps.get('missing', [])) or 'none')}; "
                     f"featured instead {esc(json.dumps(gaps.get('equivalent', {})))}</p>"]
            for v in versions:
                parts.append(self._version_card(v, ctx))
            if apps:
                parts.append("<h3>Applications</h3><table><tr><th>mode</th><th>status</th>"
                             "<th>when</th><th>notes</th><th>screenshot</th></tr>" + "".join(
                                 f"<tr><td>{esc(a['mode'])}</td><td>{esc(a['status'])}</td><td>"
                                 f"{esc(a['submitted_at'] or a['created_at'])}</td><td>"
                                 f"{esc(a['notes'] or '')}</td><td class=muted>"
                                 f"{esc(a['screenshot'] or '')}</td></tr>" for a in apps)
                             + "</table>")
            parts.append(f"<h3>JD</h3><pre>{esc(j['description'] or '(no JD yet)')}</pre>")
        finally:
            conn.close()
        return self.page(f"Job {job_id}", "".join(parts))

    def _version_card(self, v: sqlite3.Row, ctx) -> str:
        from jobhunter.tailor.content import TailoredResume

        head = (f"<div class=card><b>Resume v{v['id']}</b> <span class=muted>cluster "
                f"{esc(str(v['cluster']))}, review {esc(v['review_status'])}, "
                f"{'verified' if v['verified'] else 'NOT verified'}</span><br>"
                f"<span class=muted>{esc(v['path'] or '')}<br>sha256 {esc(v['sha256'] or '')}"
                f"</span>")
        problems = json.loads(v["violations_json"] or "[]")
        if problems:
            head += "<ul>" + "".join(f"<li class=bad>{esc(p)}</li>" for p in problems) + "</ul>"
        if v["critic_json"]:
            c = json.loads(v["critic_json"])
            head += (f"<p>Critic: {esc(c['verdict'])}, alignment {c['alignment']}, clarity "
                     f"{c['clarity']}; {esc('; '.join(c.get('red_flags', [])))}</p>")
        if ctx is not None and v["content_json"] and v["content_json"] != "{}":
            content = TailoredResume.from_json(v["content_json"])
            master = ctx.profile.bullet_map()
            rows = []
            for b in content.all_bullets():
                src = master.get(b.id)
                diff = word_diff(src.text, b.text) if src else esc(b.text)
                rows.append(f"<tr><td class=muted>{esc(b.id)}</td><td>{diff}</td></tr>")
            skills = "; ".join(f"{s.label}: " + ", ".join(ctx.vocab.name(k) for k in s.keys)
                               for s in content.skills)
            head += (f"<p><i>{esc(content.summary_text)}</i></p><table><tr><th>id</th>"
                     f"<th>bullet (changes vs master profile)</th></tr>{''.join(rows)}</table>"
                     f"<p class=muted>{esc(skills)}</p>")
        head += (self.form(f"/resume/{v['id']}/approve", "Approve") + " " if v["verified"] else "")
        head += self.form(f"/resume/{v['id']}/reject", "Reject") + f" <a href='/edit/{v['id']}'>Edit</a>"
        return head + "</div>"

    def edit_form(self, vid: int, errors: list[str] | None = None) -> str:
        from jobhunter.tailor.content import TailoredResume

        conn = self.conn()
        try:
            v = conn.execute("SELECT * FROM resume_versions WHERE id=?", (vid,)).fetchone()
        finally:
            conn.close()
        if v is None or not v["content_json"] or v["content_json"] == "{}":
            return self.page("Not found", "<p>No editable resume version.</p>")
        content = TailoredResume.from_json(v["content_json"])
        fields = [f"<p><label>Summary<br><textarea name=summary rows=3>{esc(content.summary_text)}"
                  f"</textarea></label></p>"]
        for b in content.all_bullets():
            fields.append(f"<p><label class=muted>{esc(b.id)}<br><textarea name='b:{esc(b.id)}' "
                          f"rows=2>{esc(b.text)}</textarea></label></p>")
        err = "".join(f"<li class=bad>{esc(e)}</li>" for e in errors or [])
        body = (f"<p class=muted>Reword freely; the verifier rejects new tools, numbers or"
                f" claims that aren't in your master profile.</p><ul>{err}</ul>"
                f"<form method=post action='/resume/{vid}/edit'><input type=hidden name=token "
                f"value='{self.token}'>{''.join(fields)}<button>Save as new version</button></form>")
        return self.page(f"Edit resume v{vid}", body)

    def queue(self) -> str:
        conn = self.conn()
        try:
            rows = conn.execute("SELECT h.*, j.company, j.title FROM human_queue h LEFT JOIN jobs j"
                                " ON j.id=h.job_id WHERE h.status='open' ORDER BY h.id").fetchall()
        finally:
            conn.close()
        body = "".join(f"<tr><td>#{r['id']}</td><td>{esc(r['reason'])}</td><td>"
                       f"<a href='/job/{r['job_id']}'>{esc(str(r['company']))} - "
                       f"{esc(str(r['title']))}</a></td><td>{esc(r['detail'] or '')}</td><td>"
                       + self.form(f"/queue/{r['id']}/done", "Done") + "</td></tr>" for r in rows)
        return self.page("Human queue", "<table><tr><th></th><th>reason</th><th>job</th>"
                         "<th>detail</th><th></th></tr>" + (body or "<tr><td colspan=5 "
                         "class=muted>empty</td></tr>") + "</table>")

    def applications(self) -> str:
        conn = self.conn()
        try:
            rows = conn.execute(
                "SELECT a.*, j.company, j.title, r.cluster, r.sha256 FROM applications a JOIN jobs j"
                " ON j.id=a.job_id LEFT JOIN resume_versions r ON r.id=a.resume_version_id"
                " ORDER BY a.id DESC LIMIT 500").fetchall()
        finally:
            conn.close()
        body = "".join(
            f"<tr><td><a href='/job/{r['job_id']}'>{esc(r['company'])} - {esc(r['title'])}</a></td>"
            f"<td>{esc(r['portal'] or r['ats'] or '-')}</td><td>{esc(r['mode'])}</td><td>"
            f"{esc(r['status'])}</td><td>{esc(r['submitted_at'] or '')}</td><td>"
            f"v{r['resume_version_id'] or '-'} <span class=muted>{esc((r['sha256'] or '')[:10])}"
            f"</span></td></tr>" for r in rows)
        return self.page("Applications", "<table><tr><th>job</th><th>channel</th><th>mode</th>"
                         "<th>status</th><th>submitted</th><th>resume</th></tr>" +
                         (body or "<tr><td colspan=6 class=muted>none yet</td></tr>") + "</table>")

    def jobs(self, status: str | None) -> str:
        conn = self.conn()
        try:
            sql = "SELECT * FROM jobs" + (" WHERE status=?" if status else "") + \
                " ORDER BY id DESC LIMIT 500"
            rows = conn.execute(sql, (status,) if status else ()).fetchall()
        finally:
            conn.close()
        body = "".join(f"<tr><td>{r['id']}</td><td><a href='/job/{r['id']}'>{esc(r['company'])} - "
                       f"{esc(r['title'])}</a></td><td>{esc(r['location'] or '')}</td><td>"
                       f"{esc(r['status'])}</td><td>{esc(r['source'])}</td></tr>" for r in rows)
        return self.page("Jobs", "<table><tr><th>id</th><th>job</th><th>location</th>"
                         "<th>status</th><th>source</th></tr>" + body + "</table>")

    # ------------------------------------------------------------ actions
    def set_review(self, vid: int, status: str) -> None:
        conn = self.conn()
        try:
            with conn:
                row = conn.execute("SELECT job_id, verified FROM resume_versions WHERE id=?",
                                   (vid,)).fetchone()
                if row is None:
                    return
                if status == "approved" and not row["verified"]:
                    return  # an unverified resume can never be approved
                conn.execute("UPDATE resume_versions SET review_status=? WHERE id=?", (status, vid))
            db.record_event(conn, kind="review", stage="review", job_id=row["job_id"],
                            outcome=status, detail={"resume_version_id": vid})
        finally:
            conn.close()

    def save_edit(self, vid: int, form: dict[str, str]) -> tuple[bool, list[str], int | None]:
        from jobhunter.tailor.content import TailoredResume
        from jobhunter.tailor.pipeline import render_and_verify
        from jobhunter.tailor.render import sha256
        from jobhunter.tailor.verify import verify_content

        conn = self.conn()
        try:
            v = conn.execute("SELECT * FROM resume_versions WHERE id=?", (vid,)).fetchone()
            if v is None:
                return False, ["no such version"], None
            content = TailoredResume.from_json(v["content_json"])
            content.summary_text = " ".join(form.get("summary", content.summary_text).split())
            for b in content.all_bullets():
                if f"b:{b.id}" in form:
                    b.text = " ".join(form[f"b:{b.id}"].split())
            ctx = self.ctx(conn)
            problems = verify_content(content, ctx.profile, ctx.vocab, ctx.settings.tailor)
            if problems:
                return False, [str(p) for p in problems], None
            job = db.get_job(conn, v["job_id"])
            n = conn.execute("SELECT COUNT(*) FROM resume_versions WHERE job_id=?",
                             (v["job_id"],)).fetchone()[0]
            docx, pdf, problems = render_and_verify(ctx, job, content, n + 1)
            if problems:
                return False, [str(p) for p in problems], None
            with conn:
                cur = conn.execute(
                    "INSERT INTO resume_versions(job_id, cluster, path, pdf_path, sha256,"
                    " pdf_sha256, content_json, verified, review_status, violations_json,"
                    " critic_json, revisions) VALUES (?,?,?,?,?,?,?,1,'approved','[]',?,?)",
                    (v["job_id"], v["cluster"], str(docx), str(pdf) if pdf else None,
                     sha256(docx), sha256(pdf) if pdf else None, content.to_json(),
                     v["critic_json"], v["revisions"]))
            db.record_event(conn, kind="review", stage="review", job_id=v["job_id"],
                            outcome="edited", detail={"from": vid, "to": cur.lastrowid})
            return True, [], int(cur.lastrowid or 0)
        finally:
            conn.close()

    def resolve_queue(self, item_id: int) -> None:
        conn = self.conn()
        try:
            with conn:
                conn.execute("UPDATE human_queue SET status='done', resolved_at=datetime('now')"
                             " WHERE id=?", (item_id,))
        finally:
            conn.close()


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            log.debug("ui %s", fmt % args)

        def _send(self, body: str, status: int = 200) -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, to: str) -> None:
            self.send_response(303)
            self.send_header("Location", to)
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            url = urlsplit(self.path)
            path = url.path
            try:
                if path == "/":
                    return self._send(app.dashboard())
                if path == "/review":
                    return self._send(app.review())
                if path == "/queue":
                    return self._send(app.queue())
                if path == "/applications":
                    return self._send(app.applications())
                if path == "/jobs":
                    status = parse_qs(url.query).get("status", [None])[0]
                    return self._send(app.jobs(status))
                m = re.fullmatch(r"/job/(\d+)", path)
                if m:
                    return self._send(app.job(int(m.group(1))))
                m = re.fullmatch(r"/edit/(\d+)", path)
                if m:
                    return self._send(app.edit_form(int(m.group(1))))
                return self._send(app.page("Not found", "<p>Nothing here.</p>"), 404)
            except Exception as exc:  # noqa: BLE001
                log.error("ui error: %s", exc, exc_info=True)
                return self._send(app.page("Error", f"<pre>{esc(str(exc))}</pre>"), 500)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8")).items()}
            if not secrets.compare_digest(form.get("token", ""), app.token):
                return self._send(app.page("Forbidden", "<p>Bad token.</p>"), 403)
            path = urlsplit(self.path).path
            try:
                m = re.fullmatch(r"/resume/(\d+)/(approve|reject)", path)
                if m:
                    app.set_review(int(m.group(1)), "approved" if m.group(2) == "approve"
                                   else "rejected")
                    return self._redirect(self.headers.get("Referer") or "/review")
                m = re.fullmatch(r"/resume/(\d+)/edit", path)
                if m:
                    ok, errors, new_id = app.save_edit(int(m.group(1)), form)
                    if ok:
                        return self._redirect("/review")
                    return self._send(app.edit_form(int(m.group(1)), errors), 400)
                m = re.fullmatch(r"/queue/(\d+)/done", path)
                if m:
                    app.resolve_queue(int(m.group(1)))
                    return self._redirect("/queue")
                return self._send(app.page("Not found", ""), 404)
            except Exception as exc:  # noqa: BLE001
                log.error("ui error: %s", exc, exc_info=True)
                return self._send(app.page("Error", f"<pre>{esc(str(exc))}</pre>"), 500)

    return Handler


def serve(port: int = 8765, app: App | None = None) -> ThreadingHTTPServer:
    app = app or App()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    server.app = app  # type: ignore[attr-defined]
    return server
