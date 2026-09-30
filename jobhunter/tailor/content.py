"""The tailored resume as structured data (ids into the master profile)."""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from jobhunter.models import MasterProfile


@dataclass
class BulletOut:
    id: str
    text: str


@dataclass
class RoleOut:
    work_id: str
    bullets: list[BulletOut] = field(default_factory=list)


@dataclass
class ProjectOut:
    project_id: str
    bullets: list[BulletOut] = field(default_factory=list)


@dataclass
class SkillLine:
    label: str
    keys: list[str]


@dataclass
class TailoredResume:
    job_id: int | None
    cluster: str
    summary_text: str
    summary_fact_ids: list[str]
    experience: list[RoleOut]
    projects: list[ProjectOut]
    skills: list[SkillLine]
    jd_keywords: list[str] = field(default_factory=list)   # JD skill keys (anti-stuffing)
    allowed_skill_keys: list[str] = field(default_factory=list)  # JD asks or clearly implies
    gaps: dict[str, Any] = field(default_factory=dict)
    # strong bullets left out only because of the keyword-repeat limit; a reworded version
    # that names fewer tools may be added back (after verification)
    overflow: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> TailoredResume:
        d = json.loads(text)
        return cls(
            job_id=d.get("job_id"), cluster=d.get("cluster", ""),
            summary_text=d.get("summary_text", ""), summary_fact_ids=d.get("summary_fact_ids", []),
            experience=[RoleOut(r["work_id"], [BulletOut(**b) for b in r.get("bullets", [])])
                        for r in d.get("experience", [])],
            projects=[ProjectOut(p["project_id"], [BulletOut(**b) for b in p.get("bullets", [])])
                      for p in d.get("projects", [])],
            skills=[SkillLine(s["label"], list(s["keys"])) for s in d.get("skills", [])],
            jd_keywords=d.get("jd_keywords", []), allowed_skill_keys=d.get("allowed_skill_keys", []),
            gaps=d.get("gaps", {}), overflow=d.get("overflow", []),
        )

    def all_bullets(self) -> list[BulletOut]:
        return [b for r in self.experience for b in r.bullets] + \
               [b for p in self.projects for b in p.bullets]

    def skill_keys(self) -> list[str]:
        return [k for line in self.skills for k in line.keys]


NUM_RE = re.compile(r"(?<![A-Za-z])\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> set[str]:
    out = set()
    for m in NUM_RE.finditer(text or ""):
        value = m.group(0).replace(",", "").rstrip(".")
        if value:
            out.add(str(float(value)).rstrip("0").rstrip("."))
    return out


_NUM_UNIT = re.compile(r"(?<![A-Za-z])(\d[\d,]*(?:\.\d+)?)\s*(\+|%)?\s*([A-Za-z]+|%)?")


def numbers_with_units(text: str) -> set[tuple[str, str]]:
    """(number, unit word) pairs: "12 years" and "12 promotions" are different facts."""
    out = set()
    for m in _NUM_UNIT.finditer(text or ""):
        value = str(float(m.group(1).replace(",", ""))).rstrip("0").rstrip(".")
        unit = (m.group(2) if m.group(2) == "%" else (m.group(3) or "")).lower()
        unit = unit[:-1] if unit.endswith("s") and len(unit) > 3 else unit
        out.add((value, unit))
    return out


def format_date(value: str | int | None, fmt: str = "%b %Y") -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() == "present":
        return "Present"
    m = re.match(r"^(\d{4})-(\d{2})$", text)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), 1).strftime(fmt)
    return text


def sort_key_date(value: str) -> str:
    return "9999-99" if str(value).lower() == "present" else str(value)


def work_sorted(profile: MasterProfile, ids: list[str]) -> list[str]:
    works = profile.work_map()
    return sorted(ids, key=lambda w: (sort_key_date(works[w].end), sort_key_date(works[w].start)),
                  reverse=True)


def resume_text(content: TailoredResume, profile: MasterProfile, vocab_name,
                include_protected: bool = False) -> str:
    """Plain text of the tailored parts. Keyword counting excludes protected titles and
    company names (they are copied verbatim and can't be changed); the critic sees them."""
    parts = [content.summary_text]
    works = profile.work_map()
    projects = profile.project_map()
    for role in content.experience:
        w = works[role.work_id]
        if include_protected:
            parts.append(f"{w.title}, {w.company} ({w.start} to {w.end})")
        parts += [b.text for b in role.bullets]
    for proj in content.projects:
        parts.append(projects[proj.project_id].name)
        parts += [b.text for b in proj.bullets]
    for line in content.skills:
        parts.append(f"{line.label}: " + ", ".join(vocab_name(k) for k in line.keys))
    return "\n".join(p for p in parts if p)
