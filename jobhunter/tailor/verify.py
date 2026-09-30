"""Deterministic verifier (no LLM). A resume that fails any check is never used.

Checks:
- every id exists; bullets belong to the role / project they are listed under;
- reworded bullets: numbers and tools only from the source bullet; no familiar or
  self-attested skill inside a bullet; no skill that isn't in the profile anywhere;
- summary: numbers and skills traceable to the profile;
- skills section: only profile skills the JD asks for or clearly implies, count and
  line limits; per-keyword repetition limit across the resume;
- DOCX: protected fields (contact, titles, companies, dates, education) verbatim, no
  dates that aren't in the profile, no tools that aren't in the profile, no hidden or
  white text;
- PDF: parseable, section headings present, page count within limit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from jobhunter.models import MasterProfile, TailorSettings
from jobhunter.skills import Vocabulary
from jobhunter.tailor.content import (
    TailoredResume,
    format_date,
    numbers_in,
    numbers_with_units,
    resume_text,
)


@dataclass
class Violation:
    check: str
    detail: str

    def __str__(self) -> str:
        return f"{self.check}: {self.detail}"


def profile_numbers(profile: MasterProfile) -> set[str]:
    nums: set[str] = set()
    for fact in profile.summary_facts:
        nums |= numbers_in(fact.text)
    for bullet in profile.bullet_map().values():
        nums |= numbers_in(bullet.text)
    return nums


def profile_number_units(profile: MasterProfile) -> set[tuple[str, str]]:
    out: set[tuple[str, str]] = set()
    for text in [f.text for f in profile.summary_facts] + \
            [b.text for b in profile.bullet_map().values()]:
        out |= numbers_with_units(text)
    return out


def profile_mentions(profile: MasterProfile, vocab: Vocabulary) -> set[str]:
    """Skill keys the user's own profile text already mentions (facts are the user's)."""
    parts = [f.text for f in profile.summary_facts] + [b.text for b in profile.bullet_map().values()]
    parts += [p.name for p in profile.projects] + [w.title for w in profile.work_history]
    parts += [f"{e.degree} {e.institution}" for e in profile.education]
    parts += [c.name for c in profile.certifications]
    return vocab.mentions("\n".join(parts)) | set(profile.skill_map())


def check_bullet_text(new_text: str, source_text: str, source_skills: list[str],
                      profile: MasterProfile, vocab: Vocabulary) -> list[Violation]:
    out: list[Violation] = []
    extra_nums = numbers_in(new_text) - numbers_in(source_text)
    if extra_nums:
        out.append(Violation("invented number", f"{sorted(extra_nums)} in '{new_text[:80]}'"))
    have = profile.skill_map()
    in_source = vocab.mentions(source_text)
    allowed = set(source_skills) | in_source
    for key in sorted(vocab.mentions(new_text)):
        skill = have.get(key)
        if skill is None and key in in_source:
            continue
        if skill is None:
            out.append(Violation("invented tool", f"'{vocab.name(key)}' is not in the master"
                                 f" profile: '{new_text[:80]}'"))
        elif skill.level == "familiar":
            out.append(Violation("familiar skill in bullet", f"'{skill.name}': '{new_text[:80]}'"))
        elif skill.attested and key not in in_source:
            out.append(Violation("self-attested skill in bullet",
                                 f"'{skill.name}' has no proving bullet: '{new_text[:80]}'"))
        elif key not in allowed and not skill.attested:
            out.append(Violation("tool not in source bullet",
                                 f"'{skill.name}' is not proven by this bullet: '{new_text[:80]}'"))
    return out


def verify_content(content: TailoredResume, profile: MasterProfile, vocab: Vocabulary,
                   settings: TailorSettings) -> list[Violation]:
    out: list[Violation] = []
    works, projects = profile.work_map(), profile.project_map()
    bullets, owner = profile.bullet_map(), profile.bullet_owner()
    facts = profile.fact_map()
    have = profile.skill_map()

    for role in content.experience:
        if role.work_id not in works:
            out.append(Violation("unknown id", f"work '{role.work_id}'"))
            continue
        for b in role.bullets:
            if b.id not in bullets:
                out.append(Violation("unknown id", f"bullet '{b.id}'"))
                continue
            if owner[b.id] != role.work_id:
                out.append(Violation("moved bullet", f"'{b.id}' belongs to {owner[b.id]},"
                                     f" not {role.work_id}"))
            src = bullets[b.id]
            out += check_bullet_text(b.text, src.text, src.skills, profile, vocab)
    for proj in content.projects:
        if proj.project_id not in projects:
            out.append(Violation("unknown id", f"project '{proj.project_id}'"))
            continue
        for b in proj.bullets:
            if b.id not in bullets or owner.get(b.id) != proj.project_id:
                out.append(Violation("unknown id", f"bullet '{b.id}' in project {proj.project_id}"))
                continue
            src = bullets[b.id]
            out += check_bullet_text(b.text, src.text, src.skills, profile, vocab)

    for fid in content.summary_fact_ids:
        if fid not in facts:
            out.append(Violation("unknown id", f"summary fact '{fid}'"))
    extra = numbers_with_units(content.summary_text) - profile_number_units(profile)
    if extra:
        shown = sorted(f"{n} {u}".strip() for n, u in extra)
        out.append(Violation("invented number", f"summary has {shown}"))
    known = profile_mentions(profile, vocab)
    for key in vocab.mentions(content.summary_text):
        if key not in known:
            out.append(Violation("invented tool", f"summary mentions '{vocab.name(key)}'"))

    keys = content.skill_keys()
    if len(keys) > settings.max_skills:
        out.append(Violation("too many skills", f"{len(keys)} > {settings.max_skills}"))
    if len(content.skills) > settings.max_skill_lines:
        out.append(Violation("too many skill lines", f"{len(content.skills)} >"
                             f" {settings.max_skill_lines}"))
    if len(set(keys)) != len(keys):
        out.append(Violation("duplicate skill", ", ".join(sorted({k for k in keys
                                                                   if keys.count(k) > 1}))))
    allowed = set(content.allowed_skill_keys)
    for key in keys:
        if key not in have:
            out.append(Violation("invented tool", f"skills section lists '{key}' (not in profile)"))
        elif key not in allowed:
            out.append(Violation("skill not asked by JD", f"'{have[key].name}'"))
    for gap in content.gaps.get("missing_keys", []):
        if gap in keys:
            out.append(Violation("claimed a gap", f"'{gap}' is a JD tool you don't have"))

    text = resume_text(content, profile, vocab.name)
    counts = vocab.find(text)
    for key in content.jd_keywords:
        if counts.get(key, 0) > settings.max_keyword_repeats:
            out.append(Violation("keyword stuffing", f"'{vocab.name(key)}' appears {counts[key]}x"
                                 f" (max {settings.max_keyword_repeats})"))
    return out


# ---------------------------------------------------------------- DOCX / PDF

DATE_TOKEN = re.compile(r"\b(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+"
                        r"\d{4}|\d{4}-\d{2}|(?:19|20)\d{2})\b")


def allowed_dates(profile: MasterProfile, date_format: str) -> set[str]:
    out: set[str] = set()
    for w in profile.work_history:
        for value in (w.start, w.end):
            out.add(format_date(value, date_format))
            out.add(str(value))
            m = re.match(r"^(\d{4})", str(value))
            if m:
                out.add(m.group(1))
    for e in profile.education:
        out |= {str(e.start), str(e.end)}
    for c in profile.certifications:
        out.add(str(c.year))
    for p in profile.projects:
        if p.period:
            out |= set(re.findall(r"\d{4}", p.period))
    for text in [f.text for f in profile.summary_facts] + [b.text for b in profile.bullet_map().values()]:
        out |= set(re.findall(r"(?:19|20)\d{2}", text))
    return {d for d in out if d}


def docx_text(path: Path) -> tuple[str, list[str]]:
    """Full text plus a list of hidden-text problems (hidden, white or tiny fonts)."""
    from docx import Document

    doc = Document(str(path))
    lines: list[str] = []
    hidden: list[str] = []
    paragraphs = list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                paragraphs += cell.paragraphs
    for section in doc.sections:
        for part in (section.header, section.footer):
            paragraphs += part.paragraphs
    for p in paragraphs:
        lines.append(p.text)
        for run in p.runs:
            if not run.text.strip():
                continue
            font = run.font
            color = font.color.rgb if font.color is not None and font.color.type is not None else None
            if font.hidden:
                hidden.append(f"hidden text: '{run.text[:40]}'")
            elif color is not None and str(color).upper() == "FFFFFF":
                hidden.append(f"white text: '{run.text[:40]}'")
            elif font.size is not None and font.size.pt < 5:
                hidden.append(f"tiny text ({font.size.pt}pt): '{run.text[:40]}'")
    return "\n".join(lines), hidden


def verify_docx(path: Path, content: TailoredResume, raw_profile: MasterProfile,
                profile: MasterProfile, vocab: Vocabulary, settings: TailorSettings
                ) -> list[Violation]:
    out: list[Violation] = []
    text, hidden = docx_text(path)
    out += [Violation("hidden text", h) for h in hidden]
    c = raw_profile.contact
    for label, value in (("name", c.name), ("email", c.email), ("phone", c.phone)):
        if value and value not in text:
            out.append(Violation("protected field changed", f"contact {label} '{value}' not found"
                                 " verbatim (fix profile/base_resume.docx header or the profile)"))
    works = raw_profile.work_map()
    for role in content.experience:
        w = works.get(role.work_id)
        if w is None:
            continue
        for label, value in (("title", w.title), ("company", w.company),
                             ("start", format_date(w.start, settings.date_format)),
                             ("end", format_date(w.end, settings.date_format))):
            if value not in text:
                out.append(Violation("protected field changed", f"{w.id} {label} '{value}' missing"))
    for e in raw_profile.education:
        for value in (e.institution, e.degree):
            if value not in text:
                out.append(Violation("protected field changed", f"education '{value}' missing"))
    ok_dates = allowed_dates(raw_profile, settings.date_format)
    for token in set(DATE_TOKEN.findall(text)):
        norm = re.sub(r"\s+", " ", token)
        if norm not in ok_dates:
            out.append(Violation("unknown date", f"'{norm}' is not a date in the master profile"))
    known = profile_mentions(profile, vocab) | vocab.mentions(_header_text(path))
    body = text
    for line in content.skills:
        body = body.replace(f"{line.label}:", " ")
    for key in vocab.mentions(body):
        if key not in known:
            out.append(Violation("invented tool", f"document mentions '{vocab.name(key)}'"
                                 " which is not in your profile"))
    return out


def _header_text(path: Path) -> str:
    """Text above the first section heading (the user's own name / contact block)."""
    from docx import Document

    from jobhunter.tailor.render import section_of

    lines = []
    for p in Document(str(path)).paragraphs:
        if section_of(p):
            break
        lines.append(p.text)
    return "\n".join(lines)


REQUIRED_HEADINGS = ("experience", "skills", "education")


def pdf_info(path: Path) -> tuple[int, str]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return len(reader.pages), "\n".join((p.extract_text() or "") for p in reader.pages)


def verify_pdf(path: Path, settings: TailorSettings, headings: list[str] | None = None
               ) -> list[Violation]:
    out: list[Violation] = []
    try:
        pages, text = pdf_info(path)
    except Exception as exc:  # noqa: BLE001
        return [Violation("pdf unreadable", str(exc))]
    if pages > settings.max_pages:
        out.append(Violation("too many pages", f"{pages} > {settings.max_pages}"))
    if len(text.strip()) < 200:
        out.append(Violation("pdf text", "PDF text is empty or too short (image-only?)"))
    low = text.lower()
    for heading in headings or REQUIRED_HEADINGS:
        if heading.lower() not in low:
            out.append(Violation("pdf heading missing", heading))
    return out
