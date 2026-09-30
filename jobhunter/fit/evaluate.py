"""Run the fit pipeline over evals/jds.yaml (labeled synthetic JDs for the fake persona)
and write precision / recall to evals/REPORT.md."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import yaml

from jobhunter import db, paths
from jobhunter.config import JHError, load_settings
from jobhunter.context import load_ctx
from jobhunter.discover import JobPosting
from jobhunter.discover.store import upsert_job
from jobhunter.fit.pipeline import score_job
from jobhunter.llm import LLMClient, fake_mode


@dataclass
class EvalRow:
    id: str
    cluster: str
    label: str
    predicted: str
    score: float | None
    reason: str


def persona_dir(home: Path) -> Path:
    return home / "tests" / "fixtures" / "persona"


def run_eval(home: Path | None = None, live: bool = False) -> tuple[list[EvalRow], float]:
    home = home or paths.home()
    jds_path = home / "evals" / "jds.yaml"
    if not jds_path.exists():
        raise JHError(f"missing {jds_path}")
    persona = persona_dir(home)
    conn = db.connect(":memory:")
    # the fake persona's profile and constraints; live mode uses YOUR settings (models,
    # budgets) and YOUR ledger so real spend is counted against your caps.
    ctx = _persona_ctx(persona, conn)
    if live:
        ctx.settings = load_settings(home)
        ctx.client = LLMClient(ctx.settings, db.connect())
    items = yaml.safe_load(jds_path.read_text(encoding="utf-8"))["jds"]
    rows: list[EvalRow] = []
    for item in items:
        posting = JobPosting(company=item["company"], title=item["title"], source="eval",
                             location=item.get("location"), description=item["description"],
                             remote="remote" in (item.get("location") or "").lower(),
                             source_ref=f"eval:{item['id']}")
        job_id, _ = upsert_job(conn, posting)
        job = db.get_job(conn, job_id)
        out = score_job(conn, job, profile=ctx.profile, constraints=ctx.constraints,
                        settings=ctx.settings, vocab=ctx.vocab, client=ctx.client)
        predicted = "fit" if out.status == "fit" else "no_fit"
        rows.append(EvalRow(item["id"], item["cluster"], item["label"], predicted, out.score,
                            (out.reasons or [""])[0]))
    return rows, ctx.constraints.fit_threshold


def _persona_ctx(persona: Path, conn):
    import shutil
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="jh-eval-"))
    (tmp / "profile").mkdir()
    (tmp / "config").mkdir()
    for name in ("master_profile", "constraints", "answers", "skill_catalog"):
        shutil.copy(persona / f"{name}.yaml", tmp / "profile" / f"{name}.yaml")
    shutil.copy(persona / "settings.yaml", tmp / "config" / "settings.yaml")
    return load_ctx(home=tmp, conn=conn)


def metrics(rows: list[EvalRow], threshold: float | None = None) -> dict[str, float]:
    def pred(r: EvalRow) -> bool:
        if threshold is None:
            return r.predicted == "fit"
        return r.score is not None and r.score >= threshold

    tp = sum(pred(r) and r.label == "fit" for r in rows)
    fp = sum(pred(r) and r.label != "fit" for r in rows)
    fn = sum((not pred(r)) and r.label == "fit" for r in rows)
    tn = sum((not pred(r)) and r.label != "fit" for r in rows)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": precision, "recall": recall}


def write_report(rows: list[EvalRow], threshold: float, path: Path, live: bool) -> str:
    m = metrics(rows)
    mode = "live LLM (settings.models.screen)" if live else "offline (JH_LLM_FAKE: keyword rubric)"
    lines = [
        "# Fit scoring eval",
        "",
        f"- Generated: {dt.datetime.now().isoformat(timespec='seconds')}",
        f"- Mode: {mode}",
        f"- JDs: {len(rows)} ({sum(r.label == 'fit' for r in rows)} labeled fit), fake persona",
        f"- Threshold: {threshold}",
        "",
        f"**Precision {m['precision']:.2f}, recall {m['recall']:.2f}** "
        f"(TP {m['tp']}, FP {m['fp']}, FN {m['fn']}, TN {m['tn']})",
        "",
        "Caveat: the labels and the offline keyword rubric were written by the same author,"
        " so offline numbers are optimistic. The number that matters is the live run on the"
        " screen model (`uv run jh eval --live`).",
        "",
        "## Threshold sweep",
        "",
        "| threshold | precision | recall |",
        "|---|---|---|",
    ]
    for t in (0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
        mt = metrics(rows, t)
        lines.append(f"| {t:.1f} | {mt['precision']:.2f} | {mt['recall']:.2f} |")
    lines += ["", "## Per JD", "", "| id | cluster | label | predicted | score | first reason |",
              "|---|---|---|---|---|---|"]
    for r in rows:
        flag = "" if (r.predicted == r.label) else " **x**"
        score = "-" if r.score is None else f"{r.score:.2f}"
        reason = r.reason.replace("|", "/")[:90]
        lines.append(f"| {r.id} | {r.cluster} | {r.label} | {r.predicted}{flag} | {score} | {reason} |")
    lines += ["", "Re-run: `uv run jh --fake-llm eval` (offline) or `uv run jh eval --live`"
              " (real screen model, counts against your budget).", ""]
    text = "\n".join(lines)
    path.write_text(text, encoding="utf-8")
    return text


def main(live: bool = False) -> tuple[dict[str, float], Path]:
    if not live and not fake_mode():
        raise JHError("offline eval needs --fake-llm (or use --live for real model calls)")
    rows, threshold = run_eval(live=live)
    path = paths.home() / "evals" / "REPORT.md"
    write_report(rows, threshold, path, live)
    return metrics(rows), path
