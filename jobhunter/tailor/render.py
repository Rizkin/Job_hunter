"""Render a TailoredResume into the user's own DOCX (keeping its fonts and styles), then
convert to PDF with LibreOffice headless.

How the template is used: section headings (Summary, Experience, Projects, Skills,
Education, Certifications and common variants) are found by text. Everything between a
heading and the next heading is replaced; the first paragraphs found there are used as
formatting prototypes (role line, bullet, plain line), so the new content looks exactly
like the old. Everything above the first heading (name, contact line) is kept as is.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from docx import Document
from docx.text.paragraph import Paragraph

from jobhunter.config import JHError
from jobhunter.logging import get_logger
from jobhunter.models import MasterProfile, TailorSettings
from jobhunter.skills import Vocabulary
from jobhunter.tailor.content import TailoredResume, format_date
from jobhunter.tools import find_soffice

log = get_logger("tailor")

SECTION_NAMES = {
    "summary": ["summary", "professional summary", "profile", "profile summary", "about me",
                "career summary", "objective"],
    "experience": ["experience", "work experience", "professional experience", "employment",
                   "employment history", "work history", "career history"],
    "projects": ["projects", "personal projects", "selected projects", "key projects"],
    "skills": ["skills", "technical skills", "core skills", "key skills", "tools", "tech stack",
               "skills & tools", "skills and tools", "core competencies"],
    "education": ["education", "academic background", "qualifications"],
    "certifications": ["certifications", "certificates", "licenses & certifications",
                       "certifications & courses"],
}
_LOOKUP = {name: key for key, names in SECTION_NAMES.items() for name in names}


def section_of(paragraph: Paragraph) -> str | None:
    text = re.sub(r"[:\s]+$", "", paragraph.text.strip()).lower()
    if not text or len(text) > 40:
        return None
    return _LOOKUP.get(text)


def _is_bullet(p: Paragraph) -> bool:
    style = (p.style.name if p.style is not None else "").lower()
    has_num = p._p.pPr is not None and p._p.pPr.numPr is not None
    return "list" in style or has_num or p.text.lstrip().startswith(("•", "-", "–", "▪", "●"))


def _set_text(p: Paragraph, parts: list[tuple[str, bool | None]]) -> None:
    """Replace the runs of a cloned paragraph, keeping the first run's formatting."""
    runs = p._p.findall("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}r")
    proto_rpr = None
    if runs:
        rpr = runs[0].find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}rPr")
        proto_rpr = copy.deepcopy(rpr) if rpr is not None else None
    for child in list(p._p):
        if child.tag.endswith("}r") or child.tag.endswith("}hyperlink"):
            p._p.remove(child)
    for text, bold in parts:
        run = p.add_run(text)
        if proto_rpr is not None:
            run._r.insert(0, copy.deepcopy(proto_rpr))
        if bold is not None:
            run.bold = bold


def _insert_after(anchor, proto: Paragraph, parts: list[tuple[str, bool | None]]):
    new_p = copy.deepcopy(proto._p)
    anchor.addnext(new_p)
    para = Paragraph(new_p, proto._parent)
    _set_text(para, parts)
    return new_p


def _strip_bullet_char(p: Paragraph) -> str:
    m = re.match(r"^\s*([•\-–▪●])\s*", p.text)
    return m.group(1) + " " if m and not (p._p.pPr is not None and p._p.pPr.numPr is not None) \
        else ""


def render_docx(template: Path, out_path: Path, content: TailoredResume,
                raw_profile: MasterProfile, vocab: Vocabulary, settings: TailorSettings) -> Path:
    if not template.exists():
        raise JHError(f"Missing {template}: save your resume as profile/base_resume.docx")
    doc = Document(str(template))
    body = list(doc.paragraphs)
    headings = [(i, section_of(p)) for i, p in enumerate(body) if section_of(p)]
    if not any(s == "experience" for _, s in headings):
        raise JHError("base_resume.docx has no 'Experience' heading; the renderer needs one")
    works, projects = raw_profile.work_map(), raw_profile.project_map()
    found = {s for _, s in headings}
    for missing in ("summary", "skills", "education"):
        if missing not in found:
            log.warning("template has no %s heading; that section is left out", missing)

    for idx, (start, section) in enumerate(headings):
        end = headings[idx + 1][0] if idx + 1 < len(headings) else len(body)
        old = body[start + 1 : end]
        heading = body[start]
        plain = next((p for p in old if not _is_bullet(p) and p.text.strip()), None)
        bullet = next((p for p in old if _is_bullet(p)), None)
        proto_line = plain or bullet or heading
        proto_bullet = bullet or plain or heading
        prefix = _strip_bullet_char(bullet) if bullet is not None else ""
        new_items: list[tuple[Paragraph, list[tuple[str, bool | None]]]] = []

        if section == "summary":
            if content.summary_text:
                new_items.append((proto_line, [(content.summary_text, None)]))
        elif section == "experience":
            for role in content.experience:
                w = works[role.work_id]
                line = settings.role_format.format(
                    title=w.title, company=w.company, location=w.location or "",
                    start=format_date(w.start, settings.date_format),
                    end=format_date(w.end, settings.date_format)).strip(" |,")
                new_items.append((proto_line, [(line, None)]))
                for b in role.bullets:
                    new_items.append((proto_bullet, [(prefix + b.text, None)]))
        elif section == "projects":
            for proj in content.projects:
                p = projects[proj.project_id]
                title = p.name + (f" | {p.period}" if p.period else "")
                new_items.append((proto_line, [(title, None)]))
                for b in proj.bullets:
                    new_items.append((proto_bullet, [(prefix + b.text, None)]))
        elif section == "skills":
            label_bold = bool(plain is not None and plain.runs and plain.runs[0].bold)
            for line in content.skills:
                names = ", ".join(vocab.name(k) for k in line.keys)
                new_items.append((proto_line, [(f"{line.label}: ", True if label_bold else None),
                                               (names, False if label_bold else None)]))
        elif section == "education":
            for e in raw_profile.education:
                years = " - ".join(str(x) for x in (e.start, e.end) if x)
                text = ", ".join(x for x in (e.degree, e.institution, years) if x)
                new_items.append((proto_line, [(text, None)]))
        elif section == "certifications":
            for c in raw_profile.certifications:
                text = ", ".join(str(x) for x in (c.name, c.issuer, c.year) if x)
                new_items.append((proto_line, [(text, None)]))

        anchor = heading._p
        for proto, parts in new_items:
            anchor = _insert_after(anchor, proto, parts)
        for p in old:
            p._p.getparent().remove(p._p)
        if section == "projects" and not content.projects:
            heading._p.getparent().remove(heading._p)
        if section == "certifications" and not raw_profile.certifications:
            heading._p.getparent().remove(heading._p)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def to_pdf(docx_path: Path, soffice_override: str | None = None, timeout: int = 180) -> Path:
    soffice = find_soffice(soffice_override)
    if soffice is None:
        raise JHError("LibreOffice (soffice) not found; install it or set libreoffice_path in"
                      " config/settings.yaml")
    out_dir = docx_path.parent
    with tempfile.TemporaryDirectory(prefix="jh-lo-") as profile_dir:
        cmd = [str(soffice), f"-env:UserInstallation={Path(profile_dir).resolve().as_uri()}",
               "--headless", "--convert-to", "pdf", "--outdir", str(out_dir), str(docx_path)]
        env = {**os.environ, "HOME": os.environ.get("HOME", profile_dir)}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    pdf = docx_path.with_suffix(".pdf")
    if proc.returncode != 0 or not pdf.exists():
        detail = " ".join(line for line in proc.stderr.splitlines() if "javaldx" not in line)
        hint = ""
        if "could not be loaded" in proc.stderr:
            hint = (" LibreOffice's Writer component seems missing (Linux/WSL: sudo apt install"
                    " libreoffice-writer; Windows: reinstall LibreOffice with Writer).")
        raise JHError(f"PDF conversion failed: {detail.strip()[:200]}.{hint}")
    return pdf


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
